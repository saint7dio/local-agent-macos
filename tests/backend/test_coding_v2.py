import asyncio,json,sys
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.store import Store,StoreError
from local_agent.workspaces import Workspaces
from local_agent.tasks import TaskEngine
from local_agent.code_tests import PythonTests
from local_agent.code_files import create,read_optional,sha

@pytest.fixture
def setup(tmp_path):
 root=tmp_path.resolve();source=root/'source';source.mkdir();(source/'pkg').mkdir();(source/'pkg/calc.py').write_text('def add(a,b): return a-b\n')
 (source/'test_calc.py').write_text('import unittest\nfrom pkg.calc import add\nclass T(unittest.TestCase):\n def test_add(self): self.assertEqual(add(2,3),5)\n')
 (source/'test_new.py').write_text('import unittest\nfrom extra.tools import double\nclass T(unittest.TestCase):\n def test_double(self): self.assertEqual(double(4),8)\n')
 (source/'.local-agent-ignore').write_text('blocked/\n')
 store=Store(root/'data');ws=Workspaces(store.root);preview=ws.inspect(str(source));project=ws.create(preview['ticket'],True)
 backend=root/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
 async def inference(messages,delta):
  prompt=messages[-1]['content']
  edits=[dict(path='extra/tools.py',old='',new='def double(x): return x*2\n')] if 'extra/tools.py' in prompt else [dict(path='pkg/calc.py',old='return a-b',new='return a+b')]
  await delta(json.dumps(dict(summary='Implementiert',edits=edits)));return dict(done_reason='stop')
 engine=TaskEngine(store,backend,ws,inference);engine.coding.runner=PythonTests(Path.cwd())
 yield source,project,store,ws,engine
 store.close()

def draft(setup,**kwargs):
 _,project,_,_,engine=setup
 values=dict(title='Implementieren',steps=['Implementiere double.'],workspace_id=project['id'],coding=True,write_paths=[],test_paths=['test_new.py'],new_paths=['extra/tools.py'])
 values.update(kwargs);return engine.create(**values)['run']['id']

async def finish(engine,run_id):
 engine.approve(run_id);engine.start()
 for _ in range(1000):
  await asyncio.sleep(.01);run=engine.get(run_id)['run']
  if run['state'] in {'completed','failed','budget_exceeded'}:return run
 raise AssertionError('timeout')

@pytest.mark.skipif(sys.platform!='darwin',reason='macOS test profile')
def test_new_nested_file_real_tests_review_and_no_clobber_adoption(setup):
 async def scenario():
  source,project,store,ws,engine=setup;run_id=draft(setup)
  assert engine.get(run_id)['plan']['coding']['new_paths']==['extra/tools.py']
  result=await finish(engine,run_id)
  assert result['state']=='completed',result.get('error')
  assert result['tests']=='passed' and result['steps'][0]['test_reports'][0]['status']=='error'
  assert not (source/'extra').exists()
  assert 'extra/tools.py' in [r['path'] for r in ws.files(project['id'])['items']]
  changes=engine.coding.review(run_id)['items'];assert changes[0]['change_type']=='created'
  engine.coding.adopt(changes[0]['ticket'],True)
  assert (source/'extra/tools.py').read_text()=='def double(x): return x*2\n'
  assert engine.coding.review(run_id)['items']==[]
  await engine.close()
 asyncio.run(scenario())

@pytest.mark.skipif(sys.platform!='darwin',reason='macOS test profile')
def test_nested_existing_module_and_reset_new_file(setup):
 async def scenario():
  source,project,store,ws,engine=setup
  run_id=draft(setup,new_paths=[],write_paths=['pkg/calc.py'],test_paths=['test_calc.py'])
  result=await finish(engine,run_id);assert result['state']=='completed',result.get('error')
  assert (source/'pkg/calc.py').read_text().endswith('return a-b\n')
  assert result['tests']=='passed'
  created=draft(setup);result=await finish(engine,created);assert result['state']=='completed',result.get('error')
  item=engine.coding.review(created)['items'][0];engine.coding.reset(item['ticket'],True)
  assert not (Path(project['path'])/'extra/tools.py').exists() and not (source/'extra').exists()
  assert engine.coding.review(created)['items']==[]
  await engine.close()
 asyncio.run(scenario())

@pytest.mark.parametrize('path',['../escape.py','blocked/code.py','.git/code.py','extra/test_bad.py','extra-tools/code.py','pkg/calc.py'])
def test_new_path_permissions(setup,path):
 with pytest.raises(StoreError):draft(setup,new_paths=[path])
 assert not setup[2].all('run')

def test_new_target_collision_and_symlink_parents(setup):
 source,project,store,ws,engine=setup
 (source/'extra').mkdir();(source/'extra/tools.py').write_text('user')
 with pytest.raises(StoreError):draft(setup)
 (source/'extra/tools.py').unlink();(source/'extra').rmdir();(Path(project['path'])/'extra').symlink_to(source,target_is_directory=True)
 with pytest.raises(StoreError):draft(setup)
 assert not (source/'tools.py').exists()

