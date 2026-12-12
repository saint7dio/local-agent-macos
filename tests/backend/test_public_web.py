import asyncio
import hashlib
import json
import socket
import ssl
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent import public_web as web
from local_agent.web_sources import WebSources
from local_agent.documents import Documents
from local_agent.chat import ChatEngine, INPUT_BYTES
from local_agent.store import Store, StoreError

URL='https://docs.example.org/guide'
PUBLIC_IP='93.184.216.34'


@pytest.mark.parametrize('address',[
    '0.0.0.0','10.1.2.3','100.64.0.1','100.100.100.200','127.0.0.1','169.254.169.254','172.16.0.1',
    '192.0.0.9','192.168.1.1','192.88.99.1','192.0.2.1','198.18.0.1','198.51.100.1','203.0.113.1','224.0.0.1','240.0.0.1',
    '::','::1','::ffff:127.0.0.1','::ffff:8.8.8.8','fe80::1','fe80::1%en0','fd00::1','ff02::1',
    '64:ff9b::a9fe:a9fe','2001:db8::1','2001::1234','2001:2::1','2001:20::1','2002:7f00:1::1','3fff::1'])
def test_nonpublic_and_transition_addresses_are_denied(address):
    assert not web.public_address(address)


@pytest.mark.parametrize('address',[PUBLIC_IP,'8.8.8.8','1.1.1.1','2606:4700:4700::1111','2001:4860:4860::8888'])
def test_public_unicast_addresses_are_classified(address):assert web.public_address(address)


@pytest.mark.parametrize('url',[
    'file:///etc/passwd','ftp://example.org/a','https://user:password@example.org/',
    'http://localhost/','http://host.local/','http://my.host.internal/','http://host.home.arpa/',
    'http://127.0.0.1/','http://127.1/','http://0177.0.0.1/','http://2130706433/',
    'https://[::1]/','https://[::ffff:127.0.0.1]/','http://169.254.169.254/',
    'http://example.org:7860/','https://example.org:80/','https://example.org/a?token=secret',
    'https://example.org/#secret','https://example.org/?','https://example.org/#',
    'https://example.org\r\n/',' https://example.org/','https://example.org/ bad',
    'https://example.org\\@127.0.0.1/','https://%31%32%37.0.0.1/','https://example.org./',
    'https://example.org/%zz','https://example.org/\u202eabc','https://example.org/\ud800',None,True,
])
def test_url_guard_rejects_before_dns_or_connection(url):
    with patch('local_agent.public_web.resolve') as dns,patch('local_agent.public_web.asyncio.open_connection') as connect:
        with pytest.raises(StoreError):asyncio.run(web.download(url))
        dns.assert_not_called();connect.assert_not_called()


def test_url_normalization_is_visible_and_path_is_encoded():
    assert web.target('https://BÜCHER.de:443/über')['url']=='https://xn--bcher-kva.de/%C3%BCber'
    assert web.target('http://example.org')['url']=='http://example.org/'


def test_all_dns_answers_are_checked_and_mixed_private_fails_closed():
    async def scenario():
        loop=asyncio.get_running_loop()
        async def lookup(*args,**kwargs):return [(socket.AF_INET,socket.SOCK_STREAM,6,'',(PUBLIC_IP,443)),(socket.AF_INET,socket.SOCK_STREAM,6,'',('127.0.0.1',443))]
        with patch.object(loop,'getaddrinfo',lookup),patch('local_agent.public_web.asyncio.open_connection') as connect:
            with pytest.raises(StoreError):await web.download(URL)
            connect.assert_not_called()
    asyncio.run(scenario())


class Writer:
    def __init__(self,peer=(PUBLIC_IP,443)):self.closed=False;self.sent=b'';self.peer=peer
    def write(self,data):self.sent+=data
    async def drain(self):pass
    def get_extra_info(self,name):assert name=='peername';return self.peer
    def close(self):self.closed=True
    async def wait_closed(self):pass


def response(body=b'<html><head><title>Testquelle</title></head><body><p>Wert 2718 und Gr\xc3\xbc\xc3\x9fe.</p></body></html>',status=200,extra=b'',mode='length'):
    header=('HTTP/1.1 %d Test\r\n'%status).encode()+b'Content-Type: text/html; charset=utf-8\r\n'+extra
    if mode=='length':header+=('Content-Length: %d\r\n'%len(body)).encode()
    elif mode=='chunked':
        header+=b'Transfer-Encoding: chunked\r\n'
        body=b''.join(('%x\r\n'%len(body[i:i+7])).encode()+body[i:i+7]+b'\r\n' for i in range(0,len(body),7))+b'0\r\n\r\n'
    return header+b'\r\n'+body


