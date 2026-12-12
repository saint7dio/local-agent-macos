import asyncio
import hashlib
import json
import os
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.policy import Filter, Rule, read_at
from local_agent.workspaces import Workspaces, git, MAX_TEXT
from local_agent.store import Store, StoreError


@pytest.fixture
def project(tmp_path):
    root=tmp_path.resolve();source=root/'project';source.mkdir();data=root/'data'
    store=Store(data);store.close()
    return source,Workspaces(data)


def write(root,name,text='example'):
    p=root/name;p.parent.mkdir(parents=True,exist_ok=True);p.write_text(text);return p


@pytest.mark.parametrize('pattern,path,directory,expected',[
    ('*.log','x/a.log',False,True),('/root.txt','x/root.txt',False,False),
    ('/root.txt','root.txt',False,True),('cache/','cache',True,True),('cache/','cache',False,False),
    ('a/**/z','a/z',False,True),('a/**/z','a/b/c/z',False,True),('**/z','abz',False,False),
    ('**/z','a/z',False,True),('abc/**','abc',True,False),('abc/**','abc/x/y',False,True),
    ('ab**cd','ab/x/cd',False,False),('[!a-c]?.txt','z1.txt',False,True),
    (r'\#notes','#notes',False,True),(r'\!important','!important',False,True),
    ('[[:digit:]].txt','5.txt',False,True),
    ('[[:punct:]].txt','].txt',False,True),('a[[:alpha:]][[:digit:]]','az5',False,True),
])
def test_pattern_semantics(pattern,path,directory,expected):
    assert Rule(pattern).matches(path,directory)==expected


def test_defaults_nested_gitignore_local_priority_and_parent_negation(project):
    source,manager=project
    write(source,'.gitignore','*.log\nfolder/\n')
    write(source,'sub/.gitignore','!keep.log\n')
    write(source,'.local-agent-ignore','!folder/\nfolder/*\n!folder/keep.py\nsub/keep.log\n')
    for p in ['a.log','sub/keep.log','folder/keep.py','folder/drop.py','node_modules/a.js','Library/cache','main.py']:write(source,p)
    rows={r['path']:r for r in Filter(source).scan()}
    assert rows['a.log']['excluded']
    assert '.local-agent-ignore:' in rows['sub/keep.log']['reason']
    assert not rows['folder/keep.py']['excluded'] and rows['folder/drop.py']['excluded']
    assert 'node_modules/' in rows and 'node_modules/a.js' not in rows
    assert 'Library/' in rows and not rows['main.py']['excluded']


def test_gitignore_escapes_and_nested_patterns_match_real_git(project):
    source,manager=project
    patterns='*.log\n!keep.log\n/root.txt\na/**/z\nspace\\ \n\\#notes\n[!a-c]?.tmp\n'
    write(source,'.gitignore',patterns);write(source,'sub/.gitignore','!inner.log\n')
    git(['init','--quiet','--template=',str(source)],source)
    names=['x.log','keep.log','root.txt','sub/root.txt','a/z','a/b/z','space ','#notes','z1.tmp','b1.tmp','sub/inner.log']
    policy=Filter(source)
    for name in names:
        write(source,name)
        result=subprocess.run(['/usr/bin/git','-c','core.excludesFile=/dev/null','check-ignore','--no-index','-q','--',name],cwd=source)
        assert bool(policy.reason(name))==(result.returncode==0),name


def test_copy_requires_exact_preview_and_explicit_confirmation(project):
    source,manager=project;write(source,'main.py','original')
    view=manager.inspect(str(source))
    with pytest.raises(StoreError):manager.create(view['ticket'],False)
    assert not manager.list()['items']
    write(source,'new.py','new')
    with pytest.raises(StoreError):manager.create(view['ticket'],True)
    assert not manager.list()['items']
    view=manager.inspect(str(source));workspace=manager.create(view['ticket'],True)
    with pytest.raises(StoreError):manager.create(view['ticket'],True)
    assert workspace['permissions']==dict(read_copy=True,write_copy=False,execute=False,write_source=False)
    assert len(manager.list()['items'])==1


def test_regular_copy_omits_exclusions_keeps_original_and_supports_bounded_reads(project):
    source,manager=project;write(source,'main.py','print("🟣")\n')
    write(source,'big.txt','🟣'*20000);write(source,'node_modules/package/index.js','not copied')
    write(source,'.env','not imported');write(source,'.local-agent-ignore','secret.txt\n');write(source,'secret.txt','private')
    preview=manager.inspect(str(source));workspace=manager.create(preview['ticket'],True);work=Path(workspace['path'])
    assert not (work/'node_modules').exists() and not (work/'.env').exists() and not (work/'secret.txt').exists()
    assert (source/'main.py').read_text()=='print("🟣")\n'
    assert manager.read(workspace['id'].upper(),'main.py')['text']=='print("🟣")\n'
    snippet=manager.read(workspace['id'],'big.txt')
    assert snippet['truncated'] and len(snippet['text'].encode())<=MAX_TEXT
    for p in ['../main.py','.env','secret.txt','node_modules/package/index.js','/etc/passwd']:
        with pytest.raises(StoreError):manager.read(workspace['id'],p)
    (work/'main.py').write_text('copy changed')
    assert (source/'main.py').read_text()=='print("🟣")\n'


