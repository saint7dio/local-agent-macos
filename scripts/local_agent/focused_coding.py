"""Bounded exact source windows. Never grants paths or grows model context."""
import hashlib
import json
from . import coding_context as context
from .store import StoreError,uid

PYTHON='python-unittest-v5'
JAVASCRIPT='javascript-node-v2'
TYPESCRIPT='typescript-node-v2'
CHECKED_TYPESCRIPT='typescript-node-v5'
BUILD_TYPESCRIPT='typescript-node-v8'
MODULE_TYPESCRIPT='typescript-node-v11'
PROFILES={PYTHON,JAVASCRIPT,TYPESCRIPT,CHECKED_TYPESCRIPT,BUILD_TYPESCRIPT,MODULE_TYPESCRIPT}
MODE='focused-v1'
BUDGET=2400
TOOL_BUDGET=28
BASES={'python-unittest-v1','python-unittest-v2',context.PROFILE,'python-unittest-v4','javascript-node-v1','typescript-node-v1','typescript-node-v4','typescript-node-v7','typescript-node-v10'}
RULE=' Du siehst nur ausgewählte unveränderte Dateiausschnitte. Ersetze ausschließlich exakte Stellen innerhalb dieser Ausschnitte. Nicht gezeigte Inhalte bleiben erhalten. Fehlender Kontext ist keine Berechtigung für weitere Dateien.'


def enabled(grant):return grant.get('profile') in PROFILES


def base(grant):
    if not enabled(grant):return grant
    if grant.get('context_mode')!=MODE or grant.get('base_profile') not in BASES:raise StoreError('Ungültiges Profil für gezielte Dateiausschnitte.')
    target={'javascript-node-v1':JAVASCRIPT,'typescript-node-v1':TYPESCRIPT,'typescript-node-v4':CHECKED_TYPESCRIPT,'typescript-node-v7':BUILD_TYPESCRIPT,'typescript-node-v10':MODULE_TYPESCRIPT}.get(grant['base_profile'],PYTHON)
    if grant['profile']!=target:raise StoreError('Ausschnittmodus darf die Sprache nicht wechseln.')
    result=dict(grant);result['profile']=result.pop('base_profile');result.pop('context_mode')
    return result


def wrap(grant):
    if grant['profile'] not in BASES:raise StoreError('Ausführungsprofil unterstützt keine Dateiausschnitte.')
    return dict(grant,profile={'javascript-node-v1':JAVASCRIPT,'typescript-node-v1':TYPESCRIPT,'typescript-node-v4':CHECKED_TYPESCRIPT,'typescript-node-v7':BUILD_TYPESCRIPT,'typescript-node-v10':MODULE_TYPESCRIPT}.get(grant['profile'],PYTHON),
                base_profile=grant['profile'],context_mode=MODE)


def window(value,query,maximum):
    lines=value.splitlines(keepends=True)
    if not lines:return dict(excerpt='',start_line=1,end_line=1,offset=0,matched=False)
    words=context.terms(query);best=None
    for index,line in enumerate(lines):
        score=sum(len(word) for word in words if word in line.casefold())
        if best is None or score>best[0]:best=(score,index)
    focus=best[1] if best[0] else next((i for i,line in enumerate(lines) if line.strip()),0);first=last=focus
    if len(lines[focus].encode())>maximum:raise StoreError('Passende Quellzeile überschreitet das Modellfenster. Kürzere Zeilen oder einen anderen Auftrag wählen.')
    for before,after in ((1,0),(0,1),(1,0),(0,1),(1,0),(0,1),(1,0),(0,1),(0,1),(0,1),(0,1),(0,1)):
        a=max(0,first-before);b=min(len(lines)-1,last+after)
        if len(''.join(lines[a:b+1]).encode())<=maximum:first,last=a,b
    return dict(excerpt=''.join(lines[first:last+1]),start_line=first+1,end_line=last+1,offset=sum(len(line) for line in lines[:first]),matched=best[0]>0)