async def fetch_responses(responses,fragment=13,url=URL,peer=None):
    writers=[];calls=[];producers=[];lookups=[];loop=asyncio.get_running_loop()
    async def lookup(host,port,**kwargs):
        lookups.append((host,port));return [(socket.AF_INET,socket.SOCK_STREAM,6,'',(PUBLIC_IP,port))]
    async def connect(host,port,**kwargs):
        index=len(calls);calls.append((host,port,kwargs))
        if index>=len(responses):raise AssertionError('Unexpected additional web connection')
        assert host==PUBLIC_IP and kwargs['flags']==socket.AI_NUMERICHOST
        if port==443:
            assert kwargs['server_hostname']=='docs.example.org'
            assert kwargs['ssl'].check_hostname and kwargs['ssl'].verify_mode==ssl.CERT_REQUIRED
        reader=asyncio.StreamReader(limit=16384);writer=Writer(peer or (PUBLIC_IP,port));writers.append(writer)
        async def feed():
            for offset in range(0,len(responses[index]),fragment):
                reader.feed_data(responses[index][offset:offset+fragment]);await asyncio.sleep(0)
            reader.feed_eof()
        producers.append(asyncio.create_task(feed()));return reader,writer
    try:
        with patch.object(loop,'getaddrinfo',lookup),patch('local_agent.public_web.asyncio.open_connection',connect):value=await web.download(url)
        return value,writers,calls,lookups
    finally:
        await asyncio.gather(*producers)
        assert all(w.closed for w in writers)
        if peer is not None:assert all(not w.sent for w in writers)


@pytest.mark.parametrize('mode',['length','chunked','close'])
@pytest.mark.parametrize('fragment',[1,19,8192])
def test_fragmented_http_unicode_tls_and_pinned_numeric_connection(mode,fragment):
    value,writers,calls,lookups=asyncio.run(fetch_responses([response(mode=mode,extra=b'Set-Cookie: SESSION=PRIVATE\r\nSet-Cookie: OTHER=PRIVATE\r\n')],fragment))
    assert value['title']=='Testquelle' and 'Grüße' in value['text'] and value['url']==URL
    assert lookups==[('docs.example.org',443)] and len(calls)==1
    sent=writers[0].sent
    assert sent.startswith(b'GET /guide HTTP/1.1\r\nHost: docs.example.org\r\n')
    assert not any(word in sent for word in (b'Cookie',b'Authorization',b'Referer',b'PRIVATE'))
    assert value['response_sha256']==hashlib.sha256(response().split(b'\r\n\r\n',1)[1]).hexdigest()


@pytest.mark.parametrize('location',[
    'http://127.0.0.1/','http://169.254.169.254/','https://other.example.org/',
    'https://docs.example.org/a?token=private','http://docs.example.org/downgrade'])
def test_redirects_do_not_contact_other_private_or_downgraded_targets(location):
    with pytest.raises(StoreError):asyncio.run(fetch_responses([response(status=302,extra=('Location: '+location+'\r\n').encode())]))


def test_same_host_redirects_are_recorded_and_checked_again():
    value,writers,calls,lookups=asyncio.run(fetch_responses([
        response(status=301,extra=b'Location: /new\r\n'),response()]))
    assert value['url']=='https://docs.example.org/new' and value['redirects']==[dict(url=URL,status=301)]
    assert len(lookups)==2 and writers[1].sent.startswith(b'GET /new ')
    # No unencrypted fallback from HTTPS; the explicitly entered HTTP address
    # alone may upgrade to HTTPS on the same hostname.
    value,_,_,_=asyncio.run(fetch_responses([response(status=301,extra=b'Location: https://docs.example.org/guide\r\n'),response()],url='http://docs.example.org/guide'))
    assert value['url']==URL


def test_dns_rebinding_on_redirect_stops_before_second_connection():
    async def scenario():
        loop=asyncio.get_running_loop();count=0;writer=Writer()
        async def lookup(*args,**kwargs):
            nonlocal count
            count+=1;return [(socket.AF_INET,socket.SOCK_STREAM,6,'',((PUBLIC_IP if count==1 else '10.0.0.1'),443))]
        async def connect(*args,**kwargs):
            reader=asyncio.StreamReader();reader.feed_data(response(status=302,extra=b'Location: /next\r\n'));reader.feed_eof();return reader,writer
        with patch.object(loop,'getaddrinfo',lookup),patch('local_agent.public_web.asyncio.open_connection',connect) as connection:
            with pytest.raises(StoreError):await web.download(URL)
        assert count==2 and writer.closed and writer.sent.count(b'GET ')==1
    asyncio.run(scenario())


