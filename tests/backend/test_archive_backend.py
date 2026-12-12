"""Archive/store/protocol acceptance. Run with PYTHONPATH=scripts pytest."""
import asyncio
import concurrent.futures
import json
import os
import sqlite3
import stat
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

import pytest
from local_agent.store import Store, StoreError, ACTIVE, TERMINAL, uid
from local_agent.protocol import Decoder, encode, MAX_FRAME
from local_agent.server import ArchiveServer


@pytest.fixture
def store(tmp_path):
    value=Store(tmp_path/'data')
    yield value
    value.close()


def conversation(store, **extra):
    return store.put('conversation',dict(title='Prüfung München 🟣',messages=[{'role':'user','text':'erste\nzweite Zeile'}],**extra))


def run(store,parent,state='completed'):
    return store.put('run',dict(conversation_id=parent['id'],state=state,prompt='Beispielaufgabe',
                     result={'tests':['passed'],'diff':'-alt\n+neu'},artifact_ids=[uid()]))


def test_migration_preserves_exact_legacy_json_and_backups(tmp_path):
    root=tmp_path/'data';root.mkdir()
    database=root/'agent.sqlite3'
    old=sqlite3.connect(database)
    old.execute('CREATE TABLE entities(id TEXT PRIMARY KEY,kind TEXT NOT NULL,data TEXT NOT NULL)')
    c=uid();r=uid()
    raw=json.dumps({'id':c,'messages':['Unicode ä\nβ'],'title':'Alt'},indent=4,ensure_ascii=False)
    old.execute('INSERT INTO entities VALUES(?,?,?)',(c,'conversation',raw))
    old.execute('INSERT INTO entities VALUES(?,?,?)',(r,'run',json.dumps({'id':r,'state':'queued','conversation_id':c})))
    old.commit();old.close()
    value=Store(root)
    assert value.db.execute('SELECT data FROM entities WHERE id=?',(c,)).fetchone()[0]==raw
    assert value.get('conversation',c)['is_archived'] is False
    assert value.get('conversation',c)['archived_at'] is None
    assert value.queued()[0]['id']==r
    backups=list(root.glob('before-schema-v2-*.sqlite3'));assert len(backups)==1
    with sqlite3.connect(backups[0]) as saved:
        assert len(saved.execute('PRAGMA table_info(entities)').fetchall())==3
    value.close()
    value=Store(root);value.close()
    assert len(list(root.glob('before-schema-v2-*')))==1


def test_migration_failure_rolls_back_schema_and_keeps_backup(tmp_path):
    root=tmp_path/'data';root.mkdir()
    with sqlite3.connect(root/'agent.sqlite3') as db:
        db.execute('CREATE TABLE entities(id TEXT PRIMARY KEY,kind TEXT NOT NULL,data TEXT NOT NULL)')
        db.execute('INSERT INTO entities VALUES(?,?,?)',(uid(),'conversation','bad json'))
    with pytest.raises(ValueError):Store(root)
    with sqlite3.connect(root/'agent.sqlite3') as db:
        assert len(db.execute('PRAGMA table_info(entities)').fetchall())==3
        assert db.execute('PRAGMA user_version').fetchone()[0]==0
    assert list(root.glob('before-schema-v2-*'))


def test_schema_file_executes_and_matches_migrated_schema(store,tmp_path):
    with sqlite3.connect(tmp_path/'fresh.sqlite3') as db:
        db.executescript(Path('scripts/local_agent/schema.sql').read_text())
        assert [r[1] for r in db.execute('PRAGMA table_info(entities)')]==[r[1] for r in store.db.execute('PRAGMA table_info(entities)')]


def test_lossless_idempotent_archive_restore_and_reopen(store):
    c=conversation(store);r=run(store,c)
    artifact=store.put('artifact',dict(run_id=r['id'],path='unchanged-document.docx'))
    original=store.db.execute('SELECT data FROM entities WHERE id=?',(c['id'],)).fetchone()[0]
    first=store.archive_conversation(c['id']);assert first['changed']
    stamp=first['entity']['archived_at'];assert stamp
    assert not store.archive_conversation(c['id'])['changed']
    assert store.get('conversation',c['id'])['archived_at']==stamp
    assert store.db.execute('SELECT data FROM entities WHERE id=?',(c['id'],)).fetchone()[0]==original
    assert store.get('artifact',artifact['id'])==artifact
    assert store.get('run',r['id'])==r
    assert store.list_entities('conversation')==[]
    assert store.list_entities('run')==[]
    hidden=store.list_entities('run',archived=True)[0]
    assert hidden['id']==r['id']
    assert not hidden['is_archived'] and hidden['conversation_is_archived'] and hidden['effective_is_archived']
    reopened=Store(store.root)
    assert reopened.get('conversation',c['id'])['is_archived']
    assert reopened.restore_conversation(c['id'])['changed']
    assert not reopened.restore_conversation(c['id'])['changed']
    assert reopened.get('conversation',c['id'])['archived_at'] is None
    assert [e['kind'] for e in reopened.events()]==['conversation.archived','conversation.restored']
    reopened.close()


