import asyncio
import json
from pathlib import Path
from unittest.mock import patch
import pytest
from coordination import locked,BusyError
from local_agent.store import Store,StoreError
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces
from local_agent.chat import ChatEngine,SYSTEM,INPUT_BYTES,MAX_OUTPUT


@pytest.fixture
def setup(tmp_path):
    root=tmp_path.resolve();backend=root/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
    store=Store(root/'data');workspaces=Workspaces(store.root)
    yield backend,store,workspaces
    store.close()


async def answer(messages,delta):
    await delta('Antwort 🟣');return {'eval_count':3,'done_reason':'stop'}


async def until(condition):
    for _ in range(200):
        if condition():return
        await asyncio.sleep(0.005)
    raise AssertionError('state not reached')


def create(engine,steps=None,**kwargs):
    return engine.create('Testplan',steps or ['Erste Analyse','Zweite Analyse'],**kwargs)['run']['id']


def test_approval_queue_order_is_enqueue_order_and_results_are_not_verification(setup):
    async def scenario():
        backend,store,workspaces=setup;seen=[]
        async def infer(messages,delta):seen.append(messages);return await answer(messages,delta)
        engine=TaskEngine(store,backend,workspaces,infer)
        a=create(engine);b=create(engine,steps=['Andere Aufgabe'])
        assert not engine._queued() and not seen
        engine.approve(b);engine.approve(a);engine.approve(a)
        assert [r['id'] for r in engine._queued()]==[b,a]
        assert engine.get(a)['queue_position']==2
        assert len(store.all('approval'))==2
        engine.start();await until(lambda:store.get('run',a)['state']=='completed')
        assert len(seen)==3 and 'Andere Aufgabe' in seen[0][-1]['content']
        assert 'Antwort 🟣' in seen[-1][-1]['content']
        run=engine.get(a)['run']
        assert run['verification']=='not_checked' and run['tests']=='not_run'
        assert run['tool_count']==2 and run['used_seconds']>0
        assert all(s['state']=='completed' and s['metrics']['eval_count']==3 for s in run['steps'])
        assert store.all('tool_call')[0]['state']=='completed'
        store.archive_run(a);store.archive_conversation(run['conversation_id'])
        assert engine.get(a)['run']['is_archived'] and engine.get(a)['run']['conversation_is_archived']
        await engine.close()
    asyncio.run(scenario())


def test_pause_finishes_current_step_then_requires_new_approval_and_skips_checkpoint(setup):
    async def scenario():
        backend,store,workspaces=setup;gate=asyncio.Event();count=0
        async def slow(messages,delta):
            nonlocal count
            count+=1;await delta('Zwischenstand');await gate.wait();return {}
        engine=TaskEngine(store,backend,workspaces,slow);run_id=create(engine)
        engine.approve(run_id);engine.start();await until(lambda:count==1)
        engine.pause(run_id);engine.pause(run_id);gate.set()
        await until(lambda:store.get('run',run_id)['state']=='paused')
        assert count==1 and engine.get(run_id)['run']['steps'][0]['state']=='completed'
        with locked(backend/'state/job.lock'):pass
        engine.resume(run_id)
        assert store.get('run',run_id)['state']=='awaiting_approval'
        await asyncio.sleep(.02);assert count==1
        engine.approve(run_id);await until(lambda:store.get('run',run_id)['state']=='completed')
        assert count==2 and len(store.all('approval'))==2
        await engine.close()
    asyncio.run(scenario())


def test_pending_pause_cancel_idempotence_and_archive_guards(setup):
    backend,store,workspaces=setup;engine=TaskEngine(store,backend,workspaces,answer);run_id=create(engine)
    with pytest.raises(StoreError):store.archive_run(run_id)
    with pytest.raises(StoreError):store.archive_conversation(engine.get(run_id)['run']['conversation_id'])
    engine.approve(run_id);engine.pause(run_id)
    assert not engine._queued() and store.get('run',run_id)['state']=='paused'
    engine.cancel(run_id);before=len(store.events());engine.cancel(run_id)
    assert len(store.events())==before and store.get('run',run_id)['state']=='cancelled'
    store.archive_run(run_id)
    with pytest.raises(StoreError):engine.resume(run_id)


