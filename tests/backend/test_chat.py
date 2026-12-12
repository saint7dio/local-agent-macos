import asyncio
import json
from pathlib import Path
import pytest
from coordination import locked,BusyError
from local_agent.chat import ChatEngine,INPUT_BYTES,import_bytes,MAX_FILE
from local_agent.store import Store,StoreError


@pytest.fixture
def setup(tmp_path):
    root=tmp_path/'backend';(root/'state').mkdir(parents=True);(root/'logs').mkdir()
    store=Store(tmp_path/'data')
    yield root,store
    store.close()


async def answer(messages,delta):
    await delta('Echte ');await delta('Antwort 🟣')
    return {'eval_count':3}


def test_multiturn_stream_persistence_context_and_archive(setup):
    async def scenario():
        root,store=setup;engine=ChatEngine(store,root,inference=answer);c=engine.create()
        first=engine.send(c['id'],'Mein Name ist Ada.')
        with pytest.raises(StoreError):store.archive_conversation(c['id'])
        await engine.task
        seen=[]
        async def follow(messages,delta):
            seen.extend(messages);return await answer(messages,delta)
        engine.inference=follow;engine.send(c['id'],'Wie heiße ich?');await engine.task
        assert any(m['content']=='Mein Name ist Ada.' for m in seen)
        doc=engine.get(c['id'])
        assert len(doc['conversation']['messages'])==4
        assert doc['conversation']['messages'][-1]['text']=='Echte Antwort 🟣'
        assert doc['conversation']['last_context']['history_omitted']==0
        assert [e['kind'] for e in store.events()].count('chat.completed')==2
        assert ''.join(e['payload']['delta'] for e in store.events() if e['kind']=='chat.delta')=='Echte Antwort 🟣Echte Antwort 🟣'
        assert store.get('run',first['run_id'])['metrics']=={'eval_count':3}
        store.archive_conversation(c['id'])
        with pytest.raises(StoreError):engine.send(c['id'],'noch etwas')
        assert engine.get(c['id'])['conversation']['is_archived']
        await engine.close()
    asyncio.run(scenario())


def test_cancel_before_first_task_step_releases_locks(setup):
    async def scenario():
        root,store=setup;engine=ChatEngine(store,root,inference=answer);c=engine.create()
        r=engine.send(c['id'],'Test');engine.cancel(r['run_id']);await engine.task
        assert store.get('run',r['run_id'])['state']=='cancelled'
        with locked(root/'state/job.lock'):pass
        engine.send(c['id'],'Neue Frage');await engine.task
        await engine.close()
    asyncio.run(scenario())


def test_cancellation_keeps_partial_answer_and_restart_recovers(setup):
    async def scenario():
        root,store=setup
        async def slow(messages,delta):
            await delta('Teilantwort');await asyncio.sleep(60)
        engine=ChatEngine(store,root,inference=slow);c=engine.create();r=engine.send(c['id'],'Test')
        await asyncio.sleep(0.01);engine.cancel(r['run_id']);await engine.task
        assert engine.get(c['id'])['conversation']['messages'][-1]['text']=='Teilantwort'
        assert store.get('run',r['run_id'])['state']=='cancelled'
        engine.send(c['id'],'Noch ein Versuch');await asyncio.sleep(0.01);await engine.close()
        assert store.all('run')[0]['state']=='interrupted'
    asyncio.run(scenario())


def test_real_inference_failure_is_not_marked_success(setup):
    async def scenario():
        root,store=setup
        async def fail(messages,delta):raise OSError('mock transport')
        engine=ChatEngine(store,root,inference=fail);c=engine.create();r=engine.send(c['id'],'Test');await engine.task
        assert store.get('run',r['run_id'])['state']=='failed'
        assert engine.get(c['id'])['conversation']['messages'][-1]['state']=='failed'
        with locked(root/'logs/ui-turn.lock'):pass
    asyncio.run(scenario())


def test_only_one_answer_and_shared_aider_lock(setup):
    async def scenario():
        root,store=setup
        async def slow(messages,delta):await asyncio.sleep(60)
        engine=ChatEngine(store,root,inference=slow);a=engine.create();b=engine.create()
        with locked(root/'logs/ui-turn.lock'):
            with pytest.raises(StoreError):engine.send(a['id'],'test')
        r=engine.send(a['id'],'Test')
        with pytest.raises(StoreError):engine.send(b['id'],'parallel')
        with pytest.raises(BusyError):
            with locked(root/'state/job.lock'):pass
        engine.cancel(r['run_id']);await engine.task
    asyncio.run(scenario())


