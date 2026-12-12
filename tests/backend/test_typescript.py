import asyncio
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.store import Store,StoreError
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces
from local_agent.typescript_tests import TypeScriptTests


@pytest.fixture
def setup(tmp_path):
    root=tmp_path.resolve();source=root/'example';source.mkdir()
    (source/'calc.mts').write_text('export const first = (): number => 0;\nexport const second = (): number => 0;\n')
    for name,func,number in [('first.test.mts','first',1),('second.test.mts','second',2)]:
        (source/name).write_text("import test from 'node:test';import assert from 'node:assert/strict';import {"+func+"} from './calc.mts';test('"+func+"',()=>assert.equal("+func+"(),"+str(number)+"));\n")
    (source/'helper.mts').write_text('export const scale = (x: number): number => x*2;\n')
    (source/'types.mts').write_text('export interface Item { value: number }\n')
    (source/'hidden.mts').write_text('private=1');(source/'.local-agent-ignore').write_text('hidden.mts\n')
    store=Store(root/'data');w=Workspaces(store.root);p=w.create(w.inspect(str(source))['ticket'],True)
    backend=root/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir();calls=[]
    async def inference(messages,delta):
        assert 'TypeScript' in messages[0]['content'] and sum(len(m['content'].encode()) for m in messages)<=2400
        which='first' if messages[-1]['content'].startswith('Aufgabe: first') else 'second';number='1' if which=='first' else '2'
        calls.append(which);await delta(json.dumps(dict(summary='Korrigiert',edits=[dict(path='calc.mts',old=which+' = (): number => 0',new=which+' = (): number => '+number)])));return {}
    engine=TaskEngine(store,backend,w,inference);engine.coding.typescript_runner=TypeScriptTests(Path(__file__).resolve().parents[2])
    yield dict(root=root,source=source,store=store,w=w,p=p,engine=engine,calls=calls)
    store.close()


def draft(s,**changes):
    args=dict(title='TypeScript prüfen',steps=['first soll 1 liefern.'],workspace_id=s['p']['id'],coding=True,coding_language='typescript',write_paths=['calc.mts'],test_paths=['first.test.mts'])
    args.update(changes);return s['engine'].create(**args)


async def finish(s,value):
    engine=s['engine'];key=value['run']['id'];engine.approve(key,value['run']['plan_hash']);engine.start()
    for _ in range(1500):
        await asyncio.sleep(.01);result=engine.get(key)
        if result['run']['state'] in {'completed','failed','cancelled','budget_exceeded'}:return result
    raise AssertionError('TypeScript run did not finish')


@pytest.mark.parametrize('mode',['full','focused','sequence'])
def test_actual_typed_repair_all_modes_keeps_originals_and_reports_no_static_typecheck(setup,mode):
    async def scenario():
        s=setup;engine=s['engine'];opts={}
        if mode!='full':opts['focused_context']=True
        if mode=='sequence':opts.update(steps=['first soll 1 liefern.','second soll 2 liefern.'],test_paths=['first.test.mts','second.test.mts'],coding_step_tests=[['first.test.mts'],['first.test.mts','second.test.mts']])
        value=draft(s,**opts);grant=value['plan']['coding']
        assert grant['profile']=='typescript-node-v'+str(['full','focused','sequence'].index(mode)+1)
        assert engine.approval_preview(value['run']['id'])['type_check']=='not_run'
        result=await finish(s,value);assert result['run']['state']=='completed',result['run'].get('error')
        reports=[r for step in result['run']['steps'] for r in step['test_reports']]
        assert all(r['type_check']=='not_run' and r['transformation']=='strip-only' for r in reports)
        assert reports[-1]['status']=='passed' and all('.local-agent-transforms.json' not in r['file_hashes'] for r in reports)
        if mode=='sequence':assert s['calls']==['first','second'] and [step['test_reports'][-1]['tests_run'] for step in result['run']['steps']]==[1,2]
        assert '=> 0' in (s['source']/'calc.mts').read_text()
        assert (Path(s['p']['path'])/'first.test.mts').read_bytes()==(s['source']/'first.test.mts').read_bytes()
        review=engine.coding.review(result['run']['id']);assert [r['path'] for r in review['items']]==['calc.mts']
        engine.coding.adopt(review['items'][0]['ticket'],True)
        assert (s['source']/'calc.mts').read_bytes()==(Path(s['p']['path'])/'calc.mts').read_bytes()
        await engine.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('changes',[
 {'write_paths':['calc.ts']},{'write_paths':['calc.tsx']},{'write_paths':['calc.mjs']},
 {'write_paths':['hidden.mts']},{'write_paths':['../calc.mts']},{'write_paths':['/etc/passwd']},
 {'write_paths':['first.test.mts']},{'test_paths':['calc.mts']},{'new_paths':['new.mts']},
 {'context_paths':['types.mts']},{'dependency_paths':['helper.mts']},{'coding':False},
 {'workflow_id':'82bfb3a1-1b64-4651-8ea6-f19dfaf93c02','workflow_revision':1},
])
def test_wrong_scope_has_no_run_or_approval(setup,changes):
    with pytest.raises(StoreError):draft(setup,**changes)
    assert not setup['store'].all('run') and not setup['store'].all('approval')


