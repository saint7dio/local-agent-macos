import asyncio
from pathlib import Path
import sys
import pytest
from local_agent.code_tests import PythonTests
from local_agent.code_files import read,replace,sha
from local_agent.store import StoreError


def test_hash_checked_writes_and_symlink_rejection(tmp_path):
    p=tmp_path/'code.py';p.write_bytes(b'old')
    replace(tmp_path,'code.py',b'new',sha(b'old'))
    assert p.read_bytes()==b'new'
    with pytest.raises(StoreError):replace(tmp_path,'code.py',b'bad',sha(b'old'))
    p.unlink();p.symlink_to(tmp_path/'other')
    with pytest.raises((StoreError,OSError)):replace(tmp_path,'code.py',b'bad',None)
    for path in ['../outside.py','.env','/tmp/code.py','.git/config']:
        with pytest.raises(StoreError):replace(tmp_path,path,b'bad',None)


@pytest.mark.skipif(sys.platform!='darwin',reason='macOS kernel execution profile')
def test_real_python_sandbox_probe_and_genuine_fail_pass(tmp_path):
    async def scenario():
        root=Path.cwd();view=tmp_path.resolve()/'view';view.mkdir()
        external=tmp_path.resolve()/'external';external.write_text('outside sentinel')
        (view/'source.py').write_text('VALUE = 1\n')
        (view/'test_source.py').write_text('import unittest\nfrom source import VALUE\nclass TestValue(unittest.TestCase):\n def test_value(self): self.assertEqual(VALUE,2)\n')
        runner=PythonTests(root)
        probe=await runner.run(view,[],external,probe=True)
        assert all(probe['probe'].values()) and (view/'source.py').read_text()=='VALUE = 1\n'
        before=(view/'test_source.py').read_bytes()
        failed=await runner.run(view,['test_source.py'],external)
        assert failed['status']=='failed' and failed['failures']==1 and failed['exit_code']!=0
        (view/'source.py').write_text('VALUE = 2\n')
        passed=await runner.run(view,['test_source.py'],external)
        assert passed['status']=='passed' and passed['tests_run']==1 and passed['exit_code']==0
        assert (view/'test_source.py').read_bytes()==before
    asyncio.run(scenario())

import json
from contextlib import contextmanager
from local_agent.store import Store
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces
from local_agent.coding import Coding
from coordination import locked