def test_explicit_attachment_copy_context_and_disable(setup,tmp_path):
    root,store=setup;engine=ChatEngine(store,root,inference=answer);c=engine.create()
    source=tmp_path/'beispiel.py';original=b'def square(x):\n    return x*x\n';source.write_bytes(original)
    imported=engine.attach(c['id'],str(source));source.write_text('changed original')
    messages,context=engine.context(engine.get(c['id'])['conversation'],'Erkläre die Datei')
    assert 'return x*x' in context['files'][0]['excerpt']
    assert all(str(source) not in m['content'] for m in messages)
    assert source.read_text()=='changed original'
    engine.enable(c['id'],imported['id'],False)
    assert not engine.context(engine.get(c['id'])['conversation'],'Test')[1]['files']
    other=engine.create()
    with pytest.raises(StoreError):engine.enable(other['id'],imported['id'],True)


def test_oversized_binary_unsupported_symlink_and_credential_files_rejected(setup,tmp_path):
    root,store=setup;engine=ChatEngine(store,root);c=engine.create()
    paths=[]
    for name,data in [('huge.txt',b'a'*(MAX_FILE+1)),('binary.txt',b'\0abc'),('sample.pdf',b'%PDF'),('.env',b'key'),('bad.txt',b'\xff')]:
        p=tmp_path/name;p.write_bytes(data);paths.append(p)
    real=tmp_path/'real.txt';real.write_text('not followed');link=tmp_path/'link.txt';link.symlink_to(real);paths.append(link)
    for path in paths:
        with pytest.raises(StoreError):engine.attach(c['id'],str(path))
    assert not engine.attachments(c['id'])


def test_context_budget_excerpt_and_visible_omission(setup,tmp_path):
    root,store=setup;engine=ChatEngine(store,root);c=engine.create()
    p=tmp_path/'long.txt';p.write_text('Unicode 🟣 '+('a'*10000));engine.attach(c['id'],str(p))
    for n in range(12):
        c['messages'] += [dict(id=str(n)+'u',role='user',text='Frage '+('a'*200),state='completed'),
                          dict(id=str(n)+'a',role='assistant',text='Antwort '+('b'*200),state='completed')]
    messages,context=engine.context(c,'Neue Frage')
    assert context['input_bytes']<=INPUT_BYTES
    assert context['files'][0]['truncated']
    assert context['history_omitted']>0
    assert sum(len(m['content'].encode()) for m in messages)==context['input_bytes']


def test_recovery_does_not_erase_partial_or_retry(setup):
    root,store=setup;engine=ChatEngine(store,root);c=engine.create()
    r=store.put('run',dict(mode='chat',conversation_id=c['id'],state='running'))
    c['messages']=[dict(id='a',role='assistant',text='Gespeichert',run_id=r['id'],state='running')];store.put('conversation',c)
    recovered=ChatEngine(store,root)
    assert recovered.task is None
    assert store.get('run',r['id'])['state']=='interrupted'
    assert recovered.get(c['id'])['conversation']['messages'][0]['text']=='Gespeichert'


def test_fragmented_real_http_stream_and_actual_metrics():
    from unittest.mock import patch
    from local_agent.chat import ollama
    async def scenario():
        async def respond(reader,writer):
            header=await reader.readuntil(b'\r\n\r\n')
            size=int(next(x for x in header.decode().split('\r\n') if x.startswith('Content-Length:')).split(':')[1])
            request=json.loads(await reader.readexactly(size));assert request['model'].startswith('qwen2.5-coder:7b')
            writer.write(b'HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n')
            raw=(json.dumps({'message':{'content':'Grüße 🟣'}},ensure_ascii=False)+'\n'+json.dumps({'done':True,'eval_count':4})+'\n').encode()
            for byte in raw:writer.write(bytes([byte]));await writer.drain()
            writer.close();await writer.wait_closed()
        server=await asyncio.start_server(respond,'127.0.0.1',0)
        port=server.sockets[0].getsockname()[1];original=asyncio.open_connection
        async def redirected(host,requested_port,**kwargs):
            assert host=='127.0.0.1' and requested_port==11436
            return await original(host,port,**kwargs)
        output=[]
        async def delta(value):output.append(value)
        try:
            with patch('local_agent.chat.asyncio.open_connection',redirected):
                metrics=await ollama([{'role':'user','content':'Test'}],delta)
            assert output==['Grüße 🟣'] and metrics=={'eval_count':4}
        finally:server.close();await server.wait_closed()
    asyncio.run(scenario())


def test_native_conversations_appear_once_in_sidebar_and_each_turn_in_tasks(setup):
    from local_agent.desktop_bridge import DesktopBridge
    async def scenario():
        root,store=setup;(root/'scripts').mkdir();(root/'scripts/desktop_control.py').touch()
        engine=ChatEngine(store,root,inference=answer);c=engine.create()
        bridge=DesktopBridge(store,root)
        assert bridge.list(kind='conversation')['items'][0]['mode']=='chat'
        for text in ['Erste Frage','Rückfrage']:
            engine.send(c['id'],text);await engine.task
        assert len(bridge.list(kind='conversation')['items'])==1
        assert len(bridge.list(kind='run')['items'])==2
    asyncio.run(scenario())


