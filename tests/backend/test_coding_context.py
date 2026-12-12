import asyncio
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent import coding_context as context
from local_agent.code_tests import PythonTests
from local_agent.store import Store, StoreError
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces


@pytest.fixture
def setup(tmp_path):
    root=tmp_path.resolve();source=root/'example';source.mkdir()
    (source/'fee.py').write_text('def fee(): return 0\n')
    (source/'test_fee.py').write_text('import unittest\nfrom fee import fee\nclass Fees(unittest.TestCase):\n def test_positive(self): self.assertGreater(fee(),0)\n')
    (source/'rules.md').write_text('TOP_NOT_IN_CONTEXT\n'+''.join('Archivnotiz %04d\n'%i for i in range(500))+'fee_rule: Der gültige Gebührenwert ist 7.\n')
    (source/'reference.py').write_text('raise RuntimeError("READ_CONTEXT_MUST_NOT_EXECUTE")\n')
    (source/'hidden.md').write_text('private');(source/'.local-agent-ignore').write_text('hidden.md\n')
    store=Store(root/'data');w=Workspaces(store.root);project=w.create(w.inspect(str(source))['ticket'],True)
    backend=root/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
    engine=TaskEngine(store,backend,w);engine.coding.runner=PythonTests(Path(__file__).resolve().parents[2])
    yield store,w,project,source,backend,engine
    store.close()


def draft(setup,**kwargs):
    store,w,p,source,backend,engine=setup
    return engine.create(**dict(dict(title='Gebühr',steps=['Setze fee anhand fee_rule.'],workspace_id=p['id'],coding=True,write_paths=['fee.py'],test_paths=['test_fee.py'],context_paths=['rules.md']),**kwargs))


async def finish(engine,created):
    run_id=created['run']['id'];engine.approve(run_id,created['run']['plan_hash']);engine.start()
    for _ in range(1000):
        await asyncio.sleep(.01);value=engine.get(run_id)
        if value['run']['state'] in {'completed','failed','budget_exceeded','cancelled'}:return value
    raise AssertionError('context run did not finish')


def test_explicit_read_scope_hash_and_separate_legacy_budgets(setup):
    store,w,p,source,backend,engine=setup
    value=draft(setup);grant=value['plan']['coding']
    assert grant['profile']==context.PROFILE and value['run']['tool_budget']==24
    assert value['plan']['paths']==['fee.py','test_fee.py']
    assert grant['context_files']==[dict(path='rules.md',sha256=hashlib.sha256((source/'rules.md').read_bytes()).hexdigest(),bytes=(source/'rules.md').stat().st_size)]
    old=draft(setup,context_paths=[])
    assert old['plan']['coding']['profile']=='python-unittest-v1' and old['run']['tool_budget']==20
    assert value['plan']['capabilities']==old['plan']['capabilities']
    assert not store.all('approval') and not store.all('tool_call')


@pytest.mark.parametrize('paths',[
    ['hidden.md'],['.local-agent-ignore'],['.env'],['../outside.md'],['/etc/passwd'],
    ['fee.py'],['test_fee.py'],['rules.md','rules.md'],['RULES.md','rules.md'],['missing.md'],{},True,
    ['rules.md']*9,
])
def test_forbidden_ambiguous_or_nonexplicit_context_cannot_create_run(setup,paths):
    with pytest.raises(StoreError):draft(setup,context_paths=paths)
    assert not setup[0].all('run') and not setup[0].all('plan')


def test_symlinks_binary_size_and_changed_rules_fail_closed(setup):
    store,w,p,source,backend,engine=setup;file=Path(p['path'])/'rules.md'
    file.unlink();file.symlink_to(source/'rules.md')
    with pytest.raises(StoreError):draft(setup)
    file.unlink();file.write_bytes(b'bad\x00binary')
    with pytest.raises(StoreError):draft(setup)
    file.write_bytes(b'a'*(context.MAX_FILE_BYTES+1))
    with pytest.raises(StoreError):draft(setup)
    file.write_text((source/'rules.md').read_text())
    (Path(p['path'])/'.local-agent-ignore').write_text('')
    with pytest.raises(StoreError):draft(setup)