@pytest.mark.parametrize('state',sorted(ACTIVE))
def test_active_runs_and_their_chats_cannot_be_archived(store,state):
    c=conversation(store);r=run(store,c,state)
    with pytest.raises(StoreError):store.archive_run(r['id'])
    with pytest.raises(StoreError):store.archive_conversation(c['id'])
    assert store.events()==[]
    assert not store.get('conversation',c['id'])['is_archived']


@pytest.mark.parametrize('state',sorted(TERMINAL))
def test_all_terminal_states_can_be_archived_without_changing_execution_state(store,state):
    c=conversation(store);r=run(store,c,state)
    assert store.archive_run(r['id'])['changed']
    assert not store.archive_run(r['id'])['changed']
    assert store.get('run',r['id'])['state']==state
    assert store.restore_run(r['id'])['changed']
    assert not store.restore_run(r['id'])['changed']
    assert [e['kind'] for e in store.events()]==['run.archived','run.restored']


def test_restore_run_restores_parent_atomically_and_keeps_archived_sibling(store):
    c=conversation(store);a=run(store,c);b=run(store,c)
    store.archive_run(a['id']);store.archive_run(b['id']);store.archive_conversation(c['id'])
    result=store.restore_run(a['id'])
    assert result['restored_conversation']
    assert not store.get('conversation',c['id'])['is_archived']
    assert store.get('run',b['id'])['is_archived']
    assert [e['kind'] for e in store.events()][-2:]==['conversation.restored','run.restored']
    assert [r['id'] for r in store.list_entities('run')]==[a['id']]


def test_restore_implicitly_hidden_run_restores_only_parent(store):
    c=conversation(store);r=run(store,c);store.archive_conversation(c['id'])
    before=len(store.events());result=store.restore_run(r['id'])
    assert result['changed'] and result['restored_conversation']
    assert [e['kind'] for e in store.events(before)]==['conversation.restored']


def test_event_failure_rolls_back_flag_and_outbox_together(store):
    c=conversation(store);original=store._event
    def fail(*args,**kwargs):
        original(*args,**kwargs)
        raise RuntimeError('injected storage failure')
    with patch.object(store,'_event',side_effect=fail),pytest.raises(RuntimeError):
        store.archive_conversation(c['id'])
    assert not store.get('conversation',c['id'])['is_archived']
    assert store.events()==[]


def test_parent_restore_rollback_on_second_event_failure(store):
    c=conversation(store);r=run(store,c);store.archive_run(r['id']);store.archive_conversation(c['id'])
    original=store._event
    def fail(kind,*args,**kwargs):
        if kind=='run.restored':raise RuntimeError('injected failure')
        return original(kind,*args,**kwargs)
    count=len(store.events())
    with patch.object(store,'_event',side_effect=fail),pytest.raises(RuntimeError):store.restore_run(r['id'])
    assert store.get('run',r['id'])['is_archived'] and store.get('conversation',c['id'])['is_archived']
    assert len(store.events())==count


def test_put_cannot_bypass_archive_or_change_entity_kind(store):
    c=conversation(store);r=run(store,c)
    store.archive_conversation(c['id'])
    with pytest.raises(StoreError):store.put('conversation',dict(c,title='changed',is_archived=False))
    with pytest.raises(StoreError):run(store,c,'queued')
    store.restore_conversation(c['id']);store.archive_run(r['id'])
    with pytest.raises(StoreError):store.put('run',dict(r,state='running',is_archived=False))
    with pytest.raises(StoreError):store.put('artifact',dict(id=c['id']))
    assert store.get('run',r['id'])['is_archived']


def test_archive_versus_run_start_serializes_without_invalid_combination(store):
    c=conversation(store);r=run(store,c);barrier=threading.Barrier(2)
    def operate(archive):
        other=Store(store.root)
        try:
            barrier.wait(timeout=5)
            if archive:other.archive_conversation(c['id'])
            else:other.put('run',dict(r,state='running'))
            return True
        except StoreError:return False
        finally:other.close()
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(operate,[True,False]))
    assert sum(results)==1
    assert not (store.get('conversation',c['id'])['is_archived'] and store.get('run',r['id'])['state']=='running')


