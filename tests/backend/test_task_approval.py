import asyncio
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.tasks import TaskEngine, plan_hash
from local_agent.models import Profiles
from local_agent.store import Store, StoreError, serialize
from local_agent.workspaces import Workspaces


@pytest.fixture
def setup(tmp_path):
    root=tmp_path.resolve();store=Store(root/'data');backend=root/'backend'
    (backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
    workspaces=Workspaces(store.root);engine=TaskEngine(store,backend,workspaces)
    yield store,engine,workspaces,root
    store.close()


def test_preview_is_readonly_and_approval_pins_exact_plan(setup):
    store,engine,workspaces,root=setup
    created=engine.create('Übersicht',['Erkläre lokal']);run_id=created['run']['id'];before=store.events(0)
    value=engine.approval_preview(run_id)
    assert value['plan_hash']==created['run']['plan_hash'] and value['workspace'] is None
    assert value['execution_profile']=='text-only' and value['max_attempts']==0
    assert value['endpoint']=='127.0.0.1:11436' and not any(value['capabilities'].values())
    assert value['remaining_tools']==value['tool_budget'] and value['remaining_seconds']==600
    assert store.events(0)==before and not store.all('approval') and not engine._queued()
    engine.approve(run_id,value['plan_hash']);engine.approve(run_id,value['plan_hash'])
    assert len(store.all('approval'))==1 and engine.get(run_id)['run']['state']=='queued'
    with pytest.raises(StoreError):engine.approval_preview(run_id)


@pytest.mark.parametrize('hash_',['0'*64,'A'*64,'x',True,{},'a'*65])
def test_stale_or_malformed_hash_cannot_enqueue(setup,hash_):
    store,engine,w,root=setup;run_id=engine.create('Task',['Text'])['run']['id'];before=store.events(0)
    with pytest.raises(StoreError):engine.approve(run_id,hash_)
    assert store.events(0)==before and not store.all('approval') and not engine._queued()


def test_even_valid_new_plan_hash_does_not_accept_previous_preview(setup):
    store,engine,w,root=setup;created=engine.create('Task',['Text']);run=created['run'];old=engine.approval_preview(run['id'])
    plan=engine._plan(run);plan['title']='Another title';new_hash=plan_hash(plan)
    store.db.execute('UPDATE entities SET data=? WHERE id=?',(serialize(plan),plan['id']))
    run=dict(store.get('run',run['id']));run.pop('is_archived');run.pop('archived_at');run['plan_hash']=new_hash
    store.db.execute('UPDATE entities SET data=? WHERE id=?',(serialize(run),run['id']))
    with pytest.raises(StoreError):engine.approve(run['id'],old['plan_hash'])
    assert not store.all('approval')


def test_cancelled_archived_and_mutated_plans_have_no_preview(setup):
    store,engine,w,root=setup;created=engine.create('Task',['Text']);run=created['run']
    engine.cancel(run['id']);store.archive_run(run['id'])
    with pytest.raises(StoreError):engine.approval_preview(run['id'])
    with pytest.raises(StoreError):engine.approve(run['id'],run['plan_hash'])
    created=engine.create('Other',['Text']);plan=created['plan'];plan['capabilities']['cloud']=True
    store.db.execute('UPDATE entities SET data=? WHERE id=?',(serialize(plan),plan['id']))
    with pytest.raises(StoreError):engine.approval_preview(created['run']['id'])
    assert not store.all('approval')


def test_profile_data_target_and_coding_resources_are_explicit(setup):
    store,engine,w,root=setup
    model=Profiles(store).register('lmstudio','local/model','Mein Modell',True)
    run=engine.create('Analyse',['Text'],model=model['id'])['run']
    value=engine.approval_preview(run['id'])
    assert value['provider']=='lmstudio' and value['endpoint']=='127.0.0.1:1234'
    assert value['model_name']=='local/model' and value['model_title']=='Mein Modell'
    source=root/'python-example';source.mkdir()
    (source/'main.py').write_text('def total(): return 0\n')
    (source/'test_main.py').write_text('import unittest\nfrom main import total\nclass Test(unittest.TestCase):\n def test_total(self): self.assertEqual(total(),1)\n')
    project=w.create(w.inspect(str(source))['ticket'],True)
    run=engine.create('Reparatur',['Repariere total'],workspace_id=project['id'],coding=True,write_paths=['main.py'],test_paths=['test_main.py'])['run']
    value=engine.approval_preview(run['id'])
    assert value['write_paths']==['main.py'] and value['test_paths']==['test_main.py']
    assert value['workspace']['path']==project['path'] and value['workspace']['source']==str(source)
    assert value['max_attempts']==3 and value['capabilities']['execute'] and not value['capabilities']['web']
    assert not store.all('approval')


def test_hash_pinned_approval_rolls_back_outbox_failure(setup):
    store,engine,w,root=setup;created=engine.create('Task',['Text']);run=created['run'];before=store.events(0)
    with patch.object(store,'_event',side_effect=StoreError('outbox failed')),pytest.raises(StoreError):
        engine.approve(run['id'],run['plan_hash'])
    assert not store.all('approval') and store.events(0)==before
    assert engine.get(run['id'])['run']['state']=='awaiting_approval'


def test_private_socket_approval_preview_and_hash_pin():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='approval-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='approval',method=method,params=params)));await writer.drain()
                return json.loads(await reader.readline())
            try:
                created=await rpc('task_create',title='Prüfen',steps=['Nur Text']);run_id=created['result']['run']['id']
                value=await rpc('task_approval_preview',run_id=run_id);assert value['ok']
                assert not (await rpc('task_approval_preview',run_id=run_id,always_allow=True))['ok']
                assert not (await rpc('task_approve',run_id=run_id,expected_plan_hash='0'*64))['ok']
                assert not server.store.all('approval')
                approved=await rpc('task_approve',run_id=run_id,expected_plan_hash=value['result']['plan_hash'])
                assert approved['ok'] and approved['result']['run']['state']=='queued'
                await rpc('task_cancel',run_id=run_id)
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
