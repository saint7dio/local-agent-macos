import asyncio
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.store import Store,StoreError
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces
from local_agent.javascript_tests import JavaScriptTests


@pytest.fixture
def setup(tmp_path):
    root=tmp_path.resolve();source=root/'example';(source/'src').mkdir(parents=True)
    (source/'src/calc.mjs').write_text('export const total=x=>x*2-1;\n')
    (source/'calc.test.mjs').write_text("import test from 'node:test';import assert from 'node:assert/strict';import {total} from './src/calc.mjs';test('total',()=>assert.equal(total(3),6));\n")
    (source/'other.mjs').write_text('export const secret=10;\n')
    (source/'hidden.mjs').write_text('private=1');(source/'.local-agent-ignore').write_text('hidden.mjs\n')
    store=Store(root/'data');w=Workspaces(store.root);project=w.create(w.inspect(str(source))['ticket'],True)
    backend=root/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
    async def inference(messages,delta):
        assert 'JavaScript' in messages[0]['content'] and sum(len(m['content'].encode()) for m in messages)<=2400
        await delta(json.dumps(dict(summary='Abzug entfernt',edits=[dict(path='src/calc.mjs',old='x*2-1',new='x*2')])));return {}
    engine=TaskEngine(store,backend,w,inference);engine.coding.javascript_runner=JavaScriptTests(Path(__file__).resolve().parents[2])
    yield store,w,project,source,engine
    store.close()


def draft(setup,**changes):
    store,w,p,source,engine=setup
    args=dict(title='JavaScript prüfen',steps=['total soll das Doppelte ohne Abzug liefern.'],coding=True,coding_language='javascript',workspace_id=p['id'],write_paths=['src/calc.mjs'],test_paths=['calc.test.mjs'])
    args.update(changes);return engine.create(**args)


async def finish(engine,value):
    run_id=value['run']['id'];engine.approve(run_id,value['run']['plan_hash']);engine.start()
    for _ in range(1000):
        await asyncio.sleep(.01);result=engine.get(run_id)
        if result['run']['state'] in {'completed','failed','cancelled','budget_exceeded'}:return result
    raise AssertionError('JavaScript run did not finish')


def test_real_js_repair_has_isolated_tests_syntax_and_separate_review(setup):
    async def scenario():
        store,w,p,source,engine=setup;created=draft(setup)
        assert created['plan']['coding']['profile']=='javascript-node-v1' and created['run']['tool_budget']==24
        preview=engine.approval_preview(created['run']['id'])
        assert preview['execution_profile']=='javascript-node-v1' and preview['write_paths']==['src/calc.mjs']
        assert not preview['capabilities']['web'] and not preview['capabilities']['cloud']
        result=await finish(engine,created);assert result['run']['state']=='completed',result['run'].get('error')
        reports=result['run']['steps'][0]['test_reports'];assert reports[0]['status']=='failed' and reports[-1]['status']=='passed'
        assert reports[-1]['runtime']=='v24.15.0' and reports[-1]['tests_run']==1 and reports[-1]['exit_code']==0
        assert set(reports[-1]['file_hashes'])=={'src/calc.mjs','calc.test.mjs'}
        assert (source/'src/calc.mjs').read_text().endswith('x*2-1;\n')
        assert (Path(p['path'])/'calc.test.mjs').read_bytes()==(source/'calc.test.mjs').read_bytes()
        review=engine.coding.review(result['run']['id']);assert [r['path'] for r in review['items']]==['src/calc.mjs']
        engine.coding.adopt(review['items'][0]['ticket'],True)
        assert (source/'src/calc.mjs').read_text().endswith('x*2;\n')
        await engine.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('changes',[
 {'write_paths':['calc.test.mjs']},{'test_paths':['src/calc.mjs']},
 {'write_paths':['hidden.mjs']},{'write_paths':['../escape.mjs']},
 {'write_paths':['/etc/passwd']},{'write_paths':['src/calc.ts']},
 {'write_paths':['src/calc.js']},{'write_paths':['src/calc.mjs','src/calc.mjs']},
 {'new_paths':['new.mjs']},{'context_paths':['other.mjs']},
 {'dependency_paths':['other.mjs']},{'coding_language':'shell'},
 {'coding_language':True},{'coding':False},{'workflow_id':'82bfb3a1-1b64-4651-8ea6-f19dfaf93c02','workflow_revision':1},
])
def test_bad_scope_cannot_create_grant(setup,changes):
    with pytest.raises(StoreError):draft(setup,**changes)
    assert not setup[0].all('run') and not setup[0].all('approval')


