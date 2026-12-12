import asyncio
import json
from unittest.mock import patch
import pytest
from local_agent.lmstudio_metadata import fetch, decode, MAX_RESPONSE
from local_agent.store import StoreError


def model(key='test/model',loaded=True):
    return dict(type='llm',key=key,display_name='Lokales Modell 💜',size_bytes=4200000000,
                format='gguf',quantization=dict(name='Q4_K_M'),params_string='7B',max_context_length=32768,
                loaded_instances=[dict(id=key,config=dict(context_length=4096))] if loaded else [],
                capabilities=dict(vision=False,trained_for_tool_use=True))


def test_metadata_is_server_report_not_permissions_or_ram():
    value=decode(dict(models=[model('unloaded',False),model('loaded')]))
    assert value['items'][0]['key']=='loaded' and value['loaded_instances_count']==1
    assert value['items'][0]['loaded_instances'][0]['context_tokens']==4096
    assert value['items'][0]['max_context_tokens']==32768
    assert value['items'][0]['size_bytes']==4200000000
    assert 'ram' not in value['items'][0] and 'capabilities' not in value['items'][0]
    assert value['items'][0]['trained_for_tool_use'] is True
    value=decode(dict(models=[model(str(i),False) for i in range(101)]))
    assert len(value['items'])==100 and value['total_models']==101 and value['has_more']


@pytest.mark.parametrize('change',[dict(type='cloud'),dict(key='bad\nkey'),dict(size_bytes=True),dict(size_bytes=-1),
    dict(loaded_instances={}),dict(loaded_instances=[dict(id='x',config=dict(context_length=True))]),
    dict(max_context_length=float('inf')),dict(format='unknown'),dict(capabilities=dict(vision='yes'))])
def test_malformed_metadata_fails_closed(change):
    with pytest.raises((ValueError,TypeError)):decode(dict(models=[dict(model(),**change)]))


class Writer:
    def __init__(self):self.closed=False;self.request=b''
    def write(self,value):self.request+=value
    async def drain(self):pass
    def close(self):self.closed=True
    async def wait_closed(self):pass


async def response_case(response,fragment=11):
    reader=asyncio.StreamReader();writer=Writer();targets=[]
    async def connect(host,port,**kwargs):targets.append((host,port));return reader,writer
    async def feed():
        for offset in range(0,len(response),fragment):reader.feed_data(response[offset:offset+fragment]);await asyncio.sleep(0)
        reader.feed_eof()
    task=asyncio.create_task(feed())
    try:
        with patch('local_agent.lmstudio_metadata.asyncio.open_connection',connect):value=await fetch()
        assert targets==[('127.0.0.1',1234)]
        assert writer.request==b'GET /api/v1/models HTTP/1.1\r\nHost: 127.0.0.1:1234\r\nConnection: close\r\nAccept: application/json\r\n\r\n'
        return value
    finally:
        await task
        assert writer.closed


@pytest.mark.parametrize('mode',['close','length','chunked'])
@pytest.mark.parametrize('fragment',[1,17,8192])
def test_bounded_http_unicode_fragmentation_and_readonly_request(mode,fragment):
    body=json.dumps(dict(models=[model()]),ensure_ascii=False).encode()
    header=b'HTTP/1.1 200 OK\r\nContent-Type: application/json; charset=utf-8\r\n'
    if mode=='length':header+=('Content-Length: %d\r\n'%len(body)).encode()
    elif mode=='chunked':
        header+=b'Transfer-Encoding: chunked\r\n'
        body=b''.join(('%x\r\n'%len(body[i:i+9])).encode()+body[i:i+9]+b'\r\n' for i in range(0,len(body),9))+b'0\r\n\r\n'
    value=asyncio.run(response_case(header+b'\r\n'+body,fragment))
    assert value['items'][0]['title']=='Lokales Modell 💜'


@pytest.mark.parametrize('response',[
    b'HTTP/1.1 302 Found\r\nLocation: https://example.com\r\n\r\nPRIVATE BODY',
    b'HTTP/1.1 401 Unauthorized\r\n\r\nPRIVATE BODY',
    b'HTTP/1.1 200 OK\r\nContent-Type: text/html\r\n\r\nPRIVATE BODY',
    b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 9999999\r\n\r\n',
    b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 123\r\nContent-Length: 123\r\n\r\n',
    b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n{"models":NaN}',
    b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n\r\n'+b' '*(MAX_RESPONSE+1),
])
def test_invalid_responses_do_not_redirect_leak_or_claim_unloaded(response):
    with pytest.raises(StoreError) as error:asyncio.run(response_case(response,65536))
    assert 'PRIVATE BODY' not in str(error.value)


def test_cancellation_closes_owned_socket():
    async def scenario():
        reader=asyncio.StreamReader();writer=Writer()
        async def connect(*args,**kwargs):return reader,writer
        with patch('local_agent.lmstudio_metadata.asyncio.open_connection',connect):
            task=asyncio.create_task(fetch())
            while not writer.request:await asyncio.sleep(0)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):await task
        assert writer.closed
    asyncio.run(scenario())


def test_actual_socket_metadata_and_read_only_rpc():
    import tempfile
    from pathlib import Path
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        requests=[]
        async def respond(reader,writer):
            requests.append(await reader.readuntil(b'\r\n\r\n'))
            body=json.dumps(dict(models=[model()])).encode()
            writer.write(b'HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: '+str(len(body)).encode()+b'\r\n\r\n'+body)
            await writer.drain();writer.close();await writer.wait_closed()
        http=await asyncio.start_server(respond,'127.0.0.1',0)
        try:
            with tempfile.TemporaryDirectory(prefix='metadata-rpc-',dir='/private/tmp') as directory:
                root=Path(directory);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
                (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
                server=ArchiveServer(root/'data',backend_root=backend);await server.start()
                reader,writer=await asyncio.open_unix_connection(str(server.path))
                async def rpc(params):
                    writer.write(encode(dict(version=1,type='request',id='metadata',method='model_lmstudio_metadata',params=params)));await writer.drain()
                    return json.loads(await reader.readline())
                try:
                    with patch('local_agent.lmstudio_metadata.PORT',http.sockets[0].getsockname()[1]):
                        assert not (await rpc(dict(load=True)))['ok']
                        value=await rpc({});assert value['ok'] and value['result']['loaded_instances_count']==1
                    assert len(requests)==1 and requests[0].startswith(b'GET /api/v1/models ')
                    assert not server.store.events(0) and not server.store.all('model_profile') and not server.store.all('run')
                finally:writer.close();await writer.wait_closed();await server.close()
        finally:http.close();await http.wait_closed()
    asyncio.run(scenario())
