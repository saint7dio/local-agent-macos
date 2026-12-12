"""Explicit, fixed practice setup. Never starts jobs or overwrites user projects."""
import asyncio
import copy
import hashlib
import os
from pathlib import Path
import time
from .code_files import current,read,sha
from .javascript_tests import JavaScriptTests
from .policy import open_directory
from .store import StoreError,uid,serialize,identifier
from .typechecker import TypeChecker

LESSON='typescript-modules-v1'
HASHES={
 'bonus.mts':'83349a946090e426aeaab33f7c024cbff6f077cd4826ca1e58a0c303df381e46',
 'math.mts':'7e7b120a4c9f2ccc15d98cdc3e5b7245c5a700ff5ec64df9d818473f945da201',
 'scale.mts':'47fecf3ec2ad42157013c42e745cea4335f45747708b61a2f80a36edd31b21d6',
 'scale.test.mts':'0d92d9825081a6be2be9f168d4b16c5e154d0a682b1cb6f067dd6ef7d007b47e',
 'score.mts':'4e8abc7a0530222cd7b68af5fbd0baf1fb7e4c93e264ac27a9adee0040cd9605',
 'score.test.mts':'9f333de66c445cce4334e82e22315fee081156b54eb2663f8ba1b1cc8b661a32',
}
README=('Local Agent: geführte Coding-Übung\n\n'
 'scale.mts und score.mts enthalten absichtliche Rechenfehler.\n'
 'math.mts, bonus.mts und beide Tests bleiben unverändert.\n'
 'Im vorbereiteten Entwurf erst Plan und Zugriffe prüfen und freigeben.\n'
 'Danach Testberichte, Build-Dateien und Diff ansehen.\n'
 'Originalübernahme ändert nur diese eigens angelegten Übungsdateien.\n'
 'Dein normales Projekt und deine normale Texteingabe bleiben getrennt.\n').encode()


def draft():
    return dict(title='Übung: zwei Module sicher reparieren',
                steps=['scale soll das Ergebnis von multiply ohne Abzug zurückgeben. Nur scale korrigieren.',
                       'score soll bonus zum skalierten Wert addieren. Nur score korrigieren.'],
                coding=True,coding_language='typescript',static_typecheck=True,build_check=True,focused_context=True,
                write_paths=['scale.mts','score.mts'],test_paths=['scale.test.mts','score.test.mts'],
                dependency_paths=['bonus.mts','math.mts'],coding_step_tests=[['scale.test.mts'],['scale.test.mts','score.test.mts']],budget_seconds=600)


def remove_unchanged_exercise(folder,expected):
    """Remove one generated exercise folder only while it holds exactly `expected`.

    Returns False and leaves everything in place for any other name, extra or
    missing entry, changed byte, symlink or unexpected error.
    """
    folder=Path(folder)
    if not folder.name.startswith('Uebung-') or not expected:return False
    parent_fd=None;fd=None
    try:
        parent_fd=open_directory(folder.parent)
        fd=os.open(folder.name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=parent_fd)
        if set(os.listdir(fd))!=set(expected):return False
        for name,raw in expected.items():
            data,_=current(fd,name)
            if data!=raw:return False
        for name in expected:os.unlink(name,dir_fd=fd)
        os.fsync(fd);os.close(fd);fd=None
        os.rmdir(folder.name,dir_fd=parent_fd);os.fsync(parent_fd)
        return True
    except (OSError,StoreError):return False
    finally:
        if fd is not None:os.close(fd)
        if parent_fd is not None:os.close(parent_fd)


