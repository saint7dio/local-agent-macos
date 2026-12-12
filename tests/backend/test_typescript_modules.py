import asyncio
import copy
import json
import os
from pathlib import Path
import pytest
from local_agent.store import StoreError,serialize
from local_agent.checked_typescript import CheckedTypeScriptTests
from local_agent.typescript_build import TypeScriptBuildTests
from local_agent.typescript_modules import ModuleBuildTests,ModulesCompiler
from local_agent import coding_sequence as sequence
from test_typescript import setup,draft,finish

ROOT=Path(__file__).resolve().parents[2]


@pytest.fixture
def module_setup(setup):
    s=setup;source=s['source']
    (source/'seed.mts').write_text('export const seed = (): number => 1;\n')
    (source/'calc.mts').write_text("import {seed} from './seed.mts';\nexport const first = (): number => seed()-1;\nexport const second = (): number => 0;\n")
    (source/'other.mts').write_text('export const other: number = 0;\n')
    for n in range(1,9):(source/('dep_'+str(n)+'.mts')).write_text('export const n'+str(n)+': number = '+str(n)+';\n')
    (source/'excluded.mts').write_text('export const privateData=1;\n')
    (source/'.local-agent-ignore').write_text('excluded.mts\n')
    s['p']=s['w'].create(s['w'].inspect(str(source))['ticket'],True)
    e=s['engine'];e.coding.checked_typescript_runner=CheckedTypeScriptTests(ROOT);e.coding.build_typescript_runner=TypeScriptBuildTests(ROOT);e.coding.module_typescript_runner=ModuleBuildTests(ROOT)
    async def inference(messages,delta):
        which='first' if messages[-1]['content'].startswith('Aufgabe: first') else 'second'
        if which=='first':assert 'export const seed' in messages[-1]['content']
        assert sum(len(m['content'].encode()) for m in messages)<=2400
        s['calls'].append(which)
        edit=dict(path='calc.mts',old='seed()-1',new='seed()') if which=='first' else dict(path='calc.mts',old='second = (): number => 0',new='second = (): number => 2')
        await delta(json.dumps(dict(summary='Korrigiert',edits=[edit])));return {}
    e.inference=inference
    return s


def create(s,**changes):
    options=dict(static_typecheck=True,build_check=True,dependency_paths=['seed.mts'],steps=['first soll seed zurückgeben.'])
    options.update(changes);return draft(s,**options)


@pytest.mark.parametrize('mode',['full','focused','sequence'])
def test_additional_modules_remain_fixed_and_context_is_bounded(module_setup,mode):
    async def scenario():
        s=module_setup;e=s['engine'];options={}
        if mode!='full':options['focused_context']=True
        if mode=='sequence':options.update(steps=['first soll seed zurückgeben.','second soll 2 liefern.'],test_paths=['first.test.mts','second.test.mts'],coding_step_tests=[['first.test.mts'],['first.test.mts','second.test.mts']])
        value=create(s,**options);grant=value['plan']['coding']
        assert grant['profile']=='typescript-node-v'+str(['full','focused','sequence'].index(mode)+10)
        assert len(grant['build_modules'])==1 and 'seed.mts' not in grant['write_paths']
        preview=e.approval_preview(value['run']['id']);assert preview['build_modules']==grant['build_modules'] and 'seed.mts' in preview['read_paths']
        result=await finish(s,value);assert result['run']['state']=='completed',result['run'].get('error')
        for step in result['run']['steps']:
            report=step['test_reports'][-1];assert report['status']==report['build_status']==report['type_check']=='passed'
            assert report['dependency_hashes']['seed.mts']==grant['build_modules'][0]['sha256']
            artifact=e.coding.build_artifact(result['run']['id'],report['build_artifact_id'])
            assert artifact['read_only_modules']==['seed.mts'] and any(r['source']=='seed.mts' for r in artifact['files'])
        lookups=[r for step in result['run']['steps'] for r in step['context_lookups']]
        for lookup in lookups:
            assert lookup['used_bytes']<=lookup['budget_bytes']
            extras=[r for r in lookup['files'] if r['path']=='seed.mts'];assert extras and extras[0]['test_dependency'] is True
        if mode=='sequence':sequence.expected(s['store'],result['run'],result['plan'],2)
        assert (Path(s['p']['path'])/'seed.mts').read_bytes()==(s['source']/'seed.mts').read_bytes()
        assert 'seed()-1' in (s['source']/'calc.mts').read_text()
        review=e.coding.review(result['run']['id']);assert [r['path'] for r in review['items']]==['calc.mts']
        e.coding.adopt(review['items'][0]['ticket'],True)
        assert 'seed()-1' not in (s['source']/'calc.mts').read_text()
        await e.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('changes',[
 {'dependency_paths':['calc.mts']},{'dependency_paths':['first.test.mts']},{'dependency_paths':['excluded.mts']},
 {'dependency_paths':['../seed.mts']},{'dependency_paths':['seed.mts','seed.mts']},{'dependency_paths':['seed.mts','SEED.mts']},
 {'dependency_paths':['missing.mts']},{'dependency_paths':['seed.ts']},{'dependency_paths':'seed.mts'},
 {'dependency_paths':['seed.mts']+[f'dep_{n}.mts' for n in range(1,9)]},
 {'build_check':False},{'static_typecheck':False},{'coding_language':'javascript'},{'coding':False},
])
def test_unapproved_or_invalid_modules_create_no_run(module_setup,changes):
    with pytest.raises(StoreError):create(module_setup,**changes)
    assert not module_setup['store'].all('run') and not module_setup['store'].all('approval')


