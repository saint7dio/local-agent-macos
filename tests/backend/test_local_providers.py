import asyncio
import json
from unittest.mock import patch
import pytest
from local_agent.models import Profiles, DEFAULT_MODEL, catalog, model_snapshot, check_snapshot, infer
from local_agent.local_provider import lmstudio, MAX_LINE
from local_agent.store import Store, StoreError, serialize
from local_agent.chat import ChatEngine
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces


def profile(store):
    return Profiles(store).register('lmstudio', 'test/model-q4', 'Mein lokales Modell', True)


def test_immutable_registry_archive_idempotence_and_capabilities(tmp_path):
    store = Store(tmp_path/'data'); registry = Profiles(store)
    value = profile(store); model = value['id']; snapshot = model_snapshot(store, model)
    assert profile(store)['id'] == model
    assert len(registry.list()) == 1
    with pytest.raises(StoreError): model_snapshot(store, model, 'coding')
    with pytest.raises(StoreError): registry.archive(DEFAULT_MODEL)
    registry.archive(model); before = store.events(0)
    registry.archive(model); assert store.events(0) == before
    with pytest.raises(StoreError): model_snapshot(store, model)
    assert check_snapshot(store, model, snapshot) == model
    registry.archive(model, restore=True)
    assert model_snapshot(store, model) == snapshot
    assert [e['kind'] for e in store.events(0)] == ['model_profile.created','model_profile.archived','model_profile.restored']
    store.close(); store = Store(tmp_path/'data')
    assert model_snapshot(store, model) == snapshot; store.close()


@pytest.mark.parametrize('provider,name,title,confirmed', [
    ('openai','model','Title',True),('lmstudio','model','Title',False),
    ('lmstudio','bad\nname','Title',True),('lmstudio','model','',True),
    ('lmstudio','x'*201,'Title',True),('lmstudio',{},'Title',True)])
def test_registration_fail_closed(tmp_path,provider,name,title,confirmed):
    store=Store(tmp_path/'data')
    with pytest.raises(StoreError): Profiles(store).register(provider,name,title,confirmed)
    assert store.all('model_profile') == [] and store.events(0) == []; store.close()


def test_profile_and_plan_snapshots_cannot_change_execution(tmp_path):
    store=Store(tmp_path/'data'); model=profile(store)['id']; root=tmp_path/'backend'; root.mkdir()
    engine=TaskEngine(store,root,Workspaces(store.root))
    value=engine.create('Analyse',['Nur Text'],model=model); run=value['run']
    assert value['plan']['model_profile']['provider']=='lmstudio'
    Profiles(store).archive(model)
    assert engine._plan(run)['model']==model
    with pytest.raises(StoreError): engine.create('Neu',['Text'],model=model)
    with pytest.raises(StoreError): engine.create('Code',['Text'],model=model,coding=True)
    with pytest.raises(StoreError): engine._plan(dict(run,model_profile=None))
    snapshot=dict(value['plan']['model_profile'],provider='cloud')
    with pytest.raises(StoreError): check_snapshot(store,model,snapshot)
    raw=store.get('model_profile',model[14:]); raw['model_name']='another/model'
    store.db.execute('UPDATE entities SET data=? WHERE id=?',(serialize(raw),raw['id']))
    with pytest.raises(StoreError): engine._plan(run)
    store.close()


def test_chat_and_analysis_route_frozen_local_profiles(tmp_path):
    async def scenario():
        store=Store(tmp_path/'data'); model=profile(store)['id']
        root=tmp_path/'backend'; (root/'state').mkdir(parents=True); (root/'logs').mkdir()
        chat=ChatEngine(store,root); calls=[]
        async def backend(messages,delta,*,model_name):
            calls.append(model_name); await delta('Lokale Antwort'); return dict(done_reason='stop')
        conversation=chat.create(model)
        Profiles(store).archive(model)
        with patch('local_agent.local_provider.lmstudio',backend):
            accepted=chat.send(conversation['id'],'Frage'); await chat.task
            assert store.get('run',accepted['run_id'])['state']=='completed'
            Profiles(store).archive(model,restore=True)
            tasks=TaskEngine(store,root,Workspaces(store.root))
            value=tasks.create('Analyse',['Antworte kurz'],model=model)
            Profiles(store).archive(model); tasks.approve(value['run']['id']);tasks.start()
            for _ in range(200):
                await asyncio.sleep(.01)
                if tasks.get(value['run']['id'])['run']['state']=='completed':break
            assert tasks.get(value['run']['id'])['run']['state']=='completed'
            assert calls==['test/model-q4']*2
            await tasks.close()
        await chat.close();store.close()
    asyncio.run(scenario())


