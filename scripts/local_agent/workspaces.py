"""Explicitly approved project snapshots. No source writes or project execution.

Git projects get a new private snapshot repository and its own linked worktree.
Original Git metadata/history/configuration never enters the model workspace.
"""
import hashlib
import json
import os
import shutil
import selectors
import signal
import subprocess
import threading
import time
from pathlib import Path
from .policy import Filter, protected, read_at, open_directory, relative_path, POLICIES, MAX_ENTRIES
from .store import Store, StoreError, uid, now, serialize

MAX_COPY = 200*1024*1024
MAX_FILE = 32*1024*1024
MAX_TEXT = 65536
GIT_TIMEOUT=60
GIT_OUTPUT=2*1024*1024
GIT='/usr/bin/git'
ENV={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','LANG':'en_US.UTF-8',
     'GIT_CONFIG_NOSYSTEM':'1','GIT_CONFIG_GLOBAL':'/dev/null','GIT_TERMINAL_PROMPT':'0',
     'GIT_OPTIONAL_LOCKS':'0','GIT_ATTR_NOSYSTEM':'1'}
GIT_ARGS=[GIT,'-c','core.hooksPath=/dev/null','-c','core.fsmonitor=false',
          '-c','core.attributesFile=/dev/null','-c','core.autocrlf=false',
          '-c','commit.gpgsign=false','-c','protocol.ext.allow=never',
          '-c','user.name=Local Agent','-c','user.email=local-agent@localhost']


def git(args,cwd):
    process=None
    finished=False
    try:
        process=subprocess.Popen(GIT_ARGS+args,cwd=cwd,env=ENV,stdin=subprocess.DEVNULL,
                                 stdout=subprocess.PIPE,stderr=subprocess.PIPE,start_new_session=True)
        output=bytearray();errors=0;deadline=time.monotonic()+GIT_TIMEOUT
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout,selectors.EVENT_READ,'stdout')
            selector.register(process.stderr,selectors.EVENT_READ,'stderr')
            while selector.get_map():
                if time.monotonic()>deadline:raise StoreError('Git-Zeitlimit erreicht.')
                for key,_ in selector.select(timeout=min(0.1,max(0,deadline-time.monotonic()))):
                    data=key.fileobj.read1(65536)
                    if not data:selector.unregister(key.fileobj);continue
                    if key.data=='stdout':
                        if len(output)+len(data)>GIT_OUTPUT:raise StoreError('Git-Dateiliste überschreitet das Größenlimit.')
                        output.extend(data)
                    else:
                        errors+=len(data)
                        if errors>65536:raise StoreError('Git-Ausgabe überschreitet das Größenlimit.')
            process.wait(timeout=max(0.01,deadline-time.monotonic()))
        if process.returncode:raise StoreError('Git-Momentaufnahme konnte nicht geprüft oder erstellt werden.')
        finished=True
        return bytes(output)
    except (OSError,subprocess.TimeoutExpired):raise StoreError('Lokales Git nicht verfügbar oder Zeitlimit erreicht.') from None
    finally:
        if process:
            if not finished or process.poll() is None:
                try:os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError:pass
            process.wait()
            process.stdout.close();process.stderr.close()


def source_path(value,data_root):
    if not isinstance(value,str):raise StoreError('Bitte einen Projektordner wählen.')
    path=Path(value).expanduser()
    try:
        fd=open_directory(path);os.close(fd)
    except OSError:raise StoreError('Projektordner nicht lesbar oder symbolisch verknüpft.') from None
    # Do not silently import Home, OS trees, private configuration or this app's data.
    forbidden=[Path('/'),Path.home(),Path('/Users'),Path('/System'),Path('/Library'),Path('/private')]
    if path in forbidden or any(p.casefold() in {'.ssh','.aws','.gnupg','.codex'} for p in path.parts):
        raise StoreError('Bitte einen einzelnen Projektordner wählen, keinen System- oder privaten Konfigurationsordner.')
    if path==data_root or data_root in path.parents or path in data_root.parents:
        raise StoreError('App-Daten dürfen nicht als Projekt importiert werden.')
    return path