def test_archive_search_pagination_and_queue_index(store):
    c=conversation(store)
    # Thousands of old records must not enter the active queue or snapshot.
    with store.transaction():
        for i in range(3000):
            data=dict(id=uid(),state='completed',conversation_id=c['id'],title='archive '+str(i))
            store.db.execute('INSERT INTO entities(id,kind,data,state,conversation_id,is_archived,archived_at) VALUES(?,?,?,?,?,1,?)',
                (data['id'],'run',json.dumps(data),'completed',c['id'],'2026-10-29T00:00:00Z'))
    queued=[run(store,c,'queued') for _ in range(3)]
    assert [r['id'] for r in store.queued()]==[r['id'] for r in queued]
    assert len(store.snapshot()['entities']['run'])==3
    assert len(store.list_entities('run',archived=True,limit=20,offset=20))==20
    assert len(store.list_entities('run',archived=True,query='archive 2999'))==1
    assert store.list_entities('run',archived=True,query="%' OR 1=1 --")==[]
    detail=' '.join(r[3] for r in store.db.execute("EXPLAIN QUERY PLAN SELECT id FROM entities INDEXED BY runs_active_queue WHERE kind='run' AND is_archived=0 AND state IN ('queued','running','awaiting_approval','paused','pausing','cancelling') AND state='queued'"))
    assert 'runs_active_queue' in detail
    assert len(store.events())==0


@pytest.mark.parametrize('payload',[
    {'version':1,'text':'München 🟣\nzweite Zeile'},
    {'version':1,'type':'event','seq':1,'payload':{'id':uid()}}])
def test_ndjson_fragmented_unicode_and_batched_frames(payload):
    raw=encode(payload);decoder=Decoder();result=[]
    for byte in raw:result+=decoder.feed(bytes([byte]))
    assert result==[payload]
    assert Decoder().feed(raw+raw)==[payload,payload]


@pytest.mark.parametrize('raw',[b'not json\n',b'[]\n',b'{"version":2}\n',b'\xff\n',b'a'*(MAX_FRAME+1)])
def test_ndjson_rejects_invalid_and_oversized_frames(raw):
    with pytest.raises(ValueError):Decoder().feed(raw)


def test_private_permissions_and_future_schema_rejected(store,tmp_path):
    assert stat.S_IMODE(store.root.stat().st_mode)==0o700
    assert stat.S_IMODE((store.root/'agent.sqlite3').stat().st_mode)==0o600
    root=tmp_path/'future';root.mkdir()
    with sqlite3.connect(root/'agent.sqlite3') as db:db.execute('PRAGMA user_version=99')
    with pytest.raises(StoreError):Store(root)


def test_real_socket_actions_events_fragmentation_replay_and_validation():
    async def scenario(root):
        service=ArchiveServer(root)
        await service.start()
        c=conversation(service.store);r=run(service.store,c,'queued')
        async def request(method,params=None):
            reader,writer=await asyncio.open_unix_connection(str(service.path))
            writer.write(encode(dict(version=1,type='request',id='req',method=method,params=params or {})))
            await writer.drain();result=json.loads(await asyncio.wait_for(reader.readline(),2))
            writer.close();await writer.wait_closed();return result
        try:
            assert stat.S_IMODE(service.path.stat().st_mode)==0o600
            assert not (await request('archive_run',{'run_id':r['id']}))['ok']
            service.store.put('run',dict(r,state='completed'))
            stream,writer=await asyncio.open_unix_connection(str(service.path))
            raw=encode(dict(version=1,type='request',id='sub',method='subscribe',params={'after':0}))
            for byte in raw:writer.write(bytes([byte]))
            await writer.drain();assert json.loads(await stream.readline())['ok']
            response=await request('archive_run',{'run_id':r['id']});assert response['ok']
            event=json.loads(await asyncio.wait_for(stream.readline(),2))
            assert event['kind']=='run.archived' and event['run_id']==r['id']
            assert 'prompt' not in event['payload']
            writer.close();await writer.wait_closed()
            assert (await request('restore_run',{'run_id':r['id']}))['ok']
            replay,w=await asyncio.open_unix_connection(str(service.path))
            w.write(encode(dict(version=1,type='request',id='replay',method='subscribe',params={'after':event['seq']})))
            await w.drain();assert json.loads(await replay.readline())['ok']
            assert json.loads(await asyncio.wait_for(replay.readline(),2))['kind']=='run.restored'
            w.close();await w.wait_closed()
            assert not (await request('shell',{'command':'id'}))['ok']
            assert not (await request('archive_run',{'run_id':r['id'],'extra':'bad'}))['ok']
            assert not (await request('list',{'kind':'run','limit':-1}))['ok']
            assert (await request('snapshot'))['ok']
            duplicate=ArchiveServer(root)
            try:
                with pytest.raises((BlockingIOError,StoreError)):await duplicate.start()
            finally:await duplicate.close()
        finally:await service.close()
        assert not (Path(root)/'agent.sock').exists()
    # macOS Unix socket paths are limited to 104 bytes; pytest tmp_path can exceed it.
    with tempfile.TemporaryDirectory(prefix='la-',dir='/tmp') as root:asyncio.run(scenario(root))