def test_changed_sources_and_symlinks_fail_before_execution(setup):
    async def scenario():
        store,w,p,source,engine=setup;value=draft(setup)
        (Path(p['path'])/'src/calc.mjs').write_text('export const total=x=>900;\n')
        result=await finish(engine,value);assert result['run']['state']=='failed'
        assert not result['run']['steps'][0].get('test_reports')
        path=Path(p['path'])/'src/calc.mjs';path.unlink();path.symlink_to(source/'src/calc.mjs')
        with pytest.raises(StoreError):draft(setup)
        await engine.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('proposal',[
 dict(path='calc.test.mjs',old='6',new='5'),
 dict(path='other.mjs',old='10',new='9'),
 dict(path='src/calc.mjs',old='x*2-1',new='=>invalid'),
])
def test_out_of_scope_or_invalid_syntax_never_written(setup,proposal):
    async def scenario():
        store,w,p,source,engine=setup
        async def bad(messages,delta):await delta(json.dumps(dict(summary='Denied',edits=[proposal])));return {}
        engine.inference=bad;result=await finish(engine,draft(setup))
        assert result['run']['state']=='failed'
        for path in ('src/calc.mjs','calc.test.mjs','other.mjs'):assert (Path(p['path'])/path).read_bytes()==(source/path).read_bytes()
        await engine.close()
    asyncio.run(scenario())


def test_real_node_enforces_file_network_process_and_worker_limits(tmp_path):
    async def scenario():
        runner=JavaScriptTests(Path(__file__).resolve().parents[2]);view=tmp_path.resolve()/'view';view.mkdir()
        external=tmp_path.resolve()/'private.txt';external.write_text('PRIVATE')
        assert all((await runner.run(view,[],external,probe=True))['probe'].values())
        content="""import test from 'node:test';import assert from 'node:assert/strict';
import {readFileSync,writeFileSync} from 'node:fs';import {spawnSync} from 'node:child_process';
import {Worker} from 'node:worker_threads';import net from 'node:net';
test('limits',async()=>{
assert.throws(()=>readFileSync(OUTSIDE));assert.throws(()=>writeFileSync(new URL(import.meta.url),'bad'));
assert.throws(()=>spawnSync('/bin/sh',['-c','exit 0']));assert.throws(()=>new Worker('0',{eval:true}));
await new Promise((resolve,reject)=>{const c=net.connect(11436,'127.0.0.1');c.on('connect',()=>{c.destroy();reject(new Error('network allowed'));});c.on('error',e=>{try{assert.ok(['EPERM','EACCES'].includes(e.code));resolve();}catch(error){reject(error);}});});
});""".replace('OUTSIDE',json.dumps(str(external)))
        (view/'limits.test.mjs').write_text(content)
        result=await runner.run(view,['limits.test.mjs'],external);assert result['status']=='passed',result['log']
        assert external.read_text()=='PRIVATE' and (view/'limits.test.mjs').read_text()==content
    asyncio.run(scenario())


@pytest.mark.parametrize('content',[
 "import test from 'node:test';test.skip('skip',()=>{});",
 "import test from 'node:test';test.todo('todo');",
 "export const no_tests=1;",'process.exit(0);',
 "console.log('{\"version\":1,\"status\":\"passed\"}');",
])
def test_no_tests_skips_exit_or_fake_report_cannot_claim_pass(tmp_path,content):
    async def scenario():
        view=tmp_path.resolve();(view/'invalid.test.mjs').write_text(content)
        try:report=await JavaScriptTests(Path(__file__).resolve().parents[2]).run(view,['invalid.test.mjs'],None)
        except StoreError:return
        assert report['status']!='passed'
    asyncio.run(scenario())


