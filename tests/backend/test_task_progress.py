import asyncio
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.store import Store,StoreError
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces
from coordination import locked

@pytest.fixture
def setup(tmp_path):
 root=tmp_path.resolve();(root/'state').mkdir();(root/'logs').mkdir()
 store=Store(root/'data');engine=TaskEngine(store,root,Workspaces(store.root))
 yield root,store,engine
 store.close()

async def until(check):
 for _ in range(200):
  if check():return
  await asyncio.sleep(.01)
 raise AssertionError('timed out')

def create(engine,steps=None):return engine.create('Plan',steps or ['Erster Schritt','Zweiter Schritt'])['run']['id']

def test_actual_operation_and_checkpoints_survive_reopen(setup):
 async def scenario():
  root,store,engine=setup;started=asyncio.Event();release=asyncio.Event()
  async def infer(messages,delta):
   await delta('Zwischenantwort');started.set();await release.wait();return {}
  engine.inference=infer;run_id=create(engine);engine.approve(run_id);engine.start();await started.wait()
  value=engine.get(run_id);assert value['progress']['current_action']['kind']=='inference'
  assert value['progress']['completed_steps']==0 and not value['progress']['checkpoints']
  engine.pause(run_id);release.set();await until(lambda:engine.get(run_id)['run']['state']=='paused')
  value=engine.get(run_id);assert value['progress']['completed_steps']==1
  assert [c['kind'] for c in value['progress']['checkpoints']]==['step_completed','paused']
  assert value['progress']['current_action'] is None
  engine.resume(run_id);engine.approve(run_id);await until(lambda:engine.get(run_id)['run']['state']=='completed')
  value=engine.get(run_id);assert value['progress']['can_replan'] and value['progress']['completed_steps']==2
  assert value['progress']['checkpoints'][-1]['kind']=='completed'
  assert len([a for a in value['progress']['actions'] if a['kind']=='inference'])==2
  assert all(a['state']=='completed' for a in value['progress']['actions'])
  assert len([e for e in store.events() if e['kind']=='task.tool_finished'])==2
  await engine.close()
  other=Store(store.root)
  assert other.get('run',run_id)['checkpoints']==value['progress']['checkpoints'];other.close()
 asyncio.run(scenario())

def test_queue_explains_external_lock_without_starting_tools(setup):
 async def scenario():
  root,store,engine=setup
  async def infer(messages,delta):await delta('ok');return {}
  engine.inference=infer;run_id=create(engine,['Ein Schritt'])
  with locked(root/'state/job.lock'):
   engine.approve(run_id);engine.start();await until(lambda:engine.queue_blocked)
   value=engine.get(run_id);assert value['progress']['waiting_for_execution'] and 'Chat' in value['progress']['detail']
   assert not value['progress']['actions'] and value['run']['state']=='queued'
  await until(lambda:engine.get(run_id)['run']['state']=='completed')
  events=[e for e in store.events() if e['kind']=='task.queue_wait_changed'];assert len(events)>=2
  await engine.close()
 asyncio.run(scenario())

def test_checkpoint_event_failure_rolls_back_data_and_outbox(setup):
 _,store,engine=setup;run_id=create(engine);run=engine._run(run_id);run['state']='paused';cursor=store.snapshot()['cursor']
 event=store._event
 def fail(kind,*args,**kwargs):
  if kind=='task.checkpoint':raise StoreError('checkpoint failure')
  return event(kind,*args,**kwargs)
 with patch.object(store,'_event',side_effect=fail),pytest.raises(StoreError):engine._save(run,'paused')
 assert engine._run(run_id)['state']=='awaiting_approval' and not engine._run(run_id).get('checkpoints')
 assert not run.get('checkpoints') and store.snapshot()['cursor']==cursor

def test_checkpoint_bound_and_no_model_actions(setup):
 _,store,engine=setup;run_id=create(engine);run=engine._run(run_id)
 for _ in range(40):engine._save(run,'tests_finished')
 value=engine.get(run_id);assert len(value['progress']['checkpoints'])==32
 assert not value['progress']['can_replan'] and not value['progress']['actions']
 engine.cancel(run_id);value=engine.get(run_id);assert value['progress']['can_replan']
 store.archive_run(run_id);assert not engine.get(run_id)['progress']['can_replan']
 assert not store.all('tool_call')

def test_error_guidance_uses_recorded_state_and_keeps_partial_output(setup):
 async def scenario():
  _,store,engine=setup
  async def infer(messages,delta):await delta('Teilantwort');raise StoreError('Lokales Modell nicht verfügbar.')
  engine.inference=infer;run_id=create(engine);engine.approve(run_id);engine.start()
  await until(lambda:engine.get(run_id)['run']['state']=='failed')
  value=engine.get(run_id);assert value['run']['steps'][0]['output']=='Teilantwort'
  assert value['progress']['can_replan'] and not value['progress']['can_review']
  assert value['progress']['checkpoints'][-1]['kind']=='failed'
  assert value['progress']['actions'][0]['state']=='failed'
  assert value['progress']['current_action'] is None
  await engine.close()
 asyncio.run(scenario())
