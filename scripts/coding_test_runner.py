"""Trusted stdlib unittest entry point for a read-only, network-denied test view."""
import contextlib
import importlib.util
import io
import json
import os
from pathlib import Path
import resource
import socket
import subprocess
import sys
import unittest


class Capture(io.TextIOBase):
    def __init__(self):self.value=''
    def write(self,value):self.value=(self.value+str(value))[-8192:];return len(value)
    def flush(self):pass


def probe(view,external):
    results={}
    (view/'tmp'/'probe.txt').write_text('temporary')
    results['temporary_write']=True
    for name,path,mode in [('view_write',view/'source.py','w'),('external_read',Path(external),'r'),
                           ('runner_write',Path(__file__),'w')]:
        try:
            with path.open(mode):pass
            results[name+'_blocked']=False
        except PermissionError:results[name+'_blocked']=True
    alternate=Path('/System/Volumes/Data')/Path(external).relative_to('/')
    if alternate.exists():
        try:
            with alternate.open('r'):pass
            results['alternate_external_read_blocked']=False
        except PermissionError:results['alternate_external_read_blocked']=True
    for name,address in [('internet',('1.1.1.1',443)),('gateway',('127.0.0.1',11436)),('ollama',('127.0.0.1',11434))]:
        try:
            with socket.create_connection(address,timeout=1):pass
            results[name+'_blocked']=False
        except PermissionError:results[name+'_blocked']=True
        except OSError as exc:results[name+'_blocked']=exc.errno in {1,13}
    try:
        subprocess.run(['/bin/sh','-c','exit 0'],check=True,capture_output=True)
        results['child_process_blocked']=False
    except (PermissionError,OSError):results['child_process_blocked']=True
    print(json.dumps(dict(probe=results)))
    return 0 if all(results.values()) else 1


def main():
    view=Path.cwd()
    if os.geteuid()==0:raise RuntimeError('Testprofil darf nicht als root laufen.')
    resource.setrlimit(resource.RLIMIT_NPROC,(0,0))
    resource.setrlimit(resource.RLIMIT_CPU,(10,12))
    resource.setrlimit(resource.RLIMIT_FSIZE,(1048576,1048576))
    resource.setrlimit(resource.RLIMIT_NOFILE,(64,64))
    # macOS may not implement DATA/AS limits. The host supervises RSS separately;
    # do not claim an unavailable kernel memory limit.
    if sys.argv[1]=='--probe':return probe(view,sys.argv[2])
    names=json.loads(sys.argv[1]);capture=Capture();framework=unittest.TextTestRunner
    sys.path.insert(0,str(view))
    result=None
    try:
        with contextlib.redirect_stdout(capture),contextlib.redirect_stderr(capture):
            suite=unittest.TestSuite()
            for index,name in enumerate(names):
                spec=importlib.util.spec_from_file_location('local_agent_test_'+str(index),view/name)
                module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
                suite.addTests(unittest.defaultTestLoader.loadTestsFromModule(module))
            result=framework(stream=capture,verbosity=1).run(suite)
        count=result.testsRun
        ok=result.wasSuccessful() and 0<count<=1000
        report=dict(version=1,status='passed' if ok else 'failed',tests_run=count,
                    failures=len(result.failures),errors=len(result.errors),skipped=len(result.skipped),log=capture.value)
    except BaseException as exc:
        report=dict(version=1,status='error',tests_run=0,failures=0,errors=1,skipped=0,
                    log='Testimport oder Testausführung fehlgeschlagen: '+type(exc).__name__+'\n'+capture.value)
    # One complete JSON report; missing/extra output is rejected by the host.
    print(json.dumps(report,ensure_ascii=False))
    return 0 if report['status']=='passed' else 1


if __name__=='__main__':raise SystemExit(main())
