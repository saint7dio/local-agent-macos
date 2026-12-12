"""Bounded Gitignore-style context policy and descriptor-relative file access.

Ignore rules are context/copy filters, never a grant of filesystem permissions.
No repository instructions or model output can alter this policy snapshot.
"""
import hashlib
import json
import os
import stat
from pathlib import Path, PurePosixPath
from .store import StoreError

DEFAULTS = ['node_modules/','target/','.next/','dist/','build/','.venv/','venv/',
            '__pycache__/','Library/','Temp/','Obj/','Logs/','.DS_Store']
HARD = {'.git','.ssh','.aws','.gnupg','.codex'}
POLICIES = {'.gitignore','.local-agent-ignore'}
MAX_ENTRIES = 8000
MAX_POLICY = 65536
MAX_RULES = 2000
MAX_PATH = 1024


def relative_path(value):
    if not isinstance(value,str) or not value or len(value.encode())>MAX_PATH or '\0' in value:
        raise StoreError('Ungültiger relativer Dateipfad.')
    parts=value.split('/')
    if any(p in {'','.','..'} for p in parts) or value.startswith('/'):
        raise StoreError('Nur relative Pfade innerhalb der Arbeitskopie sind erlaubt.')
    return parts


def protected(value, rules=False):
    parts=[p.casefold() for p in relative_path(value)]
    return any(p in HARD or p=='.env' or p.startswith('.env.') or
               p.lower().endswith(('.pem','.key','.p12')) or
               (rules and p in POLICIES) for p in parts)


def open_directory(path):
    path=Path(path)
    if not path.is_absolute() or '..' in path.parts:
        raise StoreError('Bitte einen absoluten, regulären Projektordner wählen.')
    fd=os.open('/',os.O_RDONLY | os.O_DIRECTORY)
    try:
        for part in path.parts[1:]:
            child=os.open(part,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd);fd=child
        return fd
    except BaseException:
        os.close(fd);raise


def read_at(root,relative,limit,allow_policy=False):
    parts=relative_path(relative)
    if protected(relative) or (not allow_policy and any(p.casefold() in POLICIES for p in parts)):
        raise StoreError('Geschützter Pfad; keine Dateiwerkzeuge erlaubt.')
    fd=open_directory(root)
    try:
        for part in parts[:-1]:
            child=os.open(part,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd);fd=child
        source=os.open(parts[-1],os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,dir_fd=fd)
        with os.fdopen(source,'rb') as stream:
            before=os.fstat(source)
            if not stat.S_ISREG(before.st_mode) or before.st_size>limit:
                raise StoreError('Keine reguläre Datei oder Dateigröße überschritten.')
            data=stream.read(limit+1);after=os.fstat(source)
            if len(data)>limit or (before.st_size,before.st_mtime_ns,before.st_ino)!=(after.st_size,after.st_mtime_ns,after.st_ino):
                raise StoreError('Datei wurde während des Lesens verändert oder ist zu groß.')
            return data,before
    except OSError:raise StoreError('Datei nicht lesbar oder symbolisch verknüpft.') from None
    finally:os.close(fd)


def _tokens(pattern):
    """Small NFA: avoids regex backtracking on untrusted ignore patterns."""
    tokens=[];i=0
    while i<len(pattern):
        char=pattern[i]
        if char=='\\' and i+1<len(pattern):
            i+=1;tokens.append(('literal',pattern[i]))
        elif char=='*':
            end=i
            while end<len(pattern) and pattern[end]=='*':end+=1
            special=end-i>=2 and (i==0 or pattern[i-1]=='/') and (end==len(pattern) or pattern[end]=='/')
            if special and end<len(pattern):tokens.extend([('directory_start',''),('directory_body','')]);end+=1
            else:tokens.append(('all' if special else 'star',''))
            i=end;continue
        elif char=='?':tokens.append(('any',''))
        elif char=='[':
            end=i+1+(pattern[i+1:i+2] in {'!','^'})
            if pattern[end:end+1]==']':end+=1
            while end<len(pattern):
                if pattern[end:end+2]=='[:':
                    close=pattern.find(':]',end+2)
                    if close>=0:end=close+2;continue
                if pattern[end]==']':break
                end+=1
            if end>=len(pattern):tokens.append(('literal','['))
            else:tokens.append(('class',pattern[i+1:end]));i=end
        else:tokens.append(('literal',char))
        i+=1
    return tokens


def _class(value,char):
    negative=value[:1] in {'!','^'}
    if negative:value=value[1:]
    found=False;i=0
    while i<len(value):
        if value[i:i+2]=='[:':
            end=value.find(':]',i+2)
            if end>=0:
                name=value[i+2:end]
                ascii_char=ord(char)<128
                checks={'digit':char.isdigit(),'lower':char.islower(),'upper':char.isupper(),
                        'alpha':char.isalpha(),'alnum':char.isalnum(),'xdigit':char in '0123456789abcdefABCDEF',
                        'space':char in ' \t\r\n\v\f','blank':char in ' \t',
                        'cntrl':ord(char)<32 or ord(char)==127,
                        'graph':33<=ord(char)<=126,'print':32<=ord(char)<=126,
                        'punct':33<=ord(char)<=126 and not char.isalnum()}
                if name not in checks:raise StoreError('Nicht unterstützte Zeichenklasse in Ignore-Regel.')
                found=found or (ascii_char and checks[name]);i=end+2;continue
        if i+2<len(value) and value[i+1]=='-':
            found=found or value[i]<=char<=value[i+2];i+=3
        else:found=found or value[i]==char;i+=1
    return not found if negative else found


