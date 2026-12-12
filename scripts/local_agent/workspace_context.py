"""User-driven literal search and pinned line excerpts within frozen grants.

No model tools, index, regex engine, shell or permissions changes. File reads
use the same descriptor-relative, no-symlink reader as project previews.
"""
import hashlib
from .policy import Filter, read_at, relative_path
from .store import StoreError

MAX_SEARCH_FILE = 256 * 1024
MAX_SEARCH_BYTES = 8 * 1024 * 1024
MAX_SEARCH_FILES = 200
MAX_RESULTS = 80
MAX_RANGE_FILE = 2 * 1024 * 1024
MAX_RANGE_BYTES = 8192
MAX_RANGE_LINES = 80


def _project(workspaces,workspace_id):
    workspace,manifest,policies=workspaces._data(workspace_id)
    return workspace,manifest,Filter(workspace['path'],policies)


def read_range(workspaces,workspace_id,path,start_line,end_line):
    relative_path(path)
    if (type(start_line) is not int or type(end_line) is not int or
        not 1<=start_line<=end_line<=1000000 or end_line-start_line+1>MAX_RANGE_LINES):
        raise StoreError('Eine bis 80 Zeilen auswählen; Zeilennummern beginnen bei 1.')
    workspace,manifest,policy=_project(workspaces,workspace_id)
    row=next((r for r in manifest['rows'] if r['path']==path),None)
    if not row or row['excluded'] or row.get('directory') or policy.reason(path):
        raise StoreError('Datei ist vom freigegebenen Kontext ausgeschlossen.')
    raw,_=read_at(workspace['path'],path,MAX_RANGE_FILE)
    try:
        if b'\0' in raw:raise UnicodeError()
        text=raw.decode('utf-8-sig')
    except UnicodeError:raise StoreError('Zeilenauswahl benötigt eine UTF-8-Textdatei bis 2 MiB.') from None
    lines=text.splitlines(keepends=True)
    if start_line>len(lines):raise StoreError('Startzeile liegt hinter dem Dateiende.')
    end_line=min(end_line,len(lines));excerpt=''.join(lines[start_line-1:end_line]);data=excerpt.encode()
    if len(data)>MAX_RANGE_BYTES:raise StoreError('Auszug größer als 8 KiB. Weniger oder kürzere Zeilen auswählen.')
    return dict(path=path,text=excerpt,start_line=start_line,end_line=end_line,total_lines=len(lines),
                truncated=start_line>1 or end_line<len(lines),total_bytes=len(raw),shown_bytes=len(data),
                sha256=hashlib.sha256(data).hexdigest())


def search(workspaces,workspace_id,query):
    if not isinstance(query,str) or not query.strip():raise StoreError('Bitte einen Suchtext eingeben.')
    try:
        if not 2<=len(query.encode())<=128 or any(ord(c)<32 for c in query):raise StoreError('Suchtext: 2–128 UTF-8-Bytes ohne Steuerzeichen.')
    except UnicodeError:raise StoreError('Ungültiger Suchtext.') from None
    workspace,manifest,policy=_project(workspaces,workspace_id)
    rows=sorted((r for r in manifest['rows'] if not r['excluded'] and not r.get('directory')),key=lambda r:r['path'])
    results=[];scanned=0;considered=0;total=0;large=0;binary=0;unreadable=0;limited=False
    for row in rows:
        if considered>=MAX_SEARCH_FILES or total>=MAX_SEARCH_BYTES or len(results)>=MAX_RESULTS:
            limited=True;break
        considered+=1
        path=row['path']
        if policy.reason(path):continue
        if row['size']>MAX_SEARCH_FILE:large+=1;continue
        try:data,_=read_at(workspace['path'],path,min(MAX_SEARCH_FILE,MAX_SEARCH_BYTES-total))
        except StoreError:unreadable+=1;continue
        total+=len(data)
        try:
            if b'\0' in data:raise UnicodeError()
            text=data.decode('utf-8-sig')
        except UnicodeError:binary+=1;continue
        scanned+=1
        for number,line in enumerate(text.splitlines(),1):
            # Very long individual lines are not partially interpreted as matches.
            if len(line.encode())>MAX_RANGE_BYTES:continue
            folded=line.casefold();position=folded.find(query.casefold())
            if position<0:continue
            # A match can expand during Unicode case folding; use a safe snippet
            # centred on an approximate character position, never a byte offset.
            folded_offset=0;character_position=0
            for character_position,char in enumerate(line):
                width=len(char.casefold())
                if folded_offset+width>position:break
                folded_offset+=width
            snippet=line[max(0,character_position-70):character_position+170]
            results.append(dict(path=path,line=number,snippet=snippet))
            if len(results)>=MAX_RESULTS:limited=True;break
    return dict(items=results,query=query,scanned_files=scanned,considered_files=considered,
                total_files=len(rows),scanned_bytes=total,skipped_large=large,skipped_binary=binary,
                unreadable_files=unreadable,not_scanned_files=len(rows)-considered,limited=limited,
                max_files=MAX_SEARCH_FILES,max_bytes=MAX_SEARCH_BYTES)