def test_cancel_active_keeps_unicode_partial_and_unlocks(setup):
    async def scenario():
        backend,store,workspaces=setup
        async def slow(messages,delta):await delta('Teilantwort 🟣');await asyncio.sleep(60)
        engine=TaskEngine(store,backend,workspaces,slow);run_id=create(engine)
        engine.approve(run_id);engine.start()
        await until(lambda:engine.executing)
        await asyncio.sleep(.01);engine.cancel(run_id)
        await until(lambda:store.get('run',run_id)['state']=='cancelled')
        assert engine.get(run_id)['run']['steps'][0]['output']=='Teilantwort 🟣'
        assert any(e['kind']=='task.delta' and e['payload']['delta']=='Teilantwort 🟣' for e in store.events())
        with locked(backend/'state/job.lock'):pass
        assert len(store.all('tool_call'))==1
        await engine.close()
    asyncio.run(scenario())


def test_cancel_before_worker_first_step_still_releases_locks(setup):
    async def scenario():
        backend,store,workspaces=setup;engine=TaskEngine(store,backend,workspaces,answer);run_id=create(engine)
        engine.approve(run_id);engine.start()
        # Let scheduler reserve locks and enqueue the worker, then cancel before its first step.
        await asyncio.sleep(0)
        assert engine.active==run_id
        engine.cancel(run_id)
        await until(lambda:store.get('run',run_id)['state']=='cancelled')
        with locked(backend/'state/job.lock'):pass
        await engine.close()
    asyncio.run(scenario())


def test_chat_and_legacy_locks_serialize_queue_without_dropping_it(setup):
    async def scenario():
        backend,store,workspaces=setup;gate=asyncio.Event()
        async def slow(messages,delta):await gate.wait();return await answer(messages,delta)
        chat=ChatEngine(store,backend,slow);c=chat.create();chat.send(c['id'],'Hallo')
        engine=TaskEngine(store,backend,workspaces,answer);run_id=create(engine)
        engine.approve(run_id);engine.start();await asyncio.sleep(.03)
        assert store.get('run',run_id)['state']=='queued'
        gate.set();await chat.task
        engine.wake.set();await until(lambda:store.get('run',run_id)['state']=='completed')
        await engine.close();await chat.close()
    asyncio.run(scenario())


def test_recovery_marks_queued_and_running_interrupted_without_automatic_restart(setup):
    async def scenario():
        backend,store,workspaces=setup
        async def slow(messages,delta):await delta('Erhalten');await asyncio.sleep(60)
        engine=TaskEngine(store,backend,workspaces,slow);a=create(engine);b=create(engine)
        engine.approve(a);engine.approve(b);engine.start();await until(lambda:engine.executing);await asyncio.sleep(.01)
        await engine.close()
        recovered=TaskEngine(store,backend,workspaces,answer)
        assert store.get('run',a)['state']=='interrupted'
        assert store.get('run',b)['state']=='interrupted'
        assert recovered.get(a)['run']['steps'][0]['output']=='Erhalten'
        recovered.start();await asyncio.sleep(.03)
        assert recovered.active is None and not recovered._queued()
        with pytest.raises(StoreError):recovered.resume(a)
        await recovered.close()
    asyncio.run(scenario())


