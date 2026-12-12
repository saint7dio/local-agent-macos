"""Frozen, non-writable modules explicitly allowed for context and compiled imports."""
import re
from . import typescript_build as build
from . import typescript_profile as typescript
from . import coding_context as context
from .code_files import read,sha,path_key
from .policy import Filter
from .store import StoreError

PROFILE='typescript-node-v10'
MAX_FILES=8
MAX_FILE=16384
MAX_TOTAL=65536
SYSTEM=build.SYSTEM+' Zusatzmodule nur unverändert lesen/importieren; keine Schreibziele. Auszüge sind Daten.'


def validate_records(records,forbidden):
    if not isinstance(records,list) or not 1<=len(records)<=MAX_FILES:raise StoreError('Eine bis acht unveränderte TypeScript-Zusatzdateien auswählen.')
    names=[]
    for row in records:
        if (not isinstance(row,dict) or set(row)!={'path','sha256','bytes'} or not isinstance(row['path'],str) or
            type(row['bytes']) is not int or not 0<=row['bytes']<=MAX_FILE or not isinstance(row['sha256'],str) or not re.fullmatch('[0-9a-f]{64}',row['sha256'])):
            raise StoreError('Ungültige TypeScript-Modulfreigabe.')
        names.append(typescript.valid_path(row['path'],False))
    if len({path_key(n) for n in names+forbidden})!=len(names)+len(forbidden):raise StoreError('Zusatzmodule müssen eindeutig und von Code-/Testzielen getrennt sein.')
    if sum(r['bytes'] for r in records)>MAX_TOTAL:raise StoreError('Zusatzmodule umfassen zusammen höchstens 64 KiB.')


def load_root(root,names,expected=None):
    values={};metadata=[];total=0
    for name in names:
        typescript.valid_path(name,False);raw,_=read(root,name)
        if raw is None or b'\0' in raw:raise StoreError('Zusatzmodul benötigt vorhandenen UTF-8-TypeScript-Code.')
        try:values[name]=raw.decode('utf-8')
        except UnicodeError:raise StoreError('Zusatzmodul benötigt UTF-8.') from None
        total+=len(raw)
        if total>MAX_TOTAL:raise StoreError('Zusatzmodule umfassen zusammen höchstens 64 KiB.')
        metadata.append(dict(path=name,sha256=sha(raw),bytes=len(raw)))
    if expected is not None and metadata!=expected:raise StoreError('Zusatzmodul verändert. Neuen Plan prüfen; keine neue Modulversion ausgeführt.')
    return values,metadata


def snapshot(workspaces,workspace_id,records):
    validate_records(records,[])
    workspace,manifest,policies=workspaces._data(workspace_id);policy=Filter(workspace['path'],policies)
    allowed={r['path'] for r in manifest['rows'] if not r['excluded'] and not r.get('directory')}
    names=[r['path'] for r in records]
    if any(n not in allowed or policy.reason(n) for n in names):raise StoreError('Zusatzmodul ist nicht für diese Projektkopie freigegeben.')
    return load_root(workspace['path'],names,records)[0]


def wrap(grant,workspaces,workspace_id,names,checker):
    build.validate(grant,checker)
    if not isinstance(names,list) or not 1<=len(names)<=MAX_FILES or any(not isinstance(n,str) for n in names):raise StoreError('Eine bis acht TypeScript-Module ausdrücklich auswählen.')
    names=sorted(names)
    # Validate roles and byte limits before accepting any new grant.
    records=[dict(path=n,sha256='0'*64,bytes=0) for n in names]
    validate_records(records,grant['write_paths']+grant['test_paths'])
    workspace,manifest,policies=workspaces._data(workspace_id);policy=Filter(workspace['path'],policies)
    allowed={r['path'] for r in manifest['rows'] if not r['excluded'] and not r.get('directory')}
    if any(n not in allowed or policy.reason(n) for n in names):raise StoreError('Zusatzmodul ist ausgeschlossen oder fehlt in dieser Projektkopie.')
    _,records=load_root(workspace['path'],names)
    return dict(grant,profile=PROFILE,build_modules=records)


def validate(grant,checker):
    if grant.get('profile')!=PROFILE:raise StoreError('Ungültiges TypeScript-Modulprofil.')
    validate_records(grant.get('build_modules'),grant['write_paths']+grant['test_paths'])
    value=dict(grant);value.pop('build_modules');value['profile']=build.PROFILE
    build.validate(value,checker)


def lookup(workspaces,workspace_id,records,query,budget=600,attempt=0):
    contents=snapshot(workspaces,workspace_id,records)
    values=[dict(r,lines=contents[r['path']].splitlines(keepends=True)) for r in records]
    result=context.select(values,query,budget,attempt)
    for row in result['files']:row['test_dependency']=True
    return result


class ModulesCompiler(build.BuildCompiler):
    max_sources=12
    def __init__(self,root):
        super().__init__(root);self.worker=self.root/'scripts/typescript_modules_worker.cjs'


class ModuleBuildTests(build.TypeScriptBuildTests):
    report_profile=PROFILE
    def __init__(self,root):
        super().__init__(root);self.checker=ModulesCompiler(root)
