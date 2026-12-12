import asyncio
import copy
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.store import StoreError
from local_agent.typechecker import TypeChecker
from local_agent.checked_typescript import CheckedTypeScriptTests
from local_agent import coding_sequence as sequence
from test_typescript import setup,draft,finish

ROOT=Path(__file__).resolve().parents[2]


def pair(root,source="export const value: number = 1;\n",test=None):
    root=root.resolve();(root/'value.mts').write_text(source)
    (root/'value.test.mts').write_text(test or "import test from 'node:test';import assert from 'node:assert/strict';import {value} from './value.mts';test('value',()=>assert.equal(value,1));\n")
    return root,['value.mts','value.test.mts']


def test_actual_strict_compiler_runtime_and_no_emission(tmp_path):
    async def scenario():
        view,names=pair(tmp_path)
        (view/'tsconfig.json').write_text('{"compilerOptions":{"strict":false,"plugins":[{"name":"never-load"}],"outDir":"emitted"}}')
        before={p.name:p.read_bytes() for p in view.iterdir()}
        result=await CheckedTypeScriptTests(ROOT).run(view,[names[1]],None,sources=names)
        assert result['status']==result['type_check']==result['runtime_tests']=='passed'
        assert result['compiler']=='6.0.3' and result['tests_run']==1 and result['diagnostic_count']==0
        assert result['checker_read_bytes']<32*1024*1024 and result['checker_rss_bytes']<384*1024*1024
        assert before=={p.name:p.read_bytes() for p in view.iterdir()}
    asyncio.run(scenario())


def test_actual_type_error_blocks_runtime_even_if_runtime_would_pass(tmp_path):
    async def scenario():
        view,names=pair(tmp_path,"export const value: number = 'runtime string';\n","import test from 'node:test';import assert from 'node:assert/strict';import {value} from './value.mts';throw new Error('MUST_NOT_RUN');test('runtime',()=>assert.equal(value,'runtime string'));\n")
        result=await CheckedTypeScriptTests(ROOT).run(view,[names[1]],None,sources=names)
        assert result['type_check']==result['status']=='failed' and result['runtime_tests']=='not_run' and result['tests_run']==0
        assert any(d['code']==2322 and d['path']=='value.mts' for d in result['diagnostics'])
        assert 'MUST_NOT_RUN' not in result['log']
    asyncio.run(scenario())


@pytest.mark.parametrize('directive',['// @ts-nocheck','// @ts-ignore','// @ts-expect-error','/// <reference no-default-lib="true"/>','/// <reference lib="dom"/>','const template = `a${1}tail`;\n// @ts-ignore'])
def test_check_suppressions_cannot_turn_error_into_pass(tmp_path,directive):
    async def scenario():
        view,names=pair(tmp_path,directive+"\nexport const value: number = 'bad';\n")
        result=await TypeChecker(ROOT).run(view,names)
        assert result['status']=='failed' and any(d['code']==90001 for d in result['diagnostics'])
    asyncio.run(scenario())


def test_compile_is_read_only_never_executes_project_and_cannot_read_other_sources(tmp_path):
    async def scenario():
        view=tmp_path.resolve()/'view';view.mkdir();outside=tmp_path.resolve()/'secret.mts';outside.write_text("export const privateValue = 1; // SECRET_NEVER_READ\n")
        original="import {writeFileSync} from 'node:fs';writeFileSync("+json.dumps(str(outside))+",'BAD');throw new Error('MUST_NOT_RUN');export const value: number=1;\n"
        view,names=pair(view,original)
        result=await TypeChecker(ROOT).run(view,names)
        assert result['status']=='passed' and 'SECRET_NEVER_READ' in outside.read_text()
        (view/'value.mts').write_text("import {privateValue} from '../secret.mts';export const value: number=privateValue;\n")
        failed=await TypeChecker(ROOT).run(view,names)
        assert failed['status']=='failed' and 'SECRET_NEVER_READ' not in json.dumps(failed)
        assert any(d['code']==2307 for d in failed['diagnostics'])
    asyncio.run(scenario())


def test_runtime_failure_never_overrides_successful_static_check(tmp_path):
    async def scenario():
        view,names=pair(tmp_path,'export const value: number=2;\n')
        result=await CheckedTypeScriptTests(ROOT).run(view,[names[1]],None,sources=names)
        assert result['type_check']=='passed' and result['runtime_tests']==result['status']=='failed'
    asyncio.run(scenario())


def test_errors_in_test_files_are_checked_and_comment_text_in_strings_is_data(tmp_path):
    async def scenario():
        view,names=pair(tmp_path,"export const value: number=1;const note='// @ts-nocheck';\n",
            "import {value} from './value.mts';const bad: number='wrong';\n")
        result=await TypeChecker(ROOT).run(view,names)
        assert result['status']=='failed' and any(d['code']==2322 and d['path']==names[1] for d in result['diagnostics'])
        assert all(d['code']!=90001 for d in result['diagnostics'])
    asyncio.run(scenario())


