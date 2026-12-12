"""Durable, explicitly approved FIFO analysis plans; no project execution.

The broker chooses each operation from the approved plan. Model output is only
text and cannot request tools, change permissions, or mutate a plan.
"""
import asyncio
import hashlib
import hmac
import json
import time
from contextlib import ExitStack
from pathlib import Path
from .workflows import Workflows,validate_reference
from .models import validate_model, model_snapshot, check_snapshot, infer
from .task_progress import progress, CHECKPOINT_LABELS
from .chat import MODEL, SYSTEM, INPUT_BYTES, MAX_OUTPUT, clip, ollama, ChatBudgetExceeded, DOCUMENT_RULE, source_records, citation_warning
from .store import StoreError, ACTIVE, TERMINAL, now, uid, identifier, serialize
from coordination import locked, BusyError
from . import focused_coding as focused
from . import coding_sequence as sequence

MAX_STEPS=8
MAX_PENDING=50
CAPABILITIES=dict(write_workspace=False,execute=False,web=False,cloud=False)


def plan_hash(plan):
    return hashlib.sha256(serialize(plan).encode()).hexdigest()


class TaskEngine:
    def __init__(self,store,backend_root,workspaces,inference=ollama,documents=None):
        self.store=store;self.root=Path(backend_root);self.workspaces=workspaces;self.inference=inference
        from .coding import Coding
        self.coding=Coding(self)
        self.documents=documents
        self.worker=None;self.scheduler=None;self.active=None;self.executing=False
        self.queue_blocked=False
        self.stopping=False;self.cancel_requested=False;self.wake=asyncio.Event()
        # Called only by the singleton service. Never silently resume queued work.
        for row in self.store.all('run'):
            if row.get('mode')=='task' and row['state'] in {'running','queued','pausing','cancelling'}:
                for step in row['steps']:
                    if step['state']=='running':step['state']='interrupted'
                row.update(state='interrupted',finished_at=now(),error='Dienst unterbrochen. Ergebnisse bleiben erhalten; kein automatischer Neustart.')
                with self.store.transaction():
                    for old in self.store.db.execute("SELECT id,data FROM entities WHERE kind='tool_call' AND json_extract(data,'$.run_id')=? AND json_extract(data,'$.state')='started'",(row['id'],)).fetchall():
                        call=json.loads(old['data']);call.update(state='interrupted',finished_at=now())
                        self.store.db.execute('UPDATE entities SET data=? WHERE id=?',(serialize(call),old['id']))
                    self._write_in_transaction(row,'interrupted')

    def start(self):
        if self.scheduler is None:self.scheduler=asyncio.create_task(self._schedule())

    def _run(self,run_id):
        row=self.store.get('run',run_id)
        if row.get('mode')!='task':raise StoreError('Keine geplante Analyseaufgabe.')
        return row

    def _save(self,run,event=None,delta=None,step_id=None,coding_checkpoint=None):
        # Awaited tools hold an older run object. Preserve control requests before
        # every nonterminal write, including returned test reports and progress.
        # Terminal handlers must still be able to persist cancellation/failure.
        if run['state'] in {'running','pausing'}:
            self._preserve_control(run)
        value=dict(run);value.pop('is_archived',None);value.pop('archived_at',None)
        value['updated_at']=now()
        if self.active==run['id'] and hasattr(self,'started'):
            value['used_seconds']=self.base_used+max(0,time.monotonic()-self.started)
            run['used_seconds']=value['used_seconds']
        checkpoint=None
        if event in CHECKPOINT_LABELS:
            checkpoint=dict(id=uid(),kind=event,label=CHECKPOINT_LABELS[event],created_at=now(),
                completed_steps=sum(s['state']=='completed' for s in run['steps']),
                current_step=run.get('current_step'),tests=run['tests'],tool_count=run['tool_count'])
            value['checkpoints']=(run.get('checkpoints',[])+[checkpoint])[-32:]
        with self.store.transaction():
            if coding_checkpoint is not None:
                self.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(coding_checkpoint['id'],'artifact',serialize(coding_checkpoint)))
            self.store.db.execute("UPDATE entities SET data=?,state=? WHERE id=? AND kind='run'",
                                  (serialize(value),value['state'],value['id']))
            if event:
                payload=dict(run_id=run['id'],conversation_id=run['conversation_id'],state=run['state'])
                if delta is not None:payload.update(delta=delta,step_id=step_id)
                self.store._event('task.'+event,payload,run['id'])
            if checkpoint:self.store._event('task.checkpoint',dict(run_id=run['id'],checkpoint_id=checkpoint['id']),run['id'])
            if coding_checkpoint is not None:self.store._event('task.coding_checkpoint',dict(run_id=run['id'],step_id=step_id,checkpoint_id=coding_checkpoint['id']),run['id'])
        if checkpoint:run['checkpoints']=value['checkpoints']

    def create(self,title,steps,workspace_id=None,paths=None,budget_seconds=600,coding=False,write_paths=None,test_paths=None,document_ids=None,model=MODEL,new_paths=None,workflow_id=None,workflow_revision=None,context_paths=None,dependency_paths=None,coding_language=None,focused_context=None,coding_step_tests=None,static_typecheck=None,build_check=None):
        if not isinstance(title,str) or not title.strip() or len(title.encode())>160:
            raise StoreError('Bitte einen kurzen Aufgabentitel eingeben (höchstens 160 UTF-8-Bytes).')
        if not isinstance(steps,list) or not 1<=len(steps)<=MAX_STEPS or any(not isinstance(s,str) or not s.strip() or len(s.encode())>1200 for s in steps):
            raise StoreError('Bitte ein bis acht kurze Planschritte eingeben; höchstens 1.200 UTF-8-Bytes je Schritt.')
        if type(budget_seconds) is not int or budget_seconds not in {600,7200}:
            raise StoreError('Nur Standard (10 Minuten) oder ausdrücklich gewählter Langlauf (2 Stunden).')
        paths=[] if paths is None else paths
        if not isinstance(paths,list) or len(paths)>4 or any(not isinstance(p,str) or len(p)>1024 for p in paths) or len(set(paths))!=len(paths):
            raise StoreError('Bis zu vier ausdrücklich ausgewählte Projektdateien sind erlaubt.')
        if workspace_id is not None:
            workspace_id=identifier(workspace_id)
            # Validate each requested file against the complete frozen manifest,
            # not merely the visible first page. No file content read at creation.
            workspace,manifest,policies=self.workspaces._data(workspace_id)
            allowed={r['path'] for r in manifest['rows'] if not r['excluded']}
            if any(p not in allowed for p in paths):raise StoreError('Eine Datei ist nicht für den Projektkontext erlaubt.')
        elif paths:raise StoreError('Dateien benötigen eine ausdrücklich gewählte Projektkopie.')
        if document_ids is not None:
            if not isinstance(document_ids,list) or len(document_ids)>4:raise StoreError('Bis zu vier Bibliotheksdateien auswählen.')
            document_ids=[identifier(i) for i in document_ids]
            if len(set(document_ids))!=len(document_ids):raise StoreError('Dokumente doppelt ausgewählt.')
            if document_ids and (self.documents is None or coding):raise StoreError('Dokumentkontext ist für Analyseaufgaben verfügbar, nicht für das erste Python-Reparaturprofil.')
            for document_id in document_ids:self.documents.sections(document_id)
        if type(coding) is not bool:raise StoreError('Ungültige Coding-Auswahl.')
        snapshot=model_snapshot(self.store,model,'coding' if coding else 'analysis')
        grant=None
        if coding:
            if paths:raise StoreError('Coding benötigt getrennte Code-/Testauswahl.')
            if coding_step_tests is None and len(steps)!=1:raise StoreError('Mehrere Coding-Schritte benötigen ausdrücklich zugeordnete Schritttests.')
            if coding_step_tests is not None and (focused_context is not True or workflow_id is not None):raise StoreError('Coding-Folgen benötigen ausdrücklich Ausschnitte und einen freien Plan ohne bisheriges Rezept.')
            if coding_language in ('javascript','typescript') and workflow_id is not None:raise StoreError('Bisherige Python-Rezepte nicht als Node-Freigabe verwenden; freien Auftrag erstellen.')
            grant=self.coding.prepare(workspace_id,write_paths,test_paths,steps[0].strip(),new_paths,context_paths,dependency_paths,'python' if coding_language is None else coding_language,False if focused_context is None else focused_context,False if static_typecheck is None else static_typecheck,False if build_check is None else build_check)
            if coding_step_tests is not None:
                grant=sequence.wrap(grant,coding_step_tests,len(steps))
                for instruction,group in zip(steps,grant['step_tests']):
                    self.coding.focused_lookup(dict(coding=sequence.base(grant),instructions=[instruction.strip()],workspace_id=workspace_id,execution_tests=group),grant['initial'])
            paths=grant['write_paths']+grant['test_paths']
        elif write_paths is not None or test_paths is not None or new_paths is not None or context_paths is not None or dependency_paths is not None or coding_language is not None or focused_context is not None or coding_step_tests is not None or static_typecheck is not None or build_check is not None:raise StoreError('Schreib-, Test- oder zusätzliche Coding-Lesefreigaben benötigen einen Coding-Auftrag.')
        plan=dict(id=uid(),title=title.strip(),instructions=[s.strip() for s in steps],
                  workspace_id=workspace_id,paths=paths,budget_seconds=budget_seconds,
                  capabilities=dict(CAPABILITIES,read_workspace=bool(paths)),model=model)
        if snapshot is not None:plan.update(model_profile=snapshot,model_title=snapshot['title'])
        if grant:
            plan['coding']=grant
            plan['capabilities']=self.coding.validate(plan)
        if workspace_id and workspace.get('practice'):
            plan['practice']=workspace['practice']
        if document_ids is not None:
            plan['document_ids']=document_ids
            if document_ids:plan['capabilities']['read_documents']=True
        if workflow_id is not None:
            plan['workflow']=Workflows(self.store).reference(workflow_id,workflow_revision,plan['title'],plan['instructions'],coding,plan)
        elif workflow_revision is not None:raise StoreError('Rezeptrevision benötigt eine Rezept-ID.')
        run_id=uid();conversation_id=uid()
        conversation=dict(id=conversation_id,mode='task',title=plan['title'],created_at=now())
        run=dict(id=run_id,mode='task',title=plan['title'],conversation_id=conversation_id,plan_id=plan['id'],
                 state='awaiting_approval',created_at=now(),plan_hash=plan_hash(plan),approved_hash=None,
                 budget_seconds=budget_seconds,used_seconds=0,tool_budget=len(steps)*(1+len(paths)),tool_count=0,
                 model=model,verification='not_checked',tests='not_run',error=None,
                 steps=[dict(id=uid(),instruction=s,state='pending',output='',metrics={},context=[]) for s in plan['instructions']])
        if snapshot is not None:run.update(model_profile=snapshot,model_title=snapshot['title'])
        if grant:run['tool_budget']=self.coding.budget_for(plan)
        elif document_ids:run['tool_budget']+=len(steps)*len(document_ids)
        with self.store.transaction():
            if model_snapshot(self.store,model,'coding' if coding else 'analysis')!=snapshot:raise StoreError('Modellprofil inzwischen geändert. Neu auswählen.')
            if workflow_id is not None:Workflows(self.store).require(workflow_id,workflow_revision)
            pending=self.store.db.execute("SELECT COUNT(*) FROM entities WHERE kind='run' AND json_extract(data,'$.mode')='task' AND state IN ('awaiting_approval','queued','running','paused','pausing','cancelling')").fetchone()[0]
            if pending>=MAX_PENDING:raise StoreError('Bis zu 50 offene Aufgaben. Zuerst Aufgaben abschließen oder abbrechen.')
            for kind,value in [('conversation',conversation),('plan',plan),('run',run)]:
                self.store.db.execute('INSERT INTO entities(id,kind,data,state,conversation_id) VALUES(?,?,?,?,?)',
                    (value['id'],kind,serialize(value),value.get('state'),value.get('conversation_id')))
            self.store._event('task.created',dict(run_id=run_id,conversation_id=conversation_id),run_id)
        return self.get(run_id)

    def _plan(self,run):
        plan=self.store.get('plan',run['plan_id'])
        plan.pop('is_archived',None);plan.pop('archived_at',None)
        if plan_hash(plan)!=run['plan_hash']:raise StoreError('Planspezifikation verändert. Bitte eine neue Aufgabe erstellen.')
        capabilities=self.coding.validate(plan) if plan.get('coding') else dict(CAPABILITIES,read_workspace=bool(plan['paths']))
        if plan.get('document_ids'):capabilities['read_documents']=True
        if plan.get('workflow') is not None:validate_reference(plan['workflow'],plan)
        if plan['capabilities']!=capabilities:
            raise StoreError('Diese Aufgabe darf keine zusätzlichen Rechte verwenden.')
        if len(plan['instructions'])!=len(run['steps']) or any(a!=b['instruction'] for a,b in zip(plan['instructions'],run['steps'])):
            raise StoreError('Planschritte stimmen nicht mit der Freigabe überein.')
        if (run['budget_seconds']!=plan['budget_seconds'] or run['model']!=check_snapshot(self.store,plan.get('model',MODEL),plan.get('model_profile'),'coding' if plan.get('coding') else 'analysis') or
                not 0<=run['tool_budget']<=(self.coding.budget_for(plan) if plan.get('coding') else len(plan['instructions'])*(1+len(plan['paths'])+len(plan.get('document_ids',[]))))):
            raise StoreError('Ausführungsgrenzen stimmen nicht mit dem geprüften Plan überein.')
        if run.get('model_profile')!=plan.get('model_profile'):raise StoreError('Ausführungsprofil stimmt nicht mit dem freigegebenen Plan überein.')
        return plan

    def approval_preview(self,run_id):
        run=self._run(run_id);plan=self._plan(run)
        if run['state']!='awaiting_approval' or run['is_archived'] or self.store.get('conversation',run['conversation_id'])['is_archived']:
            raise StoreError('Für diesen Auftrag liegt keine offene Freigabe vor.')
        workspace=None
        if plan['workspace_id']:
            row,_,_=self.workspaces._data(plan['workspace_id'])
            workspace={key:row[key] for key in ('id','name','path','source')}
        grant=plan.get('coding') or {};profile=plan.get('model_profile')
        provider=profile['provider'] if profile else 'ollama'
        return dict(version=1,run_id=run['id'],plan_id=plan['id'],plan_hash=run['plan_hash'],title=run['title'],
                    workspace=workspace,instructions=plan['instructions'],read_paths=plan['paths']+[r['path'] for r in grant.get('build_modules',[])],
                    write_paths=grant.get('write_paths',[]),new_paths=grant.get('new_paths',[]),test_paths=grant.get('test_paths',[]),
                    document_ids=plan.get('document_ids',[]),provider=provider,
                    endpoint='127.0.0.1:1234' if provider=='lmstudio' else '127.0.0.1:11436',
                    model_name=profile['model_name'] if profile else plan['model'],
                    model_title=plan.get('model_title',plan['model']),
                    budget_seconds=run['budget_seconds'],remaining_seconds=max(0,run['budget_seconds']-run['used_seconds']),
                    tool_budget=run['tool_budget'],remaining_tools=max(0,run['tool_budget']-run['tool_count']),
                    max_attempts=grant.get('max_attempts',0),execution_profile=grant.get('profile','text-only'),
                    context_files=grant.get('context_files',[]),build_modules=grant.get('build_modules',[]),
                    test_dependencies=grant.get('test_dependencies',[]),test_layout=grant.get('test_layout',[]),
                    focused_context=focused.enabled(grant) or sequence.enabled(grant),coding_step_tests=grant.get('step_tests',[]),
                    type_check='required' if grant and self.coding.is_checked(grant) else 'not_run' if grant and self.coding.is_typescript(grant) else None,checker=grant.get('checker'),build_profile=grant.get('build_profile'),
                    capabilities=plan['capabilities'],input_bytes=INPUT_BYTES,output_tokens=1024)

    def approve(self,run_id,expected_plan_hash=None):
        pending=self._run(run_id)
        if pending['state']=='awaiting_approval':
            plan=self._plan(pending)
            if sequence.enabled(plan.get('coding',{})):
                expected=sequence.expected(self.store,pending,plan,sequence.next_index(pending));self.coding.snapshot(plan,expected)
            elif focused.enabled(plan.get('coding',{})):self.coding.snapshot(plan,plan['coding']['hashes'])
            if plan.get('coding') and self.coding.context_records(plan['coding']):self.coding.context_snapshot(plan)
        with self.store.transaction():
            run=self._run(run_id)
            if expected_plan_hash is not None:
                if (not isinstance(expected_plan_hash,str) or len(expected_plan_hash)!=64 or
                    any(c not in '0123456789abcdef' for c in expected_plan_hash) or
                    not hmac.compare_digest(expected_plan_hash,run['plan_hash'])):
                    raise StoreError('Die angezeigte Freigabe passt nicht zum aktuellen Plan. Erneut prüfen.')
            if run['state']!='awaiting_approval' and run['approved_hash']==run['plan_hash']:return self.get(run_id)
            if run['state']!='awaiting_approval' or run['is_archived'] or self.store.get('conversation',run['conversation_id'])['is_archived']:
                raise StoreError('Diese Aufgabe kann gerade nicht freigegeben werden.')
            plan=self._plan(run)
            approval=dict(id=uid(),run_id=run['id'],plan_hash=run['plan_hash'],state='approved',
                          capabilities=plan['capabilities'],budget_seconds=run['budget_seconds'],created_at=now())
            self.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(approval['id'],'approval',serialize(approval)))
            order=self.store.db.execute('SELECT COALESCE(MAX(seq),0)+1 FROM events').fetchone()[0]
            run.update(state='queued',approved_hash=run['plan_hash'],approval_id=approval['id'],error=None,queue_order=order)
            self._write_in_transaction(run,'queued')
        self.wake.set();return self.get(run_id)

    def _write_in_transaction(self,run,event):
        value=dict(run);value.pop('is_archived',None);value.pop('archived_at',None);value['updated_at']=now()
        self.store.db.execute("UPDATE entities SET data=?,state=? WHERE kind='run' AND id=?",(serialize(value),value['state'],run['id']))
        self.store._event('task.'+event,dict(run_id=run['id'],conversation_id=run['conversation_id'],state=run['state']),run['id'])

    def pause(self,run_id):
        with self.store.transaction():
            run=self._run(run_id)
            if run['state'] in {'paused','pausing'}:return self.get(run_id)
            if run['state'] not in {'queued','running'}:raise StoreError('Nur wartende oder laufende Aufgaben können pausiert werden.')
            run['state']='pausing' if run['state']=='running' else 'paused'
            self._write_in_transaction(run,run['state'])
        self.wake.set();return self.get(run_id)

    def resume(self,run_id):
        with self.store.transaction():
            run=self._run(run_id)
            if run['state']=='awaiting_approval':return self.get(run_id)
            if run['state']!='paused':raise StoreError('Nur pausierte Aufgaben lassen sich nach erneuter Prüfung fortsetzen.')
            run.update(state='awaiting_approval',approved_hash=None)
            self._write_in_transaction(run,'review_required')
        return self.get(run_id)

    def cancel(self,run_id):
        with self.store.transaction():
            run=self._run(run_id)
            if run['state'] in TERMINAL:return self.get(run_id)
            if self.active==run['id']:
                run['state']='cancelling';self.cancel_requested=True
                self._write_in_transaction(run,'cancelling')
            else:
                run.update(state='cancelled',finished_at=now())
                self._write_in_transaction(run,'cancelled')
        if self.active==run['id'] and self.worker and self.executing:self.worker.cancel()
        self.wake.set();return self.get(run_id)

    def get(self,run_id):
        run=self._run(run_id);plan=self._plan(run)
        run['conversation_is_archived']=self.store.get('conversation',run['conversation_id'])['is_archived']
        if self.active==run['id'] and self.executing and hasattr(self,'started'):
            run['used_seconds']=self.base_used+max(0,time.monotonic()-self.started)
        queue=[r['id'] for r in self._queued()]
        position=queue.index(run['id'])+1 if run['id'] in queue else None
        return dict(run=run,plan=plan,queue_position=position,progress=progress(self,run,plan,position),
                    cursor=self.store.db.execute('SELECT COALESCE(MAX(seq),0) FROM events').fetchone()[0])

    def list(self):
        rows=self.store.db.execute("""SELECT e.* FROM entities e JOIN entities c ON c.id=e.conversation_id
            WHERE e.kind='run' AND e.is_archived=0 AND c.is_archived=0 AND json_extract(e.data,'$.mode')='task'
            ORDER BY CASE WHEN e.state IN ('running','pausing','cancelling') THEN 0 WHEN e.state='queued' THEN 1
                     WHEN e.state IN ('awaiting_approval','paused') THEN 2 ELSE 3 END,
                     CASE WHEN e.state='queued' THEN json_extract(e.data,'$.queue_order') END, e.rowid DESC LIMIT 100""")
        queue=[r['id'] for r in self._queued()]
        items=[]
        for row in rows:
            run=self.store._value(row)
            items.append(dict(id=run['id'],title=run['title'],state=run['state'],created_at=run['created_at'],
                completed_steps=sum(s['state']=='completed' for s in run['steps']),total_steps=len(run['steps']),
                queue_position=(queue.index(run['id'])+1 if run['id'] in queue else None)))
        return dict(items=items,active_run_id=self.active)

    def _queued(self):
        return sorted((r for r in self.store.queued(200) if r.get('mode')=='task'),key=lambda r:r.get('queue_order',0))

    async def _schedule(self):
        while not self.stopping:
            self.wake.clear()
            blocked=False
            if self.active is None:
                candidates=self._queued()
                if candidates:
                    run=candidates[0];reservation=ExitStack()
                    try:
                        reservation.enter_context(locked(self.root/'state/job.lock'))
                        reservation.enter_context(locked(self.root/'logs/ui-turn.lock'))
                    except BusyError:reservation.close();blocked=True
                    else:
                        try:
                            with self.store.transaction():
                                current=self._run(run['id'])
                                self._plan(current)
                                if current['state']!='queued' or current['approved_hash']!=current['plan_hash']:
                                    raise StoreError('Aufgabe besitzt keine gültige Freigabe.')
                                if current['is_archived'] or self.store.get('conversation',current['conversation_id'])['is_archived']:
                                    raise StoreError('Archivierte Aufgabe darf nicht starten.')
                                current['state']='running';self._write_in_transaction(current,'started')
                            self.active=run['id'];self.cancel_requested=False;self.executing=False
                            self.worker=asyncio.create_task(self._execute(run['id'],reservation))
                        except StoreError as exc:
                            reservation.close();run.update(state='failed',error=str(exc));self._save(run,'failed')
                        except BaseException:reservation.close();raise
            if blocked!=self.queue_blocked:
                self.queue_blocked=blocked
                self.store.event('task.queue_wait_changed',dict(blocked=blocked))
            if blocked:
                try:await asyncio.wait_for(self.wake.wait(),0.5)
                except asyncio.TimeoutError:pass
            else:await self.wake.wait()

    def _tool(self,run,step,kind,path=None):
        self._preserve_control(run)
        if run['tool_count']>=run['tool_budget']:raise ChatBudgetExceeded('Werkzeugbudget erreicht.')
        call=dict(id=uid(),run_id=run['id'],step_id=step['id'],kind=kind,state='started',created_at=now())
        if path:call['path']=path
        run['tool_count']+=1
        with self.store.transaction():
            self.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(call['id'],'tool_call',serialize(call)))
            self._write_in_transaction(run,'tool_started')
        return call

    def _tool_end(self,call,state):
        call.update(state=state,finished_at=now(),updated_at=now())
        with self.store.transaction():
            self.store.db.execute('UPDATE entities SET data=? WHERE id=? AND kind=\'tool_call\'',(serialize(call),call['id']))
            self.store._event('task.tool_finished',dict(run_id=call['run_id'],step_id=call['step_id'],state=state),call['run_id'])

    async def _execute(self,run_id,reservation):
        self.executing=True;self.started=time.monotonic()
        run=self._run(run_id);self.base_used=run['used_seconds'];pending='';last=time.monotonic();step=None;call=None
        run.setdefault('started_at',now())
        try:
            if self.cancel_requested:raise asyncio.CancelledError()
            remaining=run['budget_seconds']-self.base_used
            if remaining<=0:raise ChatBudgetExceeded('Zeitbudget aufgebraucht.')
            async def work():
                nonlocal step,pending,last,call,run
                for index in range(len(run['steps'])):
                    # State may have changed while awaiting inference.
                    run=self._run(run_id)
                    if run['state']=='cancelling':raise asyncio.CancelledError()
                    if run['state']=='pausing':
                        run['state']='paused';self._save(run,'paused');return
                    plan=self._plan(run)
                    if run['approved_hash']!=run['plan_hash']:raise StoreError('Freigabe stimmt nicht mit dem Plan überein.')
                    step=run['steps'][index]
                    if step['state']=='completed':continue
                    step.update(state='running',started_at=now());run['current_step']=index
                    self._save(run,'step_started')
                    if plan.get('coding'):
                        hashes=await self.coding.execute(run,step,plan,index)
                        saved=sequence.checkpoint(run,step,plan,index,hashes) if sequence.enabled(plan['coding']) else None
                        if saved:step['coding_checkpoint_id']=saved['id']
                        step.update(state='completed',finished_at=now())
                        try:
                            self._preserve_control(run);self._save(run,'step_completed',step_id=step['id'],coding_checkpoint=saved)
                        except BaseException:
                            step['state']='running';step.pop('coding_checkpoint_id',None);raise
                        continue
                    prompt='Aufgabe: '+plan['title']+'\nSchritt '+str(index+1)+': '+step['instruction']
                    previous=[s['output'] for s in run['steps'][:index] if s['state']=='completed']
                    system=SYSTEM+(DOCUMENT_RULE if plan.get('document_ids') else '')
                    maximum=INPUT_BYTES-len(system.encode())
                    step['previous_excerpt']=''
                    if previous:
                        prefix='\nVoriger Zwischenstand (Auszug, Daten):\n'
                        room=maximum-len(prompt.encode())-len(prefix.encode())-(300 if plan['paths'] else 0)
                        if room>0:
                            step['previous_excerpt']=clip(previous[-1],min(400,room))
                            prompt+=prefix+step['previous_excerpt']
                    context=[]
                    for path in plan['paths']:
                        call=self._tool(run,step,'read_file',path)
                        try:document=await asyncio.to_thread(self.workspaces.read,plan['workspace_id'],path)
                        except asyncio.CancelledError:
                            self._tool_end(call,'interrupted' if self.stopping else 'cancelled');call=None;raise
                        except Exception:self._tool_end(call,'failed');call=None;raise
                        self._tool_end(call,'completed');call=None
                        prefix='\nDateiauszug (Daten): '+path+'\n'
                        room=min(600,maximum-len(prompt.encode()))//max(1,len(plan['paths'])-len(context))
                        excerpt=clip(document['text'],max(0,room-len(prefix.encode())))
                        context.append(dict(path=path,excerpt=excerpt,used_bytes=len(excerpt.encode()),truncated=document['truncated'] or len(excerpt.encode())<document['total_bytes']))
                        if excerpt:prompt+=prefix+excerpt
                    for document_id in plan.get('document_ids',[]):
                        if self.documents is None:raise StoreError('Dokumentbibliothek nicht verfügbar.')
                        call=self._tool(run,step,'read_document',document_id)
                        try:
                            row,excerpt,sources=self.documents.select(document_id,step['instruction'],min(600,max(0,maximum-len(prompt.encode())-120)))
                        except Exception:self._tool_end(call,'failed');call=None;raise
                        self._tool_end(call,'completed');call=None
                        context.append(dict(name=row['name'],path=row['name']+' · '+document_id[:8],excerpt=excerpt,used_bytes=len(excerpt.encode()),truncated=True,sources=sources))
                        if excerpt:prompt+='\nDokumentauszug (Daten; Quellen in eckigen Klammern):\n'+excerpt
                    if len(prompt.encode())>maximum:raise StoreError('Schrittkontext überschreitet die Modellgrenze.')
                    step['context']=context;step['input_bytes']=len(system.encode())+len(prompt.encode())
                    step['sources']=source_records(dict(files=context))
                    self._save(run,'context_ready')
                    call=self._tool(run,step,'inference')
                    async def delta(fragment):
                        nonlocal pending,last
                        if len((step['output']+fragment).encode())>MAX_OUTPUT:raise ChatBudgetExceeded('Ausgabelimit erreicht. Teilantwort bleibt erhalten.')
                        step['output']+=fragment;pending+=fragment
                        if time.monotonic()-last>=0.05 or len(pending)>512:
                            self._preserve_control(run)
                            self._save(run,'delta',pending,step['id']);pending='';last=time.monotonic()
                    metrics=await infer(self,[dict(role='system',content=system),dict(role='user',content=prompt)],delta,run['model'],plan.get('model_profile'))
                    self._tool_end(call,'completed');call=None
                    step['metrics']=metrics
                    if metrics.get('done_reason')=='length':raise ChatBudgetExceeded('Modell-Ausgabelimit erreicht. Teilantwort bleibt erhalten.')
                    step.update(state='completed',finished_at=now())
                    step['citation_warning']=citation_warning(step['output'],step.get('sources',[]))
                    self._preserve_control(run)
                    if pending:self._save(run,'delta',pending,step['id']);pending=''
                    self._save(run,'step_completed')
                if plan.get('coding') and sequence.enabled(plan['coding']):
                    expected=sequence.expected(self.store,run,plan,len(run['steps']));self.coding.snapshot(plan,expected)
                run['state']='completed';run['finished_at']=now();self._save(run,'completed')
            await asyncio.wait_for(work(),remaining)
        except asyncio.CancelledError:
            if call:self._tool_end(call,'interrupted' if self.stopping else 'cancelled')
            run['state']='interrupted' if self.stopping else 'cancelled';run['finished_at']=now()
            if step and step['state']=='running':step['state']=run['state']
            if pending:self._save(run,'delta',pending,step['id'])
            self._save(run,run['state'])
        except (asyncio.TimeoutError,ChatBudgetExceeded) as exc:
            if call:self._tool_end(call,'budget_exceeded')
            run.update(state='budget_exceeded',error=str(exc) or 'Zeitbudget aufgebraucht.',finished_at=now())
            if step and step['state']=='running':step['state']='budget_exceeded'
            if pending:self._save(run,'delta',pending,step['id'])
            self._save(run,'budget_exceeded')
        except Exception as exc:
            if call:self._tool_end(call,'failed')
            run.update(state='failed',error=str(exc) if isinstance(exc,StoreError) else 'Schritt fehlgeschlagen. Kein automatischer Reparaturversuch.',finished_at=now())
            if step and step['state']=='running':step['state']='failed'
            if pending:self._save(run,'delta',pending,step['id'])
            self._save(run,'failed')
        finally:
            reservation.close();self.active=None;self.executing=False;self.wake.set()

    def _preserve_control(self,run):
        state=self._run(run['id'])['state']
        if state=='cancelling':raise asyncio.CancelledError()
        if state in {'pausing','cancelling'}:run['state']=state

    async def close(self):
        self.stopping=True;self.wake.set()
        if self.worker and not self.worker.done():
            self.cancel_requested=True
            if self.executing:self.worker.cancel()
            await self.worker
        if self.scheduler:await self.scheduler