def test_catalog_keeps_providers_independent(tmp_path):
    async def scenario():
        store=Store(tmp_path/'data');model=profile(store)['id']
        with patch('local_agent.models._installed',side_effect=StoreError('offline')),patch('local_agent.models._lmstudio_models',return_value={'test/model-q4'}):
            value=await catalog(store)
        assert value['items'][-1]['id']==model and value['items'][-1]['installed']
        assert not value['items'][0]['installed']
        assert value['providers'][1]['available'] and not value['providers'][0]['available']
        store.close()
    asyncio.run(scenario())


def sse(text='Grüße 💜',reason='stop'):
    rows=[dict(choices=[dict(index=0,delta=dict(content=text),finish_reason=None)]),
          dict(choices=[dict(index=0,delta={},finish_reason=reason)])]
    return (': heartbeat\n\n'+''.join('data: '+json.dumps(v,ensure_ascii=False)+'\n\n' for v in rows)+'data: [DONE]\n\n').encode()


class Writer:
    def __init__(self):self.closed=False;self.request=b''
    def write(self,data):self.request+=data
    async def drain(self):pass
    def close(self):self.closed=True
    async def wait_closed(self):pass


async def response_case(response,fragment=7):
    reader=asyncio.StreamReader(limit=65536);writer=Writer();output=[];destinations=[]
    async def connect(host,port,**kwargs):destinations.append((host,port));return reader,writer
    async def feed():
        for offset in range(0,len(response),fragment):
            reader.feed_data(response[offset:offset+fragment]);await asyncio.sleep(0)
        reader.feed_eof()
    async def delta(text):output.append(text)
    producer=asyncio.create_task(feed())
    try:
        with patch('local_agent.local_provider.asyncio.open_connection',connect):
            metrics=await lmstudio([dict(role='user',content='Hallo')],delta,model_name='local/model')
        return output,metrics,writer,destinations
    finally:
        await producer
        assert writer.closed


@pytest.mark.parametrize('encoding',['chunked','length','close'])
@pytest.mark.parametrize('fragment',[1,19,4096])
def test_fragmented_http_sse_unicode_and_fixed_destination(encoding,fragment):
    data=sse();headers=b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n'
    if encoding=='chunked':
        headers+=b'Transfer-Encoding: chunked\r\n'
        data=b''.join(('%x\r\n'%len(data[i:i+13])).encode()+data[i:i+13]+b'\r\n' for i in range(0,len(data),13))+b'0\r\nX-End: yes\r\n\r\n'
    elif encoding=='length': headers+=('Content-Length: %d\r\n'%len(data)).encode()
    output,metrics,writer,destinations=asyncio.run(response_case(headers+b'\r\n'+data,fragment))
    assert ''.join(output)=='Grüße 💜' and metrics==dict(done_reason='stop')
    assert destinations==[('127.0.0.1',1234)]
    assert b'POST /v1/chat/completions' in writer.request and b'Authorization' not in writer.request
    request=json.loads(writer.request.split(b'\r\n\r\n')[1]);assert 'tools' not in request and request['max_tokens']==1024


@pytest.mark.parametrize('data',[
    b'data: [DONE]\n\n',b'data: nope\n\n',b'data: []\n\n',b'data: NaN\n\n',
    b'data: {"choices":[{"delta":{"tool_calls":[{}]}}]}\n\n',
    b'data: {"choices":[{"delta":{},"finish_reason":"tool_calls"}]}\n\n',
    b'data: '+b'x'*(MAX_LINE+1)+b'\n\n',sse()[:-14],
    b'data: {"choices":[{"delta":{"content":42}}]}\n\n'])