def test_limits_and_small_or_unmatched_excerpts_are_honest(setup):
    store,w,p,source,backend,engine=setup;value=draft(setup);plan=value['plan']
    selection=engine.coding.context_lookup(plan,plan['coding']['initial'])
    used=selection['files'][0]
    assert used['start_line']>490 and 'Gebührenwert ist 7' in used['excerpt']
    assert 'TOP_NOT_IN_CONTEXT' not in selection['addition'] and len(selection['addition'].encode())<=600
    record=plan['coding']['context_files']
    empty=context.lookup(w,p['id'],record,'Unauffindbarer Suchbegriff',0)
    assert empty['used_bytes']==0 and all(not f['excerpt'] for f in empty['files'])
    with patch('local_agent.coding_context.MAX_TOTAL_BYTES',10),pytest.raises(StoreError):draft(setup)
    with patch('local_agent.coding_context.MAX_LINES',10),pytest.raises(StoreError):draft(setup)


def test_changed_context_cannot_be_approved_or_silently_refreshed(setup):
    store,w,p,source,backend,engine=setup;value=draft(setup)
    (Path(p['path'])/'rules.md').write_text('fee_rule: anderer Wert')
    before=store.events(0)
    with pytest.raises(StoreError):engine.approve(value['run']['id'],value['run']['plan_hash'])
    assert not store.all('approval') and store.events(0)==before
    assert engine.get(value['run']['id'])['run']['state']=='awaiting_approval'


def test_relevant_late_lines_reach_model_but_context_is_not_executed(setup):
    async def scenario():
        store,w,p,source,backend,engine=setup;calls=[]
        async def inference(messages,delta):
            calls.append(messages);body=messages[-1]['content']
            assert 'Gebührenwert ist 7' in body and 'TOP_NOT_IN_CONTEXT' not in body
            assert sum(len(m['content'].encode()) for m in messages)<=2400
            await delta(json.dumps(dict(summary='Regel übernommen',edits=[dict(path='fee.py',old='return 0',new='return 7')])));return dict(done_reason='stop')
        engine.inference=inference
        value=draft(setup,context_paths=['rules.md','reference.py']);result=await finish(engine,value)
        assert result['run']['state']=='completed',result['run'].get('error')
        assert result['run']['tests']=='passed' and len(calls)==1
        step=result['run']['steps'][0];assert step['context_lookups'][0]['considered_files']==2
        assert any(r.get('kind')=='coding_context' for r in engine.coding.artifacts(result['run']['id']))
        hashes=step['test_reports'][-1]['file_hashes']
        assert set(hashes)=={'fee.py','test_fee.py'} and 'reference.py' not in hashes
        assert (source/'fee.py').read_text()=='def fee(): return 0\n'
        assert (Path(p['path'])/'fee.py').read_text()=='def fee(): return 7\n'
        # Updating a read-only reference after completion does not block review
        # or grant it original-file write permission.
        (Path(p['path'])/'rules.md').write_text('Changed after completion')
        assert [r['path'] for r in engine.coding.review(result['run']['id'])['items']]==['fee.py']
        await engine.close()
    asyncio.run(scenario())


class Runner:
    def __init__(self):self.calls=0
    async def run(self,view,names,external,probe=False):
        if probe:return dict(probe={'protected':True})
        assert not (view/'rules.md').exists() and not (view/'reference.py').exists()
        self.calls+=1
        status='passed' if self.calls>=3 else 'failed'
        return dict(status=status,tests_run=1,failures=0 if status=='passed' else 1,errors=0,skipped=0,exit_code=0 if status=='passed' else 1,
                    log='Ausgangsproblem' if self.calls==1 else 'specific_limit muss 7 sein')


def test_failed_test_changes_context_selection_without_new_rights(setup):
    async def scenario():
        store,w,p,source,backend,engine=setup
        (Path(p['path'])/'rules.md').write_text('fee_rule: zuerst 1\n'+'unrelated\n'*200+'specific_limit: endgültig 7\n')
        engine.coding.runner=Runner();calls=[]
        async def inference(messages,delta):
            calls.append(messages[-1]['content']);number=len(calls)
            if number==1:assert 'fee_rule: zuerst 1' in calls[-1] and 'endgültig 7' not in calls[-1]
            else:assert 'specific_limit: endgültig 7' in calls[-1]
            await delta(json.dumps(dict(summary='Korrektur',edits=[dict(path='fee.py',old='return '+('0' if number==1 else '1'),new='return '+('1' if number==1 else '7'))])));return {}
        engine.inference=inference;result=await finish(engine,draft(setup))
        assert result['run']['state']=='completed',result['run'].get('error')
        lookups=result['run']['steps'][0]['context_lookups'];assert [r['attempt'] for r in lookups]==[1,2]
        assert lookups[0]['files'][0]['start_line']==1 and lookups[1]['files'][0]['start_line']>190
        assert len(calls)==2 and all(len(c.encode())<2400 for c in calls)
        await engine.close()
    asyncio.run(scenario())