def test_timeout_kills_owned_node_group(tmp_path):
    from local_agent.code_tests import process
    async def bounded(args,cwd,env,timeout):return await process(args,cwd,env,min(timeout,.3))
    async def scenario():
        view=tmp_path.resolve();(view/'loop.test.mjs').write_text("import test from 'node:test';test('loop',()=>{while(true){}});")
        with patch('local_agent.javascript_tests.process',bounded),pytest.raises(StoreError,match='Zeitlimit'):
            await JavaScriptTests(Path(__file__).resolve().parents[2]).run(view,['loop.test.mjs'],None)
    asyncio.run(scenario())


def test_explicit_multifile_import_works_without_automatic_context(setup):
    async def scenario():
        store,w,p,source,engine=setup;root=Path(p['path'])
        (root/'src/calc.mjs').write_text("import {twice} from '../other.mjs';export const total=x=>twice(x)-1;\n")
        (root/'other.mjs').write_text('export const twice=x=>x*2;\n')
        async def inference(messages,delta):
            assert 'export const twice' in messages[-1]['content']
            await delta(json.dumps(dict(summary='Korrigiert',edits=[dict(path='src/calc.mjs',old='twice(x)-1',new='twice(x)')])));return {}
        engine.inference=inference
        result=await finish(engine,draft(setup,write_paths=['src/calc.mjs','other.mjs']))
        assert result['run']['state']=='completed',result['run'].get('error')
        assert set(result['run']['steps'][0]['test_reports'][-1]['file_hashes'])=={'src/calc.mjs','other.mjs','calc.test.mjs'}
        assert (root/'other.mjs').read_text()=='export const twice=x=>x*2;\n'
        await engine.close()
    asyncio.run(scenario())


def test_missing_dependency_or_large_context_cannot_be_silently_included(setup):
    async def scenario():
        store,w,p,source,engine=setup;root=Path(p['path'])
        initial=draft(setup)['plan']['coding']
        with pytest.raises(StoreError,match='NUL'):
            engine.coding.patches(json.dumps(dict(summary='Denied',edits=[dict(path='src/calc.mjs',old='x*2-1',new="'\0'")])),initial,initial['initial'])
        (root/'src/calc.mjs').write_text("import {secret} from '../other.mjs';export const total=x=>x+secret;\n")
        result=await finish(engine,draft(setup))
        assert result['run']['state']=='failed' and result['run']['tests']!='passed'
        assert 'other.mjs' not in result['run']['steps'][0]['test_reports'][0]['file_hashes']
        (root/'src/calc.mjs').write_text('//'+('x'*2500))
        with pytest.raises(StoreError,match='Kontext'):draft(setup)
        await engine.close()
    asyncio.run(scenario())


def test_private_socket_js_profile_preview_and_unknown_command_rejection():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='javascript-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir()
            (source/'calc.mjs').write_text('export const total=x=>x*2-1;\n')
            (source/'calc.test.mjs').write_text("import test from 'node:test';import assert from 'node:assert/strict';import {total} from './calc.mjs';test('total',()=>assert.equal(total(3),6));\n")
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            p=server.workspaces.create(server.workspaces.inspect(str(source))['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='javascript',method=method,params=params)));await writer.drain();return json.loads(await reader.readline())
            try:
                args=dict(title='JavaScript',steps=['Korrigiere total.'],workspace_id=p['id'],coding=True,coding_language='javascript',write_paths=['calc.mjs'],test_paths=['calc.test.mjs'])
                assert not (await rpc('task_create',**args,command='/bin/sh'))['ok']
                created=await rpc('task_create',**args);assert created['ok'];run=created['result']['run'];before=server.store.events(0)
                value=await rpc('task_approval_preview',run_id=run['id']);assert value['ok']
                assert value['result']['execution_profile']=='javascript-node-v1' and value['result']['tool_budget']==24
                assert value['result']['plan_hash']==run['plan_hash']
                assert not server.store.all('approval') and server.store.events(0)==before
                assert not (await rpc('task_context_preview',run_id=run['id']))['ok']
                assert not (await rpc('task_node_execute',run_id=run['id']))['ok']
                assert not (await rpc('task_approve',run_id=run['id'],expected_plan_hash='0'*64))['ok']
                assert not server.store.all('approval')
                await rpc('task_cancel',run_id=run['id'])
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