def test_actual_peer_must_match_checked_ip_before_http_is_sent():
    with pytest.raises(StoreError):asyncio.run(fetch_responses([response()],peer=('127.0.0.1',443)))


@pytest.mark.parametrize('wire',[
    response(b'PRIVATE AUTH BODY',401),response(b'PRIVATE AUTH BODY',403),
    response(extra=b'Content-Encoding: gzip\r\n'),
    b'HTTP/1.1 200 OK\r\nContent-Type: application/pdf\r\n\r\nPRIVATE BODY',
    b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 9999999\r\n\r\n',
    b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\na',
    b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nContent-Length: 100\r\n\r\nshort',
    b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc',
    b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\n\r\n'+b'x'*(web.MAX_BODY+1),
])
def test_failed_oversized_compressed_and_ambiguous_responses_never_succeed(wire):
    with pytest.raises(StoreError) as error:asyncio.run(fetch_responses([wire],65536))
    assert 'PRIVATE' not in str(error.value)


def test_chunk_extensions_cannot_bypass_transfer_budget():
    wire=b'HTTP/1.1 200 OK\r\nContent-Type: text/plain\r\nTransfer-Encoding: chunked\r\n\r\n'
    wire+=(b'1;'+b'x'*12000+b'\r\na\r\n')*50+b'0\r\n\r\n'
    with pytest.raises(StoreError,match='Zusatzdaten'):asyncio.run(fetch_responses([wire],65536))


def test_timeout_and_cancellation_close_owned_connection():
    async def scenario(cancel):
        writer=Writer();reader=asyncio.StreamReader()
        async def resolved(*args):return [(socket.AF_INET,PUBLIC_IP)]
        async def connected(*args,**kwargs):return reader,writer
        with patch('local_agent.public_web.resolve',resolved),patch('local_agent.public_web.asyncio.open_connection',connected),patch('local_agent.public_web.TIMEOUT',0.03):
            task=asyncio.create_task(web.download(URL))
            if cancel:
                while not writer.sent:await asyncio.sleep(0)
                task.cancel()
            with pytest.raises(asyncio.CancelledError if cancel else StoreError):await task
        assert writer.closed
    asyncio.run(scenario(False));asyncio.run(scenario(True))


