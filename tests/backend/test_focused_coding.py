import asyncio
import json
from pathlib import Path
import pytest
from local_agent import focused_coding as focused
from local_agent.code_tests import PythonTests
from local_agent.javascript_tests import JavaScriptTests
from local_agent.store import Store,StoreError
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces


@pytest.fixture(params=['python','javascript'])
def setup(tmp_path,request):
    language=request.param;root=tmp_path.resolve();source=root/'example';source.mkdir()
    code='fee.py' if language=='python' else 'fee.mjs';test='test_fee.py' if language=='python' else 'fee.test.mjs'
    prefix='#' if language=='python' else '//'
    padding=prefix+' UNSEEN_START\n'+''.join(prefix+' archived line %03d\n'%i for i in range(500))
    function='def compute_fee(): return 0\n' if language=='python' else 'export const compute_fee=()=>0;\n'
    tests=('import unittest\nfrom fee import compute_fee\nclass Fees(unittest.TestCase):\n def test_compute_fee(self): self.assertEqual(compute_fee(),7)\n' if language=='python' else "import test from 'node:test';import assert from 'node:assert/strict';import {compute_fee} from './fee.mjs';test('compute_fee',()=>assert.equal(compute_fee(),7));\n")
    (source/code).write_text(padding+function);(source/test).write_text(tests)
    (source/'rules.md').write_text('compute_fee rule: use seven.\n')
    store=Store(root/'data');w=Workspaces(store.root);project=w.create(w.inspect(str(source))['ticket'],True)
    backend=root/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
    async def inference(messages,delta):
        assert sum(len(m['content'].encode()) for m in messages)<=2400
        assert 'UNSEEN_START' not in messages[-1]['content'] and 'compute_fee' in messages[-1]['content']
        await delta(json.dumps(dict(summary='Korrigiert',edits=[dict(path=code,old='return 0' if language=='python' else '()=>0',new='return 7' if language=='python' else '()=>7')])));return {}
    engine=TaskEngine(store,backend,w,inference)
    actual=Path(__file__).resolve().parents[2];engine.coding.runner=PythonTests(actual);engine.coding.javascript_runner=JavaScriptTests(actual)
    yield dict(store=store,w=w,p=project,source=source,engine=engine,language=language,code=code,test=test)
    store.close()


def draft(setup,**changes):
    s=setup;args=dict(title='Große Datei gezielt ändern',steps=['compute_fee muss den Wert 7 liefern.'],workspace_id=s['p']['id'],coding=True,
                     coding_language=s['language'],focused_context=True,write_paths=[s['code']],test_paths=[s['test']])
    args.update(changes);return s['engine'].create(**args)


async def finish(engine,value):
    engine.approve(value['run']['id'],value['run']['plan_hash']);engine.start()
    for _ in range(1200):
        await asyncio.sleep(.01);result=engine.get(value['run']['id'])
        if result['run']['state'] in {'completed','failed','cancelled','budget_exceeded'}:return result
    raise AssertionError('Focused run did not finish')


def test_full_large_sources_are_tested_but_only_bounded_windows_are_sent(setup):
    async def scenario():
        s=setup;engine=s['engine'];created=draft(s);grant=created['plan']['coding']
        assert grant['profile']==(focused.PYTHON if s['language']=='python' else focused.JAVASCRIPT)
        assert grant['base_profile']==('python-unittest-v1' if s['language']=='python' else 'javascript-node-v1')
        assert created['run']['tool_budget']==28 and engine.approval_preview(created['run']['id'])['focused_context'] is True
        result=await finish(engine,created);assert result['run']['state']=='completed',result['run'].get('error')
        step=result['run']['steps'][0];look=step['context_lookups'][0]
        assert look['mode']==focused.MODE and look['used_bytes']<=2400 and look['source_bytes']>9000
        row=next(r for r in look['files'] if r['path']==s['code'])
        assert row['start_line']>480 and row['truncated'] and 'UNSEEN_START' not in row['excerpt']
        assert 'UNSEEN_START' not in ''.join(r['excerpt'] for r in step['context'])
        assert step['test_reports'][0]['status']=='failed' and step['test_reports'][-1]['status']=='passed'
        assert set(step['test_reports'][-1]['file_hashes'])=={s['code'],s['test']}
        before=(s['source']/s['code']).read_text();after=(Path(s['p']['path'])/s['code']).read_text()
        old,new=('return 0','return 7') if s['language']=='python' else ('()=>0','()=>7')
        assert after==before.replace(old,new) and after.startswith(before[:1000])
        review=engine.coding.review(result['run']['id']);assert [r['path'] for r in review['items']]==[s['code']]
        engine.coding.adopt(review['items'][0]['ticket'],True);assert (s['source']/s['code']).read_text()==after
        await engine.close()
    asyncio.run(scenario())


