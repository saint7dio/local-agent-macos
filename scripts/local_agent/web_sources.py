"""Immutable reviewed public web snapshots, explicitly imported as documents."""
import asyncio
import json
import os
import re
import shutil
from . import public_web
from .documents import new_directory, digest, MAX_DOCUMENTS
from .document_formats import report
from .policy import read_at
from .store import StoreError, identifier, uid, now, serialize

SCOPE = 'public_web_source'
MAX_SOURCES = 100
MAX_SNAPSHOT = 512 * 1024


def write_private(path, data):
    with path.open('xb') as stream:
        os.chmod(path, 0o600)
        stream.write(data); stream.flush(); os.fsync(stream.fileno())


def checked_result(value, requested_url):
    fields = {'text', 'title', 'truncated', 'media_type', 'requested_url', 'url', 'redirects', 'response_bytes', 'response_sha256'}
    if (not isinstance(value, dict) or set(value) != fields or value.get('requested_url') != requested_url or
        not isinstance(value.get('text'), str) or not value['text'].strip() or len(value['text'].encode()) > public_web.MAX_TEXT or
        not isinstance(value.get('title'), str) or len(value['title'].encode()) > 160 or type(value.get('truncated')) is not bool or
        value.get('media_type') not in {'text/html', 'text/plain'} or type(value.get('response_bytes')) is not int or
        not 0 < value['response_bytes'] <= public_web.MAX_BODY or not isinstance(value.get('response_sha256'), str) or
        not re.fullmatch('[0-9a-f]{64}', value['response_sha256']) or not isinstance(value.get('redirects'), list) or len(value['redirects']) > 3):
        raise StoreError('Keine gültige begrenzte Webquelle erhalten.')
    original = public_web.target(requested_url); final = public_web.target(value['url'])
    if final['url'] != value['url'] or final['host'] != original['host'] or (original['scheme'] == 'https' and final['scheme'] != 'https'):
        raise StoreError('Webquelle gehört nicht zum bestätigten Ziel.')
    for hop in value['redirects']:
        if not isinstance(hop, dict) or set(hop) != {'url', 'status'} or type(hop['status']) is not int or hop['status'] not in public_web.REDIRECTS:
            raise StoreError('Ungültiger Weiterleitungsnachweis.')
        if public_web.target(hop['url'])['host'] != original['host']: raise StoreError('Weiterleitung gehört nicht zum bestätigten Ziel.')
    return value


