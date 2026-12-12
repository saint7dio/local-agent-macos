"""Fixed Node 24 runner under macOS policy; no npm, shell or free flags."""
import asyncio
import json
from pathlib import Path
import sys
from .code_tests import process
from .store import StoreError

NODE=Path('/usr/local/bin/node')
PROFILE='javascript-node-v1'
FLAGS=['--jitless','--no-addons','--permission','--max-old-space-size=128','--stack-size=512']
VERIFIED_VERSION='v24.15.0'


class JavaScriptTests:
    report_profile=PROFILE
    def __init__(self,backend_root):
        self.root=Path(backend_root)
        self.runner=self.root/'scripts/javascript_test_runner.mjs'
        self.profile=self.root/'config/javascript-tests.sb'

    async def runtime(self):
        if sys.platform!='darwin' or not NODE.is_file() or NODE.is_symlink():raise StoreError('Geprüftes Node.js 24 unter /usr/local/bin/node fehlt; kein automatischer Download.')
        info=NODE.stat()
        if info.st_uid!=0 or info.st_mode & 0o022:raise StoreError('Node-Laufzeit benötigt eine root-eigene, nicht allgemein beschreibbare Datei.')
        env=dict(PATH='/usr/bin:/bin',HOME='/var/empty',LANG='en_US.UTF-8')
        code,out,_=await process([str(NODE),'--version'],self.root,env,5)
        if code!=0 or out.decode(errors='replace').strip()!=VERIFIED_VERSION:raise StoreError('Dieses Profil benötigt die geprüfte Node-Version '+VERIFIED_VERSION+'; andere Version erst separat prüfen.')
        return out.decode().strip()

    def arguments(self,view):
        if not self.profile.is_file() or not self.runner.is_file():raise StoreError('JavaScript-Testprofil unvollständig.')
        args=['/usr/bin/sandbox-exec']
        for key,value in dict(NODE=NODE,RUNNER=self.runner,VIEW=view).items():args+=['-D',key+'='+str(value)]
        args+=['-f',str(self.profile),str(NODE)]+FLAGS+['--allow-fs-read='+str(view),'--allow-fs-read='+str(self.runner)]
        for path in getattr(self,'extra_reads',[]):args+=['--allow-fs-read='+str(path)]
        return args

    async def run(self,view,names,external,probe=False,syntax=False):
        version=await self.runtime();view=Path(view).resolve();args=self.arguments(view)
        if syntax:
            if len(names)!=1 or not names[0].endswith('.mjs'):raise StoreError('Ungültiges Syntaxziel.')
            args+=['--check',str(view/names[0])]
        else:args+=[str(self.runner)]+(['--probe',str(external)] if probe else [json.dumps(names)])
        env=dict(PATH='/usr/bin:/bin',HOME=str(view),TMPDIR=str(view),LANG='en_US.UTF-8')
        try:code,out,err=await process(args,view,env,30)
        except asyncio.TimeoutError:raise StoreError('JavaScript-Zeitlimit erreicht; Prozessgruppe beendet.') from None
        if syntax:
            if code!=0:raise StoreError('JavaScript-Syntaxprüfung fehlgeschlagen. Keine vorgeschlagene Datei geschrieben.')
            return dict(status='passed',runtime=version)
        return self.decode_report(code,out,view,version,probe)

    def decode_report(self,code,out,view,version,probe=False):
        try:report=json.loads(out.decode())
        except (ValueError,UnicodeError):raise StoreError('Kein gültiger JavaScript-Testbericht; keine bestandenen Tests behauptet.') from None
        if probe:
            if code!=0 or not isinstance(report,dict) or set(report)!={'probe'} or not isinstance(report['probe'],dict) or set(report['probe'])!={'external_read_blocked','view_write_blocked','runner_write_blocked','worker_blocked','child_process_blocked','local_blocked','internet_blocked'} or not all(v is True for v in report['probe'].values()):raise StoreError('JavaScript-Schutzprüfung fehlgeschlagen. Kein Projektcode ausgeführt.')
            return report
        required={'version','status','tests_run','failures','errors','skipped','log'}
        if not isinstance(report,dict) or set(report)!=required or report['version']!=1 or report['status'] not in {'passed','failed','error'}:raise StoreError('Ungültiger JavaScript-Testbericht.')
        if any(type(report[k]) is not int or not 0<=report[k]<=1000 for k in ['tests_run','failures','errors','skipped']):raise StoreError('Ungültige JavaScript-Testzahlen.')
        if report['skipped']>report['tests_run'] or not isinstance(report['log'],str) or len(report['log'].encode())>16384:raise StoreError('Ungültige JavaScript-Testausgabe.')
        if report['status']=='passed' and (code!=0 or not report['tests_run'] or report['failures'] or report['errors'] or report['skipped']==report['tests_run']):raise StoreError('JavaScript-Testbericht und Prozess widersprechen sich.')
        report.update(exit_code=code,profile=self.report_profile,runtime=version,log=report['log'].replace(str(view),'<Testumgebung>'))
        return report