@pytest.mark.parametrize('source',[
 'enum Mode { One, Two }\n',
 'class Item { constructor(public value: number) {} }\n',
 'namespace Runtime { export const value = 1; }\n',
 'export const broken: number = ;\n',
 '@sealed class Item {}\n',
])
def test_unsupported_runtime_types_or_syntax_stop_without_execution(tmp_path,source):
    async def scenario():
        view=tmp_path.resolve();(view/'bad.mts').write_text(source)
        with pytest.raises(StoreError):await TypeScriptTests(Path(__file__).resolve().parents[2]).run(view,['bad.mts'],None,syntax=True)
    asyncio.run(scenario())


def test_parser_never_executes_project_code_and_actual_runtime_is_jitless_and_restricted(tmp_path):
    async def scenario():
        root=tmp_path.resolve();view=root/'view';view.mkdir();outside=root/'private.txt';outside.write_text('PRIVATE')
        runner=TypeScriptTests(Path(__file__).resolve().parents[2])
        text="import {writeFileSync} from 'node:fs';writeFileSync("+json.dumps(str(outside))+",'BAD');throw new Error('PARSER_EXECUTED');export const value: number = 1;\n"
        (view/'bad.mts').write_text(text)
        assert (await runner.run(view,['bad.mts'],None,syntax=True))['status']=='passed' and outside.read_text()=='PRIVATE'
        assert all((await runner.run(view,[],outside,probe=True))['probe'].values())
        test="""import test from 'node:test';import assert from 'node:assert/strict';
import {readFileSync,writeFileSync} from 'node:fs';import {spawnSync} from 'node:child_process';import {Worker} from 'node:worker_threads';import net from 'node:net';
test('limits',async()=>{assert.equal(typeof WebAssembly,'undefined');assert.throws(()=>readFileSync(OUTSIDE));
assert.throws(()=>writeFileSync(new URL(import.meta.url),'bad'));assert.throws(()=>spawnSync('/bin/sh',['-c','exit 0']));assert.throws(()=>new Worker('0',{eval:true}));
await new Promise<void>((resolve,reject)=>{const c=net.connect(11436,'127.0.0.1');c.on('connect',()=>{c.destroy();reject(new Error('network allowed'));});c.on('error',e=>{try{assert.ok(['EPERM','EACCES'].includes(e.code));resolve();}catch(error){reject(error);}});});});
""".replace('OUTSIDE',json.dumps(str(outside)))
        (view/'limits.test.mts').write_text(test)
        report=await runner.run(view,['limits.test.mts'],outside,sources=['limits.test.mts'])
        assert report['status']=='passed',report['log'];assert outside.read_text()=='PRIVATE'
    asyncio.run(scenario())


def test_type_errors_are_not_falsely_presented_as_checked(tmp_path):
    async def scenario():
        view=tmp_path.resolve();(view/'typed.mts').write_text("export const value: number = 'runtime string';\n")
        (view/'typed.test.mts').write_text("import test from 'node:test';import assert from 'node:assert/strict';import {value} from './typed.mts';test('runtime',()=>assert.equal(value,'runtime string'));\n")
        report=await TypeScriptTests(Path(__file__).resolve().parents[2]).run(view,['typed.test.mts'],None,sources=['typed.mts','typed.test.mts'])
        assert report['status']=='passed' and report['type_check']=='not_run'
    asyncio.run(scenario())


def test_two_selected_modules_type_only_imports_and_original_import_paths_work(setup):
    async def scenario():
        s=setup;root=Path(s['p']['path']);engine=s['engine']
        (root/'helper.mts').write_text('export interface Item { value: number }\nexport const scale=(x: number): number=>x*2;\n')
        (root/'calc.mts').write_text("import {scale} from './helper.mts';import type {Item} from './helper.mts';export const first=(): number=>{const item: Item={value:1};return scale(item.value)-2;};\n")
        async def inference(messages,delta):await delta(json.dumps(dict(summary='Korrigiert',edits=[dict(path='calc.mts',old='scale(item.value)-2',new='scale(item.value)-1')])));return {}
        engine.inference=inference
        result=await finish(s,draft(s,write_paths=['calc.mts','helper.mts']))
        assert result['run']['state']=='completed',result['run'].get('error')
        assert set(result['run']['steps'][0]['test_reports'][-1]['file_hashes'])=={'calc.mts','helper.mts','first.test.mts'}
        await engine.close()
    asyncio.run(scenario())


