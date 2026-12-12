import asyncio
import json
from pathlib import Path
import shutil
from unittest.mock import patch
import pytest
from local_agent.practice import Practice,HASHES,remove_unchanged_exercise
from local_agent.store import Store,StoreError,uid,serialize
from local_agent.workspaces import Workspaces
from local_agent.tasks import TaskEngine
from local_agent.checked_typescript import CheckedTypeScriptTests
from local_agent.typescript_build import TypeScriptBuildTests
from local_agent.typescript_modules import ModuleBuildTests

ROOT=Path(__file__).resolve().parents[2]


@pytest.fixture
def setup(tmp_path):
    root=tmp_path.resolve();home=root/'home';home.mkdir();store=Store(root/'data');w=Workspaces(store.root)
    practice=Practice(store,w,ROOT,home)
    async def ready():return dict(node='v24.15.0',compiler='6.0.3',local_model_checked=False)
    practice.readiness=ready
    yield dict(root=root,home=home,store=store,w=w,practice=practice)
    store.close()


def test_preview_has_no_copy_run_approval_or_events(setup):
    async def scenario():
        s=setup;before=s['store'].events(0);value=await s['practice'].preview()
        assert len(value['files'])==7 and value['draft']['budget_seconds']==600
        assert value['draft']['coding_step_tests']==[['scale.test.mts'],['scale.test.mts','score.test.mts']]
        assert not list(s['home'].iterdir()) and not s['store'].all('workspace')
        assert not s['store'].all('run') and not s['store'].all('approval') and s['store'].events(0)==before
    asyncio.run(scenario())


@pytest.mark.parametrize('confirmed',[False,None,1,'true'])
def test_copy_needs_explicit_confirmation(setup,confirmed):
    async def scenario():
        s=setup;p=s['practice'];preview=await p.preview()
        with pytest.raises(StoreError):await p.prepare(preview['ticket'],confirmed)
        assert not list(s['home'].iterdir()) and not s['store'].all('workspace')
    asyncio.run(scenario())


def test_preparation_is_idempotent_and_new_rounds_never_overwrite(setup):
    async def scenario():
        s=setup;p=s['practice'];preview=await p.preview()
        value=await p.prepare(preview['ticket'].upper(),True)
        assert not value['execution_started'] and not value['approval_created']
        workspace=value['workspace'];assert workspace['practice']['fingerprint']==preview['fingerprint']
        assert workspace['permissions']==dict(read_copy=True,write_copy=False,execute=False,write_source=False)
        source=Path(workspace['source']);before={f.name:f.read_bytes() for f in source.iterdir()}
        same=await p.prepare(preview['ticket'],True);assert same['workspace']['id']==workspace['id']
        assert len(s['store'].all('workspace'))==1 and len(list(source.parent.iterdir()))==1
        (source/'scale.mts').write_text('// USER CHANGED OWN PRACTICE FILE\n')
        assert (await p.prepare(preview['ticket'],True))['workspace']['id']==workspace['id']
        fresh=await p.prepare((await p.preview())['ticket'],True)
        assert fresh['workspace']['id']!=workspace['id'] and fresh['workspace']['source']!=str(source)
        assert (source/'scale.mts').read_text()=='// USER CHANGED OWN PRACTICE FILE\n'
        assert (Path(fresh['workspace']['source'])/'scale.mts').read_bytes()==before['scale.mts']
        assert not s['store'].all('run') and not s['store'].all('approval')
    asyncio.run(scenario())


@pytest.mark.parametrize('damage',['expired','unknown','type'])
def test_invalid_ticket_does_not_create_files(setup,damage):
    async def scenario():
        s=setup;p=s['practice'];preview=await p.preview();ticket=preview['ticket']
        if damage=='expired':p.tickets[ticket]['time']-=301
        if damage=='unknown':ticket=uid()
        if damage=='type':ticket=True
        with pytest.raises(StoreError):await p.prepare(ticket,True)
        assert not list(s['home'].iterdir()) and not s['store'].all('workspace')
    asyncio.run(scenario())


@pytest.mark.parametrize('damage',['content','symlink','missing'])
def test_modified_templates_fail_before_creating_user_files(setup,damage):
    async def scenario():
        s=setup;root=s['root']/'backend';folder=root/'examples/typescript-modules';folder.mkdir(parents=True)
        for name in HASHES:shutil.copyfile(ROOT/'examples/typescript-modules'/name,folder/name)
        p=s['practice'];p.root=root;preview=await p.preview();target=folder/'scale.mts'
        if damage=='content':target.write_text('export const altered=1;\n')
        if damage=='symlink':target.unlink();target.symlink_to(ROOT/'examples/typescript-modules/scale.mts')
        if damage=='missing':target.unlink()
        with pytest.raises(StoreError):await p.prepare(preview['ticket'],True)
        assert not list(s['home'].iterdir()) and not s['store'].all('workspace')
    asyncio.run(scenario())


