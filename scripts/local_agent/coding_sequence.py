"""Fixed-scope coding steps with cumulative tests and durable hash checkpoints."""
import hashlib
import json
import re
from . import focused_coding as focused
from .store import StoreError,uid,now,serialize

PYTHON='python-unittest-v6'
JAVASCRIPT='javascript-node-v3'
TYPESCRIPT='typescript-node-v3'
CHECKED_TYPESCRIPT='typescript-node-v6'
BUILD_TYPESCRIPT='typescript-node-v9'
MODULE_TYPESCRIPT='typescript-node-v12'
PROFILES={PYTHON,JAVASCRIPT,TYPESCRIPT,CHECKED_TYPESCRIPT,BUILD_TYPESCRIPT,MODULE_TYPESCRIPT}
MAX_STEPS=4


def enabled(grant):return grant.get('profile') in PROFILES


def base(grant):
    if not enabled(grant):return grant
    value=dict(grant);value.pop('step_tests',None)
    value['profile']={PYTHON:focused.PYTHON,JAVASCRIPT:focused.JAVASCRIPT,TYPESCRIPT:focused.TYPESCRIPT,CHECKED_TYPESCRIPT:focused.CHECKED_TYPESCRIPT,BUILD_TYPESCRIPT:focused.BUILD_TYPESCRIPT,MODULE_TYPESCRIPT:focused.MODULE_TYPESCRIPT}[grant['profile']]
    focused.base(value)
    return value


def validate(grant,count):
    if not enabled(grant) or not 2<=count<=MAX_STEPS:raise StoreError('Eine Coding-Folge benötigt zwei bis vier Schritte.')
    groups=grant.get('step_tests');allowed=grant['test_paths'];previous=set()
    if not isinstance(groups,list) or len(groups)!=count:raise StoreError('Für jeden Coding-Schritt passende Testdateien auswählen.')
    for group in groups:
        if (not isinstance(group,list) or not group or any(not isinstance(p,str) for p in group) or
            len(set(group))!=len(group) or not set(group)<=set(allowed) or not previous<=set(group)):
            raise StoreError('Schritttests müssen ausgewählt und kumulativ sein; bereits geprüfte Tests nicht entfernen.')
        previous=set(group)
    if previous!=set(allowed):raise StoreError('Der letzte Coding-Schritt muss alle freigegebenen Tests ausführen.')


def wrap(grant,groups,count):
    if not focused.enabled(grant):raise StoreError('Coding-Folgen benötigen ausdrücklich den Ausschnittmodus.')
    value=dict(grant,profile={focused.PYTHON:PYTHON,focused.JAVASCRIPT:JAVASCRIPT,focused.TYPESCRIPT:TYPESCRIPT,focused.CHECKED_TYPESCRIPT:CHECKED_TYPESCRIPT,focused.BUILD_TYPESCRIPT:BUILD_TYPESCRIPT,focused.MODULE_TYPESCRIPT:MODULE_TYPESCRIPT}[grant['profile']],step_tests=groups)
    validate(value,count)
    value['step_tests']=[[p for p in grant['test_paths'] if p in group] for group in groups]
    return value


def next_index(run):
    first=next((i for i,s in enumerate(run['steps']) if s['state']!='completed'),len(run['steps']))
    if any(s['state']=='completed' for s in run['steps'][first:]):raise StoreError('Coding-Schritte dürfen nicht übersprungen werden.')
    return first


