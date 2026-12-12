"""Explicit, frozen Python project maps through a separate pinned Aider parser."""
import asyncio
import hashlib
import json
import os
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from coordination import locked,BusyError
from .code_tests import process
from .policy import Filter,read_at,relative_path,protected
from .store import StoreError,uid,identifier,serialize,now

SCOPE='workspace_repo_map'
VERSION='0.86.0'
MAX_FILES=8
MAX_FILE=65536
MAX_INPUT=128*1024
MAP_BYTES=800
FIELDS={'version','engine','engine_version','text','map_budget_bytes','budget_unit','warnings_count'}


def sha(data):return hashlib.sha256(data).hexdigest()


def validate_result(value):
    if (not isinstance(value,dict) or set(value)!=FIELDS or type(value.get('version')) is not int or value['version']!=1 or
        value.get('engine')!='aider-repomap' or value.get('engine_version')!=VERSION or
        type(value.get('map_budget_bytes')) is not int or value['map_budget_bytes']!=MAP_BYTES or
        value.get('budget_unit')!='utf8_bytes' or type(value.get('warnings_count')) is not int or not 0<=value['warnings_count']<=1000 or
        not isinstance(value.get('text'),str) or not value['text'].strip() or len(value['text'].encode())>MAP_BYTES):
        raise StoreError('Keine gültige, begrenzte Projektübersicht vom Parser erhalten.')
    return value


class AiderParser:
    def __init__(self,backend_root):self.root=Path(backend_root)
    async def run(self,work,paths):
        runtime=self.root/'runtime/aider';launcher=runtime/'bin/python';python=launcher.resolve()
        worker=self.root/'scripts/repomap_worker.py';profile=self.root/'config/repomap-worker.sb'
        if sys.platform!='darwin' or not launcher.is_file() or worker.is_symlink() or not worker.is_file() or profile.is_symlink() or not profile.is_file():
            raise StoreError('Die geprüfte lokale Aider-Parserumgebung ist nicht verfügbar. Keine automatische Installation.')
        stage=work/'files';cache=work/'cache';cache.mkdir(mode=0o700)
        args=['/usr/bin/sandbox-exec']
        for key,value in dict(PYTHON=python,PYTHON_HOME=python.parent.parent,RUNTIME=runtime,WORK=stage,CACHE=cache,WORKER=worker).items():args+=['-D',key+'='+str(value)]
        args+=['-f',str(profile),str(launcher),str(worker),json.dumps(paths),str(cache)]
        home=cache/'home';home.mkdir(mode=0o700)
        env=dict(PATH='/usr/bin:/bin',HOME=str(home),TMPDIR=str(cache),LANG='en_US.UTF-8',PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',
                 HF_HUB_OFFLINE='1',HF_HUB_DISABLE_TELEMETRY='1',AIDER_ANALYTICS_DISABLE='true',DO_NOT_TRACK='1',TIKTOKEN_CACHE_DIR=str(home/'tiktoken'))
        try:code,out,_=await process(args,stage,env,15,output_limit=16384,rss_limit=384*1024*1024,disk_root=work)
        except asyncio.TimeoutError:raise StoreError('Zeitlimit der Projektübersicht erreicht. Parserprozess wurde beendet.') from None
        if code:raise StoreError('Statische Projektübersicht fehlgeschlagen. Version, Parser und kleinere Dateiauswahl prüfen.')
        try:return validate_result(json.loads(out.decode('utf-8')))
        except (ValueError,UnicodeError):raise StoreError('Projektübersicht konnte nicht sicher gelesen werden.') from None