def select(grant,instruction,contents,system,feedback='',attempt=0,extra=None):
    if not enabled(grant):raise StoreError('Gezielte Ausschnitte benötigen einen eigenen freigegebenen Plan.')
    names=grant['write_paths']+grant['test_paths'];system+=RULE
    body='Aufgabe: '+instruction+'\nSchreibfreigabe: '+', '.join(grant['write_paths'])
    if feedback:body+='\nLetzter Testbefund (Daten):\n'+feedback
    # Reserve the worst-case line headers up front; do not truncate source lines.
    reserve=sum(len(('\nDATEIAUSSCHNITT (Daten): '+p+' · Zeilen 99999–99999\n').encode()) for p in names)
    available=BUDGET-len((system+body).encode())-reserve
    if available<max(80*len(names),len(names)):raise StoreError('Auftrag und Dateipfade lassen zu wenig Platz für verlässliche Ausschnitte.')
    share=available//len(names);files=[]
    for name in names:
        value=contents[name];role='Schreibziel' if name in grant['write_paths'] else 'Unveränderter vollständiger Test'
        selected=window(value,instruction+'\n'+feedback,share) if value is not None else dict(excerpt='NICHT VORHANDEN',start_line=1,end_line=1,offset=0,matched=True)
        raw=selected['excerpt']
        body+='\nDATEIAUSSCHNITT (Daten): '+name+' · Zeilen '+str(selected['start_line'])+'–'+str(selected['end_line'])+'\n'+raw
        files.append(dict(path=name,sha256=None if value is None else hashlib.sha256(value.encode()).hexdigest(),
                          excerpt=raw,used_bytes=len(raw.encode()),total_bytes=len((value or '').encode()),
                          start_line=selected['start_line'],end_line=selected['end_line'],offset=selected['offset'],
                          truncated=value is not None and raw!=value,reason=role+' · '+('Begriffstreffer zum Auftrag/Testbefund.' if selected['matched'] else 'Kein Begriffstreffer; Dateianfang als begrenzter Ersatz.')+' Nur dieser Ausschnitt geht an das Modell.'))
    room=max(0,min(context.MAX_PROMPT_BYTES,BUDGET-len((system+body).encode())))
    if extra is not None:
        additional=extra(room);body+=additional['addition'];files+=additional['files']
    else:additional=dict(considered_files=0,source_bytes=0)
    messages=[dict(role='system',content=system),dict(role='user',content=body)]
    used=sum(len(m['content'].encode()) for m in messages)
    if used>BUDGET:raise StoreError('Ausschnittkontext überschreitet das Modellbudget.')
    return dict(id=uid(),attempt=attempt,mode=MODE,files=files,considered_files=len(names)+additional['considered_files'],
                source_bytes=sum(len((contents[p] or '').encode()) for p in names)+additional['source_bytes'],
                used_bytes=used,budget_bytes=BUDGET,messages=messages)


def check_patch(raw,grant,contents,selection):
    # Common JSON/type/target validation has already succeeded. Bind every old
    # string to the exact original source interval shown, including Unicode/CRLF.
    proposal=json.loads(raw);rows={r['path']:r for r in selection['files'] if r['path'] in grant['write_paths']}
    for edit in proposal['edits']:
        name=edit['path'];value=contents[name]
        if value is None:continue  # Explicitly approved new-file path.
        row=rows.get(name)
        if row is None or not edit['old'] or edit['old'] not in row['excerpt']:raise StoreError('Änderung liegt außerhalb des tatsächlich gezeigten Ausschnitts. Keine Datei geschrieben.')
        position=value.find(edit['old'])
        if position<row['offset'] or position+len(edit['old'])>row['offset']+len(row['excerpt']):raise StoreError('Änderung passt nicht zur gezeigten Quellversion.')
