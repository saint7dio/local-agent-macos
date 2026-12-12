import asyncio
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent import coding_sequence as sequence
from local_agent.code_tests import PythonTests
from local_agent.javascript_tests import JavaScriptTests
from local_agent.store import Store,StoreError
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces


@pytest.fixture(params=['python','javascript'])
def setup(tmp_path,request):
    language=request.param;root=tmp_path.resolve();source=root/'example';source.mkdir()
    code='calc.py' if language=='python' else 'calc.mjs'
    tests=['test_first.py','test_second.py'] if language=='python' else ['first.test.mjs','second.test.mjs']
    initial='def first(): return 0\ndef second(): return 0\n' if language=='python' else 'export const first=()=>0;\nexport const second=()=>0;\n'
    (source/code).write_text(initial)
    for name,function,expected in zip(tests,['first','second'],[1,2]):
        text=('import unittest\nfrom calc import '+function+'\nclass T(unittest.TestCase):\n def test_'+function+'(self): self.assertEqual('+function+'(),'+str(expected)+')\n' if language=='python' else "import test from 'node:test';import assert from 'node:assert/strict';import {"+function+"} from './calc.mjs';test('"+function+"',()=>assert.equal("+function+"(),"+str(expected)+"));\n")
        (source/name).write_text(text)
    store=Store(root/'data');w=Workspaces(store.root);p=w.create(w.inspect(str(source))['ticket'],True)
    backend=root/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir();calls=[]
    async def inference(messages,delta):
        body=messages[-1]['content'];which='first' if body.startswith('Aufgabe: first') else 'second'
        calls.append(which);assert sum(len(m['content'].encode()) for m in messages)<=2400
        if which=='first':assert tests[1] not in body
        old=(('def '+which+'(): return 0') if language=='python' else 'const '+which+'=()=>0')
        new=old[:-1]+('1' if which=='first' else '2')
        await delta(json.dumps(dict(summary='Korrigiert',edits=[dict(path=code,old=old,new=new)])));return {}
    engine=TaskEngine(store,backend,w,inference);actual=Path(__file__).resolve().parents[2]
    engine.coding.runner=PythonTests(actual);engine.coding.javascript_runner=JavaScriptTests(actual)
    yield dict(root=root,store=store,w=w,p=p,source=source,engine=engine,language=language,code=code,tests=tests,calls=calls,initial=initial,inference=inference,backend=backend)
    store.close()


def draft(s,**changes):
    args=dict(title='Zwei sichere Schritte',steps=['first soll 1 liefern.','second soll 2 liefern.'],workspace_id=s['p']['id'],coding=True,
              coding_language=s['language'],focused_context=True,write_paths=[s['code']],test_paths=s['tests'],coding_step_tests=[[s['tests'][0]],s['tests']])
    args.update(changes);return s['engine'].create(**args)


async def wait(engine,key,states):
    for _ in range(1500):
        await asyncio.sleep(.01);value=engine.get(key)
        if value['run']['state'] in states:return value
    raise AssertionError('Sequence did not reach '+str(states))


async def start(s,value=None):
    engine=s['engine'];value=draft(s) if value is None else value
    engine.approve(value['run']['id'],value['run']['plan_hash']);engine.start();return value['run']['id']


def test_real_two_step_chain_retests_prior_work_and_reviews_final_diff(setup):
    async def scenario():
        s=setup;engine=s['engine'];value=draft(s);grant=value['plan']['coding']
        assert grant['profile']==(sequence.PYTHON if s['language']=='python' else sequence.JAVASCRIPT)
        assert value['run']['tool_budget']==56 and engine.approval_preview(value['run']['id'])['coding_step_tests']==grant['step_tests']
        key=await start(s,value);result=await wait(engine,key,{'completed','failed'})
        assert result['run']['state']=='completed',result['run'].get('error')
        steps=result['run']['steps'];assert s['calls']==['first','second']
        assert [step['test_reports'][-1]['tests_run'] for step in steps]==[1,2]
        assert set(steps[0]['test_reports'][-1]['file_hashes'])=={s['code'],s['tests'][0]}
        assert set(steps[1]['test_reports'][-1]['file_hashes'])=={s['code'],*s['tests']}
        cp=[s['store'].get('artifact',step['coding_checkpoint_id']) for step in steps]
        assert cp[0]['previous_id'] is None and cp[1]['previous_id']==cp[0]['id']
        assert cp[0]['hashes'][s['code']]!=cp[1]['hashes'][s['code']]
        assert sequence.expected(s['store'],result['run'],result['plan'],2)==cp[1]['hashes']
        assert result['run']['tests']=='passed' and (s['source']/s['code']).read_text()==s['initial']
        review=engine.coding.review(key);assert [r['path'] for r in review['items']]==[s['code']]
        engine.coding.adopt(review['items'][0]['ticket'],True)
        assert (s['source']/s['code']).read_bytes()==(Path(s['p']['path'])/s['code']).read_bytes()
        await engine.close()
    asyncio.run(scenario())


