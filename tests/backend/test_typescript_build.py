import asyncio
import copy
import hashlib
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.store import StoreError,serialize
from local_agent.typescript_build import BuildCompiler,TypeScriptBuildTests,BUILD
from local_agent.checked_typescript import CheckedTypeScriptTests
from local_agent import coding_sequence as sequence
from test_typescript import setup,draft,finish

ROOT=Path(__file__).resolve().parents[2]


@pytest.fixture
def build_setup(setup):
    setup['engine'].coding.checked_typescript_runner=CheckedTypeScriptTests(ROOT)
    setup['engine'].coding.build_typescript_runner=TypeScriptBuildTests(ROOT)
    return setup


def files(view,number='1'):
    view=view.resolve();(view/'lib').mkdir()
    (view/'lib/value.mts').write_text('export const value: number='+number+';\n')
    (view/'value.test.mts').write_text("import test from 'node:test';import assert from 'node:assert/strict';import {value} from './lib/value.mts';test('value',()=>{assert.equal(value,1);assert.ok(import.meta.url.endsWith('.mjs'));});\n")
    return view,['lib/value.mts','value.test.mts']


def test_real_build_rewrites_imports_and_tests_only_emitted_javascript(tmp_path):
    async def scenario():
        view,names=files(tmp_path)
        (view/'tsconfig.json').write_text('{"compilerOptions":{"noEmit":true,"outDir":"UNAPPROVED"}}')
        (view/'package.json').write_text('{"scripts":{"build":"never execute"}}')
        before={str(p.relative_to(view)):p.read_bytes() for p in view.rglob('*') if p.is_file()}
        result=await TypeScriptBuildTests(ROOT).run(view,[names[1]],None,sources=names)
        assert result['status']==result['type_check']==result['build_status']==result['runtime_tests']=='passed'
        assert result['tests_run']==1 and result['build_profile']==BUILD
        outputs={r['path']:r for r in result['_build_outputs']}
        assert set(outputs)=={'lib/value.mjs','value.test.mjs'} and './lib/value.mjs' in outputs['value.test.mjs']['code']
        assert ': number' not in outputs['lib/value.mjs']['code']
        assert all(hashlib.sha256(r['code'].encode()).hexdigest()==r['sha256'] for r in outputs.values())
        assert before=={str(p.relative_to(view)):p.read_bytes() for p in view.rglob('*') if p.is_file()}
        assert not (view/'.compiled').exists() and not (view/'UNAPPROVED').exists()
    asyncio.run(scenario())


@pytest.mark.parametrize('number,expected',[("'wrong'",'type'),('2','runtime')])
def test_type_build_and_runtime_states_remain_separate(tmp_path,number,expected):
    async def scenario():
        view,names=files(tmp_path,number)
        result=await TypeScriptBuildTests(ROOT).run(view,[names[1]],None,sources=names)
        assert result['status']=='failed'
        if expected=='type':
            assert result['type_check']==result['build_status']=='failed' and result['runtime_tests']=='not_run' and result['tests_run']==0
            assert '_build_outputs' not in result and any(d['code']==2322 for d in result['diagnostics'])
        else:
            assert result['type_check']==result['build_status']=='passed' and result['runtime_tests']=='failed' and result['_build_outputs']
    asyncio.run(scenario())


def test_compiler_itself_never_executes_or_writes_project_code(tmp_path):
    async def scenario():
        outside=tmp_path.resolve()/'private.txt';outside.write_text('PRIVATE')
        view=tmp_path.resolve()/'view';view.mkdir();view,names=files(view)
        (view/names[0]).write_text("import {writeFileSync} from 'node:fs';writeFileSync("+json.dumps(str(outside))+",'BAD');throw new Error('MUST_NOT_RUN');export const value: number=1;\n")
        result=await BuildCompiler(ROOT).run(view,names)
        assert result['status']=='passed' and outside.read_text()=='PRIVATE' and not (view/'.compiled').exists()
        (view/names[0]).write_text("// @ts-nocheck\nexport const value: number='bad';\n")
        failed=await BuildCompiler(ROOT).run(view,names)
        assert failed['status']=='failed' and failed['emitted_files']==[]
    asyncio.run(scenario())


