"""Private immutable document copies, source selection and reviewed new exports."""
import asyncio
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import stat
import sys
import time
import itertools
import sqlite3
from .store import StoreError,identifier,uid,now,serialize
from .policy import open_directory,read_at,protected
from .document_formats import report,parse,FormatError,table_rows,write_office
from .code_tests import process,PYTHON

MAX_INPUT=8*1024*1024
MAX_OUTPUT=8*1024*1024
MAX_DOCUMENTS=100
TEXT_EXTENSIONS={'.txt','.md','.py','.swift','.js','.ts','.tsx','.jsx','.json','.yaml','.yml','.toml','.csv','.html','.css','.c','.cpp','.h','.rs','.go','.java','.cs','.sh','.sql','.xml','.tsv'}
EXTENSIONS=TEXT_EXTENSIONS|{'.pdf','.docx','.xlsx'}


def digest(data):return hashlib.sha256(data).hexdigest()


def new_directory(root,kind,value):
    parent=root/kind;parent.mkdir(mode=0o700,exist_ok=True)
    try:
        fd=open_directory(parent)
        try:os.mkdir(value,0o700,dir_fd=fd)
        finally:os.close(fd)
    except OSError:raise StoreError('Privater Dokumentordner ist nicht sicher erreichbar.') from None
    return parent/value


def source_bytes(value):
    if not isinstance(value,str):raise StoreError('Bitte einen Dateipfad auswählen.')
    path=Path(value).expanduser()
    if not path.is_absolute() or '..' in path.parts or protected(str(path).lstrip('/'),rules=True):
        raise StoreError('Dieser Pfad ist geschützt oder nicht absolut.')
    suffix=path.suffix.lower()
    if not suffix and path.name in {'README','LICENSE','Dockerfile'}:suffix='.txt'
    if suffix not in EXTENSIONS:raise StoreError('Unterstützt: UTF-8-Text/Code, PDF, DOCX und XLSX. Keine Makroformate oder alten DOC/XLS-Dateien.')
    limit=512*1024 if suffix in TEXT_EXTENSIONS else MAX_INPUT
    try:
        parent=open_directory(path.parent)
        try:fd=os.open(path.name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=parent)
        finally:os.close(parent)
        with os.fdopen(fd,'rb') as stream:
            before=os.fstat(stream.fileno())
            if not stat.S_ISREG(before.st_mode) or before.st_nlink!=1 or before.st_size>limit:raise StoreError('Datei zu groß oder kein unabhängiges reguläres Dokument. Text bis 512 KiB, PDF/Office bis 8 MiB.')
            data=stream.read(limit+1);after=os.fstat(stream.fileno())
            if len(data)>limit or (before.st_ino,before.st_size,before.st_mtime_ns,before.st_ctime_ns)!=(after.st_ino,after.st_size,after.st_mtime_ns,after.st_ctime_ns):
                raise StoreError('Datei während des Imports verändert oder zu groß.')
        return path.name,suffix,data
    except OSError:raise StoreError('Datei nicht lesbar oder symbolisch verknüpft. Das Original wurde nicht verändert.') from None


