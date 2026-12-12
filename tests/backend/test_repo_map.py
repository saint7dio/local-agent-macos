import asyncio
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from coordination import locked
from local_agent.chat import ChatEngine
from local_agent.repo_map import RepoMaps, AiderParser, validate_result, MAP_BYTES
from local_agent.store import Store, StoreError
from local_agent.workspaces import Workspaces


def result(text='main.py:\n│def greet(name):\n'):
    return dict(version=1, engine='aider-repomap', engine_version='0.86.0',
                text=text, map_budget_bytes=800, budget_unit='utf8_bytes', warnings_count=0)


class Parser:
    async def run(self, work, paths):
        assert paths == ['main.py']
        assert (work/'files/main.py').read_text() == 'def greet(name):\n    return name\n'
        assert sorted(p.name for p in work.iterdir()) == ['files']
        return result()


@pytest.fixture
def setup(tmp_path):
    root=tmp_path.resolve(); source=root/'example'; source.mkdir()
    (source/'main.py').write_text('def greet(name):\n    return name\n')
    (source/'secret.py').write_text('PRIVATE=1')
    (source/'.local-agent-ignore').write_text('secret.py\n')
    (source/'note.txt').write_text('not code')
    store=Store(root/'data'); workspaces=Workspaces(store.root)
    project=workspaces.create(workspaces.inspect(str(source))['ticket'],True)
    backend=root/'backend'; (backend/'state').mkdir(parents=True); (backend/'logs').mkdir()
    maps=RepoMaps(store,workspaces,backend,Parser())
    yield store,workspaces,project,source,backend,maps
    store.close()


def test_map_is_durable_hash_pinned_and_does_not_start_run(setup):
    store,w,p,source,backend,maps=setup
    value=asyncio.run(maps.create(p['id'],['main.py']))
    assert maps.get(value['id']) == value == maps.require_fresh(value['id'])
    assert value['sources'][0]['path']=='main.py' and value['map_budget_bytes']==MAP_BYTES
    assert maps.list(p['id'])==dict(items=[value],has_more=False)
    assert store.events(0)[-1]['kind']=='workspace.repo_map_created'
    assert not store.all('run') and not store.all('approval')
    engine=ChatEngine(store,backend); chat=engine.create(workspace_id=p['id'])
    attachment=engine.attach_repo_map(chat['id'],maps.require_fresh(value['id']))
    target=store.root/'attachments'/attachment['id']/'content.txt'
    assert target.read_text()==value['text'] and attachment['repo_map_id']==value['id']
    (Path(p['path'])/'main.py').write_text('def changed(): pass')
    with pytest.raises(StoreError):maps.require_fresh(value['id'])
    assert maps.get(value['id'])==value and target.read_text()==value['text']
    assert (source/'main.py').read_text()=='def greet(name):\n    return name\n'
    second=Store(store.root)
    try:assert second.get('artifact',value['id'])==value
    finally:second.close()


@pytest.mark.parametrize('paths',[[],['main.py']*2,['main.py']*9,['secret.py'],['note.txt'],['.env'],['../main.py'],['/etc/passwd'],[True],['bad\ud800.py']])
def test_rejects_nonexplicit_excluded_and_invalid_inputs(setup,paths):
    store,w,p,source,backend,maps=setup
    with pytest.raises((StoreError,UnicodeError)):maps.snapshot(p['id'],paths)
    assert not store.all('artifact')


def test_symlinks_binary_and_size_limit_fail_closed(setup):
    store,w,p,source,backend,maps=setup; path=Path(p['path'])/'main.py'
    path.unlink();path.symlink_to(source/'main.py')
    with pytest.raises(StoreError):maps.snapshot(p['id'],['main.py'])
    path.unlink();path.write_bytes(b'\0invalid')
    with pytest.raises(StoreError):maps.snapshot(p['id'],['main.py'])
    path.write_bytes(b'#'*(65536+1))
    with pytest.raises(StoreError):maps.snapshot(p['id'],['main.py'])


def test_edit_during_parser_and_event_failure_leave_no_artifact(setup):
    store,w,p,source,backend,maps=setup
    class Editing(Parser):
        async def run(self,work,paths):
            value=await super().run(work,paths)
            (Path(p['path'])/'main.py').write_text('changed')
            return value
    maps.parser=Editing()
    with pytest.raises(StoreError):asyncio.run(maps.create(p['id'],['main.py']))
    assert not store.all('artifact')
    (Path(p['path'])/'main.py').write_text((source/'main.py').read_text()); maps.parser=Parser()
    before=store.events(0)
    with patch.object(store,'_event',side_effect=StoreError('outbox failed')),pytest.raises(StoreError):
        asyncio.run(maps.create(p['id'],['main.py']))
    assert not store.all('artifact') and store.events(0)==before
    # Failed calls release both coordination locks.
    assert asyncio.run(maps.create(p['id'],['main.py']))['id']


@pytest.mark.parametrize('lock',['state/job.lock','logs/ui-turn.lock'])
def test_busy_parser_does_not_overlap_execution(setup,lock):
    store,w,p,source,backend,maps=setup
    with locked(backend/lock),pytest.raises(StoreError,match='anderer Auftrag'):
        asyncio.run(maps.create(p['id'],['main.py']))
    assert not store.all('artifact')