def test_symlinked_parent_and_unavailable_tools_are_not_bypassed(setup):
    async def scenario():
        s=setup;p=s['practice'];preview=await p.preview();outside=s['root']/'outside';outside.mkdir()
        (s['home']/'Local Agent Examples').symlink_to(outside,target_is_directory=True)
        with pytest.raises(StoreError):await p.prepare(preview['ticket'],True)
        assert not list(outside.iterdir()) and not s['store'].all('workspace')
        (s['home']/'Local Agent Examples').unlink()
        async def missing():raise StoreError('compiler missing')
        p.readiness=missing
        with pytest.raises(StoreError):await p.prepare(preview['ticket'],True)
        assert not list(s['home'].iterdir())
    asyncio.run(scenario())


def test_concurrent_prepare_is_one_copy(setup):
    async def scenario():
        s=setup;p=s['practice'];preview=await p.preview();started=asyncio.Event();release=asyncio.Event();ready=p.readiness
        async def slow():started.set();await release.wait();return await ready()
        p.readiness=slow;task=asyncio.create_task(p.prepare(preview['ticket'],True));await started.wait()
        with pytest.raises(StoreError):await p.prepare(preview['ticket'],True)
        release.set();value=await task
        assert len(s['store'].all('workspace'))==1 and (await p.prepare(preview['ticket'],True))['workspace']['id']==value['workspace']['id']
    asyncio.run(scenario())


@pytest.mark.parametrize('stage',['inspect','create'])
def test_failed_preparation_removes_its_untouched_new_folder(setup,stage):
    async def scenario():
        s=setup;p=s['practice'];preview=await p.preview();original=getattr(s['w'],stage)
        def broken(*args):raise StoreError(stage+' failed')
        setattr(s['w'],stage,broken)
        with pytest.raises(StoreError,match=stage+' failed'):await p.prepare(preview['ticket'],True)
        assert not list((s['home']/'Local Agent Examples/Guided').iterdir()) and not s['store'].all('workspace')
        setattr(s['w'],stage,original)
        assert (await p.prepare((await p.preview())['ticket'],True))['workspace']['id']
    asyncio.run(scenario())


def test_failed_preparation_keeps_a_folder_changed_in_between(setup):
    async def scenario():
        s=setup;p=s['practice'];preview=await p.preview();inspect=s['w'].inspect
        def changing(path):
            (Path(path)/'scale.mts').write_text('// USER CHANGED\n');return inspect(path)
        s['w'].inspect=changing
        with pytest.raises(StoreError):await p.prepare(preview['ticket'],True)
        [folder]=list((s['home']/'Local Agent Examples/Guided').iterdir())
        assert (folder/'scale.mts').read_text()=='// USER CHANGED\n' and not s['store'].all('workspace')
    asyncio.run(scenario())


@pytest.mark.parametrize('damage',['extra','missing','changed','symlink','name'])
def test_exercise_removal_requires_exact_untouched_files(tmp_path,damage):
    root=tmp_path.resolve();expected={'a.mts':b'one\n','README.txt':b'two\n'}
    folder=root/('Other-1' if damage=='name' else 'Uebung-1');folder.mkdir()
    for name,raw in expected.items():(folder/name).write_bytes(raw)
    if damage=='extra':(folder/'notes.txt').write_text('mine\n')
    if damage=='missing':(folder/'a.mts').unlink()
    if damage=='changed':(folder/'a.mts').write_bytes(b'mine\n')
    if damage=='symlink':(folder/'a.mts').unlink();(folder/'a.mts').symlink_to(root/'elsewhere')
    before=sorted(p.name for p in folder.iterdir())
    assert remove_unchanged_exercise(folder,expected) is False
    assert sorted(p.name for p in folder.iterdir())==before
    clean=root/'Uebung-2';clean.mkdir()
    for name,raw in expected.items():(clean/name).write_bytes(raw)
    assert remove_unchanged_exercise(clean,expected) is True and not clean.exists()


def test_exercise_removal_refuses_symlinked_folder(tmp_path):
    root=tmp_path.resolve();real=root/'real';real.mkdir();(real/'a.mts').write_bytes(b'x')
    (root/'Uebung-1').symlink_to(real,target_is_directory=True)
    assert remove_unchanged_exercise(root/'Uebung-1',{'a.mts':b'x'}) is False and (real/'a.mts').exists()