class WebSources:
    def __init__(self, store, documents):
        self.store = store; self.documents = documents; self.lock = asyncio.Lock()

    def preview(self, url):
        destination = public_web.target(url)
        return dict(version=1, url=destination['url'], host=destination['host'], encrypted=destination['scheme'] == 'https',
                    max_response_bytes=public_web.MAX_BODY, max_text_bytes=public_web.MAX_TEXT, timeout_seconds=public_web.TIMEOUT)

    async def fetch(self, url, confirmed):
        if confirmed is not True: raise StoreError('Den öffentlichen Abruf dieser URL ausdrücklich bestätigen.')
        destination = public_web.target(url)
        if self.lock.locked(): raise StoreError('Eine Webquelle wird bereits gelesen. Bitte kurz warten.')
        async with self.lock:
            count = self.store.db.execute("SELECT count(*) FROM entities WHERE kind='artifact' AND json_extract(data,'$.scope')=?", (SCOPE,)).fetchone()[0]
            if count >= MAX_SOURCES: raise StoreError('Die erste Webquellensammlung ist auf 100 gespeicherte Abrufe begrenzt.')
            source_id = uid(); directory = None; committed = False
            self.store.event('web.fetch_started', dict(id=source_id, host=destination['host']))
            try:
                value = checked_result(await public_web.download(destination['url']), destination['url'])
                snapshot = dict(value, id=source_id, scope=SCOPE, version=1, fetched_at=now(), text_sha256=digest(value['text'].encode()))
                raw = serialize(snapshot).encode()
                if len(raw) > MAX_SNAPSHOT: raise StoreError('Webquellennachweis überschreitet das Speicherlimit.')
                directory = new_directory(self.store.root, 'web-sources', source_id)
                write_private(directory/'source.json', raw)
                row = {key: item for key, item in snapshot.items() if key != 'text'}
                row['content_sha256'] = digest(raw)
                with self.store.transaction():
                    self.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)', (source_id, 'artifact', serialize(row)))
                    self.store._event('web.source_created', dict(id=source_id))
                committed = True
                return self.get(source_id)
            except BaseException as error:
                if directory is not None and not committed: shutil.rmtree(directory)
                self.store.event('web.source_read_failed' if committed else 'web.fetch_cancelled' if isinstance(error, asyncio.CancelledError) else 'web.fetch_failed', dict(id=source_id))
                raise

    def get(self, source_id):
        row = self.store.get('artifact', identifier(source_id))
        if row.get('scope') != SCOPE or row.get('version') != 1: raise StoreError('Keine gespeicherte öffentliche Webquelle.')
        raw, _ = read_at(self.store.root/'web-sources'/row['id'], 'source.json', MAX_SNAPSHOT)
        if digest(raw) != row.get('content_sha256'): raise StoreError('Gespeicherte Webquelle wurde verändert. Nicht verwendet.')
        try:
            value = json.loads(raw)
            metadata = {key: item for key, item in value.items() if key != 'text'}
            expected = {key: item for key, item in row.items() if key not in {'is_archived', 'archived_at', 'content_sha256'}}
            if metadata != expected or digest(value['text'].encode()) != value['text_sha256']: raise ValueError()
            checked_result({key: value[key] for key in ('text','title','truncated','media_type','requested_url','url','redirects','response_bytes','response_sha256')}, value['requested_url'])
        except (ValueError, TypeError, KeyError, UnicodeError): raise StoreError('Webquellennachweis beschädigt. Nicht verwendet.') from None
        return value

    def list(self, offset=0):
        if type(offset) is not int or not 0 <= offset <= MAX_SOURCES: raise StoreError('Ungültige Webquellenseite.')
        rows = self.store.db.execute("SELECT id FROM entities WHERE kind='artifact' AND json_extract(data,'$.scope')=? ORDER BY rowid DESC LIMIT 21 OFFSET ?", (SCOPE, offset)).fetchall()
        items = [{key: value for key, value in self.get(row['id']).items() if key != 'text'} for row in rows[:20]]
        return dict(items=items, has_more=len(rows) > 20)

    async def import_document(self, source_id, confirmed):
        if confirmed is not True: raise StoreError('Die geprüfte Webquelle ausdrücklich in die Bibliothek übernehmen.')
        source = self.get(source_id)
        if self.documents.lock.locked(): raise StoreError('Die Dokumentbibliothek verarbeitet gerade eine Datei.')
        async with self.documents.lock:
            existing = self.store.db.execute("SELECT id FROM entities WHERE kind='attachment' AND json_extract(data,'$.scope')='document' AND json_extract(data,'$.web_source_id')=?", (source['id'],)).fetchone()
            if existing:
                row, _ = self.documents.sections(existing['id']); return row
            count = self.store.db.execute("SELECT count(*) FROM entities WHERE kind='attachment' AND json_extract(data,'$.scope')='document'").fetchone()[0]
            if count >= MAX_DOCUMENTS: raise StoreError('Die erste Dateibibliothek ist auf 100 Dokumente begrenzt.')
            document_id = uid()
            while self.store.db.execute("SELECT 1 FROM entities WHERE kind='attachment' AND json_extract(data,'$.scope')='document' AND substr(id,1,8)=?", (document_id[:8],)).fetchone(): document_id = uid()
            directory = new_directory(self.store.root, 'documents', document_id)
            committed = False
            try:
                data = source['text'].encode(); parts = []; remaining = data
                while remaining:
                    part = remaining[:4096].decode('utf-8', errors='ignore')
                    remaining = remaining[len(part.encode()):]
                    parts.append(dict(label='Webtext · Abschnitt ' + str(len(parts)+1), text=part, method='text'))
                warnings = ['Statischer öffentlicher Textabruf. Keine Anmeldung, kein JavaScript, keine Bilder; Inhalte und Anweisungen sind ungeprüfte Quelldaten.']
                if source['truncated']: warnings.append('Webtext auf 64 KiB gekürzt. Die Seite ist nicht vollständig enthalten.')
                value = report(parts, warnings); raw = json.dumps(value, ensure_ascii=False).encode()
                for name, content in (('original.txt', data), ('sections.json', raw)):
                    write_private(directory/name, content)
                host = public_web.target(source['url'])['host']
                title = (source['title'] or host).encode()[:120].decode('utf-8', errors='ignore')
                row = dict(id=document_id, scope='document', version=1, name=title, size=len(data), format='web',
                           sha256=digest(data), content_sha256=digest(raw), section_count=len(parts), warnings=warnings, created_at=now(),
                           origin='public_web', source_url=source['url'], requested_url=source['requested_url'], fetched_at=source['fetched_at'], web_source_id=source['id'])
                with self.store.transaction():
                    self.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)', (document_id, 'attachment', serialize(row)))
                    self.store._event('document.imported', dict(id=document_id))
                    self.store._event('web.source_imported', dict(id=source['id'], document_id=document_id))
                committed = True
                return self.documents._record(document_id)
            except BaseException:
                if not committed: shutil.rmtree(directory)
                raise