@pytest.fixture
def project(tmp_path):
    base=tmp_path.resolve();backend=base/'backend'
    (backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
    source=base/'project';source.mkdir()
    (source/'calc.py').write_text('def add(a,b):\n    return a-b\n')
    (source/'test_calc.py').write_text('import unittest\nfrom calc import add\nclass TestAdd(unittest.TestCase):\n def test_add(self): self.assertEqual(add(2,3),5)\n')
    store=Store(base/'data');workspaces=Workspaces(store.root)
    preview=workspaces.inspect(str(source));workspace=workspaces.create(preview['ticket'],True)
    async def inference(messages,delta):
        await delta(json.dumps(dict(summary='Addition korrigiert.',edits=[dict(path='calc.py',old='return a-b',new='return a+b')])))
        return dict(eval_count=25,done_reason='stop')
    engine=TaskEngine(store,backend,workspaces,inference)
    engine.coding.runner=PythonTests(Path.cwd())
    yield source,workspace,store,workspaces,engine
    store.close()


def draft(project,**overrides):
    _,workspace,_,_,engine=project
    values=dict(title='Addition reparieren',steps=['Korrigiere die Addition.'],workspace_id=workspace['id'],coding=True,
                write_paths=['calc.py'],test_paths=['test_calc.py'])
    values.update(overrides)
    return engine.create(**values)['run']['id']


async def finish(engine,store,run_id):
    engine.approve(run_id);engine.start()
    for _ in range(1000):
        if store.get('run',run_id)['state'] in {'completed','failed','cancelled','budget_exceeded'}:return store.get('run',run_id)
        await asyncio.sleep(.01)
    raise AssertionError('coding did not finish')


@pytest.mark.skipif(sys.platform!='darwin',reason='macOS kernel execution profile')
def test_approved_patch_actual_tests_review_and_explicit_source_adoption(project):
    async def scenario():
        source,workspace,store,workspaces,engine=project
        original=(source/'calc.py').read_bytes();tests=(source/'test_calc.py').read_bytes()
        run_id=draft(project)
        assert not store.queued() and (source/'calc.py').read_bytes()==original
        assert engine.get(run_id)['plan']['capabilities']['write_workspace'] is True
        assert workspace['permissions']['write_copy'] is False
        result=await finish(engine,store,run_id)
        assert result['state']=='completed' and result['tests']=='passed' and result['verification']=='not_checked'
        assert [r['status'] for r in result['steps'][0]['test_reports']]==['failed','passed']
        assert result['steps'][0]['test_reports'][-1]['exit_code']==0
        assert (source/'calc.py').read_bytes()==original and (source/'test_calc.py').read_bytes()==tests
        assert Path(workspace['path'],'test_calc.py').read_bytes()==tests
        changes=engine.coding.review(run_id.upper())['items'];assert len(changes)==1 and '+    return a+b' in changes[0]['diff']
        with pytest.raises(StoreError):engine.coding.adopt(changes[0]['ticket'])
        engine.coding.adopt(changes[0]['ticket'],True)
        assert (source/'calc.py').read_text().endswith('return a+b\n')
        with pytest.raises(StoreError):engine.coding.adopt(changes[0]['ticket'],True)
        assert engine.coding.review(run_id)['items']==[]
        receipt=[r for r in store.all('artifact') if r.get('kind')=='source_adoption'][0]
        assert receipt['state']=='completed' and receipt['before'].encode()==original
        assert all(c['state']=='completed' for c in store.all('tool_call'))
        assert any(e['kind']=='task.source_adopted' for e in store.events())
        await engine.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('changes',[
    {'write_paths':['test_calc.py']}, {'test_paths':['calc.py']}, {'write_paths':['../calc.py']},
    {'write_paths':['.env']}, {'write_paths':['missing.py']}, {'write_paths':['calc.py','calc.py']},
    {'steps':['a','b']}, {'workspace_id':None}, {'paths':['calc.py']}, {'coding':False},
])
def test_coding_grants_fail_closed(project,changes):
    with pytest.raises(StoreError):draft(project,**changes)
    assert project[2].all('run')==[]


@pytest.mark.parametrize('payload',[
    '{"summary":"x","edits":[],"command":"rm"}',
    '{"summary":"x","summary":"y","edits":[]}',
    '{"summary":"x","edits":[{"path":"test_calc.py","old":"add(2,3),5","new":"add(2,3),0"}]}',
    '{"summary":"x","edits":[{"path":"calc.py","old":"not present","new":"x"}]}',
    '{"summary":"x","edits":[{"path":"calc.py","old":"return a-b","new":"return ("}]}',
    '```json\n{}\n```',
])
def test_invalid_model_patches_cannot_change_any_file(project,payload):
    _,workspace,_,_,engine=project;run_id=draft(project);plan=engine.get(run_id)['plan']
    with pytest.raises(StoreError):Coding.patches(payload,plan['coding'],plan['coding']['initial'])
    assert Path(workspace['path'],'calc.py').read_text().endswith('return a-b\n')


def test_context_is_bounded_without_silent_truncation(project):
    _,workspace,_,_,_=project;Path(workspace['path'],'calc.py').write_text('#'+('x'*2400))
    with pytest.raises(StoreError,match='Kontext'):draft(project)


def test_copy_changed_after_approval_never_starts_model_or_tests(project):
    async def scenario():
        _,workspace,store,_,engine=project;run_id=draft(project)
        Path(workspace['path'],'calc.py').write_text('USER CHANGE')
        run=await finish(engine,store,run_id)
        assert run['state']=='failed' and run['tests']=='not_run'
        assert store.all('tool_call')==[]
        assert Path(workspace['path'],'calc.py').read_text()=='USER CHANGE'
        await engine.close()
    asyncio.run(scenario())


class FakeTests:
    def __init__(self,status='passed',gate=None):self.status=status;self.gate=gate
    async def run(self,view,names,external,probe=False):
        if probe:return {'probe':{'checked':True}}
        if self.gate:await self.gate.wait()
        return dict(version=1,status=self.status,tests_run=1,failures=int(self.status=='failed'),errors=0,skipped=0,log='assertion failed',exit_code=0 if self.status=='passed' else 1)


def test_three_failed_attempts_stop_with_partial_changes_and_real_status(project):
    async def scenario():
        _,workspace,store,_,engine=project;count=0
        async def infer(messages,delta):
            nonlocal count
            count+=1
            await delta(json.dumps(dict(summary='Versuch',edits=[dict(path='calc.py',old=f'return a-{count if count>1 else "b"}',new=f'return a-{count+1}')])))
            return {}
        engine.inference=infer;engine.coding.runner=FakeTests('failed');run_id=draft(project)
        run=await finish(engine,store,run_id)
        assert count==3 and run['state']=='failed' and run['tests']=='failed'
        assert run['steps'][0]['attempts']==3 and 'return a-4' in Path(workspace['path'],'calc.py').read_text()
        assert len(engine.coding.review(run_id)['items'])==1
        await engine.close()
    asyncio.run(scenario())


def test_cancel_test_wait_closes_tools_preserves_original_and_releases_lock(project):
    async def scenario():
        source,_,store,_,engine=project;engine.coding.runner=FakeTests(gate=asyncio.Event());run_id=draft(project)
        engine.approve(run_id);engine.start()
        for _ in range(100):
            if any(c['kind']=='python_unittest' for c in store.all('tool_call')):break
            await asyncio.sleep(.01)
        engine.cancel(run_id)
        for _ in range(100):
            if engine.active is None:break
            await asyncio.sleep(.01)
        assert store.get('run',run_id)['state']=='cancelled'
        assert not any(c['state']=='started' for c in store.all('tool_call'))
        assert (source/'calc.py').read_text().endswith('return a-b\n')
        with locked(engine.root/'state/job.lock'):pass
        await engine.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('where',['copy','source','source_symlink'])
def test_review_and_adopt_refuse_later_changes(project,where):
    async def scenario():
        source,workspace,store,_,engine=project;engine.coding.runner=FakeTests();run_id=draft(project)
        assert (await finish(engine,store,run_id))['state']=='completed'
        ticket=engine.coding.review(run_id)['items'][0]['ticket']
        if where=='copy':Path(workspace['path'],'calc.py').write_text('USER COPY')
        elif where=='source':(source/'calc.py').write_text('USER SOURCE')
        else:
            (source/'other.py').write_text('KEEP');(source/'calc.py').unlink();(source/'calc.py').symlink_to(source/'other.py')
        with pytest.raises((StoreError,OSError)):engine.coding.adopt(ticket,True)
        if where=='source_symlink':assert (source/'other.py').read_text()=='KEEP'
        await engine.close()
    asyncio.run(scenario())


def test_export_crash_after_rename_recovers_receipt_without_second_write(project,monkeypatch):
    async def scenario():
        source,_,store,_,engine=project;engine.coding.runner=FakeTests();run_id=draft(project)
        await finish(engine,store,run_id);ticket=engine.coding.review(run_id)['items'][0]['ticket']
        original=store.transaction;count=0
        @contextmanager
        def fail_final_transaction():
            nonlocal count
            count+=1
            with original():
                yield
                if count==2:raise RuntimeError('simulated commit failure')
        monkeypatch.setattr(store,'transaction',fail_final_transaction)
        with pytest.raises(RuntimeError):engine.coding.adopt(ticket,True)
        assert (source/'calc.py').read_text().endswith('return a+b\n')
        assert [a for a in store.all('artifact') if a.get('kind')=='source_adoption'][0]['state']=='preparing'
        monkeypatch.setattr(store,'transaction',original)
        before=(source/'calc.py').stat().st_mtime_ns
        assert engine.coding.review(run_id)['items']==[]
        assert (source/'calc.py').stat().st_mtime_ns==before
        assert [a for a in store.all('artifact') if a.get('kind')=='source_adoption'][0]['state']=='completed'
        await engine.close()
    asyncio.run(scenario())

@pytest.mark.skipif(sys.platform!='darwin',reason='macOS kernel execution profile')
@pytest.mark.parametrize('body,expected',[
    ('import os\nos._exit(0)\n','Kein gültiger'),
    ('import os\nos.write(1,b"x"*70000)\n','Testausgabe'),
])
def test_missing_or_excessive_real_test_output_is_not_success(tmp_path,body,expected):
    async def scenario():
        view=tmp_path.resolve()/'view';view.mkdir();(view/'test_bad.py').write_text(body)
        with pytest.raises(StoreError,match=expected):await PythonTests(Path.cwd()).run(view,['test_bad.py'],tmp_path)
    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform!='darwin',reason='macOS kernel execution profile')
