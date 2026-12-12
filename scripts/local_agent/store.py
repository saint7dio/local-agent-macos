"""Transactional entities and durable event outbox (Python 3.9+, stdlib only).

Each thread/process owns its Store connection. BEGIN IMMEDIATE serializes state
validation with mutation, including run starts versus archive requests. Socket
clients replay the committed outbox; no network I/O occurs inside a transaction.
"""
import json
import os
import sqlite3
import uuid
import unicodedata
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

KINDS = frozenset({'workspace','conversation','attachment','plan','run','tool_call',
                   'approval','artifact','workflow','model_profile'})
TERMINAL = frozenset({'completed','failed','cancelled','budget_exceeded','interrupted'})
ACTIVE = frozenset({'queued','running','awaiting_approval','paused','pausing','cancelling'})
SCHEMA_VERSION = 3
MAX_RECORD = 1024 * 1024


class StoreError(ValueError):
    """Invalid operation; safe to expose the fixed message to a local UI."""


def now():
    return datetime.now(timezone.utc).isoformat()


def uid():
    return str(uuid.uuid4())


def identifier(value):
    try:
        return str(uuid.UUID(str(value)))
    except (ValueError, TypeError, AttributeError):
        raise StoreError('Ungültige Datensatz-ID.') from None


def serialize(value):
    raw = json.dumps(value, ensure_ascii=False, allow_nan=False, separators=(',', ':'))
    if len(raw.encode('utf-8')) > MAX_RECORD:
        raise StoreError('Datensatz zu groß; große Ergebnisse separat speichern.')
    return raw