class Documents:
    def __init__(self,store,backend_root):
        self.store=store;self.root=store.root;self.backend=Path(backend_root);self.lock=asyncio.Lock()

    def _record(self,document_id):
        row=self.store.get('attachment',document_id)
        if row.get('scope')!='document' or row.get('version')!=1:raise StoreError('Kein Dokument aus der Dateibibliothek.')
        return row

    def sections(self,document_id):
        row=self._record(document_id)
        raw,_=read_at(self.root/'documents'/row['id'],'sections.json',600*1024)
        if digest(raw)!=row['content_sha256']:raise StoreError('Gespeicherter Dokumenttext verändert. Datei neu importieren.')
        try:value=json.loads(raw)
        except (ValueError,UnicodeError):raise StoreError('Dokumenttext beschädigt.') from None
        return row,value['sections']

    def list(self,query='',offset=0):
        if not isinstance(query,str) or len(query)>200 or type(offset) is not int or offset<0:raise StoreError('Ungültige Dokumentliste.')
        rows=self.store.db.execute("SELECT * FROM entities WHERE kind='attachment' AND json_extract(data,'$.scope')='document' AND is_archived=0 AND instr(unicode_casefold(json_extract(data,'$.name')),unicode_casefold(?))>0 ORDER BY rowid DESC LIMIT 51 OFFSET ?",(query,offset)).fetchall()
        return dict(items=[self.store._value(r) for r in rows[:50]],has_more=len(rows)>50)

    def get(self,document_id,offset=0,query=''):
        if type(offset) is not int or offset<0 or not isinstance(query,str) or len(query)>200:raise StoreError('Ungültige Quellenauswahl.')
        row,sections=self.sections(document_id)
        selected=[s for s in sections if query.casefold() in (s['label']+' '+s['text']).casefold()]
        # Individual pages can be large; preview caps each without hiding it.
        values=[]
        for item in selected[offset:offset+20]:
            raw=item['text'].encode();part=dict(item,text=raw[:16384].decode('utf-8',errors='ignore'),truncated=len(raw)>16384)
            values.append(part)
        return dict(document=row,sections=values,has_more=len(selected)>offset+20,total=len(selected))

    async def _process(self,source,extension,output=None):
        if sys.platform!='darwin':raise StoreError('Das lokale Dokumentprofil benötigt macOS.')
        helper=self.backend/'desktop/build/DocumentTool';worker=self.backend/'scripts/document_worker.py'
        executable=helper if extension=='.pdf' or output is not None else PYTHON
        native=executable==helper
        if not executable.is_file():raise StoreError('Dokumentwerkzeug fehlt. App mit Build Mac App.command erneut bauen.')
        args=['/usr/bin/sandbox-exec']
        scratch=source.parent/'scratch'
        if native:scratch.mkdir(mode=0o700)
        parameters=dict(EXECUTABLE=executable,TOOL_DIR=helper.parent,PYTHON_HOME=PYTHON.parent.parent,PACKAGES=PYTHON.parent.parent/'lib/python3.12/site-packages',CODE=self.backend/'scripts',INPUT=source,OUTPUT=output or '/dev/null',SCRATCH=scratch)
        for key,value in parameters.items():args+=['-D',key+'='+str(value)]
        args+=['-f',str(self.backend/('config/pdf-document.sb' if native else 'config/document-parser.sb')),str(executable)]
        if output is not None:args+=['pdf',str(source),str(output)]
        elif extension=='.pdf':args+=['extract',str(source)]
        else:args+=['-I','-S','-B',str(worker),str(source),extension]
        env=dict(PATH='/usr/bin:/bin',HOME=str(scratch),CFFIXED_USER_HOME=str(scratch),TMPDIR=str(scratch),LANG='en_US.UTF-8',PYTHONDONTWRITEBYTECODE='1')
        try:code,out,err=await process(args,source.parent,env,90,output_limit=1024*1024,rss_limit=512*1024*1024,disk_root=scratch if native else None)
        except asyncio.TimeoutError:raise StoreError('Dokument-Zeitlimit erreicht. Dokument aufteilen; kein ungeschützter Ersatzweg.') from None
        finally:
            if native:shutil.rmtree(scratch)
        try:value=json.loads(out.decode('utf-8'))
        except (ValueError,UnicodeError):raise StoreError('Dokumentwerkzeug lieferte keinen gültigen Abschluss. Keine erfolgreiche Verarbeitung behauptet.') from None
        if not isinstance(value,dict) or code!=0 or value.get('error'):
            message=value.get('error') if isinstance(value,dict) else None
            raise StoreError(message if isinstance(message,str) and len(message)<300 else 'Lokale Dokumentverarbeitung fehlgeschlagen.')
        return value

    async def import_file(self,path):
        if self.lock.locked():raise StoreError('Ein Dokument wird bereits verarbeitet. Bitte kurz warten.')
        async with self.lock:
            count=self.store.db.execute("SELECT count(*) FROM entities WHERE kind='attachment' AND json_extract(data,'$.scope')='document'").fetchone()[0]
            if count>=MAX_DOCUMENTS:raise StoreError('Die erste Dateibibliothek ist auf 100 Dokumente begrenzt.')
            name,extension,data=await asyncio.to_thread(source_bytes,path)
            document_id=uid()
            while self.store.db.execute("SELECT 1 FROM entities WHERE kind='attachment' AND json_extract(data,'$.scope')='document' AND substr(id,1,8)=?",(document_id[:8],)).fetchone():document_id=uid()
            directory=new_directory(self.root,'documents',document_id)
            source=directory/('original'+extension)
            try:
                source.write_bytes(data);os.chmod(source,0o600)
                try:value=await asyncio.to_thread(parse,source,extension) if extension in TEXT_EXTENSIONS else await self._process(source,extension)
                except FormatError as exc:raise StoreError(str(exc)) from None
                if value.get('version')!=1 or not isinstance(value.get('sections'),list) or not isinstance(value.get('warnings'),list):raise StoreError('Ungültiges Dokumentprotokoll.')
                sections=value['sections'];warnings=value['warnings']
                if len(warnings)>150 or any(not isinstance(w,str) or len(w)>500 for w in warnings):raise StoreError('Ungültige Dokumenthinweise.')
                for item in sections:
                    if not isinstance(item,dict) or set(item)!={'id','label','text','method'} or any(not isinstance(v,str) for v in item.values()) or len(item['label'])>160 or item['method'] not in {'text','ocr','unreadable'}:
                        raise StoreError('Ungültiger Quellenabschnitt.')
                # Normalize IDs ourselves; child output cannot choose paths/actions.
                try:value=report(sections,warnings)
                except FormatError as exc:raise StoreError(str(exc)) from None
                raw=json.dumps(value,ensure_ascii=False).encode()
                if len(raw)>600*1024:raise StoreError('Dokumentbericht zu groß. Datei aufteilen.')
                (directory/'sections.json').write_bytes(raw);os.chmod(directory/'sections.json',0o600)
                if digest(source.read_bytes())!=digest(data):raise StoreError('Importkopie während der Verarbeitung verändert.')
                row=dict(id=document_id,scope='document',version=1,name=name,size=len(data),format=extension[1:],sha256=digest(data),content_sha256=digest(raw),section_count=len(value['sections']),warnings=value['warnings'],created_at=now())
                with self.store.transaction():
                    self.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(document_id,'attachment',serialize(row)))
                    self.store._event('document.imported',dict(id=document_id))
                return self._record(document_id)
            except BaseException:
                shutil.rmtree(directory);raise

    def select(self,document_id,query,budget,section_ids=None):
        import re
        row,sections=self.sections(document_id)
        stop={'die','der','das','und','in','im','auf','von','zu','ist','sind','was','wie','welche','welcher','bitte','the','a','an','is','of','seite','nennen','nenne'}
        terms=set(sorted(set(re.findall(r'\w+',query.casefold()))-stop,key=lambda t:(-len(t),t))[:16])
        if section_ids:
            if not isinstance(section_ids,list) or len(section_ids)>4 or len(set(section_ids))!=len(section_ids) or any(not isinstance(s,str) for s in section_ids):raise StoreError('Bis zu vier Quellenabschnitte auswählen.')
            selected=[s for s in sections if s['id'] in section_ids]
            if len(selected)!=len(section_ids):raise StoreError('Quellenabschnitt gehört nicht zu diesem Dokument.')
        else:
            def score(s):
                words=set(re.findall(r'\w+',s['text'].casefold()));labels=set(re.findall(r'\w+',s['label'].casefold()))
                return len(terms & words)+3*len(terms & labels)
            selected=sorted(sections,key=score,reverse=True)[:2]
        sources=[];parts=[];remaining=max(0,budget)
        for i,item in enumerate(selected):
            marker='Q'+row['id'][:8]+':'+item['id']
            method=' · OCR' if item['method']=='ocr' else ' · nicht lesbar' if item['method']=='unreadable' else ''
            prefix='['+marker+'] '+row['name']+' · '+item['label']+method+'\n'
            room=max(0,remaining//max(1,len(selected)-i)-len(prefix.encode()))
            raw=item['text'].encode();start=0
            if len(raw)>room and room>0:
                hits=[]
                for term in sorted(terms,key=lambda t:(-len(t),t)):
                    hits.extend(m.start() for m in itertools.islice(re.finditer(r'(?<!\w)'+re.escape(term)+r'(?!\w)',item['text'],re.I),max(0,200-len(hits))))
                if hits:
                    focus=max(hits,key=lambda p:sum(abs(p-q)<max(40,room//2) for q in hits))
                    start=max(0,focus-min(60,room//4))
            excerpt=item['text'][start:].encode()[:room].decode('utf-8',errors='ignore')
            if not excerpt:continue
            part=prefix+excerpt;parts.append(part);remaining-=len(part.encode())+1
            sources.append(dict(document_id=row['id'],section_id=item['id'],marker=marker,label=item['label'],method=item['method'],excerpt=excerpt,start_character=start,truncated=start>0 or len(excerpt.encode())<len(raw)))
            if row.get('origin')=='public_web':
                sources[-1].update(url=row['source_url'],fetched_at=row['fetched_at'])
        return row,'\n'.join(parts),sources

    async def prepare_result(self,title,content,format):
        if not isinstance(title,str) or not title.strip() or len(title.encode())>160 or not isinstance(content,str) or not content.strip() or len(content.encode())>65536 or format not in {'md','csv','docx','xlsx','pdf'}:
            raise StoreError('Ergebnis benötigt einen Titel bis 160 Bytes und Inhalt bis 64 KiB sowie ein freigegebenes Format.')
        if any(ord(c)<32 and c not in '\n\r\t' for c in title+content):raise StoreError('Ergebnis enthält unzulässige Steuerzeichen.')
        if self.lock.locked():raise StoreError('Dokumentverarbeitung beschäftigt. Bitte kurz warten.')
        async with self.lock:
            count=self.store.db.execute("SELECT count(*) FROM entities WHERE kind='artifact' AND json_extract(data,'$.kind')='document_result'").fetchone()[0]
            if count>=100:raise StoreError('Die erste Ergebnisbibliothek ist auf 100 Dateien begrenzt.')
            result_id=uid();directory=new_directory(self.root,'document-results',result_id)
            output=directory/('result.'+format);warnings=[]
            try:
                preview=content
                if format=='pdf':
                    draft=directory/'draft.json';draft.write_text(json.dumps(dict(title=title,content=content),ensure_ascii=False));os.chmod(draft,0o600)
                    output.touch(mode=0o600);await self._process(draft,'.pdf',output)
                elif format in {'docx','xlsx'}:
                    try:warnings=await asyncio.to_thread(write_office,output,format,title,content)
                    except FormatError as exc:raise StoreError(str(exc)) from None
                    os.chmod(output,0o600)
                elif format=='csv':
                    try:rows,escaped=table_rows(content)
                    except FormatError as exc:raise StoreError(str(exc)) from None
                    buffer=io.StringIO(newline='');csv.writer(buffer).writerows(rows);preview=buffer.getvalue()
                    output.write_text('\ufeff'+preview,encoding='utf-8');os.chmod(output,0o600)
                    if escaped:warnings.append(str(escaped)+' mögliche Formeln als wörtlichen Text geschützt.')
                else:output.write_text(content,encoding='utf-8');os.chmod(output,0o600)
                data,_=read_at(directory,output.name,MAX_OUTPUT)
                if not data:raise StoreError('Leere Ergebnisdatei.')
                preview_file=directory/'preview.txt';preview_file.write_text(preview,encoding='utf-8');os.chmod(preview_file,0o600)
                row=dict(id=result_id,kind='document_result',version=1,title=title.strip(),format=format,size=len(data),sha256=digest(data),preview_sha256=digest(preview.encode()),warnings=warnings,created_at=now())
                with self.store.transaction():
                    self.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(result_id,'artifact',serialize(row)))
                    self.store._event('document.result_created',dict(id=result_id))
                return row
            except BaseException:shutil.rmtree(directory);raise

    def results(self):
        rows=self.store.db.execute("SELECT * FROM entities WHERE kind='artifact' AND json_extract(data,'$.kind')='document_result' ORDER BY rowid DESC LIMIT 100").fetchall()
        return dict(items=[self.store._value(r) for r in rows])

    def result(self,result_id):
        row=self.store.get('artifact',result_id)
        if row.get('kind')!='document_result' or row.get('version')!=1 or row.get('format') not in {'md','csv','docx','xlsx','pdf'}:raise StoreError('Kein freigegebenes Dokumentergebnis.')
        data,_=read_at(self.root/'document-results'/row['id'],'preview.txt',100000)
        if digest(data)!=row['preview_sha256']:raise StoreError('Ergebnisvorschau wurde verändert.')
        return dict(result=row,preview=data.decode('utf-8'))

    def export(self,result_id,destination,confirmed=False):
        if confirmed is not True:raise StoreError('Neue Ergebnisdatei ausdrücklich zum Speichern auswählen.')
        row=self.result(result_id)['result']
        if not isinstance(destination,str):raise StoreError('Bitte ein Speicherziel auswählen.')
        target=Path(destination).expanduser()
        if target==self.root or self.root in target.parents:raise StoreError('Ergebnisse außerhalb des privaten App-Datenordners speichern.')
        if not target.is_absolute() or '..' in target.parts or target.suffix.lower()!='.'+row['format'] or protected(str(target).lstrip('/'),rules=True):
            raise StoreError('Speicherziel geschützt, nicht absolut oder mit falscher Dateiendung.')
        data,_=read_at(self.root/'document-results'/row['id'],'result.'+row['format'],MAX_OUTPUT)
        if digest(data)!=row['sha256']:raise StoreError('Ergebnisdatei verändert. Nicht exportiert.')
        try:fd=open_directory(target.parent)
        except OSError:raise StoreError('Speicherordner nicht sicher erreichbar.') from None
        temporary='.local-agent-export-'+uid()+'.tmp'
        try:
            handle=os.open(temporary,os.O_CREAT|os.O_EXCL|os.O_WRONLY|os.O_NOFOLLOW,0o600,dir_fd=fd)
            with os.fdopen(handle,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
            # link is an atomic create-if-absent; existing files and symlinks are
            # never replaced, even if they appeared after the save dialog.
            os.link(temporary,target.name,src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
            os.fsync(fd)
        except FileExistsError:raise StoreError('Am Ziel liegt bereits eine Datei. Bitte einen neuen Namen wählen; nichts überschrieben.') from None
        except OSError:raise StoreError('Speichern nicht abschließend bestätigt. Zielordner prüfen, bevor du erneut speicherst.') from None
        finally:
            try:os.unlink(temporary,dir_fd=fd)
            except FileNotFoundError:pass
            os.close(fd)
        try:self.store.event('document.exported',dict(id=row['id']))
        except sqlite3.Error:raise StoreError('Datei wurde erstellt, aber das lokale Protokoll konnte nicht abgeschlossen werden. Datei am Ziel prüfen; nichts überschreiben.') from None
        return dict(state='exported',name=target.name)
