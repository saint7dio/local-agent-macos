import asyncio
import hashlib
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.store import Store,StoreError
from local_agent.workspaces import Workspaces
from local_agent.workspace_context import search,read_range
from local_agent.chat import ChatEngine


@pytest.fixture
def setup(tmp_path):
    root=tmp_path.resolve();source=root/'example';source.mkdir()
    (source/'main.py').write_text('alpha\nStraße 💜\nneedle target\nlast\n')
    (source/'hidden.txt').write_text('needle private')
    (source/'.local-agent-ignore').write_text('hidden.txt\n')
    (source/'image.bin').write_bytes(b'needle\x00binary')
    (source/'large.py').write_text(''.join('# filler %04d '%i+'x'*70+'\n' for i in range(900))+'def important_target():\n    return 2718\n')
    store=Store(root/'data');workspaces=Workspaces(store.root)
    ticket=workspaces.inspect(str(source));project=workspaces.create(ticket['ticket'],True)
    backend=root/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
    yield store,workspaces,project,source,backend
    store.close()


def test_literal_unicode_search_stays_within_grant_and_has_real_line_numbers(setup):
    store,w,p,_,_=setup
    value=search(w,p['id'],'needle')
    assert [(r['path'],r['line']) for r in value['items']]==[('main.py',3)]
    assert value['skipped_binary']==1 and not store.all('run') and not store.all('approval')
    unicode=search(w,p['id'],'STRASSE');assert unicode['items'][0]['line']==2
    assert 'Straße' in unicode['items'][0]['snippet']
    assert not search(w,p['id'],'.*')['items']
    result=search(w,p['id'],'important_target')
    assert result['items'][0]['line']==901


def test_range_after_preview_limit_is_exact_and_hash_pinned(setup):
    _,w,p,_,_=setup
    assert w.read(p['id'],'large.py')['truncated']
    value=read_range(w,p['id'],'large.py',901,920)
    assert value['text']=='def important_target():\n    return 2718\n'
    assert value['start_line']==901 and value['end_line']==902
    assert value['total_lines']==902 and value['truncated']
    assert value['sha256']==hashlib.sha256(value['text'].encode()).hexdigest()


@pytest.mark.parametrize('start,end',[(0,5),(-1,3),(True,3),(3,2),(1,81),(1,None),(1000,1001)])
def test_invalid_line_range_cannot_read(setup,start,end):
    _,w,p,_,_=setup
    with pytest.raises(StoreError):read_range(w,p['id'],'main.py',start,end)


@pytest.mark.parametrize('path',['hidden.txt','.local-agent-ignore','.env','../main.py','/etc/passwd','image.bin'])
def test_protected_excluded_binary_and_outside_paths_fail(setup,path):
    _,w,p,_,_=setup
    with pytest.raises(StoreError):read_range(w,p['id'],path,1,2)


@pytest.mark.parametrize('query',['',' ','x','bad\ntext','x'*129,{},'\ud800'])
def test_invalid_literal_queries_fail_closed(setup,query):
    _,w,p,_,_=setup
    with pytest.raises(StoreError):search(w,p['id'],query)


def test_symlink_or_large_line_is_not_read(setup):
    _,w,p,source,_=setup;work=Path(p['path'])
    (work/'main.py').unlink();(work/'main.py').symlink_to(source/'main.py')
    assert not search(w,p['id'],'needle')['items']
    with pytest.raises(StoreError):read_range(w,p['id'],'main.py',1,2)
    (work/'main.py').unlink();(work/'main.py').write_text('x'*9000+'needle')
    with pytest.raises(StoreError):read_range(w,p['id'],'main.py',1,1)
    assert not search(w,p['id'],'needle')['items']


def test_bounded_search_reports_incomplete_results(setup):
    _,w,p,_,_=setup
    with patch('local_agent.workspace_context.MAX_SEARCH_FILES',1):value=search(w,p['id'],'needle')
    assert value['limited'] and value['not_scanned_files']>0
    with patch('local_agent.workspace_context.MAX_RESULTS',1):value=search(w,p['id'],'filler')
    assert value['limited'] and len(value['items'])==1


def test_chat_uses_only_loaded_range_and_preserves_snapshot(setup):
    async def scenario():
        store,w,p,source,backend=setup;calls=[]
        async def inference(messages,delta):
            calls.append(messages);await delta('2718');return {}
        engine=ChatEngine(store,backend,inference=inference)
        value=read_range(w,p['id'],'large.py',901,902)
        chat=engine.create(workspace_id=p['id'])
        attachment=engine.attach_workspace(chat['id'],'large.py',901,902,value['sha256'])
        assert attachment['workspace_start_line']==901 and attachment['workspace_end_line']==902
        assert 'Zeilen 901–902' in attachment['name']
        (Path(p['path'])/'large.py').write_text('changed after import')
        result=engine.send(chat['id'],'Welche Zahl steht hier?');await engine.task
        content='\n'.join(m['content'] for m in calls[0])
        assert '2718' in content and 'filler' not in content and str(source) not in content
        assert store.get('run',result['run_id'])['state']=='completed'
        await engine.close()
    asyncio.run(scenario())


def test_changed_excerpt_is_rejected_without_attachment(setup):
    store,w,p,_,backend=setup;engine=ChatEngine(store,backend)
    value=read_range(w,p['id'],'main.py',1,2);chat=engine.create(workspace_id=p['id'])
    (Path(p['path'])/'main.py').write_text('different\ncontent\n')
    with pytest.raises(StoreError):engine.attach_workspace(chat['id'],'main.py',1,2,value['sha256'])
    assert not engine.attachments(chat['id'])
    assert not store.all('run')


def test_private_rpc_read_search_and_pinned_attachment():
    import tempfile,json
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='context-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend'
            (backend/'scripts').mkdir(parents=True);(backend/'scripts/desktop_control.py').touch()
            (backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir();(source/'main.py').write_text('alpha\nneedle\nomega\n')
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            ticket=server.workspaces.inspect(str(source));project=server.workspaces.create(ticket['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='ctx',method=method,params=params)));await writer.drain()
                return json.loads(await reader.readline())
            try:
                result=await rpc('workspace_search_content',workspace_id=project['id'],query='needle')
                assert result['ok'] and result['result']['items'][0]['line']==2
                result=await rpc('workspace_read_range',workspace_id=project['id'],path='main.py',start_line=2,end_line=2)
                assert result['ok'];value=result['result']
                result=await rpc('chat_create',workspace_id=project['id']);assert result['ok'];chat=result['result']
                result=await rpc('chat_attach_workspace_range',conversation_id=chat['id'],path='main.py',start_line=2,end_line=2,expected_sha256=value['sha256'])
                assert result['ok'] and result['result']['size']==7
                assert not server.store.all('run') and not server.store.all('approval')
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
