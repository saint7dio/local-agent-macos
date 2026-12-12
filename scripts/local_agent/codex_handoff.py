"""Offline Codex readiness and exact handoff drafts, not execution authority.

This module never starts app-server, reads credentials, logs in or sends a turn.
The installed CLI schema is inspected under a no-network/no-home-read profile.
Unsupported versions fail closed; selected excerpts are local immutable data.
"""
import hashlib
import json
import os
import re
import selectors
import signal
import stat
import subprocess
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from .policy import read_at
from .store import StoreError, identifier, now, serialize, uid
from coordination import locked, BusyError

CLI = Path('/Applications/ChatGPT.app/Contents/Resources/codex-cli/CodexCLI.app/Contents/MacOS/codex')
SIGNING_REQUIREMENT = '=anchor apple generic and certificate leaf[subject.OU] = "2DC432GLL2"'
MAX_CONTEXT = 65536
MAX_PROMPT = 4000
MAX_FILES = 8
SCOPE = 'codex_handoff_v1'
NOTICE = ('Vorgesehener Empfänger: OpenAI über Codex. Enthalten sind nur der unten sichtbare Auftrag, '
          'Projektname, ausgewählte relative Dateinamen und die gezeigten Textauszüge. '
          'Keine bisherigen Chats, Originalpfade, übrigen Projektdateien oder gespeicherten Anmeldungen. '
          'Ausgewählte Texte selbst auf Geheimnisse prüfen; Inhalte werden nicht automatisch redigiert. '
          'Diese Vorschau bleibt lokal und ist keine Übertragungs- oder Ausführungsfreigabe.')


def digest(value):
    return hashlib.sha256(serialize(value).encode()).hexdigest()


def _bounded_process(args, cwd, timeout=20, limit=65536):
    """Fixed metadata commands, separated argv, bounded output and process group."""
    process = None
    try:
        process = subprocess.Popen(args, cwd=cwd, env={'PATH':'/usr/bin:/bin:/usr/sbin:/sbin','LANG':'en_US.UTF-8'},
                                   stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                   start_new_session=True)
        output = bytearray(); total = 0; deadline = time.monotonic()+timeout
        with selectors.DefaultSelector() as selector:
            selector.register(process.stdout,selectors.EVENT_READ,True)
            selector.register(process.stderr,selectors.EVENT_READ,False)
            while selector.get_map():
                if time.monotonic() >= deadline: raise StoreError('Codex-Diagnose hat ihr Zeitlimit erreicht.')
                for key,_ in selector.select(min(0.1,max(0,deadline-time.monotonic()))):
                    data = key.fileobj.read1(4096)
                    if not data: selector.unregister(key.fileobj);continue
                    total += len(data)
                    if total > limit: raise StoreError('Codex-Diagnose überschreitet das Ausgabelimit.')
                    if key.data: output.extend(data)
        process.wait(timeout=max(.01,deadline-time.monotonic()))
        if process.returncode: raise StoreError('Codex-Metadaten konnten im eingeschränkten Diagnoseprofil nicht geprüft werden.')
        return bytes(output)
    except (OSError,subprocess.TimeoutExpired):
        raise StoreError('Codex-Diagnose nicht verfügbar oder Zeitlimit erreicht.') from None
    finally:
        if process:
            if process.poll() is None:
                try: os.killpg(process.pid,signal.SIGKILL)
                except ProcessLookupError: pass
            process.wait();process.stdout.close();process.stderr.close()