def inventory(source):
    policy=Filter(source);rows=policy.scan();by_path={r['path'].rstrip('/'):r for r in rows}
    tracked=[];is_git=(source/'.git').exists()
    if (source/'.git').is_symlink():raise StoreError('Git-Verwaltung darf kein Symlink sein.')
    if is_git:
        if not (source/'.git').is_dir():
            raise StoreError('Verknüpfte Quell-Worktrees werden noch nicht importiert. Bitte einen normalen Projektordner wählen.')
        raw=git(['--git-dir='+str(source/'.git'),'--work-tree='+str(source),'ls-files','--stage','-z'],source)
        for record in raw.split(b'\0'):
            if not record:continue
            try:metadata,name=record.split(b'\t',1);mode,oid,stage=metadata.split();relative=name.decode('utf-8')
            except (ValueError,UnicodeError):raise StoreError('Git-Dateinamen oder Index nicht unterstützt.') from None
            relative_path(relative)
            if mode not in {b'100644',b'100755'} or stage!=b'0' or protected(relative):
                raise StoreError('Git enthält Konflikte, geschützte Dateien, Symlinks oder Submodule; bitte zuerst eine bereinigte Kopie wählen.')
            try:info=os.lstat(source/relative)
            except FileNotFoundError:continue  # A locally deleted tracked file stays deleted.
            # read_at will independently reject replaced ancestors while actually copying.
            if not __import__('stat').S_ISREG(info.st_mode):raise StoreError('Versionierte Datei ist keine reguläre Datei.')
            tracked.append(relative)
            if relative not in by_path:
                reason=policy.reason(relative)
                by_path[relative]=dict(path=relative,excluded=bool(reason),reason=reason or '',size=info.st_size,directory=False,
                    signature=[info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns])
    rows=sorted(by_path.values(),key=lambda r:r['path'])
    if len(rows)>MAX_ENTRIES:raise StoreError('Zu viele versionierte Dateien für diese Importgrenze.')
    copy_paths=set(tracked)|{r['path'] for r in rows if not r['excluded']}
    copied=[r for r in rows if r['path'] in copy_paths]
    if any(r['size']>MAX_FILE for r in copied) or sum(r['size'] for r in copied)>MAX_COPY:
        raise StoreError('Projektkopie zu groß: maximal 200 MiB insgesamt und 32 MiB pro Datei. Versionierte Ausschlüsse bleiben in Git-Kopien enthalten.')
    stats=dict(included=sum(not r['excluded'] for r in rows),excluded=sum(r['excluded'] for r in rows),
               copy_bytes=sum(r['size'] for r in copied),context_bytes=sum(r['size'] for r in rows if not r['excluded']),
               tracked_excluded=sum(r['excluded'] and r['path'] in tracked for r in rows))
    fingerprint=hashlib.sha256(json.dumps([rows,policy.policies,is_git,sorted(copy_paths)],sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    return dict(rows=rows,policies=policy.policies,copy_paths=sorted(copy_paths),stats=stats,is_git=is_git,fingerprint=fingerprint)


class Workspaces:
    """Thread-safe preview tickets, SQLite connections confined to their callers."""
    def __init__(self,data_root):
        self.root=Path(data_root);self.tickets={};self.lock=threading.Lock();self.copy_lock=threading.Lock()

    @staticmethod
    def page(rows,offset=0,limit=100,query=''):
        if type(offset) is not int or offset<0 or type(limit) is not int or not 1<=limit<=200 or not isinstance(query,str) or len(query)>256:
            raise StoreError('Ungültige Dateiliste.')
        selected=[r for r in rows if query.casefold() in r['path'].casefold()]
        return dict(items=[{k:v for k,v in r.items() if k!='signature'} for r in selected[offset:offset+limit]],
                    has_more=len(selected)>offset+limit,total=len(selected))

    def inspect(self,path):
        source=source_path(path,self.root);value=inventory(source);ticket=uid()
        with self.lock:
            self.tickets={k:v for k,v in self.tickets.items() if time.monotonic()-v['time']<300}
            if len(self.tickets)>=8:self.tickets.pop(next(iter(self.tickets)))
            self.tickets[ticket]=dict(time=time.monotonic(),source=source,value=value)
        return dict(ticket=ticket,name=source.name,source=str(source),is_git=value['is_git'],stats=value['stats'],
                    **self.page(value['rows']))

    def create(self,ticket,confirmed=False):
        if confirmed is not True:raise StoreError('Die angezeigte Projektkopie muss ausdrücklich bestätigt werden.')
        with self.lock:
            preview=self.tickets.pop(ticket,None)
        if not preview or time.monotonic()-preview['time']>=300:raise StoreError('Vorschau abgelaufen. Projekt erneut prüfen.')
        if not self.copy_lock.acquire(blocking=False):raise StoreError('Eine Projektkopie wird bereits erstellt.')
        base=None
        try:
            source=source_path(str(preview['source']),self.root);value=inventory(source)
            if value['fingerprint']!=preview['value']['fingerprint']:raise StoreError('Projekt oder Regeln wurden verändert. Vorschau erneut prüfen.')
            identifier=uid();parent=self.root/'workspaces';parent.mkdir(mode=0o700,exist_ok=True)
            if parent.is_symlink():raise StoreError('Unsicherer Arbeitskopienordner.')
            base=parent/identifier;base.mkdir(mode=0o700)
            seed=base/'seed';seed.mkdir(mode=0o700);baseline=base/'baseline';baseline.mkdir(mode=0o700)
            by_path={r['path']:r for r in value['rows']};hashes={}
            for relative in value['copy_paths']:
                data,info=read_at(source,relative,MAX_FILE,allow_policy=True)
                if [info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns]!=by_path[relative]['signature']:
                    raise StoreError('Projekt wurde während des Kopierens verändert. Erneut prüfen.')
                for target in [seed/relative,baseline/relative]:
                    target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                    with target.open('xb') as output:output.write(data)
                    os.chmod(target,0o700 if info.st_mode & 0o111 else 0o600)
                hashes[relative]=hashlib.sha256(data).hexdigest()
            # Freeze policies separately, including ignored rule files absent from regular copies.
            (base/'policy.json').write_text(json.dumps(value['policies'],ensure_ascii=False,sort_keys=True))
            work=base/'work'
            if value['is_git']:
                git(['init','--quiet','--template=','--initial-branch=local-agent',str(seed)],base)
                git(['add','--force','--all','--','.'],seed)
                git(['commit','--quiet','--allow-empty','--no-verify','-m','Local project snapshot'],seed)
                git(['worktree','add','--quiet','--detach',str(work),'HEAD'],seed)
                # Checkout attributes must not normalize the user's current bytes.
                for relative in value['copy_paths']:
                    data,_=read_at(baseline,relative,MAX_FILE,allow_policy=True)
                    target=work/relative
                    with target.open('wb') as output:output.write(data)
                    os.chmod(target,(baseline/relative).stat().st_mode & 0o777)
            else:seed.rename(work)
            (base/'manifest.json').write_text(json.dumps(dict(rows=value['rows'],hashes=hashes),ensure_ascii=False))
            # Source and copied policy verification before publishing any grant.
            if inventory(source)['fingerprint']!=value['fingerprint']:
                raise StoreError('Projekt wurde während des Imports verändert. Erneut prüfen.')
            frozen=Filter(work,value['policies'])
            workspace=dict(id=identifier,name=source.name,source=str(source),path=str(work),is_git=value['is_git'],
                           stats=value['stats'],policy_hash=frozen.fingerprint(),created_at=now(),
                           permissions=dict(read_copy=True,write_copy=False,execute=False,write_source=False),
                           baseline='current-files',schema=1)
            db=Store(self.root)
            try:
                with db.transaction():
                    db.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(identifier,'workspace',serialize(workspace)))
                    db._event('workspace.created',dict(id=identifier))
                return workspace
            finally:db.close()
        except BaseException:
            if base is not None:shutil.rmtree(base,ignore_errors=True)  # Only this newly generated private directory.
            raise
        finally:self.copy_lock.release()

    def get(self,workspace_id):
        db=Store(self.root)
        try:return db.get('workspace',workspace_id)
        finally:db.close()

    def list(self):
        db=Store(self.root)
        try:return dict(items=db.list_entities('workspace',limit=100,chronological=True))
        finally:db.close()

    def _data(self,workspace_id):
        workspace=self.get(workspace_id);base=self.root/'workspaces'/workspace['id']
        if workspace.get('schema')!=1 or workspace['path']!=str(base/'work'):
            raise StoreError('Nicht unterstützter Arbeitsbereich.')
        raw,_=read_at(base,'manifest.json',4*1024*1024,allow_policy=True)
        manifest=json.loads(raw)
        policy_raw,_=read_at(base,'policy.json',2*1024*1024,allow_policy=True)
        policies=json.loads(policy_raw)
        if Filter(base/'work',policies).fingerprint()!=workspace['policy_hash']:
            raise StoreError('Gespeicherte Dateiregeln beschädigt.')
        # Rule edits in the worktree never expand the frozen grant.
        for relative,content in policies.items():
            path=base/'work'/relative
            exists=path.exists() or path.is_symlink()
            if exists != (relative in manifest['hashes']):
                raise StoreError('Ignore-Regeln der Arbeitskopie verändert. Projekt erneut importieren.')
            if exists:
                current,_=read_at(base/'work',relative,65536,allow_policy=True)
                if current.decode('utf-8-sig')!=content:raise StoreError('Ignore-Regeln der Arbeitskopie verändert. Projekt erneut importieren.')
        generated=workspace.get('generated_paths',[])
        if not isinstance(generated,list) or len(generated)>1000 or any(not isinstance(p,str) for p in generated):raise StoreError('Ungültige Liste erzeugter Codedateien.')
        if generated:
            from .code_files import read_optional
            known={r['path'] for r in manifest['rows']}
            for path in generated:
                relative_path(path)
                if path in known:continue
                reason=Filter(workspace['path'],policies).reason(path)
                data,_=read_optional(workspace['path'],path)
                if data is None:continue
                manifest['rows'].append(dict(path=path,excluded=bool(reason),reason=reason or 'Aus freigegebenem Coding-Auftrag',size=len(data),directory=False))
        return workspace,manifest,policies

    def files(self,workspace_id,offset=0,limit=100,query=''):
        workspace,manifest,policies=self._data(workspace_id)
        return self.page(manifest['rows'],offset,limit,query)

    def read(self,workspace_id,path):
        workspace,manifest,policies=self._data(workspace_id)
        relative_path(path)
        row=next((r for r in manifest['rows'] if r['path']==path),None)
        if not row or row['excluded'] or Filter(workspace['path'],policies).reason(path):
            raise StoreError('Datei ist vom freigegebenen Kontext ausgeschlossen.')
        data,_=read_at(workspace['path'],path,MAX_FILE)
        if b'\0' in data:raise StoreError('Binärdatei: Vorschau folgt mit den Dokumentwerkzeugen.')
        try:data.decode('utf-8-sig')
        except UnicodeError:raise StoreError('Keine unterstützte UTF-8-Textdatei.') from None
        content=data[:MAX_TEXT].decode('utf-8-sig',errors='ignore')
        return dict(path=path,text=content,truncated=len(data)>MAX_TEXT,total_bytes=len(data),shown_bytes=min(len(data),MAX_TEXT))
