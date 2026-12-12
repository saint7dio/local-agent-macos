import asyncio
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.code_tests import PythonTests
from local_agent.store import Store, StoreError
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces


@pytest.fixture
def setup(tmp_path):
    root=tmp_path.resolve();source=root/'example';(source/'pkg').mkdir(parents=True)
    (source/'calc.py').write_text('from pkg import scale\ndef total(x): return scale(x)-1\n')
    (source/'test_calc.py').write_text('import unittest\nfrom calc import total\nclass T(unittest.TestCase):\n def test_total(self): self.assertEqual(total(3),6)\n')
    (source/'pkg/__init__.py').write_text('from .helper import scale\n')
    (source/'pkg/helper.py').write_text('def scale(x): return x*2\n')
    (source/'notes.md').write_text('scale liefert das Doppelte.\n')
    (source/'readonly.py').write_text('raise RuntimeError("REFERENCE_MUST_NOT_EXECUTE")\n')
    (source/'hidden.py').write_text('private=1');(source/'.local-agent-ignore').write_text('hidden.py\n')
    store=Store(root/'data');w=Workspaces(store.root);project=w.create(w.inspect(str(source))['ticket'],True)
    backend=root/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
    async def inference(messages,delta):
        assert sum(len(m['content'].encode()) for m in messages)<=2400
        await delta(json.dumps(dict(summary='Repariert',edits=[dict(path='calc.py',old='return scale(x)-1',new='return scale(x)')])));return {}
    engine=TaskEngine(store,backend,w,inference);engine.coding.runner=PythonTests(Path(__file__).resolve().parents[2])
    yield store,w,project,source,engine
    store.close()


def draft(setup,**kwargs):
    store,w,p,source,engine=setup
    values=dict(title='Paket verwenden',steps=['Korrigiere total mit scale.'],workspace_id=p['id'],coding=True,write_paths=['calc.py'],test_paths=['test_calc.py'],dependency_paths=['pkg/__init__.py','pkg/helper.py'])
    values.update(kwargs);return engine.create(**values)


async def finish(engine,value):
    run_id=value['run']['id'];engine.approve(run_id,value['run']['plan_hash']);engine.start()
    for _ in range(1000):
        await asyncio.sleep(.01);result=engine.get(run_id)
        if result['run']['state'] in {'completed','failed','cancelled','budget_exceeded'}:return result
    raise AssertionError('dependency run did not finish')


def test_explicit_package_imports_real_tests_and_preserves_modules(setup):
    async def scenario():
        store,w,p,source,engine=setup
        value=draft(setup,context_paths=['readonly.py']);grant=value['plan']['coding']
        assert grant['profile']=='python-unittest-v4' and value['run']['tool_budget']==24
        assert value['plan']['paths']==['calc.py','test_calc.py'] and grant['test_layout']==[]
        preview=engine.approval_preview(value['run']['id'])
        assert preview['test_dependencies']==grant['test_dependencies']
        result=await finish(engine,value)
        assert result['run']['state']=='completed',result['run'].get('error')
        report=result['run']['steps'][0]['test_reports'][-1]
        assert report['status']=='passed' and set(report['dependency_hashes'])=={'pkg/__init__.py','pkg/helper.py'}
        assert set(report['file_hashes'])=={'calc.py','test_calc.py','pkg/__init__.py','pkg/helper.py'}
        assert 'readonly.py' not in report['file_hashes']
        assert (source/'calc.py').read_text().endswith('return scale(x)-1\n')
        for record in grant['test_dependencies']:
            assert (Path(p['path'])/record['path']).read_bytes()==(source/record['path']).read_bytes()
        assert [r['path'] for r in engine.coding.review(result['run']['id'])['items']]==['calc.py']
        await engine.close()
    asyncio.run(scenario())


def test_missing_initializer_is_not_auto_approved(setup):
    with pytest.raises(StoreError,match='pkg/__init__.py'):draft(setup,dependency_paths=['pkg/helper.py'])
    assert not setup[0].all('run') and not setup[0].all('approval')


@pytest.mark.parametrize('paths',[
    ['calc.py'],['test_calc.py'],['hidden.py'],['../escape.py'],['/etc/passwd'],['.env'],
    ['notes.md'],['missing.py'],['pkg/helper.py','pkg/helper.py'],['pkg/helper.py']*9,{},True,
])
def test_invalid_dependency_scope_cannot_create_run(setup,paths):
    with pytest.raises(StoreError):draft(setup,dependency_paths=paths)
    assert not setup[0].all('run')


def test_dependencies_are_distinct_from_read_context_and_budget_is_bounded(setup):
    with pytest.raises(StoreError):draft(setup,context_paths=['pkg/helper.py'])
    with patch('local_agent.test_dependencies.MAX_TOTAL_BYTES',10),pytest.raises(StoreError):draft(setup)
    path=Path(setup[2]['path'])/'pkg/helper.py';path.write_bytes(b'#'*16385)
    with pytest.raises(StoreError):draft(setup)


