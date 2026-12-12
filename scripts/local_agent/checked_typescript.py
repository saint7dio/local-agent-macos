"""Opt-in strict, no-emit TypeScript checks; legacy runtime grants stay unchanged."""
from . import typescript_profile as legacy
from .typescript_tests import TypeScriptTests
from .typechecker import TypeChecker
from .store import StoreError

PROFILE='typescript-node-v4'
SYSTEM=legacy.SYSTEM.replace('Statische Typprüfung findet nicht statt.',
    'Code und ausgewählte Tests müssen strict/noEmit mit festen Node-Typen bestehen. Keine Prüfunterdrückung.')


def wrap(grant,checker):
    legacy.validate(grant)
    checker.verify()
    return dict(grant,profile=PROFILE,checker=checker.snapshot())


def validate(grant,checker):
    if grant.get('profile')!=PROFILE or grant.get('checker')!=checker.snapshot():
        raise StoreError('TypeScript-Compilerfreigabe passt nicht zum geprüften Bestand.')
    value=dict(grant);value.pop('checker');value['profile']=legacy.PROFILE
    legacy.validate(value)


class CheckedTypeScriptTests(TypeScriptTests):
    report_profile=PROFILE

    def __init__(self,root):
        super().__init__(root);self.checker=TypeChecker(root)

    async def run(self,view,names,external,probe=False,syntax=False,sources=None):
        if probe or syntax:return await super().run(view,names,external,probe=probe,syntax=syntax,sources=sources)
        version=await self.runtime()
        result=await self.checker.run(view,sources)
        info=dict(type_check=result['status'],compiler=result['compiler'],diagnostic_count=result['diagnostic_count'],
                  diagnostics=result['diagnostics'],checker_read_bytes=result['read_bytes'],checker_rss_bytes=result['rss_bytes'])
        if result['status']=='failed':
            lines=[str(r['path'] or '<Compiler>')+':'+str(r['line'] or 0)+' TS'+str(r['code'])+' '+r['message'] for r in result['diagnostics']]
            return dict(version=1,status='failed',tests_run=0,failures=0,errors=result['diagnostic_count'],skipped=0,
                        log=('Statische Typprüfung fehlgeschlagen; Laufzeittests nicht gestartet.\n'+'\n'.join(lines)).encode()[:8192].decode('utf-8',errors='ignore'),
                        exit_code=1,profile=PROFILE,runtime=version,runtime_tests='not_run',**info)
        report=await super().run(view,names,external,sources=sources)
        report.update(info,runtime_tests=report['status'])
        return report
