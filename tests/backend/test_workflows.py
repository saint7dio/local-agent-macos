import asyncio
import sqlite3
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.store import Store,StoreError,uid
from local_agent.workflows import Workflows,BUILTINS
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces

@pytest.fixture
def setup(tmp_path):
 root=tmp_path.resolve();store=Store(root/'data');workflows=Workflows(store)
 yield root,store,workflows
 store.close()

def save(workflows,**kwargs):
 values=dict(name='Mein Rezept',title='Kurz erklären',steps=['Erkläre Funktionen.'],coding=False,context='none');values.update(kwargs);return workflows.save(**values)

def test_builtin_recipes_are_read_only_and_never_start_work(setup):
 _,store,w=setup;items=w.list()['items'];assert len(items)==3 and all(i['builtin'] for i in items)
 assert not store.all('run') and not store.all('approval') and not store.all('tool_call')
 for key in BUILTINS:
  with pytest.raises(StoreError):save(w,workflow_id=key,expected_revision=1)
  with pytest.raises(StoreError):w.archive(key)

def test_custom_recipe_revision_idempotence_conflict_and_reopen(setup):
 _,store,w=setup;value=save(w);before=len(store.events())
 same=save(w,workflow_id=value['id'].upper(),expected_revision=1);assert same['revision']==1 and len(store.events())==before
 changed=save(w,name='Geändert',workflow_id=value['id'],expected_revision=1);assert changed['revision']==2
 with pytest.raises(StoreError):save(w,workflow_id=value['id'],expected_revision=1)
 other=Store(store.root);assert Workflows(other).get(value['id'])['name']=='Geändert';other.close()

def test_archive_restore_preserves_recipe_and_is_idempotent(setup):
 _,store,w=setup;value=save(w);w.archive(value['id']);before=len(store.events())
 assert w.archive(value['id'])['is_archived'] and len(store.events())==before
 with pytest.raises(StoreError):w.require(value['id'],1)
 restored=w.archive(value['id'],restore=True);assert not restored['is_archived'] and restored['steps']==value['steps'] and restored['revision']==1
 assert len([i for i in w.list()['items'] if not i['builtin']])==1

def test_save_event_failure_is_atomic(setup):
 _,store,w=setup;before=store.snapshot()['cursor']
 with patch.object(store,'_event',side_effect=StoreError('event failed')),pytest.raises(StoreError):save(w)
 assert len(w.list()['items'])==3 and store.snapshot()['cursor']==before

@pytest.mark.parametrize('kwargs',[
 {'name':''},{'name':'x'*161},{'title':'bad\0title'},{'steps':[]},{'steps':['x']*9},
 {'steps':['a\nb']},{'steps':['a'*1201]},{'coding':1},{'context':'shell'},
 {'coding':True,'context':'none'},{'coding':True,'context':'project','steps':['a','b']},
 {'workflow_id':None,'expected_revision':1},
])
def test_invalid_recipe_cannot_add_authority(setup,kwargs):
 _,store,w=setup
 with pytest.raises(StoreError):save(w,**kwargs)
 assert not store.all('workflow') and not store.all('run')

def test_plan_freezes_revision_and_later_recipe_changes_do_not_mutate_it(setup):
 root,store,w=setup;engine=TaskEngine(store,root,Workspaces(store.root));recipe=save(w)
 value=engine.create(recipe['title'],recipe['steps'],workflow_id=recipe['id'],workflow_revision=1)
 assert value['run']['state']=='awaiting_approval' and not store.all('approval')
 assert not value['plan']['workflow']['modified']
 save(w,name='Neue Fassung',workflow_id=recipe['id'],expected_revision=1);w.archive(recipe['id'])
 assert engine.get(value['run']['id'])['plan']==value['plan']
 engine.approve(value['run']['id']);assert engine.get(value['run']['id'])['run']['state']=='queued'
 with pytest.raises(StoreError):engine.create(recipe['title'],recipe['steps'],workflow_id=recipe['id'],workflow_revision=1)