def test_exclusive_create_never_replaces_existing_or_symlink(tmp_path):
 root=tmp_path.resolve();create(root,'new/deep/file.py',b'first')
 with pytest.raises(StoreError):create(root,'new/deep/file.py',b'overwritten')
 assert (root/'new/deep/file.py').read_bytes()==b'first'
 (root/'link').symlink_to(root/'new',target_is_directory=True)
 with pytest.raises(StoreError):create(root,'link/escaped.py',b'bad')
 assert not (root/'new/escaped.py').exists()
 assert read_optional(root,'missing/deep/file.py')==(None,None)

@pytest.mark.skipif(sys.platform!='darwin',reason='macOS test profile')
def test_late_user_creation_blocks_new_original_adoption(setup):
 async def scenario():
  source,project,store,ws,engine=setup;run_id=draft(setup);result=await finish(engine,run_id)
  assert result['state']=='completed',result.get('error')
  item=engine.coding.review(run_id)['items'][0]
  (source/'extra').mkdir();(source/'extra/tools.py').write_text('user')
  with pytest.raises(StoreError):engine.coding.adopt(item['ticket'],True)
  assert (source/'extra/tools.py').read_text()=='user'
  await engine.close()
 asyncio.run(scenario())

@pytest.mark.skipif(sys.platform!='darwin',reason='macOS test profile')
def test_two_file_patch_creates_dependency_and_updates_nested_module(setup):
 async def scenario():
  source,project,store,ws,engine=setup
  # Add an independent existing test before making a fresh approved copy.
  (source/'test_combined.py').write_text('import unittest\nfrom pkg.calc import add\nfrom extra.tools import double\nclass T(unittest.TestCase):\n def test_combined(self): self.assertEqual(double(add(2,3)),10)\n')
  inspected=ws.inspect(str(source));project=ws.create(inspected['ticket'],True)
  async def infer(messages,delta):
   await delta(json.dumps(dict(summary='Zwei Module',edits=[dict(path='pkg/calc.py',old='return a-b',new='return a+b'),dict(path='extra/tools.py',old='',new='def double(x): return x*2\n')])));return {}
  engine.inference=infer
  run_id=engine.create('Zwei Dateien',['Addition korrigieren und double ergänzen.'],workspace_id=project['id'],coding=True,write_paths=['pkg/calc.py'],test_paths=['test_combined.py'],new_paths=['extra/tools.py'])['run']['id']
  result=await finish(engine,run_id);assert result['state']=='completed',result.get('error')
  assert result['tests']=='passed'
  assert {x['change_type'] for x in engine.coding.review(run_id)['items']}=={'created','modified'}
  assert (source/'pkg/calc.py').read_text().endswith('return a-b\n') and not (source/'extra').exists()
  await engine.close()
 asyncio.run(scenario())

def test_exclusive_create_handles_late_collision(tmp_path,monkeypatch):
 import os
 root=tmp_path.resolve();original=os.link
 def collision(src,dst,**kwargs):
  fd=os.open(dst,os.O_CREAT|os.O_EXCL|os.O_WRONLY,0o600,dir_fd=kwargs['dst_dir_fd']);os.write(fd,b'user');os.close(fd)
  return original(src,dst,**kwargs)
 monkeypatch.setattr(os,'link',collision)
 with pytest.raises(StoreError):create(root,'deep/new.py',b'model')
 assert (root/'deep/new.py').read_bytes()==b'user'
 assert not list((root/'deep').glob('.local-agent-*'))

@pytest.mark.skipif(sys.platform!='darwin',reason='macOS test profile')
def test_new_original_honors_later_source_ignore_rule(setup):
 async def scenario():
  source,project,store,ws,engine=setup;run_id=draft(setup);run=await finish(engine,run_id);assert run['state']=='completed'
  item=engine.coding.review(run_id)['items'][0]
  (source/'.local-agent-ignore').write_text('blocked/\nextra/\n')
  with pytest.raises(StoreError):engine.coding.adopt(item['ticket'],True)
  assert not (source/'extra').exists()
  await engine.close()
 asyncio.run(scenario())

@pytest.mark.skipif(sys.platform!='darwin',reason='macOS test profile')
def test_new_source_post_creation_error_reconciles_without_second_write(setup,monkeypatch):
 async def scenario():
  source,project,store,ws,engine=setup;run_id=draft(setup);run=await finish(engine,run_id);assert run['state']=='completed'
  item=engine.coding.review(run_id)['items'][0]
  import local_agent.coding as module
  original=module.create;calls=[]
  def uncertain(*args):
   calls.append(args[1]);original(*args);raise StoreError('after durable create')
  monkeypatch.setattr(module,'create',uncertain)
  with pytest.raises(StoreError):engine.coding.adopt(item['ticket'],True)
  assert (source/'extra/tools.py').exists()
  assert engine.coding.review(run_id)['items']==[] and calls==['extra/tools.py']
  receipt=next(a for a in store.all('artifact') if a.get('kind')=='source_adoption')
  assert receipt['before'] is None and receipt['state']=='completed'
  await engine.close()
 asyncio.run(scenario())
