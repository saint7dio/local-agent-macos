"""Private NDJSON archive service with a durable, replayable event stream.

Run: PYTHONPATH=scripts python3 -m local_agent.server --data /private/path
Native chat and explicit text import use fixed methods. No shell or SQL actions are exposed.
"""
import argparse
import asyncio
import fcntl
import json
import os
import socket
import signal
import stat
import struct
from pathlib import Path
from .protocol import MAX_FRAME, encode, reject_constant
from .store import Store, StoreError

WRITE_TIMEOUT = 2.0


class ArchiveServer:
    def __init__(self, root, write_timeout=WRITE_TIMEOUT, backend_root=None):
        self.store = Store(root)
        self.path = self.store.root / 'agent.sock'
        self.server = None
        self.lock_fd = None
        self.sessions = set()
        self.write_timeout = write_timeout
        self.desktop=None
        self.chat=None
        self.tasks=None
        self.documents=None
        self.handoffs=None
        self.repo_maps=None
        self.web_sources=None
        self.practice=None
        from .workspaces import Workspaces
        self.workspaces=Workspaces(self.store.root)
        if backend_root is not None:
            from .desktop_bridge import DesktopBridge
            self.desktop=DesktopBridge(self.store,backend_root)

    async def start(self):
        if len(os.fsencode(self.path)) >= 104:
            raise StoreError('Socket-Pfad zu lang; kürzeren App-Datenordner verwenden.')
        lock = self.store.root / 'service.lock'
        self.lock_fd = os.open(lock,os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK,0o600)
        try:
            info=os.fstat(self.lock_fd)
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                raise StoreError('Unsichere Dienstsperre.')
            os.fchmod(self.lock_fd,0o600)
            fcntl.flock(self.lock_fd,fcntl.LOCK_EX | fcntl.LOCK_NB)
            if self.path.is_symlink():
                raise StoreError('Socket darf kein Symlink sein.')
            if self.path.exists():
                info = self.path.lstat()
                if info.st_uid != os.getuid() or not stat.S_ISSOCK(info.st_mode):
                    raise StoreError('Socket-Pfad ist anderweitig belegt.')
                probe = socket.socket(socket.AF_UNIX,socket.SOCK_STREAM)
                probe.settimeout(0.2)
                try:
                    probe.connect(str(self.path))
                except ConnectionRefusedError:
                    self.path.unlink()  # Only an owned socket with no listener.
                else:
                    raise StoreError('Auf diesem Socket läuft bereits ein Dienst.')
                finally:
                    probe.close()
            if self.desktop:
                from .documents import Documents
                self.documents=Documents(self.store,self.desktop.root)
                from .web_sources import WebSources
                self.web_sources=WebSources(self.store,self.documents)
                from .chat import ChatEngine
                self.chat=ChatEngine(self.store,self.desktop.root,documents=self.documents)
                from .tasks import TaskEngine
                self.tasks=TaskEngine(self.store,self.desktop.root,self.workspaces,documents=self.documents)
                from .practice import Practice
                self.practice=Practice(self.store,self.workspaces,self.desktop.root)
                from .codex_handoff import Handoffs
                self.handoffs=Handoffs(self.store,self.workspaces,self.desktop.root)
                from .repo_map import RepoMaps
                self.repo_maps=RepoMaps(self.store,self.workspaces,self.desktop.root)
            self.server = await asyncio.start_unix_server(self._client,path=str(self.path),limit=MAX_FRAME)
            os.chmod(self.path,0o600)
            self.socket_identity = self.path.stat().st_ino
            if self.tasks:self.tasks.start()
            return self
        except BaseException:
            os.close(self.lock_fd);self.lock_fd=None
            raise

    async def close(self):
        if self.tasks:await self.tasks.close()
        if self.chat:await self.chat.close()
        if self.server:
            self.server.close();await self.server.wait_closed()
        tasks=list(self.sessions)
        for task in tasks:task.cancel()
        if tasks:await asyncio.gather(*tasks,return_exceptions=True)
        if self.server and self.path.exists() and self.path.lstat().st_ino == self.socket_identity:
            self.path.unlink()
        if self.lock_fd is not None:
            os.close(self.lock_fd);self.lock_fd=None
        self.store.close()

    async def _send(self,writer,value):
        writer.write(encode(value))
        await asyncio.wait_for(writer.drain(),timeout=self.write_timeout)

    @staticmethod
    def _check_peer(writer):
        peer=writer.get_extra_info('socket')
        # Linux: SO_PEERCRED; macOS: LOCAL_PEERCRED (uid follows version byte
        # padding in xucred). Filesystem mode protects unsupported Unix hosts.
        if hasattr(socket,'SO_PEERCRED'):
            _,uid,_=struct.unpack('3i',peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            if uid != os.getuid():raise PermissionError('Fremder Socket-Benutzer.')
        elif hasattr(os,'getuid') and __import__('sys').platform == 'darwin':
            raw=peer.getsockopt(0,1,76)  # SOL_LOCAL, LOCAL_PEERCRED, sizeof(xucred)
            uid=struct.unpack_from('I',raw,4)[0]
            if uid != os.getuid():raise PermissionError('Fremder Socket-Benutzer.')

    def dispatch(self,method,params):
        if self.web_sources and method.startswith('web_'):
            actions={
                'web_source_preview':({'url'},self.web_sources.preview,set()),
                'web_source_get':({'source_id'},self.web_sources.get,set()),
                'web_source_list':(set(),self.web_sources.list,{'offset'}),
            }
            if method not in actions:raise StoreError('Webaktion nicht freigegeben.')
            required,action,optional=actions[method]
            if not required<=set(params) or set(params)-(required|optional):raise StoreError('Ungültige Webquellenparameter.')
            return action(**params)
        if self.repo_maps:
            if method=='workspace_repo_map_get' and set(params)=={'map_id'}:return self.repo_maps.get(params['map_id'])
            if method=='chat_attach_repo_map' and set(params)=={'conversation_id','map_id'}:
                value=self.repo_maps.require_fresh(params['map_id'])
                return self.chat.attach_repo_map(params['conversation_id'],value)
        if self.handoffs and method.startswith('codex_'):
            actions={
                'codex_handoff_prepare':({'workspace_id','paths','prompt'},self.handoffs.prepare,set()),
                'codex_handoff_get':({'handoff_id'},self.handoffs.get,set()),
                'codex_handoff_list':(set(),self.handoffs.list,{'archived','offset'}),
                'codex_handoff_start':({'handoff_id','confirmed'},self.handoffs.start,set()),
            }
            if method in {'codex_handoff_archive','codex_handoff_restore'} and set(params)=={'handoff_id'}:
                return self.handoffs.archive(params['handoff_id'],restore=method=='codex_handoff_restore')
            if method not in actions:raise StoreError('Codex-Aktion nicht freigegeben.')
            required,action,optional=actions[method]
            if not required<=set(params) or set(params)-(required|optional):raise StoreError('Ungültige Codex-Parameter.')
            return action(**params)
        if self.chat and method in {'model_profile_archive','model_profile_restore'} and set(params)=={'model'}:
            from .models import Profiles
            return Profiles(self.store).archive(params['model'],restore=method=='model_profile_restore')
        if self.tasks and method.startswith('workflow_'):
            from .workflows import Workflows
            workflows=Workflows(self.store)
            if method=='workflow_list' and not params:return workflows.list()
            if method=='workflow_save':
                required={'name','title','steps','coding','context'}
                if not required<=set(params) or set(params)-required-{'workflow_id','expected_revision'}:raise StoreError('Ungültige Rezeptparameter.')
                return workflows.save(**params)
            if method in {'workflow_archive','workflow_restore'} and set(params)=={'workflow_id'}:return workflows.archive(params['workflow_id'],restore=method=='workflow_restore')
            raise StoreError('Rezeptaktion nicht freigegeben.')
        if self.tasks and method.startswith('task_'):
            actions={
                'task_create':({'title','steps'},self.tasks.create,{'workspace_id','paths','budget_seconds','coding','write_paths','test_paths','document_ids','model','new_paths','workflow_id','workflow_revision','context_paths','dependency_paths','coding_language','focused_context','coding_step_tests','static_typecheck','build_check'}),
                'task_get':({'run_id'},self.tasks.get,set()),
                'task_list':(set(),self.tasks.list,set()),
                'task_approval_preview':({'run_id'},self.tasks.approval_preview,set()),
                'task_approve':({'run_id'},self.tasks.approve,{'expected_plan_hash'}),
                'task_pause':({'run_id'},self.tasks.pause,set()),
                'task_resume':({'run_id'},self.tasks.resume,set()),
                'task_cancel':({'run_id'},self.tasks.cancel,set()),
                'task_review':({'run_id'},self.tasks.coding.review,set()),
                'task_build_artifact':({'run_id','artifact_id'},self.tasks.coding.build_artifact,set()),
                'task_test_report':({'run_id','artifact_id'},self.tasks.coding.test_report,set()),
                'task_adopt':({'ticket','confirmed'},self.tasks.coding.adopt,set()),
                'task_reset_copy':({'ticket','confirmed'},self.tasks.coding.reset,set()),
            }
            if method not in actions:raise StoreError('Aufgabenaktion nicht freigegeben.')
            required,action,optional=actions[method]
            if not required<=set(params) or set(params)-(required|optional):raise StoreError('Ungültige Aufgabenparameter.')
            return action(**params)
        if method=='project_activity' and self.chat:
            if not {'workspace_id'}<=set(params) or set(params)-{'workspace_id','offset'}:raise StoreError('Ungültige Projektparameter.')
            from .project_activity import activity
            return activity(self.store,self.workspaces,**params)
        if self.chat:
            if method=='chat_create' and not set(params)-{'model','workspace_id'}:return self.chat.create(**params)
            if method=='chat_attach_workspace' and set(params)=={'conversation_id','path'}:return self.chat.attach_workspace(**params)
            if method=='chat_attach_workspace_range' and set(params)=={'conversation_id','path','start_line','end_line','expected_sha256'}:return self.chat.attach_workspace(**params)
            if method=='chat_get' and set(params)=={'conversation_id'}:return self.chat.get(params['conversation_id'])
            if method=='chat_attach' and set(params)=={'conversation_id','path'}:return self.chat.attach(params['conversation_id'],params['path'])
            if method=='chat_attachment_enabled' and set(params)=={'conversation_id','attachment_id','enabled'}:
                return self.chat.enable(params['conversation_id'],params['attachment_id'],params['enabled'])
            if method=='chat_send' and set(params)=={'conversation_id','prompt'}:return self.chat.send(params['conversation_id'],params['prompt'])
            if method=='chat_cancel' and set(params)=={'run_id'}:return self.chat.cancel(params['run_id'])
            if method=='chat_link_document' and {'conversation_id','document_id'}<=set(params) and not set(params)-{'conversation_id','document_id','section_ids'}:return self.chat.link_document(**params)
            if method=='chat_document_sections' and set(params)=={'conversation_id','attachment_id','section_ids'}:return self.chat.select_sections(**params)
        if self.documents and method.startswith('document_'):
            actions={
                'document_list':(set(),self.documents.list,{'query','offset'}),
                'document_get':({'document_id'},self.documents.get,{'query','offset'}),
                'document_results':(set(),self.documents.results,set()),
                'document_result':({'result_id'},self.documents.result,set()),
                'document_export':({'result_id','destination','confirmed'},self.documents.export,set()),
            }
            if method not in actions:raise StoreError('Dokumentaktion nicht freigegeben.')
            required,action,optional=actions[method]
            if not required<=set(params) or set(params)-(required|optional):raise StoreError('Ungültige Dokumentparameter.')
            return action(**params)
        if self.desktop:
            sync_result=self.desktop.sync()
            if method=='desktop_info' and not params:
                return dict(backend_root=str(self.desktop.root),protocol=1)
            if method=='desktop_sync' and not params:return sync_result
            if method=='desktop_list':
                if set(params)-{'kind','archived','limit','offset','query'}:raise StoreError('Ungültige Verlaufsparameter.')
                return self.desktop.list(**params)
            if method=='desktop_get' and set(params)=={'run_id'}:return self.desktop.get(params['run_id'])
        actions={
            'archive_conversation':('conversation_id',self.store.archive_conversation),
            'restore_conversation':('conversation_id',self.store.restore_conversation),
            'archive_run':('run_id',self.store.archive_run),
            'restore_run':('run_id',self.store.restore_run),
        }
        if method in actions:
            key,action=actions[method]
            if set(params) != {key}:raise StoreError('Unerwartete Aktionsparameter.')
            result=action(params[key])
            entity=result['entity']
            # Do not echo whole conversations into an archive acknowledgement.
            result['entity']={k:entity.get(k) for k in ('id','is_archived','archived_at')}
            return result
        if method == 'snapshot' and not params:return self.store.snapshot()
        if method == 'list':
            if set(params)-{'kind','archived','limit','offset','query'}:raise StoreError('Unerwartete Listenparameter.')
            if params.get('kind') not in {'conversation','run'}:raise StoreError('Unbekannter Listentyp.')
            return dict(items=self.store.list_entities(**params))
        if method == 'queue' and not params:return dict(items=self.store.queued())
        raise StoreError('Aktion nicht freigegeben.')

    async def _client(self,reader,writer):
        task=asyncio.current_task();self.sessions.add(task)
        writer.transport.set_write_buffer_limits(high=65536,low=16384)
        try:
            self._check_peer(writer)
            while True:
                line=await reader.readline()
                if not line:return
                request_id=None
                try:
                    if not line.endswith(b'\n') or len(line)>MAX_FRAME:raise StoreError('Ungültige NDJSON-Nachricht.')
                    request=json.loads(line.decode('utf-8'),parse_constant=reject_constant)
                    if not isinstance(request,dict) or (type(request.get('version')) is not int or request.get('version') != 1) or request.get('type') != 'request':
                        raise StoreError('Ungültige Protokollnachricht.')
                    request_id=request.get('id')
                    if not isinstance(request_id,str) or not 1<=len(request_id)<=128:
                        request_id=None;raise StoreError('Ungültige Anfrage-ID.')
                    params=request.get('params',{})
                    if not isinstance(params,dict):raise StoreError('Ungültige Parameter.')
                    method=request.get('method')
                    if not isinstance(method,str):raise StoreError('Ungültige Aktion.')
                    if method == 'subscribe':
                        if set(params)-{'after'}:raise StoreError('Unerwartete Stream-Parameter.')
                        cursor=params.get('after',0)
                        self.store.events(cursor)  # Validate before acknowledging.
                        await self._send(writer,dict(version=1,type='response',id=request_id,ok=True,result={'subscribed':True}))
                        await self._stream(reader,writer,cursor)
                        return
                    if method in {'web_source_fetch','web_source_import'} and self.web_sources:
                        required={'url','confirmed'} if method=='web_source_fetch' else {'source_id','confirmed'}
                        if set(params)!=required:raise StoreError('Ungültige Webquellenparameter.')
                        result=await (self.web_sources.fetch(**params) if method=='web_source_fetch' else self.web_sources.import_document(**params))
                    elif method in {'practice_preview','practice_prepare'} and self.practice:
                        required=set() if method=='practice_preview' else {'ticket','confirmed'}
                        if set(params)!=required:raise StoreError('Ungültige Übungsparameter.')
                        result=await (self.practice.preview() if method=='practice_preview' else self.practice.prepare(**params))
                    elif method=='task_context_preview' and self.tasks:
                        if set(params)!={'run_id'}:raise StoreError('Ungültige Kontextvorschauparameter.')
                        preview=self.tasks.approval_preview(params['run_id']);snapshot=self.tasks.get(params['run_id']);plan=snapshot['plan']
                        from . import focused_coding as focused
                        from . import coding_sequence as sequence
                        ordinal=None
                        if sequence.enabled(plan.get('coding',{})):
                            ordinal=sequence.next_index(snapshot['run'])
                            if ordinal>=len(plan['instructions']):raise StoreError('Alle Coding-Schritte sind bereits abgeschlossen.')
                            expected=sequence.expected(self.store,snapshot['run'],plan,ordinal)
                            _,contents=await asyncio.to_thread(self.tasks.coding.snapshot,plan,expected)
                            view=dict(plan,coding=sequence.base(plan['coding']),instructions=[plan['instructions'][ordinal]],execution_tests=plan['coding']['step_tests'][ordinal])
                            selection=await asyncio.to_thread(self.tasks.coding.focused_lookup,view,contents)
                            selection.pop('messages')
                        elif focused.enabled(plan.get('coding',{})):
                            _,contents=await asyncio.to_thread(self.tasks.coding.snapshot,plan,plan['coding']['hashes'])
                            selection=await asyncio.to_thread(self.tasks.coding.focused_lookup,plan,contents)
                            selection.pop('messages')
                        else:
                            if not self.tasks.coding.context_records(plan.get('coding',{})):raise StoreError('Dieser Plan hat keinen zusätzlichen Coding-Lesekontext.')
                            contents=plan['coding']['initial']
                            selection=await asyncio.to_thread(self.tasks.coding.context_lookup,plan,contents)
                            selection.pop('addition')
                        current=self.tasks.approval_preview(params['run_id'])
                        if current['plan_hash']!=preview['plan_hash']:raise StoreError('Plan inzwischen verändert. Vorschau erneut laden.')
                        result=dict(run_id=preview['run_id'],plan_hash=preview['plan_hash'],lookup=selection,step_index=ordinal)
                    elif method=='workspace_repo_map' and self.repo_maps:
                        if set(params)!={'workspace_id','paths'}:raise StoreError('Ungültige Übersichtsparameter.')
                        result=await self.repo_maps.create(**params)
                    elif method in {'workspace_repo_map_get','workspace_repo_maps'} and self.repo_maps:
                        if method=='workspace_repo_map_get':result=self.dispatch(method,params)
                        else:
                            if not {'workspace_id'}<=set(params) or set(params)-{'workspace_id','offset'}:raise StoreError('Ungültige Übersichtsparameter.')
                            result=self.repo_maps.list(**params)
                    elif method=='codex_diagnostics' and not params and self.handoffs:
                        from .codex_handoff import diagnose
                        result=await asyncio.to_thread(diagnose,self.desktop.root)
                    elif method=='model_catalog' and not params and self.chat:
                        from .models import catalog
                        result=await catalog(self.store)
                    elif method=='model_lmstudio_metadata' and not params and self.chat:
                        from .lmstudio_metadata import fetch
                        result=await fetch()
                    elif method=='model_profile_register' and self.chat:
                        if set(params)!={'provider','model_name','title','confirmed'}:raise StoreError('Ungültige Modellprofilparameter.')
                        from .models import Profiles, _lmstudio_models, valid_name
                        if params['provider']!='lmstudio' or params['confirmed'] is not True or not valid_name(params['model_name']) or not valid_name(params['title']):raise StoreError('Nur bewusst bestätigte lokale LM-Studio-Textprofile sind möglich.')
                        available=await asyncio.to_thread(_lmstudio_models)
                        if params['model_name'] not in available:raise StoreError('Modell wird vom lokalen LM-Studio-Server nicht angeboten.')
                        result=Profiles(self.store).register(**params)
                    elif method=='document_import' and self.documents:
                        if set(params)!={'path'}:raise StoreError('Ungültige Importparameter.')
                        result=await self.documents.import_file(params['path'])
                    elif method=='document_prepare_result' and self.documents:
                        if set(params)!={'title','content','format'}:raise StoreError('Ungültige Ergebnisparameter.')
                        result=await self.documents.prepare_result(**params)
                    elif method=='chat_attach' and self.documents:
                        if set(params)!={'conversation_id','path'}:raise StoreError('Ungültige Dateiparameter.')
                        self.chat._conversation(params['conversation_id'],mutable=True)
                        imported=await self.documents.import_file(params['path'])
                        result=self.chat.link_document(params['conversation_id'],imported['id'])
                    elif method.startswith('workspace_') and self.desktop:
                        result=await asyncio.to_thread(self.workspace_dispatch,method,params)
                    else:result=self.dispatch(method,params)
                    await self._send(writer,dict(version=1,type='response',id=request_id,ok=True,result=result))
                except StoreError as exc:
                    await self._send(writer,dict(version=1,type='response',id=request_id,ok=False,error=str(exc)))
                except (ValueError,TypeError,KeyError):
                    await self._send(writer,dict(version=1,type='response',id=request_id,ok=False,error='Ungültige Anfrage oder Aktion im aktuellen Zustand nicht erlaubt.'))
        except (ConnectionError,OSError,asyncio.TimeoutError,ValueError):
            pass  # Replay remains in SQLite; a slow client cannot block a writer.
        finally:
            writer.close()
            try:
                await asyncio.wait_for(writer.wait_closed(),timeout=0.2)
            except (ConnectionError,OSError,asyncio.TimeoutError,asyncio.CancelledError):
                writer.transport.abort()
            finally:
                self.sessions.discard(task)

    def workspace_dispatch(self,method,params):
        # Filesystem scans/copies run off the inference/socket event loop. Each
        # worker opens its own SQLite connection; model requests cannot call this.
        from .workspace_context import search,read_range
        if method in {'workspace_editor_preview','workspace_editor_open'}:
            required={'workspace_id','confirmed'} if method=='workspace_editor_open' else {'workspace_id'}
            if not required<=set(params) or set(params)-(required|{'path'}):raise StoreError('Ungültige Editorparameter.')
            from .editor import Editor
            editor=Editor(self.workspaces,self.desktop.root)
            return (editor.open if method=='workspace_editor_open' else editor.preview)(**params)
        actions={
            'workspace_inspect':({'path'},self.workspaces.inspect),
            'workspace_create':({'ticket','confirmed'},self.workspaces.create),
            'workspace_list':(set(),self.workspaces.list),
            'workspace_get':({'workspace_id'},lambda workspace_id:self.workspaces._data(workspace_id)[0]),
            'workspace_files':({'workspace_id'},self.workspaces.files),
            'workspace_read':({'workspace_id','path'},self.workspaces.read),
            'workspace_search_content':({'workspace_id','query'},lambda **values: search(self.workspaces,**values)),
            'workspace_read_range':({'workspace_id','path','start_line','end_line'},lambda **values: read_range(self.workspaces,**values)),
        }
        if method not in actions:raise StoreError('Projektaktion nicht freigegeben.')
        required,action=actions[method]
        optional={'offset','limit','query'} if method=='workspace_files' else set()
        if not required<=set(params) or set(params)-(required|optional):raise StoreError('Ungültige Projektparameter.')
        try:return action(**params)
        except OSError:raise StoreError('Projektdateien nicht lesbar oder während der Aktion verändert.') from None

    async def _stream(self,reader,writer,cursor):
        # Dedicated subscription connection. Use another connection for actions.
        # At most 128 bounded events are fetched at once; no per-client queue.
        while not reader.at_eof():
            batch=self.store.events(cursor,limit=16)
            for event in batch:
                await self._send(writer,event)
                cursor=event['seq']
            if not batch:
                try:
                    extra=await asyncio.wait_for(reader.read(1),timeout=0.05)
                    if not extra:return
                    raise ValueError('Stream-Verbindung akzeptiert keine weiteren Anfragen.')
                except asyncio.TimeoutError:pass
            else:await asyncio.sleep(0)


async def serve(root,backend_root=None):
    service=ArchiveServer(root,backend_root=backend_root)
    stop=asyncio.Event()
    loop=asyncio.get_running_loop()
    loop.add_signal_handler(signal.SIGTERM,stop.set)
    try:
        await service.start()
        async with service.server:await stop.wait()
    finally:
        loop.remove_signal_handler(signal.SIGTERM)
        await service.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,required=True)
    parser.add_argument('--legacy-root',type=Path)
    args=parser.parse_args()
    try:asyncio.run(serve(args.data,args.legacy_root))
    except KeyboardInterrupt:pass


if __name__ == '__main__':main()