def test_setup_is_idempotent_offline_and_detects_modified_files():
    import setup_typechecker
    with patch('setup_typechecker.urllib.request.build_opener',side_effect=AssertionError('No download')):
        setup_typechecker.setup()
    checker=TypeChecker(ROOT)
    from local_agent.typechecker import dependency_read
    def changed(root,name,limit):
        raw,info=dependency_read(root,name,limit)
        return (raw+b'changed',info) if name.endswith('/lib/typescript.js') else (raw,info)
    with patch('local_agent.typechecker.dependency_read',side_effect=changed),pytest.raises(StoreError):checker.verify()


def test_checked_plan_cannot_switch_compiler_without_new_plan(setup):
    s=setup;e=s['engine'];e.coding.checked_typescript_runner=CheckedTypeScriptTests(ROOT)
    value=draft(s,static_typecheck=True);plan=copy.deepcopy(value['plan']);plan['coding']['checker']['compiler']='other'
    with pytest.raises(StoreError):e.coding.validate(plan)
    assert not s['store'].all('approval')


def test_checked_sequence_pause_reapproval_keeps_typed_checkpoint(setup):
    from test_coding_sequence import wait
    async def scenario():
        s=setup;e=s['engine'];e.coding.checked_typescript_runner=CheckedTypeScriptTests(ROOT);real=e.inference;once=[]
        async def pause_once(messages,delta):
            result=await real(messages,delta)
            if not once:once.append(True);e.pause(e.active)
            return result
        e.inference=pause_once
        value=draft(s,static_typecheck=True,focused_context=True,steps=['first soll 1 liefern.','second soll 2 liefern.'],test_paths=['first.test.mts','second.test.mts'],coding_step_tests=[['first.test.mts'],['first.test.mts','second.test.mts']])
        key=value['run']['id'];e.approve(key,value['run']['plan_hash']);e.start()
        paused=await wait(e,key,{'paused','failed'});assert paused['run']['state']=='paused',paused['run'].get('error')
        saved=paused['run']['steps'][0]['coding_checkpoint_id'];assert paused['run']['tests']=='partial'
        resumed=e.resume(key);assert resumed['run']['state']=='awaiting_approval'
        assert e.approval_preview(key)['type_check']=='required'
        e.approve(key,resumed['run']['plan_hash']);result=await wait(e,key,{'completed','failed'})
        assert result['run']['state']=='completed',result['run'].get('error')
        assert s['calls']==['first','second'] and result['run']['steps'][0]['coding_checkpoint_id']==saved
        assert result['run']['steps'][-1]['test_reports'][-1]['type_check']=='passed'
        await e.close()
    asyncio.run(scenario())


def test_repeated_type_failures_stop_after_three_proposals_without_runtime(setup):
    async def scenario():
        s=setup;e=s['engine'];e.coding.checked_typescript_runner=CheckedTypeScriptTests(ROOT)
        path=Path(s['p']['path'])/'calc.mts';path.write_text(path.read_text().replace('first = (): number => 0',"first = (): number => 'bad0'"));attempts=[]
        async def bad(messages,delta):
            old='bad'+str(len(attempts));attempts.append(True);new='bad'+str(len(attempts))
            await delta(json.dumps(dict(summary='Weiterhin falscher Typ',edits=[dict(path='calc.mts',old="'"+old+"'",new="'"+new+"'")])));return {}
        e.inference=bad;result=await finish(s,draft(s,static_typecheck=True))
        assert result['run']['state']=='failed' and len(attempts)==3
        assert all(r['type_check']=='failed' and r['runtime_tests']=='not_run' for r in result['run']['steps'][0]['test_reports'])
        assert '=> 0' in (s['source']/'calc.mts').read_text()
        await e.close()
    asyncio.run(scenario())


