"""Read-only import of fixed desktop JSON records; never a client-selected path.

Each existing single-turn job becomes a conversation with one run. Original
records remain untouched; SQLite owns archive metadata and keeps a full copy.
"""
import fcntl
import json
import os
import stat
import uuid
from datetime import datetime
from pathlib import Path
from .store import StoreError, TERMINAL, serialize


class DesktopBridge:
    def __init__(self, store, backend_root):
        self.store=store
        self.root=Path(backend_root).resolve()
        if not (self.root/'scripts/desktop_control.py').is_file():
            raise StoreError('Desktop-Backend fehlt.')
        self.cache={}

    def busy(self):
        path=self.root/'state/job.lock'
        try:fd=os.open(path,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:return False
        try:
            try:fcntl.flock(fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:return True
            fcntl.flock(fd,fcntl.LOCK_UN);return False
        finally:os.close(fd)

    @staticmethod
    def read(path):
        try:
            fd=os.open(path,os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            with os.fdopen(fd,'rb') as source:
                metadata=os.fstat(source.fileno())
                if not stat.S_ISREG(metadata.st_mode) or metadata.st_size>1048576:return None
                raw=source.read(1048577)
            if len(raw)>1048576:return None
            value=json.loads(raw)
            if (not isinstance(value,dict) or value.get('version')!=1 or value.get('kind') not in {'job','tests'}
                    or value.get('result') not in {None,'passed','failed','timeout','error'}
                    or value.get('stage') not in {'preparing','coding','testing','restoring','finished'}
                    or not isinstance(value.get('task'),str) or len(value['task'].encode())>16384
                    or not isinstance(value.get('response'),str) or len(value['response'])>65536
                    or not isinstance(value.get('diff'),str) or len(value['diff'])>65536):return None
            datetime.fromisoformat(value['started_at'])
            if not value['task'].splitlines():return None
            if str(uuid.UUID(value['id']))!=path.stem.lower():return None
            return value
        except (OSError,ValueError,KeyError,TypeError):return None

    def sync(self):
        folder=self.root/'state/desktop-runs'
        if folder.is_symlink():raise StoreError('Unsicherer Desktop-Verlauf.')
        changed=0;busy=self.busy()
        for path in sorted(folder.glob('*.json')):
            record=self.read(path)
            if record is None:continue
            state={'passed':'completed','failed':'failed','timeout':'budget_exceeded','error':'failed'}.get(record['result'])
            if state is None:state='running' if busy else 'interrupted'
            signature=json.dumps([record,state],sort_keys=True,ensure_ascii=False)
            if self.cache.get(path.name)==signature:continue
            run_id=str(uuid.UUID(record['id']))
            conversation_id=str(uuid.uuid5(uuid.NAMESPACE_URL,'local-agent-desktop:'+str(self.root)+':'+run_id))
            conversation=dict(id=conversation_id,title=record['task'].splitlines()[0][:80],
                created_at=record['started_at'],legacy_run_id=run_id,
                messages=[dict(role='user',text=record['task']),dict(role='assistant',text=record['response'])])
            run=dict(id=run_id,conversation_id=conversation_id,state=state,title=conversation['title'],
                     created_at=record['started_at'],prompt=record['task'],legacy_record=record)
            # Import the pair and event atomically, preserving authoritative columns.
            with self.store.transaction():
                existing=self.store.db.execute('SELECT * FROM entities WHERE id=?',(run_id,)).fetchone()
                # Recheck after obtaining the write lock: an archive may race an import.
                if existing and (existing['is_archived'] or self.store.get('conversation',conversation_id)['is_archived']):
                    self.cache[path.name]=signature
                    continue
                for kind,value in [('conversation',conversation),('run',run)]:
                    old=self.store.db.execute('SELECT kind FROM entities WHERE id=?',(value['id'],)).fetchone()
                    if old and old['kind']!=kind:raise StoreError('ID-Konflikt beim Verlaufsimport.')
                    self.store.db.execute('''INSERT INTO entities(id,kind,data,state,conversation_id) VALUES(?,?,?,?,?)
                        ON CONFLICT(id) DO UPDATE SET data=excluded.data,state=excluded.state,conversation_id=excluded.conversation_id''',
                        (value['id'],kind,serialize(value),state if kind=='run' else None,conversation_id if kind=='run' else None))
                self.store._event('desktop.synced',dict(id=run_id),run_id)
            self.cache[path.name]=signature;changed+=1
        return dict(changed=changed)

    def list(self,kind='run',archived=False,limit=20,offset=0,query=''):
        if kind not in {'run','conversation'}:raise StoreError('Ungültiger Verlaufstyp.')
        rows=self.store.list_entities(kind,archived,limit,offset,query,chronological=True)
        items=[]
        for row in rows:
            mode=row.get('mode','legacy')
            run_id=row['id'] if kind=='run' else row.get('legacy_run_id')
            if mode in {'chat','task'} and kind=='conversation':
                latest=self.store.db.execute("SELECT id FROM entities WHERE kind='run' AND conversation_id=? ORDER BY rowid DESC LIMIT 1",(row['id'],)).fetchone()
                run_id=latest['id'] if latest else None
            if not run_id and mode not in {'chat','task'}:continue
            run=self.store.get('run',run_id) if run_id else None
            conversation_id=run['conversation_id'] if run else row['id']
            state=run['state'] if run else 'idle'
            active=self.store.db.execute("SELECT 1 FROM entities WHERE kind='run' AND conversation_id=? AND state IN ('running','queued','awaiting_approval','paused','pausing','cancelling') LIMIT 1",(conversation_id,)).fetchone()
            items.append(dict(id=row['id'],kind=kind,mode=mode,run_id=run_id or row['id'],conversation_id=conversation_id,
                title=row.get('title','Auftrag'),created_at=row.get('created_at',''),
                state=state,is_archived=row['is_archived'],
                run_is_archived=run['is_archived'] if run else False,
                effective_is_archived=row.get('effective_is_archived',row['is_archived']),
                conversation_is_archived=self.store.get('conversation',conversation_id)['is_archived'],
                can_archive=(not active if kind=='conversation' else state in TERMINAL)))
        return dict(items=items,has_more=len(rows)==limit)

    def get(self,run_id):
        run=self.store.get('run',run_id)
        if 'legacy_record' not in run:raise StoreError('Kein Desktop-Verlauf vorhanden.')
        return dict(record=run['legacy_record'],run_id=run['id'],conversation_id=run['conversation_id'],
                    is_archived=run['is_archived'],conversation_is_archived=self.store.get('conversation',run['conversation_id'])['is_archived'],
                    can_archive=run['state'] in TERMINAL)