@pytest.mark.parametrize('damage',['binary','large','symlink','hardlink'])
def test_module_content_and_filesystem_boundaries(module_setup,damage):
    s=module_setup;path=Path(s['p']['path'])/'seed.mts'
    if damage=='binary':path.write_bytes(b'\x00')
    if damage=='large':path.write_bytes(b'/'*16385)
    if damage=='symlink':path.unlink();path.symlink_to(s['source']/'seed.mts')
    if damage=='hardlink':path.unlink();os.link(s['source']/'seed.mts',path)
    with pytest.raises(StoreError):create(s)


def test_eight_modules_and_twelve_roots_with_full_tests(module_setup):
    async def scenario():
        s=module_setup;e=s['engine'];names=['seed.mts']+[f'dep_{n}.mts' for n in range(1,8)]
        value=create(s,dependency_paths=names,write_paths=['calc.mts','other.mts'],test_paths=['first.test.mts','second.test.mts'],focused_context=True)
        async def inference(messages,delta):
            assert sum(len(m['content'].encode()) for m in messages)<=2400
            await delta(json.dumps(dict(summary='Korrigiert',edits=[dict(path='calc.mts',old='seed()-1',new='seed()'),dict(path='calc.mts',old='second = (): number => 0',new='second = (): number => 2')])));return {}
        e.inference=inference;result=await finish(s,value);assert result['run']['state']=='completed',result['run'].get('error')
        report=result['run']['steps'][0]['test_reports'][-1]
        assert len(report['file_hashes'])==12 and len(report['dependency_hashes'])==8 and len(report['build_outputs'])==12
        artifact=e.coding.build_artifact(result['run']['id'],report['build_artifact_id']);assert len(artifact['files'])==12
        await e.close()
    asyncio.run(scenario())


def test_total_module_bytes_are_bounded(module_setup):
    s=module_setup;names=['seed.mts']+[f'dep_{n}.mts' for n in range(1,8)]
    for name in names:(Path(s['p']['path'])/name).write_text('// '+'x'*9000+'\n')
    with pytest.raises(StoreError,match='64 KiB'):create(s,dependency_paths=names,focused_context=True)


def test_changed_module_blocks_approval_and_changes_during_inference_block_writes(module_setup):
    async def scenario():
        s=module_setup;e=s['engine'];path=Path(s['p']['path'])/'seed.mts';initial=path.read_bytes()
        value=create(s,focused_context=True);path.write_bytes(initial+b'// changed\n')
        with pytest.raises(StoreError):e.approve(value['run']['id'],value['run']['plan_hash'])
        assert not s['store'].all('approval');path.write_bytes(initial);e.cancel(value['run']['id'])
        real=e.inference;before=(Path(s['p']['path'])/'calc.mts').read_bytes()
        async def changed(messages,delta):
            result=await real(messages,delta);path.write_bytes(initial+b'// changed\n');return result
        e.inference=changed;result=await finish(s,create(s,focused_context=True))
        assert result['run']['state']=='failed' and (Path(s['p']['path'])/'calc.mts').read_bytes()==before
        await e.close()
    asyncio.run(scenario())


def test_model_cannot_edit_additional_module(module_setup):
    async def scenario():
        s=module_setup;e=s['engine'];before=(Path(s['p']['path'])/'seed.mts').read_bytes()
        async def bad(messages,delta):
            await delta(json.dumps(dict(summary='Denied',edits=[dict(path='seed.mts',old='=> 1',new='=> 9')])));return {}
        e.inference=bad;result=await finish(s,create(s,focused_context=True))
        assert result['run']['state']=='failed' and (Path(s['p']['path'])/'seed.mts').read_bytes()==before
        await e.close()
    asyncio.run(scenario())


