import asyncio
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.models import DEFAULT_MODEL,LARGE_MODEL,validate_model,catalog
from local_agent.store import Store,StoreError
from local_agent.chat import ChatEngine
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces

@pytest.mark.parametrize('model',[None,'unknown',{},'http://remote/model'])
def test_unknown_models_fail_closed(model):
 with pytest.raises(StoreError):validate_model(model)

def test_large_model_cannot_gain_coding_capabilities():
 with pytest.raises(StoreError):validate_model(LARGE_MODEL,'coding')
 assert validate_model(LARGE_MODEL,'analysis')==LARGE_MODEL

def test_catalog_only_fixed_profiles_and_installation_state():
 async def scenario():
  with patch('local_agent.models._installed',return_value={DEFAULT_MODEL,'unreviewed:latest'}):
   value=await catalog()
  assert value['items'][0]['installed'] and not value['items'][1]['installed']
  assert value['other_installed']==['unreviewed:latest']
 asyncio.run(scenario())

def test_chat_model_is_frozen_per_run_and_survives_reopen(tmp_path):
 async def scenario():
  root=tmp_path/'backend';(root/'state').mkdir(parents=True);(root/'logs').mkdir()
  store=Store(tmp_path/'data');calls=[]
  async def infer(messages,delta,*,model):
   calls.append(model);await delta('Antwort');return {}
  engine=ChatEngine(store,root,inference=infer)
  c=engine.create(LARGE_MODEL);assert engine.context(c,'Frage')[1]['model']==LARGE_MODEL
  result=engine.send(c['id'],'Frage');await engine.task
  assert calls==[LARGE_MODEL] and store.get('run',result['run_id'])['model']==LARGE_MODEL
  assert engine.get(c['id'])['conversation']['model']==LARGE_MODEL
  await engine.close();store.close();store=Store(tmp_path/'data')
  assert store.get('conversation',c['id'])['model']==LARGE_MODEL;store.close()
 asyncio.run(scenario())

def test_plan_model_is_bound_to_approval_and_legacy_defaults(tmp_path):
 store=Store(tmp_path/'data');root=tmp_path/'backend';root.mkdir()
 engine=TaskEngine(store,root,Workspaces(store.root))
 value=engine.create('Analyse',['Kurze Antwort'],model=LARGE_MODEL)
 run=value['run'];assert value['plan']['model']==LARGE_MODEL
 assert engine._plan(run)['model']==LARGE_MODEL
 changed=dict(run,model=DEFAULT_MODEL)
 with pytest.raises(StoreError):engine._plan(changed)
 with pytest.raises(StoreError):engine.create('Unknown',['Step'],model='unknown')
 # Existing plans had no model field; their original hash remains supported.
 from local_agent.tasks import plan_hash
 plan=dict(value['plan']);plan.pop('model');plan.pop('is_archived',None);plan.pop('archived_at',None)
 from local_agent.store import serialize
 store.db.execute('UPDATE entities SET data=? WHERE id=?',(serialize(plan),plan['id']));run.update(model=DEFAULT_MODEL,plan_hash=plan_hash(plan))
 assert engine._plan(run).get('model') is None
 store.close()

def test_analysis_uses_approved_large_model(tmp_path):
 async def scenario():
  root=tmp_path/'backend';(root/'state').mkdir(parents=True);(root/'logs').mkdir()
  store=Store(tmp_path/'data');calls=[]
  async def infer(messages,delta,*,model):
   calls.append(model);await delta('Analyse');return {}
  engine=TaskEngine(store,root,Workspaces(store.root),inference=infer)
  value=engine.create('Analyse',['Kurz antworten'],model=LARGE_MODEL)
  engine.approve(value['run']['id'])
  engine.start()
  for _ in range(200):
   await asyncio.sleep(.01)
   if engine.get(value['run']['id'])['run']['state']=='completed':break
  assert calls==[LARGE_MODEL]
  assert engine.get(value['run']['id'])['run']['state']=='completed'
  await engine.close();store.close()
 asyncio.run(scenario())
