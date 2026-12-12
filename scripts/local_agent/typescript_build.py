"""Fixed in-memory TypeScript build; only verified outputs reach runtime tests."""
import shutil
from pathlib import Path
from . import checked_typescript as checked
from .code_files import sha
from .javascript_tests import JavaScriptTests
from .typescript_tests import TypeScriptTests
from .typechecker import TypeChecker
from .store import StoreError

PROFILE='typescript-node-v7'
BUILD='typescript-esm-build-v1'
SYSTEM=checked.SYSTEM.replace('strict/noEmit','strict')+' Fester ESM-Build; getestet wird das kompilierte JavaScript.'


def wrap(grant,checker):
    checked.validate(grant,checker)
    return dict(grant,profile=PROFILE,build_profile=BUILD)


def validate(grant,checker):
    if grant.get('profile')!=PROFILE or grant.get('build_profile')!=BUILD:raise StoreError('Ungültige TypeScript-Buildfreigabe.')
    value=dict(grant);value.pop('build_profile');value['profile']=checked.PROFILE
    checked.validate(value,checker)


class BuildCompiler(TypeChecker):
    def __init__(self,root):
        super().__init__(root);self.worker=self.root/'scripts/typescript_build_worker.cjs'

    async def run(self,view,sources):
        code,value,expected=await self.invoke(view,sources,output_limit=524288)
        if not isinstance(value,dict) or 'emitted_files' not in value:raise StoreError('Kein vollständiger Buildbericht.')
        outputs=value.pop('emitted_files');self.validate_report(code,value,expected,sources)
        validate_outputs(outputs,sources,value['status']=='passed')
        return dict(value,emitted_files=outputs)


def validate_outputs(outputs,sources,passed=True):
    if not isinstance(outputs,list) or len(outputs)!=(len(sources) if passed else 0):raise StoreError('Buildausgabe ist unvollständig.')
    seen=set();total=0
    for row in outputs:
        if (not isinstance(row,dict) or set(row)!={'path','source','code','sha256'} or
            not isinstance(row['source'],str) or row['source'] not in sources or row['source'] in seen or
            row['path']!=row['source'][:-4]+'.mjs' or not isinstance(row['code'],str)):
            raise StoreError('Buildausgabe passt nicht zu den freigegebenen Quellen.')
        raw=row['code'].encode();total+=len(raw)
        if len(raw)>32768 or total>131072 or row['sha256']!=sha(raw):raise StoreError('Buildausgabe überschreitet Grenzen oder hat einen falschen Hash.')
        seen.add(row['source'])


def verify_record(record,report,sources,run_id,step_id):
    if (record.get('kind')!='build_output' or record.get('run_id')!=run_id or record.get('step_id')!=step_id or
        record.get('id')!=report.get('build_artifact_id') or record.get('build_profile')!=BUILD or
        record.get('compiler')!='6.0.3' or report.get('compiler')!='6.0.3' or report.get('type_check')!='passed' or
        report.get('build_status')!='passed' or record.get('file_hashes')!=report.get('file_hashes') or
        not isinstance(record.get('file_hashes'),dict) or set(record['file_hashes'])!=set(sources)):
        raise StoreError('Gespeicherte Buildausgabe passt nicht zum Prüfnachweis.')
    validate_outputs(record.get('files'),sources)
    manifest=[dict(path=r['path'],source=r['source'],sha256=r['sha256'],bytes=len(r['code'].encode())) for r in record['files']]
    if report.get('build_outputs')!=manifest:raise StoreError('Buildinhalt und gespeicherte Prüfsummen widersprechen sich.')


class TypeScriptBuildTests(TypeScriptTests):
    report_profile=PROFILE

    def __init__(self,root):
        super().__init__(root);self.checker=BuildCompiler(root);self.compiled_runner=JavaScriptTests(root)

    async def run(self,view,names,external,probe=False,syntax=False,sources=None):
        if probe:return await self.compiled_runner.run(view,names,external,probe=True)
        if syntax:return await super().run(view,names,external,syntax=True)
        version=await self.runtime();result=await self.checker.run(view,sources)
        info=dict(type_check=result['status'],compiler=result['compiler'],diagnostic_count=result['diagnostic_count'],
                  diagnostics=result['diagnostics'],checker_read_bytes=result['read_bytes'],checker_rss_bytes=result['rss_bytes'],
                  build_status=result['status'],build_profile=BUILD)
        if result['status']=='failed':
            lines=[str(r['path'] or '<Compiler>')+':'+str(r['line'] or 0)+' TS'+str(r['code'])+' '+r['message'] for r in result['diagnostics']]
            return dict(version=1,status='failed',tests_run=0,failures=0,errors=result['diagnostic_count'],skipped=0,
                        log=('Typ-/Buildprüfung fehlgeschlagen; Laufzeittests nicht gestartet.\n'+'\n'.join(lines)).encode()[:8192].decode('utf-8',errors='ignore'),
                        exit_code=1,profile=self.report_profile,runtime=version,runtime_tests='not_run',**info)
        outputs=result['emitted_files'];compiled=Path(view)/'.compiled'
        # Parent-owned fresh directory; compiler/test processes cannot write here.
        compiled.mkdir(mode=0o700)
        try:
            for row in outputs:
                target=compiled/row['path'];target.parent.mkdir(mode=0o700,parents=True,exist_ok=True)
                with target.open('xb') as stream:stream.write(row['code'].encode())
            report=await self.compiled_runner.run(compiled,[n[:-4]+'.mjs' for n in names],external)
            for row in outputs:
                raw,_=self.read_output(compiled,row['path'])
                if raw is None or sha(raw)!=row['sha256']:raise StoreError('Getestete Buildausgabe wurde verändert.')
        finally:shutil.rmtree(compiled)
        report.update(info,profile=self.report_profile,runtime_tests=report['status'],_build_outputs=outputs)
        return report

    @staticmethod
    def read_output(root,path):
        from .typechecker import dependency_read
        return dependency_read(root,path,32768)
