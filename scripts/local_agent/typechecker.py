"""Pinned, offline static checks in a separate no-emit compiler process."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
from .code_files import read,parent,current
from .code_tests import process
from .javascript_tests import NODE
from .policy import open_directory
from .store import StoreError
from .typescript_profile import valid_path


def dependency_read(root,name,limit):
    fd,leaf=parent(root,name)
    try:return current(fd,leaf,limit)
    finally:os.close(fd)


class TypeChecker:
    max_sources=4
    def __init__(self,root):
        self.root=Path(root);self.install=self.root/'runtime/typescript-checker-v1'
        self.worker=self.root/'scripts/typescript_check_worker.cjs';self.profile=self.root/'config/typescript-check.sb'
        self.lock=self.root/'config/typescript-checker.lock.json'

    def snapshot(self):
        lock=json.loads(self.lock.read_text())
        return dict(version=1,compiler='6.0.3',node_types='24.10.1',undici_types='7.16.0',manifest_sha256=lock['manifest_sha256'])

    def verify(self):
        try:
            directory=open_directory(self.install);os.close(directory)
            raw,_=dependency_read(self.install,'manifest.json',262144)
            if raw is None or hashlib.sha256(raw).hexdigest()!=self.snapshot()['manifest_sha256']:raise StoreError('Checker-Dateimanifest verändert.')
            value=json.loads(raw)
            for name,digest in value['files'].items():
                data,_=dependency_read(self.install,name,16*1024*1024)
                if data is None or hashlib.sha256(data).hexdigest()!=digest:raise StoreError('Lokale Compilerdatei verändert.')
            return value
        except (OSError,ValueError,KeyError):raise StoreError('Geprüfter lokaler TypeScript-Checker fehlt. Setup separat ausführen; kein Download während Aufträgen.') from None

    async def invoke(self,view,sources,output_limit=65536):
        if not isinstance(sources,list) or not 1<=len(sources)<=self.max_sources or any(not isinstance(n,str) for n in sources) or len(set(sources))!=len(sources):
            raise StoreError('Typprüfung benötigt eindeutige ausgewählte TypeScript-Quellen.')
        for name in sources:valid_path(name,name.endswith('.test.mts'))
        await asyncio.to_thread(self.verify)
        expected={}
        for name in sources:
            raw,_=read(view,name)
            if raw is None:raise StoreError('Typprüfungsquelle fehlt.')
            expected[name]=hashlib.sha256(raw).hexdigest()
        args=['/usr/bin/sandbox-exec']
        for key,value in dict(NODE=NODE,RUNNER=self.worker,CHECKER=self.install,VIEW=view).items():args+=['-D',key+'='+str(value)]
        args+=['-f',str(self.profile),str(NODE),'--jitless','--no-addons','--permission','--max-old-space-size=192','--stack-size=1024',
               '--allow-fs-read='+str(view),'--allow-fs-read='+str(self.install),'--allow-fs-read='+str(self.worker),str(self.worker),str(self.install),json.dumps(sources)]
        try:code,out,err=await process(args,view,dict(PATH='/usr/bin:/bin',HOME=str(view),TMPDIR=str(view),LANG='en_US.UTF-8'),20,output_limit=output_limit,rss_limit=384*1024*1024)
        except asyncio.TimeoutError:raise StoreError('Statische Typprüfung wegen Zeitlimit beendet; nicht als bestanden gewertet.') from None
        try:value=json.loads(out.decode())
        except (ValueError,UnicodeError):raise StoreError('Kein gültiger statischer Typbericht; keine bestandene Typprüfung behauptet.') from None
        return code,value,expected

    def validate_report(self,code,value,expected,sources):
        fields={'version','compiler','status','diagnostic_count','diagnostics','file_hashes','read_bytes','rss_bytes'}
        if (not isinstance(value,dict) or set(value)!=fields or type(value.get('version')) is not int or value['version']!=1 or
            value.get('compiler')!='6.0.3' or value.get('status') not in ('passed','failed') or value.get('file_hashes')!=expected):
            raise StoreError('Statischer Typbericht passt nicht zu den Quellversionen.')
        if type(value.get('diagnostic_count')) is not int or value['diagnostic_count']<0 or not isinstance(value.get('diagnostics'),list) or len(value['diagnostics'])>20:
            raise StoreError('Ungültige TypeScript-Diagnostik.')
        if any(type(value.get(k)) is not int or not 0<=value[k]<=limit for k,limit in [('read_bytes',33554432),('rss_bytes',384*1024*1024)]):
            raise StoreError('Ungültiger Compiler-Verbrauchsnachweis.')
        if ((value['status']=='passed' and (code!=0 or value['diagnostic_count']!=0 or value['diagnostics'])) or
            (value['status']=='failed' and (code!=1 or value['diagnostic_count']==0 or len(value['diagnostics'])!=min(20,value['diagnostic_count'])))):
            raise StoreError('Typbericht und Compilerstatus widersprechen sich.')
        for row in value['diagnostics']:
            if (not isinstance(row,dict) or set(row)!={'code','path','line','column','message'} or type(row['code']) is not int or
                (row['path'] is not None and (not isinstance(row['path'],str) or row['path'] not in sources+['<Standardtypen>'])) or not isinstance(row['message'],str) or len(row['message'])>400 or
                any(v is not None and (type(v) is not int or v<1) for v in (row['line'],row['column']))):
                raise StoreError('Ungültige TypeScript-Diagnostik.')
        return value

    async def run(self,view,sources):
        code,value,expected=await self.invoke(view,sources)
        return self.validate_report(code,value,expected,sources)