def test_unicode_archive_search(store):
    c=conversation(store);store.archive_conversation(c['id'])
    assert store.list_entities('conversation',archived=True,query='MÜNCHEN')[0]['id']==c['id']
    assert store.list_entities('conversation',archived=True,query='erste')[0]['id']==c['id']


def test_stream_slow_receiver_disconnect_does_not_lose_event_or_block_actions():
    async def scenario(root):
        service=ArchiveServer(root,write_timeout=0.02)
        await service.start()
        c=conversation(service.store)
        try:
            # Enough durable data to fill kernel socket buffers for a non-reader.
            for i in range(80):service.store.event('test.delta',{'text':'x'*60000,'n':i})
            reader,writer=await asyncio.open_unix_connection(str(service.path),limit=4096)
            reader._transport.pause_reading()
            writer.write(encode(dict(version=1,type='request',id='slow',method='subscribe',params={'after':0})))
            await writer.drain()
            await asyncio.sleep(0.15)
            # An independent client must still archive without waiting on slow peer.
            r,w=await asyncio.open_unix_connection(str(service.path))
            w.write(encode(dict(version=1,type='request',id='action',method='archive_conversation',params={'conversation_id':c['id']})))
            await w.drain();assert json.loads(await asyncio.wait_for(r.readline(),1))['ok']
            w.close();await w.wait_closed()
            last=service.store.events(after=80)[0]
            assert last['kind']=='conversation.archived'
            writer.close();await writer.wait_closed()
            # Reconnect from persisted cursor, rather than an ephemeral client queue.
            r,w=await asyncio.open_unix_connection(str(service.path))
            w.write(encode(dict(version=1,type='request',id='replay',method='subscribe',params={'after':80})))
            await w.drain();assert json.loads(await r.readline())['ok']
            assert json.loads(await asyncio.wait_for(r.readline(),1))['seq']==last['seq']
            w.close();await w.wait_closed()
        finally:await service.close()
    with tempfile.TemporaryDirectory(prefix='la-',dir='/tmp') as root:asyncio.run(scenario(root))


def test_events_survive_service_restart_and_incomplete_frames_are_rejected():
    async def scenario(root):
        service=ArchiveServer(root);await service.start()
        c=conversation(service.store);service.store.archive_conversation(c['id'])
        await service.close()
        service=ArchiveServer(root);await service.start()
        try:
            reader,writer=await asyncio.open_unix_connection(str(service.path))
            writer.write(encode(dict(version=1,type='request',id='reconnect',method='subscribe',params={'after':0})))
            await writer.drain();assert json.loads(await reader.readline())['ok']
            assert json.loads(await asyncio.wait_for(reader.readline(),1))['kind']=='conversation.archived'
            writer.close();await writer.wait_closed()
            reader,writer=await asyncio.open_unix_connection(str(service.path))
            writer.write(b'{"version":1,"type":"request"}')
            await writer.drain();writer.write_eof()
            assert not json.loads(await asyncio.wait_for(reader.readline(),1))['ok']
            writer.close();await writer.wait_closed()
        finally:await service.close()
    with tempfile.TemporaryDirectory(prefix='la-',dir='/tmp') as root:asyncio.run(scenario(root))


def test_database_symlink_rejected(tmp_path):
    root=tmp_path/'data';root.mkdir();outside=tmp_path/'original';outside.write_text('unchanged')
    (root/'agent.sqlite3').symlink_to(outside)
    with pytest.raises(StoreError):Store(root)
    assert outside.read_text()=='unchanged'


def test_sqlite_enforces_archive_boolean(store):
    c=conversation(store)
    with pytest.raises(sqlite3.IntegrityError):
        store.db.execute('UPDATE entities SET is_archived=2 WHERE id=?',(c['id'],))
    assert not store.get('conversation',c['id'])['is_archived']


def test_nonfinite_numbers_are_not_ndjson():
    with pytest.raises(ValueError):encode({'version':1,'value':float('nan')})
    with pytest.raises(ValueError):Decoder().feed(b'{"version":1,"value":NaN}\n')


def test_unknown_legacy_run_state_blocks_conversation_archive(store):
    c=conversation(store);r=run(store,c)
    store.db.execute("UPDATE entities SET state='future_unknown_state' WHERE id=?",(r['id'],))
    with pytest.raises(StoreError):store.archive_conversation(c['id'])
    assert store.events()==[]