def test_original_module_change_prevents_adoption(module_setup):
    async def scenario():
        s=module_setup;e=s['engine'];result=await finish(s,create(s));assert result['run']['state']=='completed',result['run'].get('error')
        review=e.coding.review(result['run']['id']);original=(s['source']/'calc.mts').read_bytes()
        (s['source']/'seed.mts').write_text('export const seed=(): number=>9;\n')
        with pytest.raises(StoreError):e.coding.adopt(review['items'][0]['ticket'],True)
        assert (s['source']/'calc.mts').read_bytes()==original
        with pytest.raises(StoreError):e.coding.review(result['run']['id'])
        # Archived history remains independent of the current originals.
        report=result['run']['steps'][0]['test_reports'][-1]
        assert e.coding.build_artifact(result['run']['id'],report['build_artifact_id'])['files']
        await e.close()
    asyncio.run(scenario())


def test_transitive_unselected_import_does_not_expand_read_scope(tmp_path):
    async def scenario():
        view=tmp_path.resolve();(view/'first.mts').write_text("import {privateValue} from './unselected.mts';export const first=privateValue;\n")
        (view/'unselected.mts').write_text('export const privateValue=1; // MUST_NOT_READ\n')
        result=await ModulesCompiler(ROOT).run(view,['first.mts'])
        assert result['status']=='failed' and any(d['code']==2307 for d in result['diagnostics']) and 'MUST_NOT_READ' not in json.dumps(result)
    asyncio.run(scenario())


def test_module_sequence_reapproval_checks_frozen_dependencies(module_setup):
    from test_coding_sequence import wait
    async def scenario():
        s=module_setup;e=s['engine'];real=e.inference;once=[]
        async def pause_once(messages,delta):
            result=await real(messages,delta)
            if not once:once.append(True);e.pause(e.active)
            return result
        e.inference=pause_once
        value=create(s,focused_context=True,steps=['first soll seed zurückgeben.','second soll 2 liefern.'],test_paths=['first.test.mts','second.test.mts'],coding_step_tests=[['first.test.mts'],['first.test.mts','second.test.mts']])
        key=value['run']['id'];e.approve(key,value['run']['plan_hash']);e.start()
        paused=await wait(e,key,{'paused','failed'});assert paused['run']['state']=='paused',paused['run'].get('error')
        saved=paused['run']['steps'][0]['coding_checkpoint_id'];resumed=e.resume(key)
        module=Path(s['p']['path'])/'seed.mts';original=module.read_bytes();module.write_bytes(original+b'// CHANGED\n')
        with pytest.raises(StoreError):e.approve(key,resumed['run']['plan_hash'])
        assert len(s['store'].all('approval'))==1
        module.write_bytes(original);e.approve(key,resumed['run']['plan_hash'])
        result=await wait(e,key,{'completed','failed'});assert result['run']['state']=='completed',result['run'].get('error')
        assert s['calls']==['first','second'] and result['run']['steps'][0]['coding_checkpoint_id']==saved
        assert sequence.expected(s['store'],result['run'],result['plan'],2)
        await e.close()
    asyncio.run(scenario())


def test_private_rpc_module_preview_is_read_only_and_bound_to_plan():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='modules-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir()
            (source/'helper.mts').write_text('export const value: number=1;\n')
            (source/'calc.mts').write_text("import {value} from './helper.mts';export const first: number=value-1;\n")
            (source/'calc.test.mts').write_text("import test from 'node:test';import assert from 'node:assert/strict';import {first} from './calc.mts';test('value',()=>assert.equal(first,1));\n")
            server=ArchiveServer(root/'data',backend_root=backend);await server.start();e=server.tasks
            e.coding.checked_typescript_runner=CheckedTypeScriptTests(ROOT);e.coding.build_typescript_runner=TypeScriptBuildTests(ROOT);e.coding.module_typescript_runner=ModuleBuildTests(ROOT)
            project=server.workspaces.create(server.workspaces.inspect(str(source))['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='modules',method=method,params=params)));await writer.drain();return json.loads(await reader.readline())
            try:
                args=dict(title='Module',steps=['first soll value liefern.'],workspace_id=project['id'],coding=True,coding_language='typescript',static_typecheck=True,build_check=True,dependency_paths=['helper.mts'],write_paths=['calc.mts'],test_paths=['calc.test.mts'])
                assert not (await rpc('task_create',**args,build_modules=[]))['ok']
                value=(await rpc('task_create',**args))['result'];run=value['run'];before=server.store.events(0)
                approval=(await rpc('task_approval_preview',run_id=run['id']))['result']
                assert approval['build_modules'][0]['path']=='helper.mts' and 'helper.mts' in approval['read_paths']
                preview=(await rpc('task_context_preview',run_id=run['id']))['result']
                assert preview['plan_hash']==run['plan_hash'] and preview['lookup']['used_bytes']<=600
                assert preview['lookup']['files'][0]['test_dependency'] is True
                assert server.store.events(0)==before and not server.store.all('approval') and not e._queued()
                await rpc('task_cancel',run_id=run['id'])
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