def test_malformed_or_unfinished_streams_never_succeed(data):
    with pytest.raises(StoreError):asyncio.run(response_case(b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\n\r\n'+data,4096))


@pytest.mark.parametrize('headers',[
    b'HTTP/1.1 302 Found\r\nLocation: https://example.com\r\n',
    b'HTTP/1.1 401 Unauthorized\r\n',
    b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n',
    b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nContent-Length: 9999999\r\n',
    b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\nContent-Length: 5\r\n'])
def test_http_errors_do_not_redirect_or_leak_body(headers):
    with pytest.raises(StoreError) as exc:asyncio.run(response_case(headers+b'\r\nPRIVATE SERVER BODY',4096))
    assert 'PRIVATE' not in str(exc.value)


def test_cancellation_closes_owned_stream():
    async def scenario():
        reader=asyncio.StreamReader();writer=Writer()
        async def connect(*args,**kwargs):return reader,writer
        async def delta(value):pass
        with patch('local_agent.local_provider.asyncio.open_connection',connect):
            task=asyncio.create_task(lmstudio([],delta,model_name='test'))
            for _ in range(10):
                if writer.request:break
                await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):await task
        assert writer.closed
    asyncio.run(scenario())


def test_registry_transactions_rollback_events_and_limit_includes_archive(tmp_path):
    store=Store(tmp_path/'data');registry=Profiles(store)
    with patch.object(store,'_event',side_effect=StoreError('outbox failed')),pytest.raises(StoreError):profile(store)
    assert registry.list()==[]
    value=profile(store)
    with patch.object(store,'_event',side_effect=StoreError('outbox failed')),pytest.raises(StoreError):registry.archive(value['id'])
    assert not registry.get(value['id'])['is_archived']
    registry.archive(value['id'])
    for i in range(19):registry.register('lmstudio','test/'+str(i),'Test',True)
    with pytest.raises(StoreError):registry.register('lmstudio','too-many','Test',True)
    assert len(registry.list())==20;store.close()


def test_model_discovery_rejects_redirects_errors_and_large_responses():
    from local_agent.models import _lmstudio_models
    class Response:
        status=302
        def read(self,size):return b'{"data":[]}'
    class Connection:
        closed=False
        def __init__(self,host,port,timeout):assert (host,port)==('127.0.0.1',1234)
        def request(self,*args,**kwargs):assert args==('GET','/v1/models')
        def getresponse(self):return Response()
        def close(self):self.closed=True
    with patch('local_agent.models.http.client.HTTPConnection',Connection),pytest.raises(StoreError):_lmstudio_models()


def test_real_socket_profile_rpc_requires_confirmation_and_offered_model():
    import tempfile
    from pathlib import Path
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='provider-rpc-',dir='/private/tmp') as directory:
            root=Path(directory);backend=root/'backend'
            (backend/'scripts').mkdir(parents=True);(backend/'scripts/desktop_control.py').touch()
            (backend/'state').mkdir();(backend/'logs').mkdir()
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='test',method=method,params=params)))
                await writer.drain();return json.loads(await reader.readline())
            try:
                params=dict(provider='lmstudio',model_name='test/model-q4',title='Local test',confirmed=True)
                with patch('local_agent.models._lmstudio_models',return_value={'test/model-q4'}):
                    assert not (await rpc('model_profile_register',**dict(params,confirmed=False)))['ok']
                    assert not (await rpc('model_profile_register',**dict(params,provider='cloud')))['ok']
                    assert not (await rpc('model_profile_register',**dict(params,model_name='missing')))['ok']
                    assert not (await rpc('model_profile_register',**dict(params,url='http://remote')))['ok']
                    value=await rpc('model_profile_register',**params);assert value['ok'];model=value['result']['id']
                    chat=await rpc('chat_create',model=model);assert chat['ok']
                    assert chat['result']['model_profile']['provider']=='lmstudio'
                    assert (await rpc('model_profile_archive',model=model))['ok']
                    assert not (await rpc('chat_create',model=model))['ok']
                    assert (await rpc('model_profile_restore',model=model))['ok']
                    assert not (await rpc('model_profile_execute',model=model))['ok']
                assert not server.store.all('run') and not server.store.all('approval')
            finally:
                writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())


def test_actual_http_socket_streams_into_durable_chat(tmp_path):
    async def scenario():
        requests=[]
        async def respond(reader,writer):
            try:
                header=await reader.readuntil(b'\r\n\r\n')
                size=int(next(v.split(b':',1)[1] for v in header.split(b'\r\n') if v.lower().startswith(b'content-length:')))
                requests.append(json.loads(await reader.readexactly(size)))
                writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: text/event-stream\r\nTransfer-Encoding: chunked\r\n\r\n')
                for byte in sse('Socket-Antwort 💜'):
                    writer.write(b'1\r\n'+bytes([byte])+b'\r\n');await writer.drain()
                writer.write(b'0\r\n\r\n');await writer.drain()
            finally:writer.close();await writer.wait_closed()
        server=await asyncio.start_server(respond,'127.0.0.1',0)
        store=Store(tmp_path/'data');model=profile(store)['id'];root=tmp_path/'backend'
        (root/'state').mkdir(parents=True);(root/'logs').mkdir()
        engine=ChatEngine(store,root)
        try:
            with patch('local_agent.local_provider.PORT',server.sockets[0].getsockname()[1]):
                chat=engine.create(model);run=engine.send(chat['id'],'Kurze lokale Probe');await engine.task
            assert store.get('run',run['run_id'])['state']=='completed'
            assert engine.get(chat['id'])['conversation']['messages'][-1]['text']=='Socket-Antwort 💜'
            assert requests[0]['model']=='test/model-q4'
            assert requests[0]['messages'][-1]['content']=='Kurze lokale Probe'
        finally:
            await engine.close();store.close();server.close();await server.wait_closed()
    asyncio.run(scenario())