@pytest.mark.parametrize('failure',['error','tokens','bytes','timeout','tool_budget'])
def test_failures_and_budget_limits_stop_without_automatic_retry(setup,failure):
    async def scenario():
        backend,store,workspaces=setup;count=0
        async def bounded(messages,delta):
            nonlocal count
            count+=1;await delta('Anfang')
            if failure=='error':raise OSError('do not expose private details')
            if failure=='bytes':await delta('x'*(MAX_OUTPUT+1))
            if failure=='timeout':raise asyncio.TimeoutError()
            return {'done_reason':'length'}
        engine=TaskEngine(store,backend,workspaces,bounded);r=create(engine)
        if failure=='tool_budget':
            row=store.get('run',r);row['tool_budget']=0;store.put('run',row)
        engine.approve(r);engine.start()
        await until(lambda:store.get('run',r)['state'] in {'failed','budget_exceeded'})
        run=engine.get(r)['run']
        assert run['state']==('failed' if failure=='error' else 'budget_exceeded')
        assert count==(0 if failure=='tool_budget' else 1)
        assert 'private details' not in (run['error'] or '')
        assert run['steps'][1]['state']=='pending'
        await engine.close()
    asyncio.run(scenario())


def test_project_paths_use_frozen_filter_and_real_context_is_bounded(setup,tmp_path):
    async def scenario():
        backend,store,workspaces=setup;source=tmp_path.resolve()/'source';source.mkdir()
        (source/'code.py').write_text('VALUE = 2718\n'+'# text\n'*1000)
        (source/'.local-agent-ignore').write_text('hidden.txt\n');(source/'hidden.txt').write_text('not included')
        project=workspaces.create(workspaces.inspect(str(source))['ticket'],True);seen=[]
        async def infer(messages,delta):seen.extend(messages);return await answer(messages,delta)
        engine=TaskEngine(store,backend,workspaces,infer)
        with pytest.raises(StoreError):create(engine,workspace_id=project['id'],paths=['hidden.txt'])
        run_id=create(engine,steps=['Erkläre VALUE'],workspace_id=project['id'].upper(),paths=['code.py'])
        engine.approve(run_id);engine.start();await until(lambda:store.get('run',run_id)['state']=='completed')
        run=engine.get(run_id)['run'];context=run['steps'][0]['context'][0]
        assert '2718' in context['excerpt'] and context['truncated'] and run['tool_count']==2
        assert context['excerpt'] in seen[-1]['content']
        assert sum(len(m['content'].encode()) for m in seen)<=INPUT_BYTES
        assert str(source) not in seen[-1]['content']
        await engine.close()
    asyncio.run(scenario())


def test_invalid_parameters_and_modified_plan_never_grant_execution(setup):
    async def scenario():
        backend,store,workspaces=setup;engine=TaskEngine(store,backend,workspaces,answer)
        for kwargs in [dict(budget_seconds=True),dict(budget_seconds=800),dict(paths=['../secret']),dict(paths=[{}]),dict(workspace_id=False),dict(workspace_id='')]:
            with pytest.raises(StoreError):create(engine,**kwargs)
        for steps in [[],['x']*9,['🟣'*400]]:
            with pytest.raises(StoreError):engine.create('title',steps)
        run_id=create(engine);engine.approve(run_id)
        plan=store.get('plan',engine.get(run_id)['run']['plan_id']);plan['capabilities']['execute']=True;store.put('plan',plan)
        engine.start();await until(lambda:store.get('run',run_id)['state']=='failed')
        assert not store.all('tool_call')
        await engine.close()
    asyncio.run(scenario())


def test_creation_and_approval_roll_back_with_events(setup):
    backend,store,workspaces=setup;engine=TaskEngine(store,backend,workspaces,answer)
    with patch.object(store,'_event',side_effect=RuntimeError('injected')),pytest.raises(RuntimeError):create(engine)
    assert not store.all('run') and not store.all('plan') and not store.all('conversation')
    run_id=create(engine)
    with patch.object(store,'_event',side_effect=RuntimeError('injected')),pytest.raises(RuntimeError):engine.approve(run_id)
    assert not store.all('approval') and store.get('run',run_id)['state']=='awaiting_approval'