def test_actual_compiled_tests_keep_jit_file_network_and_process_limits(tmp_path):
    async def scenario():
        outside=tmp_path.resolve()/'private.txt';outside.write_text('PRIVATE')
        view=tmp_path.resolve()/'view';view.mkdir()
        text="""import test from 'node:test';import assert from 'node:assert/strict';
import {readFileSync,writeFileSync} from 'node:fs';import {spawnSync} from 'node:child_process';import {Worker} from 'node:worker_threads';import net from 'node:net';
test('limits',async()=>{assert.equal(Reflect.get(globalThis,'WebAssembly'),undefined);assert.throws(()=>readFileSync(OUTSIDE));
assert.throws(()=>writeFileSync(new URL(import.meta.url),'bad'));assert.throws(()=>spawnSync('/bin/sh',['-c','exit 0']));assert.throws(()=>new Worker('0',{eval:true}));
await new Promise<void>((resolve,reject)=>{const c=net.connect(11436,'127.0.0.1');c.on('connect',()=>{c.destroy();reject(new Error('network allowed'));});c.on('error',e=>{try{assert.ok(['EPERM','EACCES'].includes((e as NodeJS.ErrnoException).code!));resolve();}catch(error){reject(error);}});});});
""".replace('OUTSIDE',json.dumps(str(outside)))
        (view/'limits.test.mts').write_text(text)
        runner=TypeScriptBuildTests(ROOT)
        assert all((await runner.run(view,[],outside,probe=True))['probe'].values())
        result=await runner.run(view,['limits.test.mts'],outside,sources=['limits.test.mts'])
        assert result['status']=='passed',result['log']
        assert outside.read_text()=='PRIVATE'
    asyncio.run(scenario())


@pytest.mark.parametrize('mode',['full','focused','sequence'])
def test_real_coding_builds_artifacts_and_scopes_history(build_setup,mode):
    async def scenario():
        s=build_setup;e=s['engine'];options=dict(static_typecheck=True,build_check=True)
        if mode!='full':options['focused_context']=True
        if mode=='sequence':options.update(steps=['first soll 1 liefern.','second soll 2 liefern.'],test_paths=['first.test.mts','second.test.mts'],coding_step_tests=[['first.test.mts'],['first.test.mts','second.test.mts']])
        value=draft(s,**options);grant=value['plan']['coding']
        assert grant['profile']=='typescript-node-v'+str(['full','focused','sequence'].index(mode)+7)
        assert e.approval_preview(value['run']['id'])['build_profile']==BUILD
        result=await finish(s,value);assert result['run']['state']=='completed',result['run'].get('error')
        assert '_build_outputs' not in json.dumps(result['run']) and 'emitted_files' not in json.dumps(result['run'])
        for step in result['run']['steps']:
            report=step['test_reports'][-1];assert report['build_status']==report['type_check']==report['runtime_tests']=='passed'
            artifact=e.coding.build_artifact(result['run']['id'],report['build_artifact_id'])
            assert len(artifact['files'])==len(grant['write_paths'])+report['tests_run']
            assert all(r['path'].endswith('.mjs') for r in artifact['files'])
        if mode=='sequence':sequence.expected(s['store'],result['run'],result['plan'],2)
        other=draft(s,static_typecheck=True,build_check=True)
        with pytest.raises(StoreError):e.coding.build_artifact(other['run']['id'],report['build_artifact_id'])
        e.cancel(other['run']['id'])
        s['store'].archive_run(result['run']['id']);s['store'].archive_conversation(result['run']['conversation_id'])
        assert e.coding.build_artifact(result['run']['id'],report['build_artifact_id'])['compiler']=='6.0.3'
        assert '=> 0' in (s['source']/'calc.mts').read_text() and (Path(s['p']['path'])/'first.test.mts').read_bytes()==(s['source']/'first.test.mts').read_bytes()
        await e.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('change',[{'build_check':'yes'},{'build_check':1},{'static_typecheck':False},{'coding_language':'javascript'},{'coding_language':'python'},{'coding':False}])
def test_invalid_build_rights_create_no_run(build_setup,change):
    options=dict(static_typecheck=True,build_check=True);options.update(change)
    with pytest.raises(StoreError):draft(build_setup,**options)
    assert not build_setup['store'].all('run') and not build_setup['store'].all('approval')