def test_test_process_cannot_write_even_scratch_or_spawn_shell(tmp_path):
    async def scenario():
        view=tmp_path.resolve()/'view';view.mkdir()
        (view/'test_guard.py').write_text('import unittest,subprocess\nfrom pathlib import Path\nclass TestGuard(unittest.TestCase):\n def test_write(self):\n  with self.assertRaises(PermissionError): Path("tmp/denied").write_text("no")\n def test_shell(self):\n  with self.assertRaises(OSError) as error: subprocess.run(["/bin/sh","-c","exit 0"])\n  self.assertIn(error.exception.errno, [1,13,35])\n')
        report=await PythonTests(Path.cwd()).run(view,['test_guard.py'],tmp_path)
        assert report['status']=='passed' and report['tests_run']==2 and not (view/'tmp/denied').exists(),report
    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform!='darwin',reason='macOS libproc supervision')
def test_rss_supervision_terminates_owned_process(tmp_path,monkeypatch):
    async def scenario():
        import local_agent.code_tests as module
        monkeypatch.setattr(module,'RSS_LIMIT',32*1024*1024)
        view=tmp_path.resolve()/'view';view.mkdir()
        (view/'test_memory.py').write_text('import time\nvalue=bytearray(80*1024*1024)\ntime.sleep(2)\n')
        with pytest.raises(StoreError,match='Speicherverbrauch'):await PythonTests(Path.cwd()).run(view,['test_memory.py'],tmp_path)
    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform!='darwin',reason='macOS execution profile')