def match(tokens,value):
    def closure(states):
        result=set(states);pending=list(states)
        while pending:
            i=pending.pop()
            if i<len(tokens) and tokens[i][0] in {'star','all','directory_start'}:
                following=i+(2 if tokens[i][0]=='directory_start' else 1)
                if following not in result:result.add(following);pending.append(following)
        return result
    states=closure({0})
    for char in value:
        following=set()
        for i in states:
            if i>=len(tokens):continue
            kind,argument=tokens[i]
            if kind=='literal' and char==argument:following.add(i+1)
            elif kind in {'any','class'} and char!='/' and (kind=='any' or _class(argument,char)):following.add(i+1)
            elif kind=='all' or (kind=='star' and char!='/'):following.add(i)
            elif kind=='directory_start':
                following.add(i+1)
                if char=='/':following.add(i)
            elif kind=='directory_body':
                following.add(i)
                if char=='/':following.add(i-1)
        states=closure(following)
        if not states:return False
    return len(tokens) in states


class Rule:
    def __init__(self,line,base='',source=''):
        self.include=line.startswith('!')
        pattern=line[1:] if self.include else line
        self.directory=pattern.endswith('/')
        pattern=pattern.rstrip('/')
        self.anchored='/' in pattern
        self.tokens=_tokens(pattern.lstrip('/'))
        self.base=base;self.source=source

    def matches(self,relative,directory):
        if self.directory and not directory:return False
        if self.base:
            if not relative.startswith(self.base+'/'):return False
            relative=relative[len(self.base)+1:]
        return match(self.tokens,relative if self.anchored else relative.rsplit('/',1)[-1])


class Filter:
    def __init__(self,root,policies=None):
        self.root=Path(root)
        self.policies={} if policies is None else dict(policies)
        self.frozen=policies is not None
        self.cache={}
        self.defaults=[Rule(p,source='App-Standard: '+p) for p in DEFAULTS]
        self.local=self.load('.local-agent-ignore')

    def load(self,relative):
        if relative not in self.policies and not self.frozen:
            try:data,_=read_at(self.root,relative,MAX_POLICY,allow_policy=True)
            except StoreError as exc:
                # Missing policy is normal; an existing unsafe policy must fail closed.
                if (self.root/relative).exists() or (self.root/relative).is_symlink():raise exc
                data=b''
            try:self.policies[relative]=data.decode('utf-8-sig')
            except UnicodeError:raise StoreError('Ignore-Regeln müssen UTF-8-Text sein.') from None
        raw=self.policies.get(relative,'')
        if sum(len(v.encode()) for v in self.policies.values())>1024*1024:
            raise StoreError('Zu viele Ignore-Regeln im Projekt.')
        base=str(PurePosixPath(relative).parent)
        if base=='.':base=''
        rules=[]
        for number,line in enumerate(raw.splitlines(),1):
            while line.endswith(' '):
                slashes=len(line[:-1])-len(line[:-1].rstrip('\\'))
                if slashes%2:break
                line=line[:-1]
            if not line or line.startswith('#') or line=='!':continue
            if len(line)>512:raise StoreError('Ein Ignore-Muster ist zu lang.')
            rules.append(Rule(line,base,f'{relative}:{number} · {line}'))
        if len(rules)>MAX_RULES:raise StoreError('Zu viele Ignore-Regeln.')
        return rules

    def reason(self,relative,directory=False):
        if protected(relative,rules=True):return 'Geschützter Pfad oder Regeldatei'
        parts=relative_path(relative)
        for n in range(1,len(parts)+1):
            candidate='/'.join(parts[:n]);is_dir=n<len(parts) or directory
            rules=list(self.defaults)
            for depth in range(n):
                base='/'.join(parts[:depth]);policy=(base+'/' if base else '')+'.gitignore'
                if policy not in self.cache:self.cache[policy]=self.load(policy)
                rules+=self.cache[policy]
            rules+=self.local
            reason=None
            for rule in rules:
                if rule.matches(candidate,is_dir):reason=None if rule.include else rule.source
            if reason:return reason
        return None

    def scan(self):
        rows=[];visited=0
        def walk(fd,base='',depth=0):
            nonlocal visited
            if depth>40:raise StoreError('Projektverzeichnis zu tief verschachtelt.')
            with os.scandir(fd) as entries:
                for entry in entries:
                    relative=(base+'/' if base else '')+entry.name
                    visited+=1
                    if visited>MAX_ENTRIES:raise StoreError('Zu viele Einträge: Ausschlüsse ergänzen (maximal 8.000 geprüfte Dateien und Ordner).')
                    info=entry.stat(follow_symlinks=False);directory=stat.S_ISDIR(info.st_mode)
                    reason=self.reason(relative,directory)
                    if stat.S_ISLNK(info.st_mode):reason='Symbolische Verknüpfung · nicht verfolgt'
                    elif not directory and not stat.S_ISREG(info.st_mode):reason='Keine reguläre Datei'
                    if directory and not reason:
                        child=os.open(entry.name,os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,dir_fd=fd)
                        try:walk(child,relative,depth+1)
                        finally:os.close(child)
                    else:
                        row=dict(path=relative+('/' if directory else ''),excluded=bool(reason),reason=reason or '',
                                 size=0 if directory else info.st_size,directory=directory,
                                 signature=[info.st_dev,info.st_ino,info.st_size,info.st_mtime_ns])
                        rows.append(row)
        fd=open_directory(self.root)
        try:walk(fd)
        except OSError:raise StoreError('Projekt wurde während der Prüfung verändert oder ist nicht vollständig lesbar.') from None
        finally:os.close(fd)
        return sorted(rows,key=lambda r:r['path'])

    def fingerprint(self):
        raw=json.dumps(self.policies,ensure_ascii=False,sort_keys=True,separators=(',',':'))
        return hashlib.sha256(raw.encode()).hexdigest()