def test_symlink_or_changed_dependency_never_executes(setup):
    store,w,p,source,engine=setup;value=draft(setup);path=Path(p['path'])/'pkg/helper.py'
    path.write_text('def scale(x): return 900\n')
    with pytest.raises(StoreError,match='verändert'):engine.approve(value['run']['id'],value['run']['plan_hash'])
    assert not store.all('approval')
    path.unlink();path.symlink_to(source/'pkg/helper.py')
    with pytest.raises(StoreError):draft(setup)
    path.unlink();path.hardlink_to(source/'pkg/helper.py')
    with pytest.raises(StoreError):draft(setup)


def test_namespace_packages_pin_absent_initializers(setup):
    store,w,p,source,engine=setup
    (Path(p['path'])/'pkg/__init__.py').unlink()
    (Path(p['path'])/'calc.py').write_text('from pkg.helper import scale\ndef total(x): return scale(x)-1\n')
    value=draft(setup,dependency_paths=['pkg/helper.py'])
    assert value['plan']['coding']['test_layout']==['pkg/__init__.py']
    (Path(p['path'])/'pkg/__init__.py').write_text('raise RuntimeError("NOT_APPROVED")\n')
    with pytest.raises(StoreError,match='Paketinitialisierung'):engine.approve(value['run']['id'],value['run']['plan_hash'])
    assert not store.all('approval')


def test_read_context_cannot_implicitly_become_executable_module(setup):
    async def scenario():
        store,w,p,source,engine=setup;called=[]
        async def inference(*args,**kwargs):called.append(True);raise AssertionError('No model after failed imports')
        engine.inference=inference
        result=await finish(engine,draft(setup,dependency_paths=[],context_paths=['pkg/helper.py','pkg/__init__.py']))
        assert result['run']['state']=='failed' and not called
        assert not result['run']['steps'][0]['test_reports'][0].get('dependency_hashes')
        await engine.close()
    asyncio.run(scenario())


def test_module_cannot_escape_existing_readonly_no_network_profile(setup,tmp_path):
    async def scenario():
        store,w,p,source,engine=setup;outside=tmp_path.resolve()/'outside.txt';outside.write_text('PRIVATE')
        checks='''import errno,socket,subprocess
from pathlib import Path
def denied(action,codes=(errno.EPERM,errno.EACCES)):
 try:action()
 except OSError as error:return error.errno in codes
 return False
def network():
 with socket.socket() as connection:connection.connect(('127.0.0.1',11436))
assert denied(lambda:Path(OUTSIDE).read_text())
assert denied(lambda:Path(__file__).write_text('bad'))
assert denied(network)
assert denied(lambda:subprocess.run(['/bin/sh','-c','exit 0']),(errno.EPERM,errno.EACCES,errno.EAGAIN))
def scale(x): return x*2
'''.replace('OUTSIDE',repr(str(outside)))
        (Path(p['path'])/'pkg/helper.py').write_text(checks)
        result=await finish(engine,draft(setup))
        assert result['run']['state']=='completed',result['run']['steps'][0].get('test_reports')
        assert outside.read_text()=='PRIVATE'
        assert (Path(p['path'])/'pkg/helper.py').read_text()==checks
        await engine.close()
    asyncio.run(scenario())


def test_model_cannot_write_dependency_and_late_edit_blocks_code_write(setup):
    async def scenario():
        store,w,p,source,engine=setup
        async def bad(messages,delta):
            await delta(json.dumps(dict(summary='Denied',edits=[dict(path='pkg/helper.py',old='x*2',new='x*3')])));return {}
        engine.inference=bad;result=await finish(engine,draft(setup));assert result['run']['state']=='failed'
        async def stale(messages,delta):
            (Path(p['path'])/'pkg/helper.py').write_text('def scale(x): return x*3\n')
            await delta(json.dumps(dict(summary='No write',edits=[dict(path='calc.py',old='scale(x)-1',new='scale(x)')])));return {}
        engine.inference=stale;result=await finish(engine,draft(setup))
        assert result['run']['state']=='failed' and 'verändert' in result['run']['error']
        assert (Path(p['path'])/'calc.py').read_text().endswith('return scale(x)-1\n')
        await engine.close()
    asyncio.run(scenario())


def test_analysis_cannot_acquire_test_modules(setup):
    store,w,p,source,engine=setup
    with pytest.raises(StoreError):engine.create('Text',['Analyse'],workspace_id=p['id'],dependency_paths=['pkg/helper.py'])
    assert not store.all('run')