def test_symlink_files_and_ancestors_never_followed(project,tmp_path):
    source,manager=project;outside=write(tmp_path.resolve(),'outside.txt','hidden')
    (source/'link.txt').symlink_to(outside);(source/'linked').symlink_to(tmp_path.resolve(),target_is_directory=True)
    rows={r['path']:r for r in Filter(source).scan()}
    assert rows['link.txt']['excluded'] and rows['linked']['excluded']
    with pytest.raises(StoreError):read_at(source,'link.txt',100)
    with pytest.raises(StoreError):read_at(source,'linked/outside.txt',100)
    alias=tmp_path.resolve()/'source-alias';alias.symlink_to(source,target_is_directory=True)
    with pytest.raises(StoreError):manager.inspect(str(alias))


def test_changed_policy_cannot_expand_copy_context(project):
    source,manager=project;write(source,'main.py');write(source,'.gitignore','*.log\n')
    write(source,'private.log','not copied')
    workspace=manager.create(manager.inspect(str(source))['ticket'],True)
    work=Path(workspace['path']);write(work,'.gitignore','!private.log\n')
    with pytest.raises(StoreError):manager.files(workspace['id'])
    with pytest.raises(StoreError):manager.read(workspace['id'],'private.log')


def test_git_snapshot_contains_tracked_exclusions_without_source_git_mutation(project):
    source,manager=project
    write(source,'main.py','current\r\n');write(source,'build/versioned.txt','versioned but excluded')
    write(source,'.gitignore','build/\n');write(source,'.gitattributes','*.py text eol=lf\n')
    git(['init','--quiet','--template=','--initial-branch=test',str(source)],source)
    git(['add','-f','.'],source);git(['commit','--quiet','-m','initial'],source)
    write(source,'main.py','uncommitted\r\n');write(source,'new.py','new file')
    write(source,'build/untracked.txt','should not be copied')
    before={p:hashlib.sha256((source/'.git'/p).read_bytes()).hexdigest() for p in ['HEAD','index','config']}
    marker=source/'executed';hook=write(source,'.git/hooks/pre-commit','#!/bin/sh\ntouch '+str(marker)+'\n');hook.chmod(0o700)
    preview=manager.inspect(str(source));workspace=manager.create(preview['ticket'],True);work=Path(workspace['path'])
    assert workspace['is_git'] and (work/'.git').is_file()
    assert (work/'main.py').read_bytes()==b'uncommitted\r\n'
    assert (work/'build/versioned.txt').read_text()=='versioned but excluded'
    assert not (work/'build/untracked.txt').exists()
    assert (work/'new.py').is_file() and not marker.exists()
    assert workspace['stats']['tracked_excluded']>=1
    with pytest.raises(StoreError):manager.read(workspace['id'],'build/versioned.txt')
    after={p:hashlib.sha256((source/'.git'/p).read_bytes()).hexdigest() for p in before}
    assert before==after and not (source/'.git/worktrees').exists()
    assert 'Local project snapshot' in git(['log','--format=%s'],work).decode()


def test_git_with_tracked_credentials_or_symlinks_is_rejected(project):
    source,manager=project;write(source,'.env','example only')
    git(['init','--quiet','--template=',str(source)],source);git(['add','-f','.env'],source)
    with pytest.raises(StoreError):manager.inspect(str(source))


def test_failure_during_copy_leaves_no_grant_or_partial_workspace(project):
    source,manager=project;write(source,'main.py')
    view=manager.inspect(str(source))
    with patch('local_agent.workspaces.read_at',side_effect=StoreError('injected')):
        with pytest.raises(StoreError):manager.create(view['ticket'],True)
    assert not manager.list()['items']
    assert not list((manager.root/'workspaces').iterdir())


def test_limits_pagination_and_frozen_rules_survive_restart(project):
    source,manager=project
    for n in range(7):write(source,f'file{n}.py')
    workspace=manager.create(manager.inspect(str(source))['ticket'],True)
    other=Workspaces(manager.root)
    page=other.files(workspace['id'],limit=3)
    assert page['has_more'] and len(page['items'])==3
    assert len(other.files(workspace['id'],query='file4')['items'])==1
    with patch('local_agent.workspaces.MAX_COPY',1),pytest.raises(StoreError):manager.inspect(str(source))
    for p in [str(Path.home()),'/',str(manager.root),str(manager.root.parent)]:
        with pytest.raises(StoreError):manager.inspect(p)