@pytest.mark.parametrize('damage',['path','source','hash','missing','duplicate','oversize'])
def test_emitter_protocol_cannot_substitute_outputs(tmp_path,damage):
    async def scenario():
        view,names=files(tmp_path);compiler=BuildCompiler(ROOT)
        rows=[dict(path=n[:-4]+'.mjs',source=n,code='export {};\n',sha256=hashlib.sha256(b'export {};\n').hexdigest()) for n in names]
        if damage=='path':rows[0]['path']='../outside.mjs'
        if damage=='source':rows[0]['source']='outside.mts'
        if damage=='hash':rows[0]['sha256']='0'*64
        if damage=='missing':rows.pop()
        if damage=='duplicate':rows[1]=rows[0]
        if damage=='oversize':rows[0]['code']='x'*32769;rows[0]['sha256']=hashlib.sha256(rows[0]['code'].encode()).hexdigest()
        response=dict(version=1,compiler='6.0.3',status='passed',diagnostic_count=0,diagnostics=[],read_bytes=1,rss_bytes=1,file_hashes={n:hashlib.sha256((view/n).read_bytes()).hexdigest() for n in names},emitted_files=rows)
        async def forged(*args,**kwargs):return 0,json.dumps(response).encode(),b''
        with patch('local_agent.typechecker.process',forged),pytest.raises(StoreError):await compiler.run(view,names)
    asyncio.run(scenario())


def test_build_checkpoint_detects_missing_or_changed_output(build_setup):
    async def scenario():
        s=build_setup;e=s['engine'];value=draft(s,static_typecheck=True,build_check=True,focused_context=True,steps=['first soll 1 liefern.','second soll 2 liefern.'],test_paths=['first.test.mts','second.test.mts'],coding_step_tests=[['first.test.mts'],['first.test.mts','second.test.mts']])
        result=await finish(s,value);assert result['run']['state']=='completed',result['run'].get('error')
        key=result['run']['steps'][0]['test_reports'][-1]['build_artifact_id'];db=s['store'].db
        raw=db.execute('SELECT data FROM entities WHERE id=?',(key,)).fetchone()['data'];row=json.loads(raw)
        changed=copy.deepcopy(row);changed['files'][0]['code']+='\n// MODIFIED'
        db.execute('UPDATE entities SET data=? WHERE id=?',(serialize(changed),key))
        with pytest.raises(StoreError):sequence.expected(s['store'],result['run'],result['plan'],2)
        with pytest.raises(StoreError):e.coding.build_artifact(result['run']['id'],key)
        db.execute('UPDATE entities SET data=? WHERE id=?',(raw,key));sequence.expected(s['store'],result['run'],result['plan'],2)
        receipt_id=row['test_report_id'];saved_report=db.execute('SELECT data FROM entities WHERE id=?',(receipt_id,)).fetchone()['data']
        db.execute('DELETE FROM entities WHERE id=?',(receipt_id,))
        with pytest.raises(StoreError):sequence.expected(s['store'],result['run'],result['plan'],2)
        with pytest.raises(StoreError):e.coding.build_artifact(result['run']['id'],key)
        db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(receipt_id,'artifact',saved_report))
        db.execute('DELETE FROM entities WHERE id=?',(key,))
        with pytest.raises(StoreError):sequence.expected(s['store'],result['run'],result['plan'],2)
        await e.close()
    asyncio.run(scenario())


def test_runtime_cancellation_removes_private_compiled_view(tmp_path):
    async def scenario():
        view,names=files(tmp_path);runner=TypeScriptBuildTests(ROOT);started=asyncio.Event()
        async def pending(*args,**kwargs):started.set();await asyncio.Event().wait()
        runner.compiled_runner.run=pending
        task=asyncio.create_task(runner.run(view,[names[1]],None,sources=names))
        await asyncio.wait_for(started.wait(),15);assert (view/'.compiled').is_dir()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):await task
        assert not (view/'.compiled').exists()
    asyncio.run(scenario())


