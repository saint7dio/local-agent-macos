"""Fixed macOS unittest profile. No shell, user commands, network or source access."""
import asyncio
import ctypes
import json
import os
from pathlib import Path
import signal
import stat
import sys
from .store import StoreError
from .policy import open_directory

OUTPUT_LIMIT=65536
TEST_TIMEOUT=30
RSS_LIMIT=256*1024*1024
PYTHON=(Path(__file__).resolve().parents[2]/'runtime/aider/bin/python').resolve()


async def process(argv,cwd,env,timeout,*,output_limit=OUTPUT_LIMIT,rss_limit=None,disk_root=None):
    ceiling=RSS_LIMIT if rss_limit is None else rss_limit
    # macOS does not implement a useful RLIMIT_AS/DATA cap. Sample the owned
    # child via libproc instead. This is supervision, not a hard allocation cap.
    lib=ctypes.CDLL('/usr/lib/libproc.dylib',use_errno=True)
    lib.proc_pidinfo.argtypes=[ctypes.c_int,ctypes.c_int,ctypes.c_uint64,ctypes.c_void_p,ctypes.c_int]
    lib.proc_pidinfo.restype=ctypes.c_int
    child=await asyncio.create_subprocess_exec(*argv,cwd=cwd,env=env,stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.PIPE,start_new_session=True)
    async def collect(stream):
        result=bytearray()
        while True:
            chunk=await stream.read(8192)
            if not chunk:return bytes(result)
            if len(result)+len(chunk)>output_limit:raise StoreError('Ausgabe überschreitet das Limit (Testausgabe/Dokument).')
            result.extend(chunk)
    readers=[asyncio.create_task(collect(child.stdout)),asyncio.create_task(collect(child.stderr))]
    async def supervise():
        while child.returncode is None:
            if disk_root is not None:
                stack=[(str(disk_root),0)];entries=0;size=0
                while stack:
                    directory,depth=stack.pop()
                    if depth>12:raise StoreError('Temporärer Dokumentcache zu tief verschachtelt.')
                    try:directory_fd=open_directory(directory)
                    except FileNotFoundError:continue
                    except OSError:raise StoreError('Unsicherer temporärer Dokumentcache.') from None
                    try:
                        with os.scandir(directory_fd) as listing:
                            for entry in listing:
                                entries+=1
                                if entries>2048:raise StoreError('Zu viele temporäre Dokumentdateien.')
                                try:info=entry.stat(follow_symlinks=False)
                                except FileNotFoundError:continue
                                if stat.S_ISDIR(info.st_mode):stack.append((os.path.join(directory,entry.name),depth+1))
                                else:size+=info.st_size
                                if size>128*1024*1024:raise StoreError('Temporärer Dokumentcache überschreitet 128 MiB.')
                    finally:os.close(directory_fd)
            info=ctypes.create_string_buffer(96)  # struct proc_taskinfo, macOS SDK
            count=lib.proc_pidinfo(child.pid,4,0,info,96)
            if count==96:
                if ctypes.c_uint64.from_buffer(info,8).value>ceiling:
                    raise StoreError('Verarbeitung wegen Speicherverbrauch über '+str(ceiling//1048576)+' MiB beendet.')
            elif child.returncode is None:
                # Reap a just-exited child before declaring supervision lost.
                try:await asyncio.wait_for(asyncio.shield(child.wait()),0.05)
                except asyncio.TimeoutError:raise StoreError('Test-Speicherüberwachung nicht verfügbar.') from None
            await asyncio.sleep(0.05)
    monitor=asyncio.create_task(supervise())
    try:
        async def complete():
            out,err=await asyncio.gather(*readers)
            code=await child.wait();return code,out,err
        operation=asyncio.create_task(complete())
        done,_=await asyncio.wait({operation,monitor},timeout=timeout,return_when=asyncio.FIRST_COMPLETED)
        if not done:raise asyncio.TimeoutError()
        if monitor in done:await monitor
        return await operation
    finally:
        # Kill the isolated process group even when its leader already exited.
        try:os.killpg(child.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        for reader in readers:reader.cancel()
        monitor.cancel()
        if 'operation' in locals():operation.cancel()
        await asyncio.gather(*readers,return_exceptions=True)
        await asyncio.gather(monitor,*([operation] if 'operation' in locals() else []),return_exceptions=True)
        await child.wait()


class PythonTests:
    def __init__(self,backend_root):
        self.root=Path(backend_root)
        self.runner=(self.root/'scripts/coding_test_runner.py').resolve()
        self.profile=self.root/'config/coding-tests.sb'

    async def run(self,view,names,external,probe=False):
        if sys.platform!='darwin' or not PYTHON.is_file() or not self.runner.is_file():
            raise StoreError('Das geprüfte macOS-Python-Testprofil ist nicht verfügbar.')
        view=Path(view).resolve();temp=view/'tmp';temp.mkdir(mode=0o700,exist_ok=True)
        args=['/usr/bin/sandbox-exec']
        # Pure unittest v1 is read-only, including scratch files. The trusted
        # probe alone exercises temporary writes; project code gets less access.
        for key,value in dict(PYTHON=PYTHON,PYTHON_HOME=PYTHON.parent.parent,PACKAGES=PYTHON.parent.parent/'lib/python3.12/site-packages',RUNNER=self.runner,VIEW=view,TEMP=temp if probe else '/dev/null').items():args+=['-D',key+'='+str(value)]
        args+=['-f',str(self.profile),str(PYTHON),'-I','-S','-B',str(self.runner)]
        args+=['--probe',str(external)] if probe else [json.dumps(names)]
        env=dict(PATH='/usr/bin:/bin',HOME=str(temp),TMPDIR=str(temp),LANG='en_US.UTF-8',PYTHONDONTWRITEBYTECODE='1')
        try:code,out,err=await process(args,view,env,TEST_TIMEOUT)
        except asyncio.TimeoutError:raise StoreError('Test-Zeitlimit erreicht; Testprozess beendet.') from None
        try:report=json.loads(out.decode('utf-8'))
        except (ValueError,UnicodeError):raise StoreError('Kein gültiger Testbericht; keine bestandenen Tests behauptet.') from None
        if probe:
            if code!=0 or not isinstance(report.get('probe'),dict) or not report['probe'] or not all(v is True for v in report['probe'].values()):
                raise StoreError('Schutzprüfung fehlgeschlagen. Projektcode wurde nicht ausgeführt.')
            return report
        required={'version','status','tests_run','failures','errors','skipped','log'}
        if not isinstance(report,dict) or set(report)!=required or report.get('version')!=1 or report.get('status') not in {'passed','failed','error'}:
            raise StoreError('Ungültiger Testbericht.')
        if any(type(report[k]) is not int or report[k]<0 for k in ['tests_run','failures','errors','skipped']):raise StoreError('Ungültige Testzahlen.')
        if report['tests_run']>1000 or report['skipped']>report['tests_run']:raise StoreError('Testzahlen außerhalb der Grenzen.')
        if not isinstance(report['log'],str) or len(report['log'].encode())>16384:raise StoreError('Ungültige Testausgabe.')
        if report['status']=='passed' and (code!=0 or not 0<report['tests_run']<=1000 or report['failures'] or report['errors'] or report['skipped']==report['tests_run']):
            raise StoreError('Testbericht und tatsächliches Ergebnis widersprechen sich.')
        report.update(exit_code=code,profile='python-unittest',log=report['log'].replace(str(view),'<Testumgebung>'))
        return report