def test_cancellation_releases_locks_and_never_persists_partial_map(setup):
    store,w,p,source,backend,maps=setup
    async def scenario():
        started=asyncio.Event()
        class Waiting:
            async def run(self,work,paths):started.set();await asyncio.Event().wait()
        maps.parser=Waiting(); task=asyncio.create_task(maps.create(p['id'],['main.py']))
        await started.wait();task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        assert not store.all('artifact')
        maps.parser=Parser();assert (await maps.create(p['id'],['main.py']))['id']
    asyncio.run(scenario())


def test_attachment_rejects_wrong_workspace_archive_and_rolls_back(setup):
    store,w,p,source,backend,maps=setup
    value=asyncio.run(maps.create(p['id'],['main.py'])); engine=ChatEngine(store,backend)
    other=engine.create()
    with pytest.raises(StoreError):engine.attach_repo_map(other['id'],value)
    chat=engine.create(workspace_id=p['id'])
    with patch.object(store,'_event',side_effect=StoreError('outbox failed')),pytest.raises(StoreError):
        engine.attach_repo_map(chat['id'],value)
    assert not engine.attachments(chat['id']) and not list((store.root/'attachments').iterdir())
    store.archive_conversation(chat['id'])
    with pytest.raises(StoreError):engine.attach_repo_map(chat['id'],value)


@pytest.mark.parametrize('change',[dict(engine_version='future'),dict(text='x'*801),dict(text=''),dict(warnings_count=True),dict(version=True),dict(extra=1)])
def test_parser_result_limits_and_pin(change):
    with pytest.raises(StoreError):validate_result(dict(result(),**change))


def test_real_pinned_aider_parser_uses_only_private_cache(tmp_path):
    async def scenario():
        work=tmp_path.resolve();stage=work/'files';stage.mkdir()
        # Top-level project code must never be executed by a static parser.
        source="raise RuntimeError('PROJECT_CODE_EXECUTED')\ndef greet(name):\n    return name\n"
        (stage/'main.py').write_text(source)
        value=await AiderParser(Path(__file__).resolve().parents[2]).run(work,['main.py'])
        assert 'greet' in value['text'] and len(value['text'].encode())<=800
        assert (stage/'main.py').read_text()==source
        assert sorted(p.name for p in stage.iterdir())==['main.py']
        assert (work/'cache/tags').is_dir()
    asyncio.run(scenario())


def test_actual_parser_profile_denies_input_writes_outside_reads_and_network(tmp_path):
    from local_agent.code_tests import process
    async def scenario():
        work=tmp_path.resolve()/'scope';work.mkdir();stage=work/'files';stage.mkdir()
        (stage/'main.py').write_text('def greet(name): return name\n')
        sentinel=tmp_path.resolve()/'outside.txt';sentinel.write_text('PRIVATE')
        code='''import errno,json,pathlib,socket,sys
result={}
for name,path,mode in [('outside_read',sys.argv[1],'r'),('input_write','main.py','w')]:
 try:
  with open(path,mode) as stream:stream.read() if mode=='r' else stream.write('bad')
  result[name]=False
 except PermissionError:result[name]=True
with socket.socket() as sock:
 try:sock.connect(('127.0.0.1',9));result['network']=False
 except OSError as exc:result['network']=exc.errno in (errno.EPERM,errno.EACCES)
path=pathlib.Path(sys.argv[2])/'allowed.txt';path.write_text('cache');result['private_cache']=path.read_text()=='cache'
print(json.dumps(result))
'''
        async def inspect(argv,cwd,env,timeout,**kwargs):
            status,out,err=await process(argv[:-3]+['-c',code,str(sentinel),str(work/'cache')],cwd,env,timeout,**kwargs)
            assert status==0 and json.loads(out)==dict(outside_read=True,input_write=True,network=True,private_cache=True)
            return await process(argv,cwd,env,timeout,**kwargs)
        with patch('local_agent.repo_map.process',inspect):
            assert 'greet' in (await AiderParser(Path(__file__).resolve().parents[2]).run(work,['main.py']))['text']
        assert sentinel.read_text()=='PRIVATE'
    asyncio.run(scenario())


def test_private_socket_create_get_list_and_attach():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='repomap-rpc-',dir='/private/tmp') as directory:
            root=Path(directory); backend=root/'backend'; (backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch(); (backend/'state').mkdir(); (backend/'logs').mkdir()
            source=root/'example';source.mkdir();(source/'main.py').write_text('def greet(name):\n    return name\n')
            server=ArchiveServer(root/'data',backend_root=backend);await server.start();server.repo_maps.parser=Parser()
            project=server.workspaces.create(server.workspaces.inspect(str(source))['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='map',method=method,params=params)));await writer.drain()
                return json.loads(await reader.readline())
            try:
                assert not (await rpc('workspace_repo_map',workspace_id=project['id'],paths=['main.py'],shell=True))['ok']
                value=await rpc('workspace_repo_map',workspace_id=project['id'],paths=['main.py']);assert value['ok'];map_id=value['result']['id']
                assert (await rpc('workspace_repo_map_get',map_id=map_id))['result']==value['result']
                assert len((await rpc('workspace_repo_maps',workspace_id=project['id']))['result']['items'])==1
                chat=await rpc('chat_create',workspace_id=project['id'])
                assert (await rpc('chat_attach_repo_map',conversation_id=chat['result']['id'],map_id=map_id))['ok']
                assert not server.store.all('run') and not server.store.all('approval')
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
