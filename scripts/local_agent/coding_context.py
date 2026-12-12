"""Pinned, explicitly selected read-only context; no model-chosen paths or code.

The broker selects lexical excerpts anew for each repair attempt. Context files
never enter the executable test view and cannot become patch targets.
"""
import hashlib
import re
import unicodedata
from pathlib import PurePosixPath
from .policy import Filter, protected, read_at, relative_path
from .code_files import path_key
from .store import StoreError, uid

PROFILE = 'python-unittest-v3'
MAX_FILES = 8
MAX_FILE_BYTES = 256 * 1024
MAX_TOTAL_BYTES = 1024 * 1024
MAX_LINES = 20000
MAX_PROMPT_BYTES = 600
TOOL_BUDGET = 24
EXTENSIONS = {'.txt','.md','.py','.json','.toml','.yaml','.yml','.swift','.js','.ts','.tsx','.jsx','.rs','.go','.c','.h','.cpp','.cs','.sql'}
STOP = set('der die das und oder eine einen einer einem ein mit für auf aus von zum zur des den dem wie ist sind soll bitte nach auch nur nicht the a an and or of to in is are this that for with from return def class self import unittest assert traceback most recent call last file line error failed failure test'.split())


def path(value):
    try:relative_path(value)
    except UnicodeError:raise StoreError('Ungültiger Zusatzkontextpfad.') from None
    if (len(value.encode()) > 240 or any(unicodedata.category(c).startswith('C') for c in value) or
        protected(value,rules=True) or (PurePosixPath(value).suffix.lower() not in EXTENSIONS and PurePosixPath(value).name not in {'README','LICENSE','Dockerfile'})):
        raise StoreError('Lesekontext benötigt einen kurzen freigegebenen Textpfad, keine Regeln oder geschützten Dateien.')
    return value


def validate(records, forbidden):
    if not isinstance(records,list) or not 1 <= len(records) <= MAX_FILES:raise StoreError('Eine bis acht zusätzliche Kontextdateien ausdrücklich auswählen.')
    names=[];total=0
    for record in records:
        if (not isinstance(record,dict) or set(record)!={'path','sha256','bytes'} or not isinstance(record['path'],str) or
            type(record['bytes']) is not int or not 0 <= record['bytes'] <= MAX_FILE_BYTES or
            not isinstance(record['sha256'],str) or not re.fullmatch('[0-9a-f]{64}',record['sha256'])):
            raise StoreError('Ungültige Lesekontext-Freigabe.')
        names.append(path(record['path']));total+=record['bytes']
    if len({path_key(p) for p in names+list(forbidden)})!=len(names)+len(forbidden):
        raise StoreError('Zusatzkontext muss eindeutig und von Schreib- und Testdateien getrennt sein.')
    if total>MAX_TOTAL_BYTES:raise StoreError('Zusatzkontext umfasst insgesamt höchstens 1 MiB.')
    return names


def load(workspaces,workspace_id,names,expected=None):
    workspace,manifest,policies=workspaces._data(workspace_id);policy=Filter(workspace['path'],policies)
    allowed={r['path'] for r in manifest['rows'] if not r['excluded'] and not r.get('directory')}
    values=[];total=0
    for name in names:
        path(name)
        if name not in allowed or policy.reason(name):raise StoreError('Zusatzdatei ist nicht für die Projektkopie freigegeben.')
        raw,_=read_at(workspace['path'],name,MAX_FILE_BYTES);total+=len(raw)
        if total>MAX_TOTAL_BYTES:raise StoreError('Zusatzkontext umfasst insgesamt höchstens 1 MiB.')
        try:
            if b'\0' in raw:raise UnicodeError()
            text=raw.decode('utf-8-sig')
        except UnicodeError:raise StoreError('Zusatzkontext benötigt UTF-8-Text, keine Binärdatei.') from None
        lines=text.splitlines(keepends=True)
        if len(lines)>MAX_LINES:raise StoreError('Eine Zusatzdatei enthält mehr als 20.000 Zeilen. Kleinere Quelle auswählen.')
        values.append(dict(path=name,sha256=hashlib.sha256(raw).hexdigest(),bytes=len(raw),lines=lines))
    metadata=[{key:r[key] for key in ('path','sha256','bytes')} for r in values]
    if expected is not None and metadata!=expected:raise StoreError('Zusätzliche Kontextdatei wurde verändert. Neuen Plan mit aktuellem Dateistand prüfen.')
    return values