def test_combined_selection_cannot_exceed_eight_or_hide_module_package_collision(setup):
    from local_agent.test_dependencies import layout
    with pytest.raises(StoreError,match='kollidieren'):layout(['pkg.py','pkg/helper.py'])
    with pytest.raises(StoreError):draft(setup,context_paths=['notes.md','readonly.py']*4)
    from local_agent import test_dependencies as dependencies
    records=[dict(path='m%d.py'%i,bytes=0,sha256='a'*64) for i in range(7)]
    with pytest.raises(StoreError):dependencies.validate(
        records,['pkg/__init__.py'],['calc.py','test_calc.py'],
        [dict(path='notes.md',bytes=0,sha256='a'*64),dict(path='readonly.py',bytes=0,sha256='a'*64)])
    for malformed in (None,{},[{}]):
        with pytest.raises(StoreError):dependencies.validate(records,[],['calc.py','test_calc.py'],malformed)
    with pytest.raises(StoreError,match='64 KiB'):dependencies.validate(
        [dict(path='m%d.py'%i,bytes=16384,sha256='a'*64) for i in range(5)],[],['calc.py','test_calc.py'],[])


def test_changed_module_after_queue_cannot_reach_tests(setup):
    async def scenario():
        store,w,p,source,engine=setup;value=draft(setup);run_id=value['run']['id']
        engine.approve(run_id,value['run']['plan_hash'])
        (Path(p['path'])/'pkg/helper.py').write_text('def scale(x): return x*99\n')
        engine.start()
        for _ in range(100):
            await asyncio.sleep(.01);result=engine.get(run_id)
            if result['run']['state']=='failed':break
        assert result['run']['state']=='failed' and 'verändert' in result['run']['error']
        assert not result['run']['steps'][0].get('test_reports')
        assert (Path(p['path'])/'calc.py').read_bytes()==(source/'calc.py').read_bytes()
        await engine.close()
    asyncio.run(scenario())


def test_namespace_without_initializer_can_run_and_cannot_gain_one_during_inference(setup):
    async def scenario():
        store,w,p,source,engine=setup;root=Path(p['path']);(root/'pkg/__init__.py').unlink()
        (root/'calc.py').write_text('from pkg.helper import scale\ndef total(x): return scale(x)-1\n')
        result=await finish(engine,draft(setup,dependency_paths=['pkg/helper.py']))
        assert result['run']['state']=='completed',result['run'].get('error')
        (root/'calc.py').write_text('from pkg.helper import scale\ndef total(x): return scale(x)-1\n')
        async def late_initializer(messages,delta):
            (root/'pkg/__init__.py').write_text('raise RuntimeError("NOT_APPROVED")\n')
            await delta(json.dumps(dict(summary='Denied',edits=[dict(path='calc.py',old='scale(x)-1',new='scale(x)')])));return {}
        engine.inference=late_initializer
        result=await finish(engine,draft(setup,dependency_paths=['pkg/helper.py']))
        assert result['run']['state']=='failed' and 'Paketinitialisierung' in result['run']['error']
        assert (root/'calc.py').read_text().endswith('return scale(x)-1\n')
        await engine.close()
    asyncio.run(scenario())


def test_private_socket_exposes_execution_scope_without_granting_from_preview():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='test-dependencies-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir()
            (source/'calc.py').write_text('from helper import scale\ndef total(x): return scale(x)-1\n')
            (source/'helper.py').write_text('def scale(x): return x*2\n')
            (source/'test_calc.py').write_text('import unittest\nfrom calc import total\nclass T(unittest.TestCase):\n def test_total(self): self.assertEqual(total(3),6)\n')
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            project=server.workspaces.create(server.workspaces.inspect(str(source))['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='dependencies',method=method,params=params)));await writer.drain()
                return json.loads(await reader.readline())
            try:
                value=await rpc('task_create',title='Module',steps=['Nutze scale.'],workspace_id=project['id'],coding=True,
                                write_paths=['calc.py'],test_paths=['test_calc.py'],dependency_paths=['helper.py'])
                assert value['ok'];created=value['result'];run_id=created['run']['id'];before=server.store.events(0)
                approval=await rpc('task_approval_preview',run_id=run_id);assert approval['ok']
                assert approval['result']['execution_profile']=='python-unittest-v4'
                assert [m['path'] for m in approval['result']['test_dependencies']]==['helper.py']
                preview=await rpc('task_context_preview',run_id=run_id);assert preview['ok']
                assert preview['result']['plan_hash']==created['run']['plan_hash']
                assert preview['result']['lookup']['files'][0]['test_dependency'] is True
                assert not server.store.all('approval') and server.store.events(0)==before
                assert not (await rpc('task_context_preview',run_id=run_id,dependency_paths=['/etc/passwd']))['ok']
                assert not (await rpc('task_dependency_execute',run_id=run_id))['ok']
                assert not (await rpc('task_approve',run_id=run_id,expected_plan_hash=created['run']['plan_hash'],allow_all_modules=True))['ok']
                (Path(project['path'])/'helper.py').write_text('def scale(x): return 999\n')
                assert not (await rpc('task_context_preview',run_id=run_id))['ok']
                assert not (await rpc('task_approve',run_id=run_id,expected_plan_hash=created['run']['plan_hash']))['ok']
                assert not server.store.all('approval')
                await rpc('task_cancel',run_id=run_id)
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