def test_syntax_failure_or_unshown_edit_never_writes_copy(setup):
    async def scenario():
        s=setup;engine=s['engine'];before=(Path(s['p']['path'])/'calc.mts').read_bytes()
        async def bad(messages,delta):await delta(json.dumps(dict(summary='Denied',edits=[dict(path='calc.mts',old='first = (): number => 0',new='first = (): number => ;')])));return {}
        engine.inference=bad;result=await finish(s,draft(s))
        assert result['run']['state']=='failed' and (Path(s['p']['path'])/'calc.mts').read_bytes()==before
        await engine.close()
    asyncio.run(scenario())


def test_focused_ts_cannot_patch_unshown_text_or_changed_sources(setup):
    async def scenario():
        s=setup;root=Path(s['p']['path']);engine=s['engine']
        path=root/'calc.mts';path.write_text('// UNSEEN\n'+'// archived data\n'*500+path.read_text());before=path.read_bytes()
        async def bad(messages,delta):
            assert 'UNSEEN' not in messages[-1]['content']
            await delta(json.dumps(dict(summary='Denied',edits=[dict(path='calc.mts',old='UNSEEN',new='CHANGED')])));return {}
        engine.inference=bad;result=await finish(s,draft(s,focused_context=True))
        assert result['run']['state']=='failed' and 'Ausschnitt' in result['run']['error'] and path.read_bytes()==before
        value=draft(s,focused_context=True);path.write_text(path.read_text()+'\n')
        with pytest.raises(StoreError):engine.approve(value['run']['id'],value['run']['plan_hash'])
        path.unlink();path.symlink_to(s['source']/'calc.mts')
        with pytest.raises(StoreError):draft(s)
        await engine.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('damage',['hash','path','type'])
def test_parser_metadata_cannot_substitute_other_sources(tmp_path,damage):
    async def scenario():
        from local_agent.code_files import sha
        view=tmp_path.resolve();raw=b'export const value: number=1;\n';(view/'value.mts').write_bytes(raw)
        row=dict(path='value.mts',sha256=sha(raw),code='export const value=1;\n')
        if damage=='hash':row['sha256']='0'*64
        if damage=='path':row['path']='outside.mts'
        if damage=='type':row['path']=[]
        async def invalid(*args,**kwargs):return 0,json.dumps(dict(version=1,records=[row])).encode(),b''
        with patch('local_agent.typescript_tests.process',invalid),pytest.raises(StoreError):
            await TypeScriptTests(Path(__file__).resolve().parents[2]).transform(view,['value.mts'])
    asyncio.run(scenario())


def test_private_socket_has_explicit_ts_limits_and_no_typecheck_override():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='typescript-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir();(source/'value.mts').write_text('export const value: number=0;\n')
            (source/'value.test.mts').write_text("import test from 'node:test';import assert from 'node:assert/strict';import {value} from './value.mts';test('value',()=>assert.equal(value,1));\n")
            server=ArchiveServer(root/'data',backend_root=backend);await server.start();p=server.workspaces.create(server.workspaces.inspect(str(source))['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='typescript',method=method,params=params)));await writer.drain();return json.loads(await reader.readline())
            try:
                params=dict(title='TypeScript',steps=['value muss 1 liefern.'],workspace_id=p['id'],coding=True,coding_language='typescript',focused_context=True,write_paths=['value.mts'],test_paths=['value.test.mts'])
                assert not (await rpc('task_create',**params,type_check='passed'))['ok']
                result=await rpc('task_create',**params);assert result['ok'];run=result['result']['run'];before=server.store.events(0)
                approval=await rpc('task_approval_preview',run_id=run['id']);assert approval['ok'] and approval['result']['type_check']=='not_run'
                preview=await rpc('task_context_preview',run_id=run['id']);assert preview['ok'] and preview['result']['plan_hash']==run['plan_hash']
                assert preview['result']['lookup']['used_bytes']<=2400 and not server.store.all('approval') and before==server.store.events(0)
                assert not (await rpc('task_tsc_execute',run_id=run['id']))['ok']
                await rpc('task_cancel',run_id=run['id'])
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