def test_recipe_requirement_and_modified_text(setup):
 root,store,w=setup;engine=TaskEngine(store,root,Workspaces(store.root));items=list(BUILTINS)
 for key in items:
  recipe=w.get(key)
  with pytest.raises(StoreError):engine.create(recipe['title'],recipe['steps'],workflow_id=key,workflow_revision=1)
 recipe=save(w)
 edited=engine.create('Angepasst',['Andere Frage'],workflow_id=recipe['id'],workflow_revision=1)
 assert edited['plan']['workflow']['modified'] and not edited['plan']['capabilities']['execute']
 assert store.all('approval')==[]

def test_recipe_limit_includes_archive(setup):
 _,store,w=setup
 for _ in range(50):value=save(w)
 w.archive(value['id'])
 with pytest.raises(StoreError):save(w)
 assert len(w.list()['items'])==53

def test_real_socket_only_recipe_management_not_execution():
 import tempfile,json
 from local_agent.server import ArchiveServer
 from local_agent.protocol import encode
 async def scenario():
  with tempfile.TemporaryDirectory(prefix='recipe-rpc-',dir='/private/tmp') as directory:
   root=Path(directory);backend=root/'backend';(backend/'scripts').mkdir(parents=True);(backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
   server=ArchiveServer(root/'data',backend_root=backend);await server.start()
   reader,writer=await asyncio.open_unix_connection(str(server.path))
   async def rpc(method,**params):
    writer.write(encode(dict(version=1,type='request',id='recipe',method=method,params=params)));await writer.drain();return json.loads(await reader.readline())
   try:
    assert len((await rpc('workflow_list'))['result']['items'])==3
    assert not (await rpc('workflow_save',name='Bad',title='Bad',steps=['x'],coding=False,context='none',capabilities={'execute':True}))['ok']
    value=await rpc('workflow_save',name='Eigen',title='Eigen',steps=['Erkläre kurz'],coding=False,context='none');assert value['ok']
    key=value['result']['id'];assert (await rpc('workflow_archive',workflow_id=key))['ok']
    assert (await rpc('workflow_restore',workflow_id=key))['ok']
    assert not (await rpc('workflow_execute',workflow_id=key))['ok']
    assert not server.store.all('run') and not server.store.all('approval')
   finally:writer.close();await writer.wait_closed();await server.close()
 asyncio.run(scenario())

def test_revision_changed_during_plan_preparation_is_rejected_atomically(setup):
 root,store,w=setup;recipe=save(w);engine=TaskEngine(store,root,Workspaces(store.root));original=Workflows.reference
 def changed(self,*args,**kwargs):
  ref=original(self,*args,**kwargs)
  save(w,name='Parallel geändert',workflow_id=recipe['id'],expected_revision=1)
  return ref
 with patch.object(Workflows,'reference',changed),pytest.raises(StoreError):engine.create(recipe['title'],recipe['steps'],workflow_id=recipe['id'],workflow_revision=1)
 assert not store.all('run') and not store.all('conversation') and not store.all('approval')
 assert w.get(recipe['id'])['revision']==2

def test_archive_event_failure_preserves_recipe(setup):
 _,store,w=setup;recipe=save(w)
 with patch.object(store,'_event',side_effect=StoreError('event failed')),pytest.raises(StoreError):w.archive(recipe['id'])
 assert not w.get(recipe['id'])['is_archived'] and w.get(recipe['id'])['steps']==recipe['steps']

def test_document_recipe_requires_selected_sources_and_creates_only_analysis(setup):
 from local_agent.documents import Documents
 async def scenario():
  root,store,w=setup;(root/'state').mkdir();(root/'logs').mkdir();source=root/'notes.txt';source.write_text('Kennzahl 2718')
  docs=Documents(store,root);document=await docs.import_file(str(source))
  engine=TaskEngine(store,root,Workspaces(store.root),documents=docs)
  recipe=w.get(list(BUILTINS)[2])
  value=engine.create(recipe['title'],recipe['steps'],workflow_id=recipe['id'],workflow_revision=1,document_ids=[document['id']])
  assert value['run']['state']=='awaiting_approval' and value['plan']['capabilities']['read_documents']
  assert not value['plan']['capabilities']['execute'] and not value['plan']['capabilities']['write_workspace']
  assert not store.all('tool_call') and not store.all('approval')
 asyncio.run(scenario())