class Practice:
    def __init__(self,store,workspaces,root,home=None):
        self.store=store;self.workspaces=workspaces;self.root=Path(root);self.home=Path.home() if home is None else Path(home)
        self.tickets={}

    def sources(self):
        values={}
        for name,expected in HASHES.items():
            raw,_=read(self.root/'examples/typescript-modules',name)
            if raw is None or sha(raw)!=expected:raise StoreError('Geprüfte Übungsdateien fehlen oder wurden verändert. Installation prüfen.')
            values[name]=raw
        values['README.txt']=README
        fingerprint=hashlib.sha256(serialize(dict(lesson=LESSON,files={n:sha(b) for n,b in values.items()},draft=draft())).encode()).hexdigest()
        return values,fingerprint

    async def readiness(self):
        version=await JavaScriptTests(self.root).runtime()
        await asyncio.to_thread(TypeChecker(self.root).verify)
        return dict(node=version,compiler='6.0.3',local_model_checked=False)

    async def preview(self):
        readiness=await self.readiness();files,fingerprint=self.sources();ticket=uid();moment=time.monotonic()
        self.tickets={k:v for k,v in self.tickets.items() if moment-v['time']<300}
        if len(self.tickets)>=8:self.tickets.pop(next(iter(self.tickets)))
        self.tickets[ticket]=dict(time=moment,fingerprint=fingerprint,preparing=False,result=None)
        return dict(version=1,ticket=ticket,lesson_id=LESSON,title='Coding sicher ausprobieren',fingerprint=fingerprint,
                    files=[dict(path=n,bytes=len(b),sha256=sha(b)) for n,b in files.items()],draft=draft(),readiness=readiness,
                    source_parent=str(self.home/'Local Agent Examples/Guided'),expires_in_seconds=300)

    def materialize(self,files):
        fd=open_directory(self.home)
        try:
            for part in ('Local Agent Examples','Guided'):
                try:os.mkdir(part,0o700,dir_fd=fd)
                except FileExistsError:pass
                child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd);os.close(fd);fd=child
                info=os.fstat(fd)
                if info.st_uid!=os.getuid() or info.st_mode & 0o022:raise StoreError('Übungsordner muss dir gehören und darf nicht von anderen beschreibbar sein.')
            name='Uebung-'+uid();os.mkdir(name,0o700,dir_fd=fd)
            target=os.open(name,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            try:
                for relative,raw in files.items():
                    out=os.open(relative,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=target)
                    with os.fdopen(out,'wb') as stream:stream.write(raw);stream.flush();os.fsync(stream.fileno())
                os.fsync(target)
            finally:os.close(target)
            os.fsync(fd)
        finally:os.close(fd)
        return self.home/'Local Agent Examples/Guided'/name

    async def prepare(self,ticket,confirmed=False):
        if confirmed is not True:raise StoreError('Anlegen und Importieren eigener Übungsdateien ausdrücklich bestätigen.')
        ticket=identifier(ticket)
        pending=self.tickets.get(ticket)
        if not pending or time.monotonic()-pending['time']>=300:raise StoreError('Übungsvorschau abgelaufen. Erneut prüfen.')
        if pending['result'] is not None:return copy.deepcopy(pending['result'])
        if pending['preparing']:raise StoreError('Diese Übung wird bereits vorbereitet.')
        pending['preparing']=True
        source=None;workspace=None;files=None
        try:
            await self.readiness();files,fingerprint=self.sources()
            if fingerprint!=pending['fingerprint']:raise StoreError('Übung seit der Vorschau verändert. Erneut prüfen.')
            source=await asyncio.to_thread(self.materialize,files)
            preview=await asyncio.to_thread(self.workspaces.inspect,str(source))
            if preview['total']!=len(files) or {r['path'] for r in preview['items']}!=set(files):raise StoreError('Übungsordner wurde verändert. Keine automatische Wiederholung.')
            for name,raw in files.items():
                if read(source,name)[0]!=raw:raise StoreError('Übungsdatei wurde während der Vorbereitung verändert.')
            workspace=await asyncio.to_thread(self.workspaces.create,preview['ticket'],True)
            workspace['name']='Coding-Übung '+workspace['id'][:8]
            workspace['practice']=dict(lesson_id=LESSON,fingerprint=fingerprint)
            workspace=self.store.put('workspace',workspace)
            result=dict(version=1,lesson_id=LESSON,workspace=workspace,draft=draft(),execution_started=False,approval_created=False)
            pending['result']=copy.deepcopy(result)
            return result
        except BaseException as error:
            if source is not None and workspace is None:
                # No project copy references the new folder yet: remove it only while untouched.
                remove_unchanged_exercise(source,files)
            if isinstance(error,OSError):raise StoreError('Übung konnte nicht sicher angelegt werden. Vorhandene Dateien bleiben unverändert.') from None
            raise
        finally:pending['preparing']=False