def supports_restricted_reads(schema):
    """Require explicit schema fields; readOnly alone traditionally reads Home."""
    if not isinstance(schema,dict):return False
    definitions = schema.get('definitions',{})
    if not isinstance(definitions,dict):return False
    def resolve(node,depth=0):
        if not isinstance(node,dict) or depth>12:return {}
        ref=node.get('$ref')
        if ref is not None:
            if not isinstance(ref,str) or not ref.startswith('#/definitions/'):return {}
            return resolve(definitions.get(ref[14:]),depth+1)
        return node
    def alternatives(node):
        node=resolve(node)
        rows=node.get('oneOf',node.get('anyOf'))
        return [resolve(v) for v in rows] if isinstance(rows,list) else [node]
    def properties(node):
        fields=node.get('properties',{})
        return fields if isinstance(fields,dict) else {}
    def field_type(fields,name,key):
        value=fields.get(name,{})
        return value.get(key) if isinstance(value,dict) else None
    policies=alternatives(properties(schema).get('sandboxPolicy'))
    for policy in policies:
        for variant in alternatives(policy):
            fields=properties(variant)
            if field_type(fields,'type','enum')!=['readOnly']:continue
            for access in alternatives(fields.get('access')):
                props=properties(access)
                if (field_type(props,'type','enum')==['restricted'] and
                    field_type(props,'readableRoots','type')=='array' and
                    field_type(props,'includePlatformDefaults','type')=='boolean'):
                    return True
    return False


def diagnose(backend_root):
    result=dict(found=False,signature_verified=False,cli_version=None,restricted_reads=False,
                protocol_compatible=False,execution_available=False,authentication_checked=False,
                cloud_contacted=False,cli_path=str(CLI),schema_sha256=None)
    if not CLI.exists():return dict(result,message='Die bekannte gebündelte Codex-CLI wurde nicht gefunden. Keine automatische Installation.')
    try:
        # Do not follow a replaced executable or an ancestor link.
        current=Path('/')
        for part in CLI.parts[1:]:
            current=current/part;info=current.lstat()
            if stat.S_ISLNK(info.st_mode) or info.st_uid not in {0,os.getuid()} or info.st_mode & stat.S_IWOTH:
                raise StoreError('Codex-Pfad ist symbolisch verknüpft, fremd oder allgemein beschreibbar.')
        if not stat.S_ISREG(CLI.stat().st_mode) or not os.access(CLI,os.X_OK):raise StoreError('Codex-Datei ist kein ausführbares Programm.')
        result['found']=True
        _bounded_process(['/usr/bin/codesign','--verify','--strict','-R',SIGNING_REQUIREMENT,str(CLI)],str(Path(backend_root)),timeout=10)
        result['signature_verified']=True
        profile=Path(backend_root)/'config/codex-diagnostics.sb'
        if profile.is_symlink() or not profile.is_file():raise StoreError('Festes Codex-Diagnoseprofil fehlt.')
        with tempfile.TemporaryDirectory(prefix='local-agent-codex-',dir='/private/tmp') as folder:
            output=Path(folder).resolve()
            base=['/usr/bin/sandbox-exec','-f',str(profile),'-D','EXECUTABLE='+str(CLI),'-D','OUTPUT='+str(output),str(CLI)]
            raw=_bounded_process(base+['--version'],str(output),timeout=10,limit=8192)
            version=raw.decode('utf-8').strip()
            if not re.fullmatch(r'codex-cli [0-9]+\.[0-9]+\.[0-9]+[A-Za-z0-9.+-]*',version):raise StoreError('Codex-Version nicht eindeutig erkennbar.')
            result['cli_version']=version
            _bounded_process(base+['app-server','generate-json-schema','--out',str(output/'schemas')],str(output))
            schema_raw,_=read_at(output,'schemas/v2/TurnStartParams.json',2*1024*1024,allow_policy=True)
            result['schema_sha256']=hashlib.sha256(schema_raw).hexdigest()
            result['restricted_reads']=supports_restricted_reads(json.loads(schema_raw))
            result['protocol_compatible']=result['restricted_reads']
        result['message']=('Protokoll unterstützt begrenzte Leserechte. Anmeldung und Ausführungsadapter sind noch nicht freigeschaltet.'
                           if result['restricted_reads'] else
                           'Diese Codex-Version unterstützt keine explizit begrenzten Leserechte. Übergabe bleibt gesperrt; kein Ersatz durch allgemeines Nur-Lesen.')
        return result
    except (StoreError,OSError,ValueError,TypeError) as exc:
        message=str(exc) if isinstance(exc,StoreError) else 'Lokale Codex-Metadaten sind nicht sicher prüfbar.'
        return dict(result,message=message)