def test_old_mode_still_rejects_large_prompt_and_new_flag_is_strict(setup):
    with pytest.raises(StoreError,match='Kontext'):draft(setup,focused_context=False)
    for value in (1,'true',{},[]):
        with pytest.raises(StoreError):draft(setup,focused_context=value)
    with pytest.raises(StoreError):draft(setup,coding=False)
    assert not setup['store'].all('run')


def test_model_cannot_patch_valid_but_unshown_text(setup):
    async def scenario():
        s=setup;engine=s['engine'];before=(Path(s['p']['path'])/s['code']).read_bytes()
        async def hidden(messages,delta):
            await delta(json.dumps(dict(summary='Denied',edits=[dict(path=s['code'],old='UNSEEN_START',new='ATTACK')])));return {}
        engine.inference=hidden;result=await finish(engine,draft(s))
        assert result['run']['state']=='failed' and 'Ausschnitt' in result['run']['error']
        assert (Path(s['p']['path'])/s['code']).read_bytes()==before
        assert not [r for r in engine.coding.artifacts(result['run']['id']) if r['kind']=='coding_change']
        await engine.close()
    asyncio.run(scenario())


def test_changed_full_source_blocks_approval_even_outside_visible_window(setup):
    s=setup;created=draft(s);path=Path(s['p']['path'])/s['code']
    path.write_text(path.read_text().replace('UNSEEN_START','USER_CHANGED'))
    with pytest.raises(StoreError):s['engine'].approve(created['run']['id'],created['run']['plan_hash'])
    assert not s['store'].all('approval')


def test_focused_profile_cannot_switch_language_or_inflate_old_budget(setup):
    s=setup;created=draft(s);grant=created['plan']['coding'];changed=dict(grant)
    changed['base_profile']='javascript-node-v1' if s['language']=='python' else 'python-unittest-v1'
    with pytest.raises(StoreError):s['engine'].coding.validate(dict(created['plan'],coding=changed))
    with pytest.raises(StoreError):focused.base(dict(grant,context_mode='unlimited'))
    legacy=focused.base(grant)
    assert s['engine'].coding.budget_for(dict(coding=legacy))==(20 if s['language']=='python' else 24)


def test_unicode_crlf_offsets_and_long_lines_are_not_silently_truncated():
    value='# ö\r\n'+('# padding\r\n'*300)+'def compute_fee(): return 0\r\n'
    row=focused.window(value,'compute_fee',150)
    assert value[row['offset']:row['offset']+len(row['excerpt'])]==row['excerpt'] and '\r\n' in row['excerpt']
    with pytest.raises(StoreError):focused.window('compute_fee '+'x'*1000,'compute_fee',100)


def test_focus_reselects_when_last_failure_changes(setup):
    s=setup;plan=draft(s)['plan'];grant=plan['coding'];contents=dict(grant['initial'])
    contents[s['code']]='alpha_rule=0\n'+('# gap\n'*150)+'beta_rule=1\n'
    first=s['engine'].coding.focused_lookup(dict(plan,instructions=['alpha_rule']),contents)
    second=s['engine'].coding.focused_lookup(dict(plan,instructions=['other']),contents,'beta_rule '*8)
    a=next(r for r in first['files'] if r['path']==s['code']);b=next(r for r in second['files'] if r['path']==s['code'])
    assert a['start_line']<10 and b['start_line']>140


def test_reference_context_or_forbidden_js_extras_remain_separate(setup):
    async def scenario():
        s=setup;engine=s['engine']
        if s['language']=='javascript':
            with pytest.raises(StoreError):draft(s,context_paths=['rules.md'])
        else:
            value=draft(s,context_paths=['rules.md']);assert value['plan']['coding']['base_profile']=='python-unittest-v3'
            result=await finish(engine,value);assert result['run']['state']=='completed',result['run'].get('error')
            lookup=result['run']['steps'][0]['context_lookups'][0]
            assert 'rules.md' in {r['path'] for r in lookup['files']}
            assert lookup['used_bytes']<=2400
            assert 'rules.md' not in result['run']['steps'][0]['test_reports'][-1]['file_hashes']
        await engine.close()
    asyncio.run(scenario())