def test_invalid_groups_or_implicit_expansion_have_no_run_or_approval(setup):
    s=setup;a,b=s['tests']
    cases=[dict(coding_step_tests=None),dict(focused_context=False),dict(coding=False),dict(coding_step_tests=True),
           dict(coding_step_tests=[[a],[b]]),dict(coding_step_tests=[[a],[a]]),dict(coding_step_tests=[[],[a,b]]),
           dict(coding_step_tests=[[a],[a,a,b]]),dict(coding_step_tests=[[a],['/etc/passwd']]),dict(coding_step_tests=[[a]]),
           dict(steps=['one'],coding_step_tests=[[a,b]]),dict(steps=['one']*5,coding_step_tests=[[a,b]]*5),
           dict(workflow_id='82bfb3a1-1b64-4651-8ea6-f19dfaf93c02',workflow_revision=1)]
    for changes in cases:
        with pytest.raises(StoreError):draft(s,**changes)
    assert not s['store'].all('run') and not s['store'].all('approval')


async def paused_first(s):
    real=s['inference'];once=[]
    async def pause_once(messages,delta):
        result=await real(messages,delta)
        if not once:once.append(True);s['engine'].pause(s['engine'].active)
        return result
    s['engine'].inference=pause_once
    key=await start(s);value=await wait(s['engine'],key,{'paused','failed'})
    assert value['run']['state']=='paused',value['run'].get('error')
    assert value['run']['steps'][0]['state']=='completed' and value['run']['tests']=='partial'
    return key,value


def test_pause_resume_uses_checkpoint_and_does_not_repeat_completed_step(setup):
    async def scenario():
        s=setup;engine=s['engine'];key,value=await paused_first(s)
        saved=value['run']['steps'][0]['coding_checkpoint_id']
        value=engine.resume(key);assert value['run']['state']=='awaiting_approval'
        engine.approve(key,value['run']['plan_hash'])
        result=await wait(engine,key,{'completed','failed'})
        assert result['run']['state']=='completed',result['run'].get('error')
        assert s['calls']==['first','second'] and result['run']['steps'][0]['coding_checkpoint_id']==saved
        assert len(s['store'].all('approval'))==2
        await engine.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('report_number', [1, 2])
def test_pause_requested_during_test_report_waits_at_step_boundary(setup, report_number):
    """A control request arriving during a test must survive its delayed result."""
    async def scenario():
        s=setup;engine=s['engine'];value=draft(s)
        runner=engine.coding.runner_for(value['plan']['coding'])
        real=runner.run;reached=asyncio.Event();release=asyncio.Event();calls=[]
        async def delayed_report(*args, **kwargs):
            report=await real(*args, **kwargs);calls.append(report)
            if len(calls)==report_number:
                reached.set();await release.wait()
            return report
        with patch.object(runner,'run',side_effect=delayed_report):
            key=await start(s,value)
            await asyncio.wait_for(reached.wait(),10)
            engine.pause(key)
            assert engine.get(key)['run']['state']=='pausing'
            cursor=s['store'].snapshot()['cursor'];release.set()
            paused=await wait(engine,key,{'paused','completed','failed'})
            assert paused['run']['state']=='paused',paused['run'].get('error')
            assert [step['state'] for step in paused['run']['steps']]==['completed','pending']
            assert s['calls']==['first']
            reports=[event for event in s['store'].events(cursor) if event['kind']=='task.tests_finished']
            assert reports and all(event['payload']['state']=='pausing' for event in reports)
            assert not any(event['kind']=='task.step_started' for event in s['store'].events(cursor))
            saved=paused['run']['steps'][0]['coding_checkpoint_id']
            value=engine.resume(key);engine.approve(key,value['run']['plan_hash'])
            result=await wait(engine,key,{'completed','failed'})
            assert result['run']['state']=='completed',result['run'].get('error')
            assert result['run']['steps'][0]['coding_checkpoint_id']==saved and s['calls']==['first','second']
            assert (s['source']/s['code']).read_text()==s['initial']
        await engine.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('damage',['file','missing_checkpoint','report','checkpoint_hash'])