def test_explicit_long_budget_and_real_deadline_enforcement(setup):
    async def scenario():
        backend,store,workspaces=setup
        async def slow(messages,delta):await delta('Gespeichert');await asyncio.sleep(60)
        engine=TaskEngine(store,backend,workspaces,slow)
        long_id=create(engine,budget_seconds=7200)
        assert engine.get(long_id)['run']['budget_seconds']==7200
        engine.cancel(long_id)
        run_id=create(engine);row=store.get('run',run_id);row['used_seconds']=599.99;store.put('run',row)
        engine.approve(run_id);engine.start()
        await until(lambda:store.get('run',run_id)['state']=='budget_exceeded')
        assert engine.get(run_id)['run']['steps'][0]['output']=='Gespeichert'
        assert store.get('run',run_id)['used_seconds']>=600
        await engine.close()
    asyncio.run(scenario())


def test_model_output_is_data_and_cannot_request_shell_or_modify_budget(setup):
    async def scenario():
        backend,store,workspaces=setup
        raw='{"tool":"shell","argv":["touch","anything"],"budget_seconds":999999}'
        async def malicious(messages,delta):await delta(raw);return {}
        engine=TaskEngine(store,backend,workspaces,malicious)
        run_id=create(engine,steps=['Erklären']);engine.approve(run_id);engine.start()
        await until(lambda:store.get('run',run_id)['state']=='completed')
        assert engine.get(run_id)['run']['steps'][0]['output']==raw
        assert {c['kind'] for c in store.all('tool_call')}=={'inference'}
        assert store.get('run',run_id)['budget_seconds']==600
        assert not (backend/'anything').exists()
        await engine.close()
    asyncio.run(scenario())


def test_queue_api_uses_real_ndjson_arrays_events_and_archive(tmp_path):
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='tasks-',dir='/private/tmp') as directory:
            root=Path(directory);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch()
            service=ArchiveServer(root/'data',backend_root=backend);await service.start()
            service.tasks.inference=answer
            reader,writer=await asyncio.open_unix_connection(str(service.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='native',method=method,params=params)));await writer.drain()
                return json.loads(await reader.readline())
            try:
                created=await rpc('task_create',title='Prüfung 🟣',steps=['Erste Frage','Folgefrage'])
                run_id=created['result']['run']['id'].upper()
                assert created['result']['run']['state']=='awaiting_approval'
                assert not (await rpc('task_approve',run_id=run_id,execute=True))['ok']
                assert (await rpc('task_approve',run_id=run_id))['ok']
                await until(lambda:service.store.get('run',run_id)['state']=='completed')
                result=await rpc('task_get',run_id=run_id)
                assert result['result']['run']['steps'][-1]['output']=='Antwort 🟣'
                summary=(await rpc('desktop_list',kind='conversation'))['result']['items'][0]
                assert summary['mode']=='task'
                assert (await rpc('archive_run',run_id=run_id))['ok']
                assert not (await rpc('task_list'))['result']['items']
                assert (await rpc('task_get',run_id=run_id))['result']['run']['is_archived']
                delta=next(e for e in service.store.events() if e['kind']=='task.delta')
                assert delta['payload']['step_id'] and delta['payload']['run_id']==run_id.lower()
            finally:
                writer.close();await writer.wait_closed();await service.close()
    asyncio.run(scenario())


def test_crash_recovery_closes_inflight_tool_and_keeps_output_atomically(setup):
    backend,store,workspaces=setup;engine=TaskEngine(store,backend,workspaces,answer)
    run_id=create(engine);row=store.get('run',run_id);row['state']='running'
    row['steps'][0].update(state='running',output='Zwischenstand');store.put('run',row)
    call=store.put('tool_call',dict(run_id=run_id,kind='inference',state='started'))
    recovered=TaskEngine(store,backend,workspaces,answer)
    assert recovered.get(run_id)['run']['steps'][0]['output']=='Zwischenstand'
    assert store.get('tool_call',call['id'])['state']=='interrupted'
    assert store.get('run',run_id)['state']=='interrupted'