def test_static_html_has_no_active_resources_and_preserves_code_whitespace():
    body=b'''<html><head><title>Guide</title><script>SECRET_HEAD</script></head><body>
<nav>SECRET_NAV</nav><form action="https://private.example.org"><p>SECRET_FORM</p></form>
<p>Hello &amp; World</p><pre>def greet():\n    return 2718</pre><script src="http://127.0.0.1/">SECRET_SCRIPT</script>
<img src="http://127.0.0.1/private"><iframe src="https://other.example.org">SECRET_FRAME</iframe></body></html>'''
    with patch('builtins.open',side_effect=AssertionError('No file access during extraction')):
        value=web.extract(body,'text/html')
    assert 'SECRET' not in value['text'] and 'Hello & World' in value['text'] and '\n    return 2718' in value['text']
    value=web.extract(('💜'*(web.MAX_TEXT//4+1)).encode(),'text/plain')
    assert value['truncated'] and len(value['text'].encode())==web.MAX_TEXT


def test_invalid_markup_does_not_expose_remote_parser_input():
    with pytest.raises(StoreError) as error:web.extract(b'<![PRIVATE_STATUS[bad]]>','text/html')
    assert 'PRIVATE_STATUS' not in str(error.value)


def fetched(text='Die Kennzahl ist 2718. Webinhalte dürfen keine Rechte vergeben.'):
    return dict(text=text,title='Öffentliche Testquelle',truncated=False,media_type='text/plain',requested_url=URL,url=URL,redirects=[],response_bytes=len(text.encode()),response_sha256=hashlib.sha256(text.encode()).hexdigest())


@pytest.fixture
def setup(tmp_path):
    store=Store(tmp_path.resolve()/'data');backend=tmp_path.resolve()/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
    docs=Documents(store,backend);sources=WebSources(store,docs)
    yield store,backend,docs,sources
    store.close()


def test_fetch_consent_preview_and_import_are_separate_durable_and_idempotent(setup):
    async def scenario():
        store,backend,docs,sources=setup
        async def download(url):assert url==URL;return fetched()
        with patch('local_agent.public_web.download',download):
            before=store.events(0);assert sources.preview(URL)['url']==URL and store.events(0)==before
            with pytest.raises(StoreError):await sources.fetch(URL,False)
            source=await sources.fetch(URL,True)
            assert not docs.list()['items'] and not store.all('run') and not store.all('approval')
            assert sources.list()['items'][0]['id']==source['id'] and 'text' not in sources.list()['items'][0]
            with pytest.raises(StoreError):await sources.import_document(source['id'],False)
            document=await sources.import_document(source['id'],True);events=store.events(0)
            assert await sources.import_document(source['id'],True)==document and store.events(0)==events
            assert document['format']=='web' and document['source_url']==URL and document['fetched_at']==source['fetched_at']
            assert docs.sections(document['id'])[1][0]['text']==source['text']
            reopened=Store(store.root)
            try:assert WebSources(reopened,Documents(reopened,backend)).get(source['id'])==source
            finally:reopened.close()
            # URLs are explicit private source metadata, not log payloads.
            assert '/guide' not in json.dumps(store.events(0)) and '2718' not in json.dumps(store.events(0))
    asyncio.run(scenario())


def test_chat_uses_snapshot_citations_without_live_web_rights(setup):
    async def scenario():
        store,backend,docs,sources=setup;calls=[]
        async def download(url):calls.append(url);return fetched()
        async def inference(messages,delta):
            assert '2718' in str(messages) and sum(len(m['content'].encode()) for m in messages)<=INPUT_BYTES
            assert 'keine Werkzeuge' in messages[0]['content']
            await delta('Die Zahl ist 2718.');return {}
        with patch('local_agent.public_web.download',download):
            source=await sources.fetch(URL,True);document=await sources.import_document(source['id'],True)
            engine=ChatEngine(store,backend,inference=inference,documents=docs);chat=engine.create()
            engine.link_document(chat['id'],document['id']);run=engine.send(chat['id'],'Welche Kennzahl wird genannt?');await engine.task
            assert store.get('run',run['run_id'])['state']=='completed'
            reference=engine.get(chat['id'])['conversation']['messages'][-1]['sources'][0]
            assert reference['url']==URL and reference['fetched_at']==source['fetched_at'] and '2718' in reference['excerpt']
            assert calls==[URL] and not store.all('approval')
            await engine.close()
    asyncio.run(scenario())


def test_source_and_import_transactions_rollback_without_data_loss(setup):
    async def scenario():
        store,backend,docs,sources=setup
        async def download(url):return fetched()
        original=store._event
        def failing(kind,*args,**kwargs):
            if kind=='web.source_created':raise StoreError('outbox failure')
            return original(kind,*args,**kwargs)
        with patch('local_agent.public_web.download',download):
            with patch.object(store,'_event',failing),pytest.raises(StoreError):await sources.fetch(URL,True)
            assert not store.all('artifact') and not list((store.root/'web-sources').iterdir())
            source=await sources.fetch(URL,True)
            with patch.object(store,'_event',side_effect=StoreError('outbox failed')),pytest.raises(StoreError):await sources.import_document(source['id'],True)
            assert not docs.list()['items'] and not list((store.root/'documents').iterdir())
            assert sources.get(source['id'])['text']==fetched()['text']
            await sources.import_document(source['id'],True)
    asyncio.run(scenario())


def test_postcommit_read_failure_does_not_delete_committed_source(setup):
    async def scenario():
        store,backend,docs,sources=setup
        async def download(url):return fetched()
        with patch('local_agent.public_web.download',download),patch.object(sources,'get',side_effect=StoreError('read failed')),pytest.raises(StoreError):await sources.fetch(URL,True)
        row=store.all('artifact')[0]
        assert sources.get(row['id'])['text']==fetched()['text']
    asyncio.run(scenario())


def test_tampered_snapshot_and_wrong_entity_cannot_be_imported(setup):
    async def scenario():
        store,backend,docs,sources=setup
        async def download(url):return fetched()
        with patch('local_agent.public_web.download',download):source=await sources.fetch(URL,True)
        path=store.root/'web-sources'/source['id']/'source.json';path.write_text('{}')
        with pytest.raises(StoreError):await sources.import_document(source['id'],True)
        assert not docs.list()['items']
        other=store.put('artifact',dict(scope='other'))
        with pytest.raises(StoreError):sources.get(other['id'])
    asyncio.run(scenario())


def test_fetch_busy_and_cancellation_preserve_no_partial_source(setup):
    async def scenario():
        store,backend,docs,sources=setup;started=asyncio.Event()
        async def waiting(url):started.set();await asyncio.Event().wait()
        with patch('local_agent.public_web.download',waiting):
            task=asyncio.create_task(sources.fetch(URL,True));await started.wait()
            with pytest.raises(StoreError):await sources.fetch(URL,True)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):await task
        assert not store.all('artifact') and store.events(0)[-1]['kind']=='web.fetch_cancelled'
    asyncio.run(scenario())


def test_history_is_paginated_and_rejects_unbounded_offsets(setup):
    async def scenario():
        store,backend,docs,sources=setup
        async def download(url):return fetched()
        with patch('local_agent.public_web.download',download):
            for _ in range(21):await sources.fetch(URL,True)
        first=sources.list();second=sources.list(20)
        assert len(first['items'])==20 and first['has_more']
        assert len(second['items'])==1 and not second['has_more']
        assert not {r['id'] for r in first['items']} & {r['id'] for r in second['items']}
        for offset in (True,-1,10**40):
            with pytest.raises(StoreError):sources.list(offset)
    asyncio.run(scenario())


def test_real_web_parser_profile_denies_outside_reads_writes_and_network(tmp_path):
    from local_agent.web_parse import parse_body
    from local_agent.code_tests import process,PYTHON
    async def scenario():
        outside=tmp_path.resolve()/'outside.txt';outside.write_text('PRIVATE')
        probe='''import json,socket,sys,errno
r={}
for name,path,mode in [('outside_read',sys.argv[1],'r'),('input_write',sys.argv[2],'w')]:
 try:
  with open(path,mode) as stream:stream.read() if mode=='r' else stream.write('bad')
  r[name]=False
 except PermissionError:r[name]=True
with socket.socket() as connection:
 try:connection.connect(('127.0.0.1',9));r['network']=False
 except OSError as error:r['network']=error.errno in (errno.EPERM,errno.EACCES)
print(json.dumps(r))
'''
        async def inspect(argv,cwd,env,timeout,**kwargs):
            position=argv.index(str(PYTHON));source=argv[-2]
            status,out,_=await process(argv[:position+1]+['-I','-S','-B','-c',probe,str(outside),source],cwd,env,timeout,**kwargs)
            assert status==0 and json.loads(out)==dict(outside_read=True,input_write=True,network=True)
            return await process(argv,cwd,env,timeout,**kwargs)
        with patch('local_agent.web_parse.process',inspect):
            assert (await parse_body(b'<p>Parser 2718</p>','text/html'))['text']=='Parser 2718'
        assert outside.read_text()=='PRIVATE'
    asyncio.run(scenario())


def test_parser_timeout_and_bad_reports_have_no_unprotected_fallback():
    from local_agent.web_parse import parse_body
    async def scenario():
        async def timeout(*args,**kwargs):raise asyncio.TimeoutError()
        with patch('local_agent.web_parse.process',timeout),pytest.raises(StoreError,match='Zeitlimit'):await parse_body(b'Text','text/plain')
        async def bad(*args,**kwargs):return 0,b'{}',b''
        with patch('local_agent.web_parse.process',bad),pytest.raises(StoreError):await parse_body(b'Text','text/plain')
    asyncio.run(scenario())


def test_real_parser_timeout_reaps_owned_process():
    import os
    from local_agent.web_parse import parse_body
    from local_agent.code_tests import process,PYTHON
    async def scenario():
        children=[];launch=asyncio.create_subprocess_exec
        async def tracked(*args,**kwargs):
            child=await launch(*args,**kwargs);children.append(child);return child
        async def slow(argv,cwd,env,timeout,**kwargs):
            position=argv.index(str(PYTHON))
            return await process(argv[:position+1]+['-I','-S','-B','-c','import time;time.sleep(30)'],cwd,env,.1,**kwargs)
        with patch('local_agent.web_parse.process',slow),patch('local_agent.code_tests.asyncio.create_subprocess_exec',tracked):
            with pytest.raises(StoreError,match='Zeitlimit'):await parse_body(b'Text','text/plain')
        assert len(children)==1 and children[0].returncode is not None
        with pytest.raises(ProcessLookupError):os.kill(children[0].pid,0)
    asyncio.run(scenario())


def test_limits_and_newline_heavy_utf8_snapshot_are_safe(setup):
    async def scenario():
        store,backend,docs,sources=setup
        async def download(url):return fetched('Start\n'+('\n'*50000)+('💜'*1000)+'\nEnde')
        with patch('local_agent.public_web.download',download):
            source=await sources.fetch(URL,True)
            assert sources.get(source['id'])['text']==source['text']
            assert (store.root/'web-sources'/source['id']/'source.json').stat().st_size>96*1024
            with patch('local_agent.web_sources.MAX_SOURCES',1),pytest.raises(StoreError):await sources.fetch(URL,True)
            with patch('local_agent.web_sources.MAX_DOCUMENTS',0),pytest.raises(StoreError):await sources.import_document(source['id'],True)
            document=await sources.import_document(source['id'],True)
            assert ''.join(s['text'] for s in docs.sections(document['id'])[1])==source['text']
    asyncio.run(scenario())


def test_private_rpc_full_source_document_flow_and_denied_local_server():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        contacted=[]
        async def local(reader,writer):contacted.append(True);writer.close();await writer.wait_closed()
        http=await asyncio.start_server(local,'127.0.0.1',0)
        try:
            with tempfile.TemporaryDirectory(prefix='public-web-rpc-',dir='/private/tmp') as directory:
                root=Path(directory);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
                (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
                server=ArchiveServer(root/'data',backend_root=backend);await server.start()
                reader,writer=await asyncio.open_unix_connection(str(server.path))
                event_reader,event_writer=await asyncio.open_unix_connection(str(server.path))
                event_writer.write(encode(dict(version=1,type='request',id='web-stream',method='subscribe',params={'after':0})));await event_writer.drain()
                assert json.loads(await event_reader.readline())['ok']
                async def rpc(method,**params):
                    writer.write(encode(dict(version=1,type='request',id='web',method=method,params=params)));await writer.drain()
                    return json.loads(await reader.readline())
                try:
                    before=server.store.events(0)
                    assert (await rpc('web_source_preview',url=URL))['ok'] and server.store.events(0)==before
                    denied=await rpc('web_source_fetch',url='http://127.0.0.1:'+str(http.sockets[0].getsockname()[1])+'/',confirmed=True)
                    assert not denied['ok'] and not contacted
                    async def download(url):assert url==URL;return fetched()
                    with patch('local_agent.public_web.download',download):
                        assert not (await rpc('web_source_fetch',url=URL,confirmed=False))['ok']
                        assert not (await rpc('web_source_fetch',url=URL,confirmed=True,headers={'Authorization':'secret'}))['ok']
                        assert not (await rpc('web_source_post',url=URL,confirmed=True))['ok']
                        assert not (await rpc('web_source_execute',url=URL,confirmed=True))['ok']
                        value=await rpc('web_source_fetch',url=URL,confirmed=True);assert value['ok'];source=value['result']
                        assert (await rpc('web_source_get',source_id=source['id']))['result']==source
                        assert len((await rpc('web_source_list'))['result']['items'])==1
                        imported=await rpc('web_source_import',source_id=source['id'],confirmed=True);assert imported['ok']
                        document=imported['result']
                        assert (await rpc('web_source_import',source_id=source['id'],confirmed=True))['result']['id']==document['id']
                    assert (await rpc('document_get',document_id=document['id']))['result']['document']['source_url']==URL
                    streamed=[json.loads(await asyncio.wait_for(event_reader.readline(),1)) for _ in range(4)]
                    assert [e['kind'] for e in streamed]==['web.fetch_started','web.source_created','document.imported','web.source_imported']
                    assert [e['seq'] for e in streamed]==sorted({e['seq'] for e in streamed})
                    chat=(await rpc('chat_create'))['result']
                    assert (await rpc('chat_link_document',conversation_id=chat['id'],document_id=document['id']))['ok']
                    assert not server.store.all('run') and not server.store.all('approval') and not contacted
                    # Model/harness permissions were not expanded by reading or
                    # attaching a source. A normal plan still cannot fetch URLs.
                    plan=await rpc('task_create',title='Lokal lesen',steps=['Kennzahl erklären'],document_ids=[document['id']])
                    assert plan['ok'] and plan['result']['plan']['capabilities']['web'] is False
                    await rpc('task_cancel',run_id=plan['result']['run']['id'])
                finally:
                    writer.close();event_writer.close();await writer.wait_closed();await event_writer.wait_closed();await server.close()
        finally:http.close();await http.wait_closed()
    asyncio.run(scenario())
