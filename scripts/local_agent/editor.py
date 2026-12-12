"""Explicit handoff to installed VS Code. Not an editor/computer automation API."""
import json
import os
import plistlib
import stat
import subprocess
import sys
from contextlib import ExitStack
from pathlib import Path
from coordination import locked, BusyError
from .documents import new_directory
from .policy import Filter, open_directory, protected, read_at, relative_path
from .store import Store, StoreError, uid, now, serialize

APPS=(Path('/Applications/Visual Studio Code.app'),Path.home()/'Applications/Visual Studio Code.app')
REQUIREMENT='=anchor apple generic and identifier "com.microsoft.VSCode" and certificate leaf[subject.OU] = "UBF8T346G9"'
SETTINGS={
    'telemetry.telemetryLevel':'off','workbench.enableExperiments':False,
    'update.mode':'none','extensions.autoUpdate':False,'extensions.autoCheckUpdates':False,
    'extensions.ignoreRecommendations':True,'security.workspace.trust.enabled':True,
    'security.workspace.trust.startupPrompt':'never','security.workspace.trust.emptyWindow':False,
    'security.workspace.trust.untrustedFiles':'newWindow','task.allowAutomaticTasks':'off',
    'chat.disableAIFeatures':True,'git.enabled':False,'npm.autoDetect':'off',
    'typescript.disableAutomaticTypeAcquisition':True,'workbench.startupEditor':'none',
}


def installed():
    if sys.platform!='darwin':raise StoreError('Die Editorübergabe benötigt macOS und eine vorhandene VS-Code-App.')
    app=next((path for path in APPS if path.exists() or path.is_symlink()),None)
    if app is None:raise StoreError('VS Code wurde nicht gefunden. Keine automatische Installation.')
    try:
        fd=open_directory(app);os.close(fd)
        portable=app.parent/'code-portable-data'
        if portable.exists() or portable.is_symlink():raise ValueError()
        for part in (app,app/'Contents',app/'Contents/MacOS'):
            info=part.lstat()
            if stat.S_ISLNK(info.st_mode) or info.st_uid not in {0,os.getuid()} or info.st_mode & (stat.S_IWGRP|stat.S_IWOTH):raise ValueError()
        raw,_=read_at(app,'Contents/Info.plist',65536)
        plist=plistlib.loads(raw)
        if plist.get('CFBundleIdentifier')!='com.microsoft.VSCode':raise ValueError()
        executable=plist.get('CFBundleExecutable')
        if executable not in {'Code','Electron'}:raise ValueError()
        info=(app/'Contents/MacOS'/executable).lstat()
        if not stat.S_ISREG(info.st_mode) or not info.st_mode & stat.S_IXUSR or info.st_mode & (stat.S_IWGRP|stat.S_IWOTH):raise ValueError()
        version=plist.get('CFBundleShortVersionString')
        if not isinstance(version,str) or len(version)>80 or not version:raise ValueError()
        result=subprocess.run(['/usr/bin/codesign','--verify','--strict','-R',REQUIREMENT,str(app)],
                              stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                              env={'PATH':'/usr/bin:/bin'},timeout=10,check=False)
        if result.returncode:raise ValueError()
        return dict(app_path=str(app),editor_version=version,signature_verified=True)
    except (OSError,ValueError,subprocess.TimeoutExpired):
        raise StoreError('VS-Code-Pfad oder Microsoft-Signatur konnte nicht sicher geprüft werden. Kein Ersatzprogramm wird gestartet.') from None


class Editor:
    def __init__(self,workspaces,backend_root):self.workspaces=workspaces;self.root=Path(backend_root)

    def _workspace(self,workspace_id,path=None):
        workspace,manifest,policies=self.workspaces._data(workspace_id)
        if path is not None:
            relative_path(path)
            allowed={row['path'] for row in manifest['rows'] if not row['excluded'] and not row.get('directory')}
            if path not in allowed or protected(path,rules=True) or Filter(workspace['path'],policies).reason(path):
                raise StoreError('Nur ausdrücklich gewählte freigegebene Dateien der Projektkopie öffnen.')
            raw,_=read_at(workspace['path'],path,2*1024*1024)
            if b'\0' in raw:raise StoreError('Für den Editor eine kleine Textdatei auswählen.')
            try:raw.decode('utf-8')
            except UnicodeError:raise StoreError('Für den Editor eine UTF-8-Textdatei auswählen.') from None
        return workspace

    def _idle(self,store):
        if store.db.execute("SELECT 1 FROM entities WHERE kind='run' AND state IN ('queued','running','pausing','cancelling') LIMIT 1").fetchone():
            raise StoreError('Vor der Editorübergabe wartende oder laufende Agentenaufträge abschließen, pausieren oder abbrechen.')

    def preview(self,workspace_id,path=None):
        workspace=self._workspace(workspace_id,path);app=installed();store=Store(self.workspaces.root)
        try:self._idle(store)
        finally:store.close()
        return dict(version=1,workspace_id=workspace['id'],workspace_name=workspace['name'],copy_path=workspace['path'],path=path,
                    **app,settings=dict(SETTINGS),extensions_disabled=True,workspace_trust_disabled=False)

    def open(self,workspace_id,confirmed,path=None):
        if confirmed is not True:raise StoreError('Das Öffnen der Projektkopie im externen Editor ausdrücklich bestätigen.')
        try:
            with ExitStack() as reservation:
                reservation.enter_context(locked(self.root/'state/job.lock'))
                reservation.enter_context(locked(self.root/'logs/ui-turn.lock'))
                value=self.preview(workspace_id,path)
                # Each handoff starts with fresh user data; no trust database,
                # credentials, extensions or settings from the user's editor.
                session_id=uid();profile=new_directory(self.workspaces.root,'editor-sessions',session_id)
                user=profile/'data/User';user.mkdir(mode=0o700,parents=True)
                settings=user/'settings.json';settings.write_text(json.dumps(SETTINGS,indent=2)+'\n');os.chmod(settings,0o600)
                extensions=profile/'extensions';extensions.mkdir(mode=0o700)
                argv=['/usr/bin/open','-n','-a',value['app_path'],'--args','--new-window',
                      '--disable-extensions','--user-data-dir',str(profile/'data'),'--extensions-dir',str(extensions),
                      '--folder-uri',Path(value['copy_path']).as_uri()]
                if path is not None:argv+=['--file-uri',(Path(value['copy_path'])/path).as_uri()]
                row=dict(id=session_id,scope='editor_handoff_v1',workspace_id=value['workspace_id'],path=path,
                         state='launch_requested',created_at=now(),editor_version=value['editor_version'],signature_verified=True)
                store=Store(self.workspaces.root)
                try:
                    # Persist the intent first; never call a successful launch a
                    # verified window, test result or controlled editor session.
                    with store.transaction():
                        self._idle(store)
                        store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(session_id,'artifact',serialize(row)))
                        store._event('workspace.editor_launch_requested',dict(id=session_id,workspace_id=value['workspace_id']))
                    try:
                        result=subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,
                                              env={'PATH':'/usr/bin:/bin','HOME':str(Path.home()),'LANG':'en_US.UTF-8'},
                                              timeout=10,check=False)
                        if result.returncode:raise ValueError()
                    except (OSError,ValueError,subprocess.TimeoutExpired):
                        raise StoreError('Die Editoröffnung wurde angefordert, konnte aber nicht bestätigt werden. VS Code prüfen; keine automatische Wiederholung.') from None
                    return row
                finally:store.close()
        except BusyError:raise StoreError('Coding oder ein anderer Auftrag ist beschäftigt. Editor erst nach Abschluss öffnen.') from None