def test_cancelling_actual_tests_reaps_process_group(tmp_path,monkeypatch):
    async def scenario():
        real=asyncio.create_subprocess_exec;children=[]
        async def record(*args,**kwargs):
            child=await real(*args,**kwargs);children.append(child);return child
        monkeypatch.setattr(asyncio,'create_subprocess_exec',record)
        view=tmp_path.resolve()/'view';view.mkdir()
        (view/'test_wait.py').write_text('import time\ntime.sleep(60)\n')
        task=asyncio.create_task(PythonTests(Path.cwd()).run(view,['test_wait.py'],tmp_path))
        for _ in range(100):
            if children:break
            await asyncio.sleep(.01)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        assert children and children[0].returncode is not None and children[0].returncode!=0
    asyncio.run(scenario())


@pytest.mark.parametrize('reason',['archived','busy'])
def test_original_adoption_honors_archive_and_shared_locks(project,reason):
    async def scenario():
        source,_,store,_,engine=project;engine.coding.runner=FakeTests();run_id=draft(project)
        await finish(engine,store,run_id);ticket=engine.coding.review(run_id)['items'][0]['ticket']
        if reason=='archived':
            store.archive_run(run_id)
            with pytest.raises(StoreError):engine.coding.adopt(ticket,True)
        else:
            with locked(engine.root/'logs/ui-turn.lock'):
                with pytest.raises(StoreError):engine.coding.adopt(ticket,True)
        assert (source/'calc.py').read_text().endswith('return a-b\n')
        await engine.close()
    asyncio.run(scenario())


def test_truncated_proposal_keeps_copy_and_partial_artifact(project):
    async def scenario():
        _,workspace,store,_,engine=project;engine.coding.runner=FakeTests()
        async def truncated(messages,delta):await delta('{"summary":"partial');return dict(done_reason='length')
        engine.inference=truncated;run_id=draft(project);result=await finish(engine,store,run_id)
        assert result['state']=='budget_exceeded' and Path(workspace['path'],'calc.py').read_text().endswith('return a-b\n')
        assert any(a.get('kind')=='partial_proposal' for a in store.all('artifact'))
        await engine.close()
    asyncio.run(scenario())