def test_native_uppercase_uuids_preserve_links_context_archive_and_cancel(setup,tmp_path):
    async def scenario():
        root,store=setup;engine=ChatEngine(store,root,inference=answer);c=engine.create();upper=c['id'].upper()
        p=tmp_path/'native.txt';p.write_text('Kennzahl 2718')
        a=engine.attach(upper,str(p))
        assert engine.get(upper)['attachments'][0]['conversation_id']==c['id']
        assert engine.context(engine.get(upper)['conversation'],'Frage')[1]['files'][0]['excerpt']=='Kennzahl 2718'
        r=engine.send(upper,'Erste Frage')
        with pytest.raises(StoreError):store.archive_conversation(upper)
        engine.cancel(r['run_id'].upper());await engine.task
        assert store.get('run',r['run_id'])['state']=='cancelled'
        assert store.get('run',r['run_id'])['conversation_id']==c['id']
        engine.enable(upper,a['id'].upper(),False)
        assert not engine.get(upper)['attachments'][0]['enabled']
        with locked(root/'state/job.lock'):pass
    asyncio.run(scenario())


def test_archive_between_context_and_run_start_wins_without_data_loss(setup):
    from unittest.mock import patch
    async def scenario():
        root,store=setup;engine=ChatEngine(store,root,inference=answer);c=engine.create()
        other=Store(store.root);original=engine.context
        def archive_first(conversation,prompt):
            result=original(conversation,prompt)
            other.archive_conversation(c['id'])
            return result
        try:
            with patch.object(engine,'context',side_effect=archive_first),pytest.raises(StoreError):
                engine.send(c['id'],'Nicht mehr starten')
            assert store.get('conversation',c['id'])['messages']==[]
            assert not store.all('run') and engine.task is None
            with locked(root/'state/job.lock'):pass
        finally:other.close()
    asyncio.run(scenario())


def test_chat_transaction_failure_does_not_leave_messages_run_or_locks(setup):
    from unittest.mock import patch
    async def scenario():
        root,store=setup;engine=ChatEngine(store,root,inference=answer);c=engine.create()
        with patch.object(store,'_event',side_effect=RuntimeError('injected')),pytest.raises(RuntimeError):
            engine.send(c['id'],'Rollback')
        assert store.get('conversation',c['id'])['messages']==[]
        assert not store.all('run') and not store.events()
        with locked(root/'state/job.lock'):pass
        with locked(root/'logs/ui-turn.lock'):pass
    asyncio.run(scenario())


def test_native_chat_rpc_over_private_socket():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='chat-',dir='/private/tmp') as directory:
            root=Path(directory)/'backend';(root/'scripts').mkdir(parents=True)
            (root/'scripts/desktop_control.py').touch();(root/'state').mkdir();(root/'logs').mkdir()
            service=ArchiveServer(Path(directory)/'data',backend_root=root)
            await service.start();service.chat.inference=answer
            reader,writer=await asyncio.open_unix_connection(str(service.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='native',method=method,params=params)))
                await writer.drain();return json.loads(await reader.readline())
            try:
                c=(await rpc('chat_create'))['result'];cid=c['id'].upper()
                accepted=await rpc('chat_send',conversation_id=cid,prompt='Grüße 🟣')
                assert accepted['ok'];await service.chat.task
                doc=(await rpc('chat_get',conversation_id=cid))['result']
                assert doc['conversation']['messages'][-1]['text']=='Echte Antwort 🟣'
                assert doc['active_run_id'] is None
                assert (await rpc('archive_conversation',conversation_id=cid))['ok']
                assert not (await rpc('chat_send',conversation_id=cid,prompt='gesperrt'))['ok']
                assert not (await rpc('chat_send',conversation_id=cid,prompt='Test',shell='echo'))['ok']
                assert (await rpc('restore_conversation',conversation_id=cid))['ok']
            finally:
                writer.close();await writer.wait_closed();await service.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('limit',['time','tokens','bytes'])
def test_budget_endings_keep_partial_and_never_claim_completion(setup,limit):
    from local_agent.chat import MAX_OUTPUT
    async def scenario():
        root,store=setup
        async def bounded(messages,delta):
            await delta('Gespeicherter Anfang')
            if limit=='time':raise asyncio.TimeoutError()
            if limit=='bytes':await delta('x'*(MAX_OUTPUT+1))
            return {'done_reason':'length','eval_count':1024}
        engine=ChatEngine(store,root,inference=bounded);c=engine.create()
        r=engine.send(c['id'],'Frage');await engine.task
        assert store.get('run',r['run_id'])['state']=='budget_exceeded'
        message=engine.get(c['id'])['conversation']['messages'][-1]
        assert message['state']=='budget_exceeded' and message['text']=='Gespeicherter Anfang'
        assert not any(e['kind']=='chat.completed' for e in store.events())
        with locked(root/'state/job.lock'):pass
    asyncio.run(scenario())