def test_python_new_file_and_test_dependencies_preserve_base_grants(tmp_path):
    async def scenario():
        root=tmp_path.resolve();source=root/'example';(source/'pkg').mkdir(parents=True)
        (source/'pkg/__init__.py').write_text('from .helper import scale\n')
        (source/'pkg/helper.py').write_text('def scale(x): return x*2\n')
        (source/'test_new.py').write_text('import unittest\nfrom new import compute_fee\nclass T(unittest.TestCase):\n def test_compute_fee(self): self.assertEqual(compute_fee(3),6)\n')
        store=Store(root/'data');w=Workspaces(store.root);p=w.create(w.inspect(str(source))['ticket'],True)
        backend=root/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
        async def inference(messages,delta):
            assert sum(len(m['content'].encode()) for m in messages)<=2400 and 'NICHT VORHANDEN' in messages[-1]['content']
            await delta(json.dumps(dict(summary='Neu',edits=[dict(path='new.py',old='',new='from pkg import scale\ndef compute_fee(x): return scale(x)\n')])));return {}
        engine=TaskEngine(store,backend,w,inference);engine.coding.runner=PythonTests(Path(__file__).resolve().parents[2])
        try:
            value=engine.create('Neu mit Paket',['compute_fee nutzt scale.'],workspace_id=p['id'],coding=True,write_paths=[],new_paths=['new.py'],test_paths=['test_new.py'],dependency_paths=['pkg/__init__.py','pkg/helper.py'],focused_context=True)
            assert value['plan']['coding']['base_profile']=='python-unittest-v4'
            result=await finish(engine,value);assert result['run']['state']=='completed',result['run'].get('error')
            report=result['run']['steps'][0]['test_reports'][-1]
            assert set(report['dependency_hashes'])=={'pkg/__init__.py','pkg/helper.py'}
            assert not (source/'new.py').exists()
            review=engine.coding.review(result['run']['id']);assert [r['path'] for r in review['items']]==['new.py']
            engine.coding.reset(review['items'][0]['ticket'],True);assert not (Path(p['path'])/'new.py').exists()
        finally:await engine.close();store.close()
    asyncio.run(scenario())


def test_full_tests_are_not_silently_replaced_by_their_window(setup):
    async def scenario():
        s=setup;engine=s['engine'];path=Path(s['p']['path'])/s['test']
        prefix='#' if s['language']=='python' else '//'
        padding=''.join(prefix+' test archive %03d\n'%i for i in range(400))
        path.write_text(padding+path.read_text())
        value=draft(s);result=await finish(engine,value)
        assert result['run']['state']=='completed',result['run'].get('error')
        look=result['run']['steps'][0]['context_lookups'][0]
        row=next(r for r in look['files'] if r['path']==s['test'])
        assert row['start_line']>390 and row['total_bytes']>7000 and row['truncated']
        assert result['run']['steps'][0]['test_reports'][-1]['tests_run']==1
        await engine.close()
    asyncio.run(scenario())


def test_private_socket_preview_is_hash_bound_and_readonly_for_both_languages():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='focused-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir()
            (source/'fee.py').write_text('# archive\n'*500+'def compute_fee(): return 0\n')
            (source/'test_fee.py').write_text('import unittest\nfrom fee import compute_fee\nclass T(unittest.TestCase):\n def test_compute_fee(self): self.assertEqual(compute_fee(),7)\n')
            (source/'fee.mjs').write_text('// archive\n'*500+'export const compute_fee=()=>0;\n')
            (source/'fee.test.mjs').write_text("import test from 'node:test';import assert from 'node:assert/strict';import {compute_fee} from './fee.mjs';test('compute_fee',()=>assert.equal(compute_fee(),7));\n")
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            p=server.workspaces.create(server.workspaces.inspect(str(source))['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='focused',method=method,params=params)));await writer.drain();return json.loads(await reader.readline())
            try:
                for language,code,test in [('python','fee.py','test_fee.py'),('javascript','fee.mjs','fee.test.mjs')]:
                    created=await rpc('task_create',title='Ausschnitt',steps=['compute_fee muss 7 liefern.'],workspace_id=p['id'],coding=True,coding_language=language,write_paths=[code],test_paths=[test],focused_context=True)
                    assert created['ok'];run=created['result']['run'];before=server.store.events(0)
                    approval=await rpc('task_approval_preview',run_id=run['id']);assert approval['ok'] and approval['result']['focused_context'] is True
                    preview=await rpc('task_context_preview',run_id=run['id']);assert preview['ok']
                    assert preview['result']['plan_hash']==run['plan_hash'] and preview['result']['lookup']['used_bytes']<=2400
                    assert preview['result']['lookup']['files'][0]['start_line']>480
                    assert not {'messages','addition'} & set(preview['result']['lookup'])
                    assert not server.store.all('approval') and server.store.events(0)==before
                    assert not (await rpc('task_context_preview',run_id=run['id'],paths=['/etc/passwd']))['ok']
                    path=Path(p['path'])/code;path.write_text(path.read_text().replace('archive','changed',1))
                    assert not (await rpc('task_context_preview',run_id=run['id']))['ok']
                    assert not (await rpc('task_approve',run_id=run['id'],expected_plan_hash=run['plan_hash']))['ok']
                    assert not server.store.all('approval')
                    await rpc('task_cancel',run_id=run['id'])
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