class Store:
    def __init__(self, root):
        self.root = Path(root).absolute()
        if self.root.is_symlink():
            raise StoreError('App-Datenordner darf kein Symlink sein.')
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.root.stat().st_uid != os.getuid():
            raise PermissionError('Fremder App-Datenordner.')
        os.chmod(self.root, 0o700)
        path = self.root / 'agent.sqlite3'
        for name in ('agent.sqlite3','agent.sqlite3-wal','agent.sqlite3-shm'):
            item = self.root / name
            if item.is_symlink() or (item.exists() and (not item.is_file() or item.stat().st_uid != os.getuid())):
                raise StoreError('Unsichere Datenbankdatei.')
        self.db = sqlite3.connect(str(path), timeout=5, isolation_level=None)
        self.db.row_factory = sqlite3.Row
        self.db.create_function('unicode_casefold',1,lambda value: unicodedata.normalize('NFC',str(value).casefold()),deterministic=True)
        os.chmod(path, 0o600)
        self.db.execute('PRAGMA busy_timeout=5000')
        self.db.execute('PRAGMA foreign_keys=ON')
        self.db.execute('PRAGMA journal_mode=WAL')
        self.db.execute('PRAGMA synchronous=FULL')
        try:
            self._migrate()
        except BaseException:
            self.db.close()
            raise

    def close(self):
        self.db.close()

    @contextmanager
    def transaction(self):
        self.db.execute('BEGIN IMMEDIATE')
        try:
            yield
            self.db.execute('COMMIT')
        except BaseException:
            self.db.execute('ROLLBACK')
            raise

    def _migrate(self):
        version = self.db.execute('PRAGMA user_version').fetchone()[0]
        if version > SCHEMA_VERSION:
            raise StoreError('Datenbank stammt aus einer neueren App-Version.')
        exists = self.db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='entities'").fetchone()
        if version < SCHEMA_VERSION and exists:
            self.backup('before-schema-v2' if version<2 else 'before-schema-v3')
        with self.transaction():
            # Execute separately: executescript would implicitly commit a migration.
            script = Path(__file__).with_name('schema.sql').read_text(encoding='utf-8')
            statements = [s.strip() for s in script.split(';') if s.strip()]
            self.db.execute(statements[0])
            columns = {r['name'] for r in self.db.execute('PRAGMA table_info(entities)')}
            for name, definition in [
                ('is_archived', 'BOOLEAN NOT NULL DEFAULT 0 CHECK (is_archived IN (0, 1))'),
                ('archived_at', 'TEXT NULL'), ('state', 'TEXT NULL'), ('conversation_id', 'TEXT NULL')]:
                if name not in columns:
                    self.db.execute('ALTER TABLE entities ADD COLUMN ' + name + ' ' + definition)
            if version < 2:
                # Backfill query columns without rewriting any original JSON content.
                for row in self.db.execute('SELECT id,kind,data FROM entities').fetchall():
                    data = json.loads(row['data'])
                    if not isinstance(data,dict):
                        raise StoreError('Beschädigter Bestandsdatensatz; Sicherung prüfen.')
                    if row['kind'] == 'run':
                        self.db.execute('UPDATE entities SET state=?,conversation_id=? WHERE id=?',
                                        (data.get('state'),data.get('conversation_id'),row['id']))
            for statement in statements[1:]:
                self.db.execute(statement)
            self.db.execute('PRAGMA user_version=3')

    def _row(self, kind, value):
        if kind not in KINDS:
            raise StoreError('Unbekannter Datensatztyp.')
        row = self.db.execute('SELECT * FROM entities WHERE kind=? AND id=?', (kind,identifier(value))).fetchone()
        if row is None:
            raise StoreError('Datensatz nicht gefunden.')
        return row

    @staticmethod
    def _value(row):
        value = json.loads(row['data'])
        # Columns are authoritative; JSON cannot override archive state.
        value.update(is_archived=bool(row['is_archived']), archived_at=row['archived_at'])
        if 'conversation_is_archived' in row.keys():
            value['conversation_is_archived']=bool(row['conversation_is_archived'])
            value['effective_is_archived']=value['is_archived'] or value['conversation_is_archived']
        return value

    def get(self, kind, value):
        return self._value(self._row(kind,value))

    def put(self, kind, data):
        if kind not in KINDS or not isinstance(data,dict):
            raise StoreError('Unbekannter Datensatztyp.')
        value = dict(data)
        value['id'] = identifier(value.get('id') or uid())
        value.setdefault('created_at',now())
        value['updated_at'] = now()
        # Archive mutations must use the explicit transactional actions below.
        value.pop('is_archived',None); value.pop('archived_at',None)
        with self.transaction():
            old = self.db.execute('SELECT * FROM entities WHERE id=?',(value['id'],)).fetchone()
            if old and old['kind'] != kind:
                raise StoreError('Datensatz-ID ist bereits anders belegt.')
            state = value.get('state') if kind == 'run' else None
            conversation_id = value.get('conversation_id') if kind == 'run' else None
            if kind == 'run':
                if state not in ACTIVE | TERMINAL:
                    raise StoreError('Unbekannter Auftragszustand.')
                if old and old['conversation_id'] != conversation_id:
                    raise StoreError('Gesprächszuordnung eines Auftrags ist unveränderlich.')
                if conversation_id:
                    conversation_id = identifier(conversation_id)
                    value['conversation_id'] = conversation_id
                    parent = self._row('conversation',conversation_id)
                    if state in ACTIVE and parent['is_archived']:
                        raise StoreError('Archiviertes Gespräch zuerst wiederherstellen.')
                elif not old:
                    raise StoreError('Neuer Auftrag benötigt ein Gespräch.')
                if state in ACTIVE and old and old['is_archived']:
                    raise StoreError('Archivierten Auftrag zuerst wiederherstellen.')
            if kind == 'conversation' and old and old['is_archived']:
                # Even hidden message/history changes must wait for restore.
                old_value = json.loads(old['data'])
                comparable = dict(value);comparable.pop('updated_at',None)
                old_value.pop('updated_at',None)
                if comparable != old_value:
                    raise StoreError('Archiviertes Gespräch zuerst wiederherstellen.')
            self.db.execute('''INSERT INTO entities(id,kind,data,state,conversation_id) VALUES(?,?,?,?,?)
                ON CONFLICT(id) DO UPDATE SET data=excluded.data,state=excluded.state,conversation_id=excluded.conversation_id''',
                (value['id'],kind,serialize(value),state,conversation_id))
            return self.get(kind,value['id'])

    def all(self, kind):
        """Internal migration/recovery use. UI uses bounded list_entities instead."""
        return [self._value(r) for r in self.db.execute('SELECT * FROM entities WHERE kind=? ORDER BY rowid DESC',(kind,))]

    def list_entities(self, kind, archived=False, limit=50, offset=0, query='', chronological=False):
        if (kind not in KINDS or type(archived) is not bool or type(limit) is not int or not 1 <= limit <= 200
                or type(offset) is not int or offset < 0 or not isinstance(query,str) or len(query)>256):
            raise StoreError('Ungültige Listenabfrage.')
        # Effective archive for runs includes a hidden/archived parent conversation.
        clause = 'e.is_archived=?'
        args = [kind,int(archived)]
        if kind == 'run':
            clause = '(e.is_archived=1 OR c.is_archived=1)' if archived else 'e.is_archived=0 AND COALESCE(c.is_archived,0)=0'
            args = [kind]
        sql = 'SELECT e.*,COALESCE(c.is_archived,0) AS conversation_is_archived FROM entities e LEFT JOIN entities c ON c.id=e.conversation_id AND c.kind=\'conversation\' WHERE e.kind=? AND '+clause
        if query:
            # Literal case-insensitive substring, not user-supplied SQL wildcards.
            sql += ' AND instr(unicode_casefold(e.data),unicode_casefold(?))>0'; args.append(query)
        sql += (" ORDER BY julianday(json_extract(e.data,'$.created_at')) DESC, e.rowid DESC" if chronological else ' ORDER BY e.rowid DESC') + ' LIMIT ? OFFSET ?';args.extend([limit,offset])
        return [self._value(r) for r in self.db.execute(sql,args)]

    def queued(self,limit=50):
        if type(limit) is not int or not 1<=limit<=200:
            raise StoreError('Ungültiges Limit.')
        return [self._value(r) for r in self.db.execute('''SELECT e.* FROM entities e INDEXED BY runs_active_queue
            LEFT JOIN entities c ON c.id=e.conversation_id AND c.kind='conversation'
            WHERE e.kind='run' AND e.is_archived=0
            AND e.state IN ('queued','running','awaiting_approval','paused','pausing','cancelling')
            AND e.state='queued' AND COALESCE(c.is_archived,0)=0 ORDER BY e.rowid LIMIT ?''',(limit,))]

    def _event(self,kind,payload,run_id=None):
        raw = serialize(payload)
        if len(raw.encode('utf-8')) > MAX_RECORD - 4096:
            raise StoreError('Ereignis zu groß; Artefaktverweis verwenden.')
        cursor = self.db.execute('INSERT INTO events(run_id,kind,data,created_at) VALUES(?,?,?,?)',
                                 (run_id,kind,raw,now()))
        return cursor.lastrowid

    def event(self,kind,data,run_id=None):
        with self.transaction():
            return self._event(kind,data,run_id)

    def _set_archived(self,row,archived):
        if bool(row['is_archived']) == archived:
            return False
        timestamp = now() if archived else None
        self.db.execute('UPDATE entities SET is_archived=?,archived_at=? WHERE id=?',
                        (int(archived),timestamp,row['id']))
        kind = row['kind'] + ('.archived' if archived else '.restored')
        self._event(kind,dict(id=row['id'],is_archived=archived,archived_at=timestamp),
                    row['id'] if row['kind']=='run' else None)
        return True

    def archive_conversation(self,conversation_id):
        with self.transaction():
            row = self._row('conversation',conversation_id)
            # Unknown legacy states are conservatively non-terminal too.
            terminal = ','.join('?' for _ in TERMINAL)
            active = self.db.execute("SELECT 1 FROM entities WHERE kind='run' AND conversation_id=? AND (state IS NULL OR state NOT IN ("+terminal+')) LIMIT 1',
                                     (row['id'],*sorted(TERMINAL))).fetchone()
            if active:
                raise StoreError('Gespräch enthält noch einen nicht beendeten Auftrag.')
            changed = self._set_archived(row,True)
            return dict(changed=changed,entity=self.get('conversation',row['id']))

    def restore_conversation(self,conversation_id):
        with self.transaction():
            row = self._row('conversation',conversation_id)
            changed = self._set_archived(row,False)
            return dict(changed=changed,entity=self.get('conversation',row['id']))

    def archive_run(self,run_id):
        with self.transaction():
            row = self._row('run',run_id)
            if row['state'] not in TERMINAL:
                raise StoreError('Auftrag muss zuerst beendet oder abgebrochen werden.')
            changed = self._set_archived(row,True)
            return dict(changed=changed,entity=self.get('run',row['id']))

    def restore_run(self,run_id):
        with self.transaction():
            row = self._row('run',run_id)
            parent_changed = False
            if row['conversation_id']:
                parent_changed = self._set_archived(self._row('conversation',row['conversation_id']),False)
            changed = self._set_archived(row,False)
            return dict(changed=changed or parent_changed,restored_conversation=parent_changed,
                        entity=self.get('run',row['id']))

    def events(self,after=0,limit=128):
        if type(after) is not int or after<0 or type(limit) is not int or not 1<=limit<=128:
            raise StoreError('Ungültiger Ereigniscursor.')
        rows = self.db.execute('SELECT * FROM events WHERE seq>? ORDER BY seq LIMIT ?',(after,limit))
        return [dict(version=1,type='event',seq=r['seq'],run_id=r['run_id'],kind=r['kind'],
                     payload=json.loads(r['data']),created_at=r['created_at']) for r in rows]

    def snapshot(self):
        # One read transaction gives a consistent snapshot/cursor pair for replay.
        self.db.execute('BEGIN')
        try:
            kinds=['workspace','conversation','attachment','plan','run','approval','artifact','workflow','model_profile']
            result=dict(entities={k:self.list_entities(k) for k in kinds},
                        cursor=self.db.execute('SELECT COALESCE(MAX(seq),0) FROM events').fetchone()[0])
            self.db.execute('COMMIT')
            return result
        except BaseException:
            self.db.execute('ROLLBACK');raise

    def recover(self):
        for run in self.all('run'):
            if run.get('state') in {'running','cancelling','pausing'}:
                run.update(state='interrupted',finished_at=now(),message='Dienst unterbrochen; bewusst neu starten.')
                self.put('run',run)
                self.event('run.interrupted',dict(id=run['id']),run['id'])

    def backup(self,label='backup'):
        if not label.replace('-','').isalnum():
            raise StoreError('Ungültiger Sicherungsname.')
        path=self.root/(label+'-'+uid()+'.sqlite3')
        destination=sqlite3.connect(str(path))
        try:
            self.db.backup(destination)
            destination.execute('PRAGMA journal_mode=DELETE')
        finally:
            destination.close()
        os.chmod(path,0o600)
        return path