def test_guided_flow_through_review_adoption_and_archive(setup):
    async def scenario():
        s=setup;p=s['practice'];prepared=await p.prepare((await p.preview())['ticket'],True)
        backend=s['root']/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
        async def inference(messages,delta):
            first=messages[-1]['content'].startswith('Aufgabe: scale')
            edit=dict(path='scale.mts',old='multiply(value, factor) - 1',new='multiply(value, factor)') if first else dict(path='score.mts',old='scale(value, factor) - bonus',new='scale(value, factor) + bonus')
            await delta(json.dumps(dict(summary='Korrigiert',edits=[edit])));return {}
        e=TaskEngine(s['store'],backend,s['w'],inference)
        e.coding.checked_typescript_runner=CheckedTypeScriptTests(ROOT);e.coding.build_typescript_runner=TypeScriptBuildTests(ROOT);e.coding.module_typescript_runner=ModuleBuildTests(ROOT)
        workspace=prepared['workspace'];original={f.name:f.read_bytes() for f in Path(workspace['source']).iterdir()}
        value=e.create(**prepared['draft'],workspace_id=workspace['id']);key=value['run']['id']
        assert value['plan']['practice']==workspace['practice'] and not s['store'].all('approval')
        assert e.approval_preview(key)['build_modules'] and not e._queued()
        e.approve(key,value['run']['plan_hash']);e.start()
        for _ in range(2000):
            await asyncio.sleep(.01);result=e.get(key)
            if result['run']['state'] in {'completed','failed'}:break
        assert result['run']['state']=='completed',result['run'].get('error')
        assert {f.name:f.read_bytes() for f in Path(workspace['source']).iterdir()}==original
        assert [step['test_reports'][-1]['tests_run'] for step in result['run']['steps']]==[1,2]
        for step in result['run']['steps']:
            assert e.coding.build_artifact(key,step['test_reports'][-1]['build_artifact_id'])['files']
        review=e.coding.review(key);assert {r['path'] for r in review['items']}=={'scale.mts','score.mts'}
        for item in review['items']:assert e.coding.adopt(item['ticket'],True)['state']=='completed'
        assert (Path(workspace['source'])/'math.mts').read_bytes()==original['math.mts']
        assert (Path(workspace['source'])/'bonus.mts').read_bytes()==original['bonus.mts']
        s['store'].archive_run(key);s['store'].archive_conversation(result['run']['conversation_id'])
        report=result['run']['steps'][-1]['test_reports'][-1]
        assert e.coding.build_artifact(key,report['build_artifact_id'])['files']
        s['store'].restore_conversation(result['run']['conversation_id']);s['store'].restore_run(key)
        assert e.get(key)['run']['state']=='completed'
        await e.close()
    asyncio.run(scenario())


def test_private_rpc_only_prepares_confirmed_example_and_recovers_project_by_id():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='practice-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            home=root/'home';home.mkdir();server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            practice=Practice(server.store,server.workspaces,ROOT,home)
            async def ready():return dict(node='v24.15.0',compiler='6.0.3',local_model_checked=False)
            practice.readiness=ready;server.practice=practice
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='practice',method=method,params=params)));await writer.drain();return json.loads(await reader.readline())
            try:
                assert not (await rpc('practice_preview',path=str(home)))['ok']
                before=server.store.events(0);preview=(await rpc('practice_preview'))['result']
                assert server.store.events(0)==before and not list(home.iterdir())
                assert not (await rpc('practice_prepare',ticket=preview['ticket'],confirmed=False))['ok']
                assert not (await rpc('practice_prepare',ticket=preview['ticket'],confirmed=True,command='exit 0'))['ok']
                prepared=await rpc('practice_prepare',ticket=preview['ticket'].upper(),confirmed=True);assert prepared['ok']
                key=prepared['result']['workspace']['id']
                # A hundred newer metadata rows push this validated project
                # beyond the bounded list; no extra filesystem fixtures needed.
                with server.store.transaction():
                    for _ in range(100):
                        padding_id=uid();server.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(padding_id,'workspace',serialize(dict(id=padding_id,name='padding',created_at='2099-01-01T00:00:00+00:00'))))
                assert len((await rpc('workspace_list'))['result']['items'])==100
                assert all(row['id']!=key for row in (await rpc('workspace_list'))['result']['items'])
                recovered=await rpc('workspace_get',workspace_id=key.upper())
                assert recovered['ok'] and recovered['result']['practice']['lesson_id']=='typescript-modules-v1'
                assert not (await rpc('workspace_get',workspace_id=key,execute=True))['ok']
                assert not server.store.all('run') and not server.store.all('approval') and not server.tasks._queued()
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
