"""Pinned Python modules explicitly approved for readonly sandbox test imports."""
import os
from pathlib import PurePosixPath
import re
import stat
from .code_files import read, sha, path_key
from .policy import Filter, protected, relative_path, open_directory
from .store import StoreError
from . import coding_context as context

PROFILE='python-unittest-v4'
MAX_FILES=8
MAX_FILE_BYTES=16384
MAX_TOTAL_BYTES=65536


def module_path(value):
    parts=relative_path(value)
    if (len(value.encode())>240 or len(parts)>6 or not value.endswith('.py') or
        any(not re.fullmatch(r'[A-Za-z_][A-Za-z_0-9]*',part) for part in parts[:-1]+[parts[-1][:-3]]) or
        protected(value,rules=True) or parts[-1].startswith('test_')):
        raise StoreError('Testabhängigkeiten benötigen vorhandene Python-Modulpfade bis sechs Ebenen, keine weiteren Testdateien.')
    return value


def initializers(paths):
    result=set()
    for value in paths:
        parts=relative_path(value)
        for count in range(1,len(parts)):result.add('/'.join(parts[:count])+'/__init__.py')
    return sorted(result)


def layout(paths):
    # Do not silently choose Python's precedence between module.py and module/.
    keys={path_key(p) for p in paths}
    for value in paths:
        if PurePosixPath(value).name!='__init__.py' and any(k.startswith(path_key(value[:-3])+'/') for k in keys):
            raise StoreError('Moduldatei und gleichnamiges Paket kollidieren. Eindeutige Testauswahl wählen.')
    return sorted(set(initializers(paths))-set(paths))


def exists(root,value):
    parts=relative_path(value)
    try:fd=open_directory(PurePosixPath(root).joinpath(*parts[:-1]))
    except FileNotFoundError:return False
    except OSError:raise StoreError('Paketpfad ist nicht sicher lesbar.') from None
    try:
        try:info=os.stat(parts[-1],dir_fd=fd,follow_symlinks=False)
        except FileNotFoundError:return False
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1:raise StoreError('Paketinitialisierung ist keine unabhängige reguläre Datei.')
        return True
    finally:os.close(fd)


def validate(records,absent,core_paths,context_records):
    if not isinstance(context_records,list):raise StoreError('Ungültige zusätzliche Lesekontext-Freigabe.')
    if context_records:context.validate(context_records,core_paths)
    context.validate(records,core_paths+[r['path'] for r in context_records])
    for record in records:
        module_path(record['path'])
        if record['bytes']>MAX_FILE_BYTES:raise StoreError('Testmodul überschreitet 16 KiB.')
    if sum(r['bytes'] for r in records)>MAX_TOTAL_BYTES:raise StoreError('Testmodule umfassen zusammen höchstens 64 KiB.')
    context.validate(context_records+records,core_paths)
    if not isinstance(absent,list) or absent!=layout(core_paths+[r['path'] for r in records]):
        raise StoreError('Paketstruktur stimmt nicht mit der Ausführungsfreigabe überein.')


def snapshot(workspaces,workspace_id,records,absent,core_paths):
    workspace,manifest,policies=workspaces._data(workspace_id)
    allowed={r['path'] for r in manifest['rows'] if not r['excluded'] and not r.get('directory')};policy=Filter(workspace['path'],policies)
    contents={};total=0
    for record in records:
        value=module_path(record['path'])
        if value not in allowed or policy.reason(value):raise StoreError('Testmodul ist nicht für die Projektkopie freigegeben.')
        data,_=read(workspace['path'],value)
        if data is None or b'\0' in data:raise StoreError('Testabhängigkeit benötigt vorhandenen UTF-8-Python-Code.')
        try:text=data.decode('utf-8')
        except UnicodeError:raise StoreError('Testmodul benötigt UTF-8.') from None
        total+=len(data)
        if total>MAX_TOTAL_BYTES:raise StoreError('Testmodule umfassen zusammen höchstens 64 KiB.')
        if len(data)!=record['bytes'] or sha(data)!=record['sha256']:raise StoreError('Testabhängigkeit verändert. Neuen Plan prüfen; keine neue Dateiversion ausgeführt.')
        contents[value]=text
    if absent!=layout(core_paths+list(contents)):raise StoreError('Ungültige Paketstruktur.')
    for value in absent:
        if exists(workspace['path'],value):raise StoreError('Paketinitialisierung muss separat zur Ausführung ausgewählt werden: '+value)
    return contents


def prepare(workspaces,workspace_id,names,core_paths,context_records):
    if not isinstance(names,list) or not 1<=len(names)<=MAX_FILES or any(not isinstance(p,str) for p in names):
        raise StoreError('Eine bis acht Testabhängigkeiten ausdrücklich auswählen.')
    records=context.prepare(workspaces,workspace_id,names,core_paths+[r['path'] for r in context_records])
    absent=layout(core_paths+names)
    validate(records,absent,core_paths,context_records)
    snapshot(workspaces,workspace_id,records,absent,core_paths)
    return records,absent