def test_build_and_test_report_storage_is_atomic(build_setup):
    async def scenario():
        s=build_setup;e=s['engine']
        s['store'].db.execute("CREATE TEMP TRIGGER reject_test_receipt BEFORE INSERT ON entities WHEN NEW.kind='artifact' AND json_extract(NEW.data,'$.kind')='test_report' BEGIN SELECT RAISE(ABORT,'test receipt write failed'); END")
        result=await finish(s,draft(s,static_typecheck=True,build_check=True))
        assert result['run']['state']=='failed'
        assert not result['run']['steps'][0].get('test_reports')
        assert not [r for r in e.coding.artifacts(result['run']['id']) if r['kind'] in {'build_output','test_report','coding_checkpoint'}]
        await e.close()
    asyncio.run(scenario())


def test_build_sequence_pause_reapproval_preserves_artifact(build_setup):
    from test_coding_sequence import wait
    async def scenario():
        s=build_setup;e=s['engine'];real=e.inference;once=[]
        async def pause_once(messages,delta):
            result=await real(messages,delta)
            if not once:once.append(True);e.pause(e.active)
            return result
        e.inference=pause_once
        value=draft(s,static_typecheck=True,build_check=True,focused_context=True,steps=['first soll 1 liefern.','second soll 2 liefern.'],test_paths=['first.test.mts','second.test.mts'],coding_step_tests=[['first.test.mts'],['first.test.mts','second.test.mts']])
        key=value['run']['id'];e.approve(key,value['run']['plan_hash']);e.start()
        paused=await wait(e,key,{'paused','failed'});assert paused['run']['state']=='paused',paused['run'].get('error')
        saved=paused['run']['steps'][0]['test_reports'][-1]['build_artifact_id']
        resumed=e.resume(key);assert e.approval_preview(key)['build_profile']==BUILD;e.approve(key,resumed['run']['plan_hash'])
        result=await wait(e,key,{'completed','failed'});assert result['run']['state']=='completed',result['run'].get('error')
        assert s['calls']==['first','second'] and result['run']['steps'][0]['test_reports'][-1]['build_artifact_id']==saved
        assert e.coding.build_artifact(key,saved)['files']
        await e.close()
    asyncio.run(scenario())


def test_private_socket_only_exposes_approved_build_and_scoped_artifact_reads():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='build-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir();_,names=files(source,'0')
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            e=server.tasks;e.coding.checked_typescript_runner=CheckedTypeScriptTests(ROOT);e.coding.build_typescript_runner=TypeScriptBuildTests(ROOT)
            async def inference(messages,delta):
                await delta(json.dumps(dict(summary='Korrigiert',edits=[dict(path=names[0],old='value: number=0',new='value: number=1')])));return {}
            e.inference=inference;project=server.workspaces.create(server.workspaces.inspect(str(source))['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='build',method=method,params=params)));await writer.drain();return json.loads(await reader.readline())
            try:
                args=dict(title='Build',steps=['value soll 1 liefern.'],workspace_id=project['id'],coding=True,coding_language='typescript',static_typecheck=True,build_check=True,write_paths=[names[0]],test_paths=[names[1]])
                assert not (await rpc('task_create',**args,command='npm run build'))['ok']
                value=(await rpc('task_create',**args))['result'];key=value['run']['id']
                preview=(await rpc('task_approval_preview',run_id=key))['result'];assert preview['build_profile']==BUILD and not e._queued()
                assert not (await rpc('task_build_artifact',run_id=key,artifact_id=value['plan']['id']))['ok']
                assert (await rpc('task_approve',run_id=key,expected_plan_hash=value['run']['plan_hash']))['ok']
                for _ in range(1500):
                    await asyncio.sleep(.01);result=(await rpc('task_get',run_id=key))['result']
                    if result['run']['state'] in {'completed','failed'}:break
                assert result['run']['state']=='completed',result['run'].get('error')
                artifact=result['run']['steps'][0]['test_reports'][-1]['build_artifact_id']
                response=await rpc('task_build_artifact',run_id=key,artifact_id=artifact);assert response['ok'] and response['result']['files']
                assert not (await rpc('task_build_artifact',run_id=key,artifact_id=artifact,execute=True))['ok']
                assert (source/names[0]).read_text().endswith('=0;\n')
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