class Handoffs:
    def __init__(self,store,workspaces,backend_root):
        self.store=store;self.workspaces=workspaces;self.root=Path(backend_root)

    def prepare(self,workspace_id,paths,prompt):
        workspace_id=identifier(workspace_id)
        if not isinstance(prompt,str) or not prompt.strip():raise StoreError('Bitte einen Auftrag für die Vorschau eingeben.')
        try:
            if len(prompt.encode())>MAX_PROMPT or '\0' in prompt:raise StoreError('Auftrag auf höchstens 4.000 UTF-8-Bytes begrenzen.')
        except UnicodeError:raise StoreError('Auftrag enthält ungültige Textzeichen.') from None
        if (not isinstance(paths,list) or not 1<=len(paths)<=MAX_FILES or
            any(not isinstance(p,str) for p in paths) or len(set(paths))!=len(paths)):
            raise StoreError('Eine bis acht unterschiedliche Projektdateien ausdrücklich auswählen.')
        try:
            with ExitStack() as locks:
                locks.enter_context(locked(self.root/'state/job.lock'))
                locks.enter_context(locked(self.root/'logs/ui-turn.lock'))
                workspace,_,_=self.workspaces._data(workspace_id)
                sources=[];total=0
                for path in paths:
                    source=self.workspaces.read(workspace_id,path)
                    text=source['text'];size=len(text.encode())
                    total+=size
                    if total>MAX_CONTEXT:raise StoreError('Ausgewählte Auszüge überschreiten zusammen 64 KiB. Weniger oder kleinere Dateien wählen.')
                    sources.append(dict(path=path,text=text,bytes=size,total_bytes=source['total_bytes'],
                                        truncated=source['truncated'],sha256=hashlib.sha256(text.encode()).hexdigest()))
                packet=dict(version=1,recipient='OpenAI / Codex',project_name=workspace['name'],prompt=prompt.strip(),sources=sources)
                value=dict(id=uid(),scope=SCOPE,workspace_id=workspace_id,title=prompt.strip().splitlines()[0][:80],
                           created_at=now(),packet=packet,packet_sha256=digest(packet),context_bytes=total,
                           payload_bytes=len(serialize(packet).encode()),transmitted=False,notice=NOTICE)
                with self.store.transaction():
                    self.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(value['id'],'plan',serialize(value)))
                    self.store._event('codex_handoff.prepared',dict(id=value['id']))
                return self.get(value['id'])
        except BusyError:raise StoreError('Ein anderer Auftrag läuft. Vorschau nach Abschluss erneut erstellen.') from None

    def get(self,handoff_id):
        value=self.store.get('plan',identifier(handoff_id))
        if value.get('scope')!=SCOPE or not isinstance(value.get('packet'),dict) or value.get('packet_sha256')!=digest(value['packet']):
            raise StoreError('Keine unveränderte Codex-Übergabevorschau.')
        return value

    def list(self,archived=False,offset=0):
        if type(archived) is not bool or type(offset) is not int or offset<0:raise StoreError('Ungültige Vorschauseite.')
        rows=self.store.db.execute("SELECT id FROM entities WHERE kind='plan' AND is_archived=? AND json_extract(data,'$.scope')=? ORDER BY rowid DESC LIMIT 51 OFFSET ?",(int(archived),SCOPE,offset)).fetchall()
        values=[self.get(r['id']) for r in rows[:50]]
        return dict(items=[{k:v[k] for k in ('id','title','created_at','workspace_id','context_bytes','payload_bytes','is_archived','transmitted')} for v in values],has_more=len(rows)>50)

    def archive(self,handoff_id,restore=False):
        with self.store.transaction():
            value=self.get(handoff_id);target=not restore
            if value['is_archived']!=target:
                self.store.db.execute("UPDATE entities SET is_archived=?,archived_at=? WHERE kind='plan' AND id=?",(int(target),now() if target else None,value['id']))
                self.store._event('codex_handoff.restored' if restore else 'codex_handoff.archived',dict(id=value['id']))
        return self.get(handoff_id)

    def start(self,handoff_id,confirmed):
        self.get(handoff_id)
        # No execution path exists in this increment, even with a forged UI flag.
        raise StoreError('Codex-Ausführung ist noch nicht freigeschaltet. Die Vorschau erteilt keine Cloud- oder Werkzeugfreigabe.')
