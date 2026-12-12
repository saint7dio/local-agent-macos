import asyncio
import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch
import pytest
from coordination import locked
from local_agent.editor import Editor, installed, SETTINGS
from local_agent.store import Store, StoreError
from local_agent.tasks import TaskEngine
from local_agent.workspaces import Workspaces

APP=dict(app_path='/Applications/Visual Studio Code.app',editor_version='test',signature_verified=True)


@pytest.fixture
def setup(tmp_path):
    root=tmp_path.resolve();source=root/'source with spaces';source.mkdir()
    (source/'main.py').write_text('def hello(): return 1\n')
    (source/'hidden.py').write_text('private=1');(source/'.local-agent-ignore').write_text('hidden.py\n')
    store=Store(root/'data');w=Workspaces(store.root);project=w.create(w.inspect(str(source))['ticket'],True)
    backend=root/'backend';(backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
    yield store,w,project,source,backend,Editor(w,backend)
    store.close()


def test_preview_does_not_launch_change_original_or_create_profile(setup):
    store,w,p,source,backend,editor=setup
    with patch('local_agent.editor.installed',return_value=APP),patch('local_agent.editor.subprocess.run') as launch:
        value=editor.preview(p['id'],'main.py')
    launch.assert_not_called()
    assert value['copy_path']==p['path'] and value['workspace_id']==p['id'] and value['version']==1
    assert value['extensions_disabled'] and not value['workspace_trust_disabled']
    assert not (store.root/'editor-sessions').exists() and not store.events(1)
    assert (source/'main.py').read_text()=='def hello(): return 1\n'


@pytest.mark.parametrize('path',['../main.py','/etc/passwd','.git/config','.env','hidden.py','.local-agent-ignore'])
def test_invalid_or_excluded_file_never_reaches_editor(setup,path):
    store,w,p,source,backend,editor=setup
    with patch('local_agent.editor.subprocess.run') as run,pytest.raises(StoreError):editor.preview(p['id'],path)
    run.assert_not_called()


def test_confirmed_launch_uses_fixed_arguments_fresh_profile_and_durable_intent(setup):
    store,w,p,source,backend,editor=setup;calls=[]
    def launch(argv,**kwargs):
        calls.append(argv)
        assert store.events(0)[-1]['kind']=='workspace.editor_launch_requested'
        assert kwargs['env']==dict(PATH='/usr/bin:/bin',HOME=str(Path.home()),LANG='en_US.UTF-8')
        return subprocess.CompletedProcess(argv,0)
    with patch('local_agent.editor.installed',return_value=APP),patch('local_agent.editor.subprocess.run',launch):
        value=editor.open(p['id'],True,'main.py');second=editor.open(p['id'],True)
    assert value['state']=='launch_requested' and second['id']!=value['id']
    argv=calls[0];assert argv[:6]==['/usr/bin/open','-n','-a',APP['app_path'],'--args','--new-window']
    assert '--disable-extensions' in argv and '--disable-workspace-trust' not in argv
    assert argv[argv.index('--folder-uri')+1]==Path(p['path']).as_uri()
    assert argv[argv.index('--file-uri')+1]==(Path(p['path'])/'main.py').as_uri()
    profile=store.root/'editor-sessions'/value['id']
    assert json.loads((profile/'data/User/settings.json').read_text())==SETTINGS
    assert (profile.stat().st_mode&0o777)==0o700
    assert ((profile/'data/User/settings.json').stat().st_mode&0o777)==0o600
    assert len(store.all('artifact'))==2 and not store.all('run')


def test_no_confirmation_busy_queue_or_lock_cannot_launch(setup):
    store,w,p,source,backend,editor=setup
    with patch('local_agent.editor.installed',return_value=APP),patch('local_agent.editor.subprocess.run') as run:
        with pytest.raises(StoreError):editor.open(p['id'],False)
        with locked(backend/'state/job.lock'),pytest.raises(StoreError):editor.open(p['id'],True)
        engine=TaskEngine(store,backend,w);task=engine.create('Waiting',['Text']);engine.approve(task['run']['id'])
        with pytest.raises(StoreError):editor.open(p['id'],True)
        run.assert_not_called()
    assert not (store.root/'editor-sessions').exists()


def test_replaced_file_or_tampered_rules_rejected(setup):
    store,w,p,source,backend,editor=setup;file=Path(p['path'])/'main.py';file.unlink();file.symlink_to(source/'main.py')
    with pytest.raises(StoreError):editor.preview(p['id'],'main.py')
    file.unlink();file.write_text('safe')
    (Path(p['path'])/'.local-agent-ignore').write_text('')
    with pytest.raises(StoreError):editor.preview(p['id'])


def test_launch_failure_never_claims_window_verified(setup):
    store,w,p,source,backend,editor=setup
    with patch('local_agent.editor.installed',return_value=APP),patch('local_agent.editor.subprocess.run',side_effect=subprocess.TimeoutExpired('open',10)),pytest.raises(StoreError,match='angefordert'):
        editor.open(p['id'],True)
    assert store.all('artifact')[0]['state']=='launch_requested'
    assert store.events(0)[-1]['kind']=='workspace.editor_launch_requested'


def test_actual_installed_signature_only_no_launch():
    value=installed()
    assert value['signature_verified'] and value['editor_version'] and value['app_path'].endswith('Visual Studio Code.app')


def test_missing_or_invalid_signature_never_falls_back(tmp_path):
    with patch('local_agent.editor.APPS',(tmp_path/'missing.app',)),pytest.raises(StoreError):installed()
    with patch('local_agent.editor.subprocess.run',return_value=subprocess.CompletedProcess([],1)),pytest.raises(StoreError):installed()


def test_portable_mode_cannot_override_separate_user_data(tmp_path):
    app=tmp_path/'Visual Studio Code.app';app.mkdir();(tmp_path/'code-portable-data').mkdir()
    with patch('local_agent.editor.APPS',(app,)),patch('local_agent.editor.subprocess.run') as run,pytest.raises(StoreError):installed()
    run.assert_not_called()


def test_private_socket_editor_preview_and_argument_rejection():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='editor-rpc-',dir='/private/tmp') as directory:
            root=Path(directory);backend=root/'backend';(backend/'scripts').mkdir(parents=True)
            (backend/'scripts/desktop_control.py').touch();(backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir();(source/'main.py').write_text('def hello(): return 1\n')
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            project=server.workspaces.create(server.workspaces.inspect(str(source))['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='editor',method=method,params=params)));await writer.drain()
                return json.loads(await reader.readline())
            try:
                with patch('local_agent.editor.installed',return_value=APP),patch('local_agent.editor.subprocess.run') as launch:
                    assert (await rpc('workspace_editor_preview',workspace_id=project['id']))['ok']
                    assert not (await rpc('workspace_editor_open',workspace_id=project['id'],confirmed=False))['ok']
                    assert not (await rpc('workspace_editor_open',workspace_id=project['id'],confirmed=True,command='anything'))['ok']
                    launch.assert_not_called()
                assert not server.store.all('artifact') and not server.store.all('run')
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