def test_pause_refuses_changed_files_missing_checkpoint_or_report(setup,damage):
    async def scenario():
        s=setup;engine=s['engine'];key,value=await paused_first(s)
        if damage=='file':
            path=Path(s['p']['path'])/s['code'];path.write_text(path.read_text()+'\n')
        elif damage=='missing_checkpoint':s['store'].db.execute("DELETE FROM entities WHERE id=?",(value['run']['steps'][0]['coding_checkpoint_id'],))
        elif damage=='report':
            row=s['store'].get('run',key);row['steps'][0]['test_reports'][-1]['tests_run']=999;s['store'].put('run',row)
        else:
            cp=s['store'].get('artifact',value['run']['steps'][0]['coding_checkpoint_id']);cp.pop('is_archived');cp.pop('archived_at');cp['hashes'][s['code']]='a'*64
            s['store'].db.execute('UPDATE entities SET data=? WHERE id=?',(json.dumps(cp),cp['id']))
        value=engine.resume(key)
        with pytest.raises(StoreError):engine.approve(key,value['run']['plan_hash'])
        assert len(s['store'].all('approval'))==1 and s['calls']==['first']
        await engine.close()
    asyncio.run(scenario())


def test_failure_stops_following_steps_after_three_attempts(setup):
    async def scenario():
        s=setup;engine=s['engine'];real=s['inference'];attempts=[]
        async def broken(messages,delta):
            if messages[-1]['content'].startswith('Aufgabe: first'):return await real(messages,delta)
            previous='0' if not attempts else attempts[-1];number='9' if previous!='9' else '8';attempts.append(number)
            prefix='def second(): return ' if s['language']=='python' else 'const second=()=>'
            await delta(json.dumps(dict(summary='Failing',edits=[dict(path=s['code'],old=prefix+previous,new=prefix+number)])));return {}
        engine.inference=broken
        value=draft(s,steps=['first soll 1 liefern.','second soll 2 liefern.','Zusätzliche Arbeit'],coding_step_tests=[[s['tests'][0]],s['tests'],s['tests']])
        key=await start(s,value);result=await wait(engine,key,{'completed','failed'})
        assert result['run']['state']=='failed' and len(attempts)==3
        assert [step['state'] for step in result['run']['steps']]==['completed','failed','pending']
        assert result['run']['steps'][1]['test_reports'][-1]['tests_run']==2
        checkpoints=[r for r in engine.coding.artifacts(key) if r['kind']=='coding_checkpoint'];assert len(checkpoints)==1
        assert (s['source']/s['code']).read_text()==s['initial']
        await engine.close()
    asyncio.run(scenario())


def test_cancel_during_second_step_preserves_first_checkpoint(setup):
    async def scenario():
        s=setup;engine=s['engine'];started=asyncio.Event();real=s['inference']
        async def block(messages,delta):
            if messages[-1]['content'].startswith('Aufgabe: first'):return await real(messages,delta)
            started.set();await asyncio.Event().wait()
        engine.inference=block;key=await start(s);await asyncio.wait_for(started.wait(),5)
        engine.cancel(key);result=await wait(engine,key,{'cancelled','failed'})
        assert result['run']['state']=='cancelled' and result['run']['steps'][0]['coding_checkpoint_id']
        assert result['run']['steps'][1]['state']=='cancelled'
        assert len(engine.coding.review(key)['items'])==1
        await engine.close()
    asyncio.run(scenario())


def test_checkpoint_and_step_completion_roll_back_together(setup):
    async def scenario():
        s=setup;engine=s['engine'];event=s['store']._event
        def fail(kind,*args,**kwargs):
            if kind=='task.coding_checkpoint':raise StoreError('checkpoint event failed')
            return event(kind,*args,**kwargs)
        with patch.object(s['store'],'_event',side_effect=fail):
            key=await start(s);result=await wait(engine,key,{'failed','completed'})
        assert result['run']['state']=='failed' and s['calls']==['first']
        assert not result['run']['steps'][0].get('coding_checkpoint_id') and result['run']['steps'][0]['state']=='failed'
        assert not [r for r in engine.coding.artifacts(key) if r['kind']=='coding_checkpoint']
        assert not [e for e in s['store'].events(0) if e['type']=='task.step_completed']
        assert (s['source']/s['code']).read_text()==s['initial']
        await engine.close()
    asyncio.run(scenario())