def test_model_cannot_patch_readonly_file_and_user_edit_blocks_pending_patch(setup):
    async def scenario():
        store,w,p,source,backend,engine=setup;engine.coding.runner=Runner()
        async def forbidden(messages,delta):
            await delta(json.dumps(dict(summary='Bad',edits=[dict(path='rules.md',old='fee_rule',new='edited')])));return {}
        engine.inference=forbidden;result=await finish(engine,draft(setup))
        assert result['run']['state']=='failed' and (Path(p['path'])/'fee.py').read_text().endswith('return 0\n')
        async def stale(messages,delta):
            (Path(p['path'])/'rules.md').write_text('User changed reference')
            await delta(json.dumps(dict(summary='Should not apply',edits=[dict(path='fee.py',old='return 0',new='return 7')])));return {}
        engine.inference=stale;result=await finish(engine,draft(setup))
        assert result['run']['state']=='failed' and 'verändert' in result['run']['error']
        assert (Path(p['path'])/'fee.py').read_text().endswith('return 0\n')
        await engine.close()
    asyncio.run(scenario())


def test_legacy_plan_cannot_gain_v3_budget_or_context_by_mutation(setup):
    store,w,p,source,backend,engine=setup;value=draft(setup,context_paths=[]);run=value['run']
    row=store.get('run',run['id']);row['tool_budget']=24;store.put('run',row)
    with pytest.raises(StoreError):engine.get(run['id'])
    with pytest.raises(StoreError):engine.create('No implicit context',['Analyze'],workspace_id=p['id'],context_paths=['rules.md'])


def test_explicit_new_file_remains_separate_from_readonly_context(setup):
    async def scenario():
        store,w,p,source,backend,engine=setup
        (Path(p['path'])/'test_fee.py').write_text('import unittest\nfrom extra.fee import fee\nclass Fees(unittest.TestCase):\n def test_positive(self): self.assertGreater(fee(),0)\n')
        async def inference(messages,delta):
            assert 'Gebührenwert ist 7' in messages[-1]['content']
            await delta(json.dumps(dict(summary='Neu',edits=[dict(path='extra/fee.py',old='',new='def fee(): return 7\n')])));return {}
        engine.inference=inference
        result=await finish(engine,draft(setup,write_paths=[],new_paths=['extra/fee.py']))
        assert result['run']['state']=='completed',result['run'].get('error')
        assert (Path(p['path'])/'extra/fee.py').is_file() and not (source/'extra').exists()
        assert set(result['run']['steps'][0]['test_reports'][-1]['file_hashes'])=={'extra/fee.py','test_fee.py'}
        await engine.close()
    asyncio.run(scenario())


def test_private_socket_context_preview_is_readonly_hash_bound_and_strict():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='coding-context-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir()
            (source/'fee.py').write_text('def fee(): return 0\n')
            (source/'test_fee.py').write_text('import unittest\nfrom fee import fee\nclass T(unittest.TestCase):\n def test_fee(self): self.assertGreater(fee(),0)\n')
            (source/'rules.md').write_text('fee_rule gilt: 7\n')
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            p=server.workspaces.create(server.workspaces.inspect(str(source))['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='context',method=method,params=params)));await writer.drain()
                return json.loads(await reader.readline())
            try:
                params=dict(title='Fee',steps=['Nutze fee_rule.'],workspace_id=p['id'],coding=True,write_paths=['fee.py'],test_paths=['test_fee.py'],context_paths=['rules.md'])
                value=await rpc('task_create',**params);assert value['ok'];created=value['result'];run_id=created['run']['id']
                before=server.store.events(0)
                preview=await rpc('task_context_preview',run_id=run_id);assert preview['ok']
                assert preview['result']['plan_hash']==created['run']['plan_hash']
                assert preview['result']['lookup']['files'][0]['start_line']==1
                assert 'addition' not in preview['result']['lookup']
                assert not server.store.all('approval') and server.store.events(0)==before
                assert not (await rpc('task_context_preview',run_id=run_id,paths=['/etc/passwd']))['ok']
                assert not (await rpc('task_context_execute',run_id=run_id))['ok']
                (Path(p['path'])/'rules.md').write_text('User update')
                assert not (await rpc('task_context_preview',run_id=run_id))['ok']
                assert not (await rpc('task_approve',run_id=run_id,expected_plan_hash=created['run']['plan_hash']))['ok']
                assert not server.store.all('approval')
                await rpc('task_cancel',run_id=run_id)
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