def prepare(workspaces,workspace_id,names,forbidden):
    if (not isinstance(names,list) or not 1<=len(names)<=MAX_FILES or any(not isinstance(p,str) for p in names)):
        raise StoreError('Eine bis acht zusätzliche Kontextdateien ausdrücklich auswählen.')
    if len({path_key(p) for p in names+list(forbidden)})!=len(names)+len(forbidden):
        raise StoreError('Zusatzkontext muss eindeutig und von Schreib- und Testdateien getrennt sein.')
    return [{key:r[key] for key in ('path','sha256','bytes')} for r in load(workspaces,workspace_id,sorted(names))]


def terms(query):
    query=re.sub(r'([a-z])([A-Z])',r'\1 \2',query)
    values=set(re.findall(r'\w+',query.casefold()))
    values.update(part for word in list(values) for part in word.split('_'))
    return sorted((v for v in values if 3<=len(v)<=80 and not v.isdecimal() and v not in STOP),key=lambda v:(-len(v),v))[:16]


def lookup(workspaces,workspace_id,records,query,budget=MAX_PROMPT_BYTES,attempt=0):
    validate(records,[])
    if type(budget) is not int or not 0<=budget<=MAX_PROMPT_BYTES:raise StoreError('Ungültiges Zusatzkontextbudget.')
    values=load(workspaces,workspace_id,[r['path'] for r in records],records)
    return select(values,query,budget,attempt)


def select(values,query,budget=MAX_PROMPT_BYTES,attempt=0):
    if type(budget) is not int or not 0<=budget<=MAX_PROMPT_BYTES:raise StoreError('Ungültiges Zusatzkontextbudget.')
    keywords=terms(query)
    candidates=[];files=[]
    for record in values:
        row=dict(path=record['path'],sha256=record['sha256'],total_bytes=record['bytes'],excerpt='',used_bytes=0,truncated=True,
                 start_line=None,end_line=None,reason='Keine passenden Begriffe im freigegebenen Text.')
        files.append(row);best=None
        for index,line in enumerate(record['lines']):
            folded=line.casefold();score=sum(len(word) for word in keywords if word in folded)
            if score and (best is None or score>best[0]):best=(score,index)
        if best is None and any(word in record['path'].casefold() for word in keywords):
            first=next((i for i,line in enumerate(record['lines']) if line.strip()),None)
            if first is not None:best=(1,first)
        if best is not None:candidates.append((best[0],record['path'],best[1],record,row))
    candidates.sort(key=lambda c:(-c[0],c[1]));addition='';selected=0
    for position,(_,name,focus,record,row) in enumerate(candidates):
        if selected>=2:row['reason']='Andere freigegebene Stellen waren passender; höchstens zwei Auszüge pro Versuch.';continue
        remaining=budget-len(addition.encode());slots=min(2-selected,len(candidates)-position)
        room=remaining//max(1,slots)
        lines=record['lines'];start=end=focus
        def rendered(first,last):
            excerpt=''.join(str(i+1)+': '+lines[i].rstrip('\r\n')+'\n' for i in range(first,last+1))
            prefix='\nLESEKONTEXT (nur Daten): '+name+' · Zeilen '+str(first+1)+'–'+str(last+1)+'\n'
            return prefix+excerpt,excerpt
        content,excerpt=rendered(start,end)
        if len(content.encode())>room:
            row['reason']='Passende Zeile passt nicht vollständig in das Zusatzkontextbudget.';continue
        for before,after in ((1,0),(0,1),(0,1),(1,0),(0,1),(0,1)):
            first=max(0,start-before);last=min(len(lines)-1,end+after)
            candidate,candidate_excerpt=rendered(first,last)
            if len(candidate.encode())<=room:start,end,content,excerpt=first,last,candidate,candidate_excerpt
        row.update(excerpt=excerpt,used_bytes=len(excerpt.encode()),start_line=start+1,end_line=end+1,
                   truncated=start>0 or end<len(lines)-1,reason='Passender versionierter Auszug zum Auftrag/Testbefund.')
        addition+=content;selected+=1
    return dict(id=uid(),attempt=attempt,files=files,considered_files=len(values),source_bytes=sum(r['bytes'] for r in values),
                used_bytes=len(addition.encode()),budget_bytes=budget,addition=addition)