def test_budget_end_between_steps_preserves_verified_first_step(setup):
    async def scenario():
        s=setup;engine=s['engine'];key,value=await paused_first(s)
        row=s['store'].get('run',key);row['tool_budget']=row['tool_count'];s['store'].put('run',row)
        value=engine.resume(key);engine.approve(key,value['run']['plan_hash'])
        result=await wait(engine,key,{'budget_exceeded','failed','completed'})
        assert result['run']['state']=='budget_exceeded' and s['calls']==['first']
        assert result['run']['steps'][0]['coding_checkpoint_id'] and result['run']['steps'][1]['state']=='budget_exceeded'
        await engine.close()
    asyncio.run(scenario())


def test_restart_during_second_step_retains_checkpoint_but_never_resumes_automatically(setup):
    async def scenario():
        s=setup;engine=s['engine'];started=asyncio.Event();real=s['inference']
        async def block(messages,delta):
            if messages[-1]['content'].startswith('Aufgabe: first'):return await real(messages,delta)
            started.set();await asyncio.Event().wait()
        engine.inference=block;key=await start(s);await asyncio.wait_for(started.wait(),5)
        await engine.close()
        result=engine.get(key);assert result['run']['state']=='interrupted' and result['run']['steps'][0]['coding_checkpoint_id']
        second=TaskEngine(s['store'],s['backend'],s['w'],s['inference']);second.start()
        await asyncio.sleep(.02);assert second.active is None and s['calls']==['first']
        with pytest.raises(StoreError):second.resume(key)
        assert len(second.coding.review(key)['items'])==1
        await second.close()
    asyncio.run(scenario())


def test_large_logs_are_stored_separately_and_full_report_is_scoped(setup):
    async def scenario():
        s=setup;engine=s['engine'];real=engine.coding.runner if s['language']=='python' else engine.coding.javascript_runner
        class Verbose:
            async def run(self,*args,**kwargs):
                report=await real.run(*args,**kwargs)
                if 'log' in report:report['log']+='\n'+'log '*2000
                return report
        if s['language']=='python':engine.coding.runner=Verbose()
        else:engine.coding.javascript_runner=Verbose()
        key=await start(s);value=await wait(engine,key,{'completed','failed'});assert value['run']['state']=='completed'
        report=value['run']['steps'][0]['test_reports'][-1]
        assert report['log_truncated'] is True and len(report['log'].encode())<=2048
        full=engine.coding.test_report(key,report['report_artifact_id']);assert len(full['log'].encode())>8000
        other=draft(s)
        with pytest.raises(StoreError):engine.coding.test_report(other['run']['id'],report['report_artifact_id'])
        checkpoint=value['run']['steps'][0]['coding_checkpoint_id']
        with pytest.raises(StoreError):engine.coding.test_report(key,checkpoint)
        assert len(json.dumps(value).encode())<1024*1024
        await engine.close()
    asyncio.run(scenario())


def test_private_socket_next_step_preview_test_groups_and_report_boundaries():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='sequence-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir();(source/'calc.py').write_text('def first(): return 0\ndef second(): return 0\n')
            for name,function,n in [('test_first.py','first',1),('test_second.py','second',2)]:
                (source/name).write_text('import unittest\nfrom calc import '+function+'\nclass T(unittest.TestCase):\n def test_value(self): self.assertEqual('+function+'(),'+str(n)+')\n')
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            p=server.workspaces.create(server.workspaces.inspect(str(source))['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='sequence',method=method,params=params)));await writer.drain();return json.loads(await reader.readline())
            try:
                groups=[['test_first.py'],['test_first.py','test_second.py']]
                created=await rpc('task_create',title='Folge',steps=['first soll 1 liefern.','second soll 2 liefern.'],workspace_id=p['id'],coding=True,focused_context=True,write_paths=['calc.py'],test_paths=groups[-1],coding_step_tests=groups)
                assert created['ok'];run=created['result']['run'];before=server.store.events(0)
                preview=await rpc('task_context_preview',run_id=run['id']);assert preview['ok']
                assert preview['result']['step_index']==0 and {r['path'] for r in preview['result']['lookup']['files']}=={'calc.py','test_first.py'}
                approval=await rpc('task_approval_preview',run_id=run['id']);assert approval['ok'] and approval['result']['coding_step_tests']==groups
                assert approval['result']['tool_budget']==56 and preview['result']['plan_hash']==run['plan_hash']
                assert not server.store.all('approval') and before==server.store.events(0)
                assert not (await rpc('task_context_preview',run_id=run['id'],step_index=500))['ok']
                assert not (await rpc('task_test_report',run_id=run['id'],artifact_id=run['plan_id']))['ok']
                assert not (await rpc('task_sequence_resume',run_id=run['id']))['ok']
                await rpc('task_cancel',run_id=run['id'])
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
