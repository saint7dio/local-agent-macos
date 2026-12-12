"""Trusted parse-only worker; transformed code runs with the existing JITless flags."""
import asyncio
import json
from pathlib import Path
from .code_tests import process
from .code_files import read,sha
from .javascript_tests import JavaScriptTests
from .store import StoreError

PROFILE='typescript-node-v1'


class TypeScriptTests(JavaScriptTests):
    report_profile=PROFILE
    def __init__(self,backend_root):
        super().__init__(backend_root)
        self.runner=self.root/'scripts/typescript_test_runner.mjs'
        self.worker=self.root/'scripts/typescript_worker.mjs'
        self.shared=self.root/'scripts/javascript_test_runner.mjs'
        self.profile=self.root/'config/typescript-tests.sb'
        self.extra_reads=[self.shared,self.worker]

    def arguments(self,view):
        args=super().arguments(view)
        return args[:1]+['-D','SHARED='+str(self.shared),'-D','WORKER='+str(self.worker)]+args[1:]

    async def transform(self,view,sources):
        if not isinstance(sources,list) or not 1<=len(sources)<=4:raise StoreError('TypeScript benötigt ausdrücklich bereitgestellte Quelldateien.')
        expected={}
        for name in sources:
            raw,_=read(view,name)
            if raw is None:raise StoreError('TypeScript-Quelle fehlt.')
            expected[name]=sha(raw)
        args=self.arguments(view)
        args.remove('--jitless')
        args+=['--disallow-code-generation-from-strings',str(self.worker),json.dumps(sources)]
        env=dict(PATH='/usr/bin:/bin',HOME=str(view),TMPDIR=str(view),LANG='en_US.UTF-8')
        try:code,out,err=await process(args,view,env,5,output_limit=524288)
        except asyncio.TimeoutError:raise StoreError('TypeScript-Parserzeitlimit erreicht; kein Projektcode ausgeführt.') from None
        if code!=0:raise StoreError('TypeScript konnte nicht im eingeschränkten Strip-Modus geparst werden. Syntax prüfen; Enums, Dekoratoren und Parameter-Properties sind nicht unterstützt.')
        try:value=json.loads(out.decode('utf-8'))
        except (ValueError,UnicodeError):raise StoreError('Ungültige TypeScript-Parserantwort.') from None
        if not isinstance(value,dict) or set(value)!={'version','records'} or value['version']!=1 or not isinstance(value['records'],list) or len(value['records'])!=len(expected):raise StoreError('Ungültiger TypeScript-Quellnachweis.')
        seen=set()
        for record in value['records']:
            if not isinstance(record,dict) or set(record)!={'path','sha256','code'} or not isinstance(record['path'],str) or record['path'] not in expected or record['path'] in seen or record['sha256']!=expected[record['path']] or not isinstance(record['code'],str) or len(record['code'].encode())>16384:
                raise StoreError('TypeScript-Transformation stimmt nicht mit den ausgewählten Dateien überein.')
            seen.add(record['path'])
        return value

    async def run(self,view,names,external,probe=False,syntax=False,sources=None):
        if probe:return await super().run(view,names,external,probe=True)
        version=await self.runtime();view=Path(view).resolve()
        value=await self.transform(view,names if syntax else sources)
        if syntax:
            for record in value['records']:
                path=view/'.local-agent-syntax.mjs';path.write_text(record['code'],encoding='utf-8')
                args=self.arguments(view)+['--check',str(path)]
                try:code,out,err=await process(args,view,dict(PATH='/usr/bin:/bin',HOME=str(view),TMPDIR=str(view),LANG='en_US.UTF-8'),5)
                finally:path.unlink()
                if code!=0:raise StoreError('Transformierte TypeScript-Syntax ungültig. Keine vorgeschlagene Datei geschrieben.')
            return dict(status='passed',runtime=version,type_check='not_run')
        cache=view/'.local-agent-transforms.json';cache.write_text(json.dumps(value,ensure_ascii=False),encoding='utf-8')
        args=self.arguments(view)+[str(self.runner),json.dumps(names)]
        try:code,out,err=await process(args,view,dict(PATH='/usr/bin:/bin',HOME=str(view),TMPDIR=str(view),LANG='en_US.UTF-8'),30)
        except asyncio.TimeoutError:raise StoreError('TypeScript-Testzeitlimit erreicht; Prozessgruppe beendet.') from None
        finally:cache.unlink()
        report=self.decode_report(code,out,view,version)
        report.update(type_check='not_run',transformation='strip-only',transformed_hashes={r['path']:sha(r['code'].encode()) for r in value['records']})
        return report