class RepoMaps:
    def __init__(self,store,workspaces,backend_root,parser=None):
        self.store=store;self.workspaces=workspaces;self.root=Path(backend_root);self.parser=parser or AiderParser(backend_root)

    def snapshot(self,workspace_id,paths):
        if (not isinstance(paths,list) or not 1<=len(paths)<=MAX_FILES or any(not isinstance(p,str) for p in paths) or len(set(paths))!=len(paths)):
            raise StoreError('Eine bis acht unterschiedliche Python-Dateien ausdrücklich auswählen.')
        workspace,manifest,policies=self.workspaces._data(workspace_id);policy=Filter(workspace['path'],policies)
        allowed={r['path'] for r in manifest['rows'] if not r['excluded'] and not r.get('directory')}
        items=[];total=0
        for path in sorted(paths):
            relative_path(path)
            try:path_bytes=len(path.encode('utf-8'))
            except UnicodeError:raise StoreError('Ungültiger Dateipfad.') from None
            if (path not in allowed or policy.reason(path) or protected(path,rules=True) or not path.endswith('.py') or
                path_bytes>240 or any(ord(c)<32 or ord(c)==127 for c in path)):
                raise StoreError('Nur freigegebene Python-Dateien mit kurzen regulären Pfaden verwenden.')
            data,_=read_at(workspace['path'],path,MAX_FILE)
            try:
                if b'\0' in data:raise UnicodeError()
                data.decode('utf-8')
            except UnicodeError:raise StoreError('Projektübersicht benötigt UTF-8-Python-Dateien.') from None
            total+=len(data)
            if total>MAX_INPUT:raise StoreError('Dateiauswahl größer als 128 KiB. Weniger Python-Dateien wählen.')
            items.append(dict(path=path,data=data,sha256=sha(data),bytes=len(data)))
        return workspace,items

    async def create(self,workspace_id,paths):
        workspace_id=identifier(workspace_id)
        try:
            with ExitStack() as reservation:
                reservation.enter_context(locked(self.root/'state/job.lock'))
                reservation.enter_context(locked(self.root/'logs/ui-turn.lock'))
                workspace,items=await asyncio.to_thread(self.snapshot,workspace_id,paths)
                started=time.monotonic()
                with tempfile.TemporaryDirectory(prefix='local-agent-repomap-',dir='/private/tmp') as directory:
                    work=Path(directory).resolve()
                    stage=work/'files';stage.mkdir(mode=0o700)
                    for item in items:
                        target=stage/item['path'];target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                        with target.open('xb') as stream:stream.write(item['data'])
                        os.chmod(target,0o600)
                    result=validate_result(await self.parser.run(work,[i['path'] for i in items]))
                sources=[{k:i[k] for k in ('path','sha256','bytes')} for i in items]
                # User edits outside our locks still need a fresh source check.
                _,current=await asyncio.to_thread(self.snapshot,workspace_id,paths)
                if sources!=[{k:i[k] for k in ('path','sha256','bytes')} for i in current]:raise StoreError('Projektdateien während der Übersichtserstellung geändert. Neu erstellen.')
                value=dict(id=uid(),scope=SCOPE,version=1,workspace_id=workspace_id,workspace_name=workspace['name'],
                           sources=sources,created_at=now(),text=result['text'],sha256=sha(result['text'].encode()),
                           source_bytes=sum(i['bytes'] for i in items),map_budget_bytes=MAP_BYTES,budget_unit='utf8_bytes',
                           engine='aider-repomap',engine_version=VERSION,warnings_count=result['warnings_count'],elapsed_seconds=time.monotonic()-started)
                with self.store.transaction():
                    self.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(value['id'],'artifact',serialize(value)))
                    self.store._event('workspace.repo_map_created',dict(id=value['id'],workspace_id=workspace_id))
                return self.get(value['id'])
        except BusyError:raise StoreError('Ein anderer Auftrag läuft. Projektübersicht nach Abschluss erneut erstellen.') from None

    def get(self,map_id):
        value=self.store.get('artifact',identifier(map_id))
        if (value.get('scope')!=SCOPE or value.get('version')!=1 or not isinstance(value.get('text'),str) or
            len(value['text'].encode())>MAP_BYTES or sha(value['text'].encode())!=value.get('sha256')):
            raise StoreError('Keine unveränderte Projektübersicht gefunden.')
        return value

    def list(self,workspace_id,offset=0):
        workspace_id=identifier(workspace_id);self.workspaces._data(workspace_id)
        if type(offset) is not int or offset<0:raise StoreError('Ungültige Übersichtsseite.')
        rows=self.store.db.execute("SELECT id FROM entities WHERE kind='artifact' AND json_extract(data,'$.scope')=? AND json_extract(data,'$.workspace_id')=? ORDER BY rowid DESC LIMIT 21 OFFSET ?",(SCOPE,workspace_id,offset)).fetchall()
        values=[self.get(r['id']) for r in rows[:20]]
        return dict(items=values,has_more=len(rows)>20)

    def require_fresh(self,map_id):
        value=self.get(map_id)
        _,items=self.snapshot(value['workspace_id'],[s['path'] for s in value['sources']])
        if value['sources']!=[{k:i[k] for k in ('path','sha256','bytes')} for i in items]:
            raise StoreError('Projektübersicht ist veraltet. Vor dem Anhängen neu erstellen.')
        return value