def test_explicit_copy_reset_preserves_original_and_keeps_previous_test_evidence(project):
    async def scenario():
        source,workspace,store,_,engine=project;engine.coding.runner=FakeTests();run_id=draft(project)
        initial=(source/'calc.py').read_bytes();await finish(engine,store,run_id)
        ticket=engine.coding.review(run_id.upper())['items'][0]['ticket']
        with pytest.raises(StoreError):engine.coding.reset(ticket)
        engine.coding.reset(ticket,True)
        assert (source/'calc.py').read_bytes()==initial and Path(workspace['path'],'calc.py').read_bytes()==initial
        run=store.get('run',run_id)
        assert run['tests']=='not_run' and run['steps'][0]['test_reports'][-1]['status']=='passed'
        assert engine.coding.review(run_id)['items']==[]
        with pytest.raises(StoreError):engine.coding.reset(ticket,True)
        await engine.close()
    asyncio.run(scenario())


def test_unapplied_intent_does_not_hide_earlier_valid_changes(project):
    async def scenario():
        _,workspace,store,_,engine=project;engine.coding.runner=FakeTests();run_id=draft(project)
        run=await finish(engine,store,run_id);current=Path(workspace['path'],'calc.py').read_bytes()
        engine.coding.artifact(run,'coding_change',path='calc.py',text='not applied',sha256=sha(b'not applied'),before_hash=sha(current),state='preparing')
        assert len(engine.coding.review(run_id)['items'])==1
        await engine.close()
    asyncio.run(scenario())


def test_failed_reset_keeps_prior_change_reviewable(project,monkeypatch):
    async def scenario():
        import local_agent.coding as module
        _,workspace,store,_,engine=project;engine.coding.runner=FakeTests();run_id=draft(project)
        await finish(engine,store,run_id);ticket=engine.coding.review(run_id)['items'][0]['ticket']
        def fail(*args):raise StoreError('simulated write failure')
        monkeypatch.setattr(module,'replace',fail)
        with pytest.raises(StoreError):engine.coding.reset(ticket,True)
        assert 'return a+b' in Path(workspace['path'],'calc.py').read_text()
        assert len(engine.coding.review(run_id)['items'])==1
        await engine.close()
    asyncio.run(scenario())


def test_ambiguous_post_rename_error_is_reconciled_without_overwriting(project,monkeypatch):
    async def scenario():
        import local_agent.coding as module
        source,_,store,_,engine=project;engine.coding.runner=FakeTests();run_id=draft(project)
        await finish(engine,store,run_id);ticket=engine.coding.review(run_id)['items'][0]['ticket'];real=module.replace
        def rename_then_error(*args):
            real(*args)
            raise StoreError('simulated directory fsync failure')
        monkeypatch.setattr(module,'replace',rename_then_error)
        with pytest.raises(StoreError,match='nicht abschließend'):engine.coding.adopt(ticket,True)
        before=(source/'calc.py').stat().st_mtime_ns
        assert engine.coding.review(run_id)['items']==[]
        assert (source/'calc.py').stat().st_mtime_ns==before and (source/'calc.py').read_text().endswith('return a+b\n')
        await engine.close()
    asyncio.run(scenario())


@pytest.mark.skipif(sys.platform!='darwin',reason='macOS runtime package isolation')
def test_runtime_extra_packages_are_not_readable_by_project_tests(tmp_path):
    async def scenario():
        from local_agent.code_tests import PYTHON
        packages=PYTHON.parent.parent/'lib/python3.12/site-packages'
        assert packages.is_dir()
        view=tmp_path.resolve()/'view';view.mkdir()
        (view/'test_packages.py').write_text('import unittest\nfrom pathlib import Path\nclass TestPackages(unittest.TestCase):\n def test_packages(self):\n  with self.assertRaises(PermissionError): list(Path('+repr(str(packages))+').iterdir())\n')
        report=await PythonTests(Path.cwd()).run(view,['test_packages.py'],tmp_path)
        assert report['status']=='passed',report['log']
    asyncio.run(scenario())