def expected(store,run,plan,index):
    grant=plan['coding'];hashes=grant['hashes'];previous=None
    for ordinal,step in enumerate(run['steps'][:index]):
        key=step.get('coding_checkpoint_id')
        if step['state']!='completed' or not key:raise StoreError('Ein vorheriger Coding-Schritt besitzt keinen bestätigten Zwischenstand.')
        row=store.db.execute("SELECT data FROM entities WHERE kind='artifact' AND id=?",(key,)).fetchone()
        if row is None:raise StoreError('Gespeicherter Coding-Zwischenstand fehlt. Keine Fortsetzung.')
        record=json.loads(row['data'])
        fields={'id','kind','run_id','step_id','ordinal','plan_hash','previous_id','hashes','test_paths','test_report_sha256','created_at'}
        if (set(record)!=fields or record['id']!=key or record['kind']!='coding_checkpoint' or record['run_id']!=run['id'] or
            record['step_id']!=step['id'] or record['ordinal']!=ordinal or record['plan_hash']!=run['plan_hash'] or record['previous_id']!=previous or
            record['test_paths']!=grant['step_tests'][ordinal] or not isinstance(record['hashes'],dict) or set(record['hashes'])!=set(grant['hashes'])):
            raise StoreError('Coding-Zwischenstand gehört nicht zur freigegebenen Folge.')
        for name,digest in record['hashes'].items():
            if digest is None:
                if name not in grant.get('new_paths',[]):raise StoreError('Unerwartet fehlende Datei im Zwischenstand.')
            elif not isinstance(digest,str) or not re.fullmatch('[0-9a-f]{64}',digest):raise StoreError('Ungültige Dateiversion im Zwischenstand.')
            if name in grant['test_paths'] and digest!=grant['hashes'][name]:raise StoreError('Testdateien dürfen im Zwischenstand nicht verändert sein.')
        report=step.get('test_reports',[])
        if not report or report[-1]['status']!='passed' or hashlib.sha256(serialize(report[-1]).encode()).hexdigest()!=record['test_report_sha256']:
            raise StoreError('Coding-Zwischenstand hat keinen passenden bestandenen Testbericht.')
        if grant['profile'] in {CHECKED_TYPESCRIPT,BUILD_TYPESCRIPT,MODULE_TYPESCRIPT} and report[-1].get('type_check')!='passed':raise StoreError('Statische Typprüfung des Zwischenstands fehlt.')
        if grant['profile'] in {BUILD_TYPESCRIPT,MODULE_TYPESCRIPT} and (report[-1].get('build_status')!='passed' or not report[-1].get('build_artifact_id')):raise StoreError('Buildnachweis des Zwischenstands fehlt.')
        if grant['profile'] in {BUILD_TYPESCRIPT,MODULE_TYPESCRIPT}:
            from .typescript_build import verify_record
            artifact=store.db.execute("SELECT data FROM entities WHERE kind='artifact' AND id=?",(report[-1]['build_artifact_id'],)).fetchone()
            if artifact is None:raise StoreError('Gespeicherte Buildausgabe des Zwischenstands fehlt.')
            output=json.loads(artifact['data']);sources=grant['write_paths']+record['test_paths']+[r['path'] for r in grant.get('build_modules',[])]
            if any(report[-1].get('file_hashes',{}).get(r['path'])!=r['sha256'] for r in grant.get('build_modules',[])):raise StoreError('Zwischenstand enthält eine nicht freigegebene Modulversion.')
            verify_record(output,report[-1],sources,run['id'],step['id'])
            if output.get('test_report_id'):
                receipt=store.db.execute("SELECT data FROM entities WHERE kind='artifact' AND id=?",(output['test_report_id'],)).fetchone()
                if receipt is None:raise StoreError('Gespeicherter Buildprüfbericht des Zwischenstands fehlt.')
                full=json.loads(receipt['data'])
                if full.get('kind')!='test_report' or full.get('run_id')!=run['id'] or full.get('step_id')!=step['id']:raise StoreError('Buildprüfbericht ist falsch zugeordnet.')
                verify_record(output,full['report'],sources,run['id'],step['id'])
                if any(full['report'].get(k)!=report[-1].get(k) for k in ('status','tests_run','failures','errors','skipped','exit_code','type_check','runtime_tests','build_status')):
                    raise StoreError('Buildprüfbericht und Zwischenstand widersprechen sich.')
        tested=report[-1].get('file_hashes',{})
        if any(tested.get(p)!=record['hashes'][p] for p in grant['write_paths']+record['test_paths']):
            raise StoreError('Zwischenstand und tatsächlich getestete Dateiversionen widersprechen sich.')
        hashes=record['hashes'];previous=key
    return hashes


def checkpoint(run,step,plan,index,hashes):
    report=step['test_reports'][-1]
    if plan['coding']['profile'] in {CHECKED_TYPESCRIPT,BUILD_TYPESCRIPT,MODULE_TYPESCRIPT} and report.get('type_check')!='passed':raise StoreError('Coding-Zwischenstand benötigt bestandene statische Typprüfung.')
    if plan['coding']['profile'] in {BUILD_TYPESCRIPT,MODULE_TYPESCRIPT} and (report.get('build_status')!='passed' or not report.get('build_artifact_id')):raise StoreError('Coding-Zwischenstand benötigt einen bestandenen Buildnachweis.')
    if report['status']!='passed':raise StoreError('Coding-Schritt benötigt bestandene Schritttests.')
    return dict(id=uid(),kind='coding_checkpoint',run_id=run['id'],step_id=step['id'],ordinal=index,
                plan_hash=run['plan_hash'],previous_id=None if index==0 else run['steps'][index-1]['coding_checkpoint_id'],
                hashes=hashes,test_paths=plan['coding']['step_tests'][index],
                test_report_sha256=hashlib.sha256(serialize(report).encode()).hexdigest(),created_at=now())