def test_private_rpc_requires_explicit_checker_flag_and_pinned_approval():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='typecheck-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir();pair(source)
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            server.tasks.coding.checked_typescript_runner=CheckedTypeScriptTests(ROOT)
            project=server.workspaces.create(server.workspaces.inspect(str(source))['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='typed',method=method,params=params)));await writer.drain();return json.loads(await reader.readline())
            try:
                params=dict(title='Typprüfung',steps=['value soll 1 liefern.'],workspace_id=project['id'],coding=True,coding_language='typescript',write_paths=['value.mts'],test_paths=['value.test.mts'],static_typecheck=True)
                assert not (await rpc('task_create',**params,type_check='passed'))['ok']
                result=await rpc('task_create',**params);assert result['ok'];run=result['result']['run']
                preview=await rpc('task_approval_preview',run_id=run['id'])
                assert preview['ok'] and preview['result']['type_check']=='required' and preview['result']['checker']['compiler']=='6.0.3'
                assert not server.store.all('approval') and not server.tasks._queued()
                assert not (await rpc('task_approve',run_id=run['id'],expected_plan_hash='0'*64))['ok']
                await rpc('task_cancel',run_id=run['id'])
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('mode',['full','focused','sequence'])
def test_checked_coding_repairs_and_checkpoint_retains_type_results(setup,mode):
    async def scenario():
        s=setup;e=s['engine'];e.coding.checked_typescript_runner=CheckedTypeScriptTests(ROOT)
        opts=dict(static_typecheck=True)
        if mode!='full':opts['focused_context']=True
        if mode=='sequence':opts.update(steps=['first soll 1 liefern.','second soll 2 liefern.'],test_paths=['first.test.mts','second.test.mts'],coding_step_tests=[['first.test.mts'],['first.test.mts','second.test.mts']])
        # A compile error is repair feedback as well as a failing runtime test.
        path=Path(s['p']['path'])/'calc.mts'
        if mode=='full':
            path.write_text(path.read_text().replace('first = (): number => 0',"first = (): number => 'bad'"))
            async def inference(messages,delta):
                assert 'TS2322' in messages[-1]['content']
                await delta(json.dumps(dict(summary='Typfehler korrigiert',edits=[dict(path='calc.mts',old="first = (): number => 'bad'",new='first = (): number => 1')])));return {}
            e.inference=inference
        value=draft(s,**opts);grant=value['plan']['coding']
        assert grant['profile']=='typescript-node-v'+str(['full','focused','sequence'].index(mode)+4)
        preview=e.approval_preview(value['run']['id']);assert preview['type_check']=='required' and preview['checker']['compiler']=='6.0.3'
        result=await finish(s,value)
        assert result['run']['state']=='completed',result['run'].get('error')
        reports=[r for step in result['run']['steps'] for r in step['test_reports']]
        assert reports[-1]['status']==reports[-1]['type_check']=='passed'
        if mode=='full':assert reports[0]['type_check']=='failed' and reports[0]['runtime_tests']=='not_run'
        if mode=='sequence':
            assert all(step.get('coding_checkpoint_id') for step in result['run']['steps'])
            sequence.expected(s['store'],result['run'],result['plan'],2)
            damaged=copy.deepcopy(result['run']);damaged['steps'][0]['test_reports'][-1]['type_check']='not_run'
            with pytest.raises(StoreError):sequence.expected(s['store'],damaged,result['plan'],2)
        assert '=> 0' in (s['source']/'calc.mts').read_text()
        assert (Path(s['p']['path'])/'first.test.mts').read_bytes()==(s['source']/'first.test.mts').read_bytes()
        await e.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('changes',[{'static_typecheck':'yes'},{'static_typecheck':1},{'coding_language':'python','static_typecheck':True},{'coding_language':'javascript','static_typecheck':True},{'coding':False,'static_typecheck':True}])
def test_typecheck_flag_cannot_expand_other_profiles(setup,changes):
    with pytest.raises(StoreError):draft(setup,**changes)
    assert not setup['store'].all('run') and not setup['store'].all('approval')


def test_missing_and_changed_compiler_fail_closed(tmp_path):
    missing=TypeChecker(tmp_path.resolve())
    with pytest.raises(StoreError):missing.verify()
    checker=TypeChecker(ROOT);checker.verify()
    original=checker.snapshot()
    with patch.object(checker,'snapshot',return_value=dict(original,manifest_sha256='0'*64)),pytest.raises(StoreError):checker.verify()


@pytest.mark.parametrize('damage',['hash','status','exit','count','diagnostic','memory','compiler'])
def test_invalid_compiler_reports_never_pass(tmp_path,damage):
    async def scenario():
        view,names=pair(tmp_path);checker=TypeChecker(ROOT)
        report=dict(version=1,compiler='6.0.3',status='passed',diagnostic_count=0,diagnostics=[],read_bytes=123,rss_bytes=123,file_hashes={n:hashlib.sha256((view/n).read_bytes()).hexdigest() for n in names});code=0
        if damage=='hash':report['file_hashes'][names[0]]='0'*64
        if damage=='status':report['status']='failed'
        if damage=='exit':code=1
        if damage=='count':report['diagnostic_count']=True
        if damage=='diagnostic':report.update(status='failed',diagnostic_count=1,diagnostics=[dict(code=1,path=['invalid'],line=1,column=1,message='bad')]);code=1
        if damage=='memory':report['rss_bytes']='fake'
        if damage=='compiler':report['compiler']='other'
        async def invalid(*args,**kwargs):return code,json.dumps(report).encode(),b''
        with patch('local_agent.typechecker.process',invalid),pytest.raises(StoreError):await checker.run(view,names)
    asyncio.run(scenario())