def test_private_socket_workspace_rpc_and_existing_methods_remain_usable():
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='workspace-',dir='/private/tmp') as directory:
            root=Path(directory);backend=root/'backend';write(backend,'scripts/desktop_control.py','')
            source=root/'source';write(source,'hello.py','print("hello")')
            service=ArchiveServer(root/'data',backend_root=backend);await service.start()
            reader,writer=await asyncio.open_unix_connection(str(service.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='w',method=method,params=params)));await writer.drain()
                return json.loads(await reader.readline())
            try:
                preview=(await rpc('workspace_inspect',path=str(source)))['result']
                w=(await rpc('workspace_create',ticket=preview['ticket'],confirmed=True))['result']
                assert (await rpc('workspace_read',workspace_id=w['id'],path='hello.py'))['result']['text']=='print("hello")'
                assert not (await rpc('workspace_create',ticket='invalid',confirmed=True,shell='bad'))['ok']
                assert (await rpc('desktop_info'))['ok']
            finally:
                writer.close();await writer.wait_closed();await service.close()
    asyncio.run(scenario())


def test_excluded_build_tree_is_not_walked_and_negation_cannot_override_secrets(project):
    source,manager=project
    write(source,'node_modules/deep/package/a.js')
    write(source,'.local-agent-ignore','!.env\n!node_modules/\nnode_modules/*\n')
    write(source,'.env','example only')
    rows={r['path']:r for r in Filter(source).scan()}
    assert rows['.env']['excluded']
    assert 'node_modules/deep/' in rows and 'node_modules/deep/package/a.js' not in rows


def test_protected_names_are_case_insensitive_on_mac(project):
    source,manager=project
    write(source,'.ENV','example only');write(source,'private.KEY','example only')
    rows={r['path']:r for r in Filter(source).scan()}
    assert rows['.ENV']['excluded'] and rows['private.KEY']['excluded']


def test_unsafe_policy_and_file_replacement_are_rejected(project,tmp_path):
    source,manager=project
    write(source,'main.py')
    outside=write(tmp_path.resolve(),'outside-ignore','!*.txt')
    (source/'.local-agent-ignore').symlink_to(outside)
    with pytest.raises(StoreError):manager.inspect(str(source))
    (source/'.local-agent-ignore').unlink()
    workspace=manager.create(manager.inspect(str(source))['ticket'],True)
    target=Path(workspace['path'])/'main.py';target.unlink();target.symlink_to(outside)
    with pytest.raises(StoreError):manager.read(workspace['id'],'main.py')


def test_empty_directory_count_and_git_output_are_bounded(project):
    import sys
    source,manager=project
    for n in range(4):(source/str(n)).mkdir()
    with patch('local_agent.policy.MAX_ENTRIES',3),pytest.raises(StoreError):Filter(source).scan()
    with patch('local_agent.workspaces.GIT_OUTPUT',100),patch('local_agent.workspaces.GIT_ARGS',[sys.executable,'-c','print("x"*1000)']):
        with pytest.raises(StoreError):git([],source)
    with patch('local_agent.workspaces.GIT_TIMEOUT',0.02),patch('local_agent.workspaces.GIT_ARGS',[sys.executable,'-c','import time;time.sleep(60)']):
        with pytest.raises(StoreError):git([],source)


def test_slow_project_scan_does_not_block_other_socket_clients():
    import threading
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='workspace-',dir='/private/tmp') as directory:
            root=Path(directory);backend=root/'backend';write(backend,'scripts/desktop_control.py','')
            source=root/'source';write(source,'hello.py')
            service=ArchiveServer(root/'data',backend_root=backend);await service.start()
            entered=threading.Event();release=threading.Event();original=service.workspaces.inspect
            def slow(path):
                entered.set();release.wait(3);return original(path)
            a,wa=await asyncio.open_unix_connection(str(service.path))
            b,wb=await asyncio.open_unix_connection(str(service.path))
            try:
                with patch.object(service.workspaces,'inspect',side_effect=slow):
                    wa.write(encode(dict(version=1,type='request',id='scan',method='workspace_inspect',params={'path':str(source)})))
                    await wa.drain()
                    assert await asyncio.to_thread(entered.wait,2)
                    wb.write(encode(dict(version=1,type='request',id='other',method='desktop_info',params={})))
                    await wb.drain()
                    assert json.loads(await asyncio.wait_for(b.readline(),1))['ok']
                    release.set()
                    assert json.loads(await asyncio.wait_for(a.readline(),2))['ok']
            finally:
                release.set();wa.close();wb.close();await wa.wait_closed();await wb.wait_closed();await service.close()
    asyncio.run(scenario())
