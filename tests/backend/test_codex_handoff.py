import asyncio
import copy
import hashlib
import json
import os
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.codex_handoff import Handoffs, supports_restricted_reads, diagnose, SCOPE
from local_agent.store import Store, StoreError, serialize
from local_agent.workspaces import Workspaces
from coordination import locked


@pytest.fixture
def setup(tmp_path):
    root=tmp_path.resolve();backend=root/'backend'
    (backend/'state').mkdir(parents=True);(backend/'logs').mkdir()
    source=root/'example';source.mkdir()
    (source/'main.py').write_text('def answer():\n    return 42\n')
    (source/'notes.md').write_text('Grüße 💜\n')
    (source/'.local-agent-ignore').write_text('hidden.txt\n')
    (source/'hidden.txt').write_text('Must stay out')
    store=Store(root/'data');workspaces=Workspaces(store.root)
    ticket=workspaces.inspect(str(source));project=workspaces.create(ticket['ticket'],True)
    yield store,workspaces,Handoffs(store,workspaces,backend),project,source,backend
    store.close()


def prepare(setup,**kwargs):
    _,_,handoffs,project,_,_=setup
    args=dict(workspace_id=project['id'],paths=['main.py','notes.md'],prompt='Erkläre diese beiden Dateien.')
    args.update(kwargs);return handoffs.prepare(**args)


def test_exact_snapshot_is_local_durable_and_separate_from_queue(setup):
    store,_,handoffs,project,source,_=setup
    before=(source/'main.py').read_bytes();value=prepare(setup)
    assert value['packet']['project_name']=='example'
    assert value['packet']['sources'][1]['text']=='Grüße 💜\n'
    assert value['context_bytes']==sum(len(s['text'].encode()) for s in value['packet']['sources'])
    assert value['payload_bytes']==len(serialize(value['packet']).encode())
    assert value['packet_sha256']==hashlib.sha256(serialize(value['packet']).encode()).hexdigest()
    raw=serialize(value['packet']);assert str(source) not in raw and project['path'] not in raw
    assert '.local-agent-ignore' not in raw and 'Must stay out' not in raw
    assert not value['transmitted'] and value['scope']==SCOPE
    assert (source/'main.py').read_bytes()==before
    assert not store.queued() and not store.all('run') and not store.all('approval') and not store.all('tool_call')
    other=Store(store.root)
    try:assert Handoffs(other,None,setup[-1]).get(value['id'])['packet']==value['packet']
    finally:other.close()
    (Path(project['path'])/'main.py').write_text('Changed after preview')
    assert handoffs.get(value['id'])['packet']==value['packet']


@pytest.mark.parametrize('kwargs',[
    dict(paths=[]),dict(paths=['main.py']*2),dict(paths=['hidden.txt']),dict(paths=['.local-agent-ignore']),
    dict(paths=['../main.py']),dict(paths=['/etc/passwd']),dict(paths=['.env']),dict(paths=['missing']),
    dict(paths=[{}]),dict(paths='main.py'),dict(prompt=''),dict(prompt='x'*4001),dict(prompt='bad\0text'),dict(prompt='\ud800')])
def test_invalid_context_cannot_create_preview_or_authority(setup,kwargs):
    store,_,_,_,_,_=setup;before=len(store.events(0))
    with pytest.raises(StoreError):prepare(setup,**kwargs)
    assert not store.all('plan') and len(store.events(0))==before
    assert not store.all('run') and not store.all('approval')


def test_changed_symlink_and_context_limits_fail_closed(setup):
    store,_,_,project,source,_=setup;work=Path(project['path'])
    (work/'main.py').unlink();(work/'main.py').symlink_to(source/'main.py')
    with pytest.raises(StoreError):prepare(setup)
    assert not store.all('plan')
    (work/'main.py').unlink();(work/'main.py').write_text('x'*65536)
    with pytest.raises(StoreError):prepare(setup)
    assert not store.all('plan')
    (work/'main.py').write_text('x'*70000)
    value=prepare(setup,paths=['main.py']);excerpt=value['packet']['sources'][0]
    assert excerpt['truncated'] and excerpt['bytes']==65536 and excerpt['total_bytes']==70000


def test_busy_coding_and_transaction_failure_leave_no_partial_draft(setup):
    store,_,_,_,_,backend=setup
    with locked(backend/'state/job.lock'),pytest.raises(StoreError):prepare(setup)
    with locked(backend/'logs/ui-turn.lock'),pytest.raises(StoreError):prepare(setup)
    with patch.object(store,'_event',side_effect=StoreError('outbox failed')),pytest.raises(StoreError):prepare(setup)
    assert not store.all('plan') and not store.all('run')


def test_archive_preserves_snapshot_and_never_grants_execution(setup):
    store,_,handoffs,_,_,_=setup;value=prepare(setup)
    archived=handoffs.archive(value['id']);before=len(store.events(0))
    assert archived['is_archived'] and archived['packet']==value['packet']
    handoffs.archive(value['id']);assert len(store.events(0))==before
    assert not handoffs.list()['items'] and len(handoffs.list(True)['items'])==1
    with pytest.raises(StoreError):handoffs.start(value['id'],True)
    assert not store.all('run') and not store.all('approval')
    restored=handoffs.archive(value['id'],restore=True);assert not restored['is_archived']
    assert restored['packet_sha256']==value['packet_sha256']
    with patch.object(store,'_event',side_effect=StoreError('outbox failed')),pytest.raises(StoreError):handoffs.archive(value['id'])
    assert not handoffs.get(value['id'])['is_archived']


def test_scope_and_modified_packet_rejected(setup):
    store,_,handoffs,_,_,_=setup;value=prepare(setup)
    unrelated=store.put('plan',dict(scope='unrelated'))
    with pytest.raises(StoreError):handoffs.get(unrelated['id'])
    changed=dict(value);changed['packet']=dict(value['packet'],prompt='changed')
    store.db.execute('UPDATE entities SET data=? WHERE id=?',(serialize(changed),value['id']))
    with pytest.raises(StoreError):handoffs.get(value['id'])


def test_preview_pagination_and_archive_are_independent(setup):
    _,_,handoffs,_,_,_=setup
    for _ in range(51):last=prepare(setup)
    page=handoffs.list();assert len(page['items'])==50 and page['has_more']
    assert len(handoffs.list(offset=50)['items'])==1
    handoffs.archive(last['id']);assert not handoffs.list()['has_more']
    assert len(handoffs.list(True)['items'])==1
    with pytest.raises(StoreError):handoffs.list(offset=-1)


def supported_schema():
    return dict(properties=dict(sandboxPolicy={'anyOf':[{'$ref':'#/definitions/SandboxPolicy'},{'type':'null'}]}),
        definitions=dict(SandboxPolicy={'oneOf':[dict(properties=dict(type=dict(enum=['readOnly']),access={'$ref':'#/definitions/ReadOnlyAccess'}))]},
                         ReadOnlyAccess={'oneOf':[dict(properties=dict(type=dict(enum=['fullAccess']))),dict(properties=dict(type=dict(enum=['restricted']),readableRoots=dict(type='array'),includePlatformDefaults=dict(type='boolean')))]}))


def test_schema_checks_explicit_restricted_read_fields_not_version_number():
    schema=supported_schema();assert supports_restricted_reads(schema)
    old=copy.deepcopy(schema);del old['definitions']['SandboxPolicy']['oneOf'][0]['properties']['access']
    assert not supports_restricted_reads(old)
    assert not supports_restricted_reads({'version':'9999.0.0'})
    assert not supports_restricted_reads(None)
    assert not supports_restricted_reads(dict(properties=[]))
    assert not supports_restricted_reads(dict(definitions=[],properties={}))
    assert not supports_restricted_reads(dict(properties=dict(sandboxPolicy=dict(properties=dict(type='bad')))))
    cyclic=copy.deepcopy(schema);cyclic['definitions']['ReadOnlyAccess']={'$ref':'#/definitions/ReadOnlyAccess'}
    assert not supports_restricted_reads(cyclic)
    remote=copy.deepcopy(schema);remote['definitions']['ReadOnlyAccess']={'$ref':'https://example.com/schema'}
    assert not supports_restricted_reads(remote)


def test_offline_diagnosis_only_fixed_metadata_commands_and_sandbox(tmp_path):
    root=tmp_path.resolve();cli=root/'codex';cli.write_text('dummy');cli.chmod(0o700)
    (root/'config').mkdir();(root/'config/codex-diagnostics.sb').write_text('test fixture only')
    calls=[]
    def metadata(args,cwd,**kwargs):
        calls.append(args)
        if args[0]=='/usr/bin/codesign':return b''
        assert args[0]=='/usr/bin/sandbox-exec' and 'EXECUTABLE='+str(cli) in args
        if args[-1]=='--version':return b'codex-cli 0.166.0-alpha.5.1\n'
        assert args[-4:-1]==['app-server','generate-json-schema','--out']
        output=Path(args[-1])/'v2';output.mkdir(parents=True)
        (output/'TurnStartParams.json').write_text(json.dumps(supported_schema()))
        return b''
    with patch('local_agent.codex_handoff.CLI',cli),patch('local_agent.codex_handoff._bounded_process',metadata):value=diagnose(root)
    assert value['protocol_compatible'] and not value['execution_available']
    assert not value['authentication_checked'] and not value['cloud_contacted']
    assert len(calls)==3 and not any('account/read' in a or 'turn/start' in a for a in calls)


def test_actual_diagnostic_profile_allows_only_own_output_files(tmp_path):
    import subprocess
    import sys
    if sys.platform!='darwin':pytest.skip('macOS profile')
    root=tmp_path.resolve();output=root/'output';output.mkdir()
    inside=output/'inside.txt';inside.write_text('own-test')
    outside=root/'outside.txt';outside.write_text('own-private-sentinel')
    profile=Path(__file__).resolve().parents[2]/'config/codex-diagnostics.sb'
    args=['/usr/bin/sandbox-exec','-f',str(profile),'-D','EXECUTABLE=/bin/cat','-D','OUTPUT='+str(output),'/bin/cat']
    accepted=subprocess.run(args+[str(inside)],capture_output=True,timeout=3)
    rejected=subprocess.run(args+[str(outside)],capture_output=True,timeout=3)
    assert accepted.returncode==0 and accepted.stdout==b'own-test'
    assert rejected.returncode!=0 and b'own-private-sentinel' not in rejected.stdout


def test_real_private_rpc_has_no_cloud_or_generic_process_action():
    import tempfile
    from local_agent.server import ArchiveServer
    from local_agent.protocol import encode
    async def scenario():
        with tempfile.TemporaryDirectory(prefix='codex-rpc-',dir='/private/tmp') as folder:
            root=Path(folder);backend=root/'backend'
            (backend/'scripts').mkdir(parents=True);(backend/'scripts/desktop_control.py').touch()
            (backend/'state').mkdir();(backend/'logs').mkdir()
            source=root/'example';source.mkdir();(source/'main.py').write_text('print(42)\n')
            server=ArchiveServer(root/'data',backend_root=backend);await server.start()
            preview=server.workspaces.inspect(str(source));workspace=server.workspaces.create(preview['ticket'],True)
            reader,writer=await asyncio.open_unix_connection(str(server.path))
            async def rpc(method,**params):
                writer.write(encode(dict(version=1,type='request',id='test',method=method,params=params)))
                await writer.drain();return json.loads(await reader.readline())
            try:
                request=dict(workspace_id=workspace['id'],paths=['main.py'],prompt='Explain')
                assert not (await rpc('codex_handoff_prepare',**dict(request,execute=True)))['ok']
                response=await rpc('codex_handoff_prepare',**request);assert response['ok'];value=response['result']
                assert not value['transmitted']
                assert not (await rpc('codex_handoff_start',handoff_id=value['id'],confirmed=True))['ok']
                assert not (await rpc('codex_login',confirmed=True))['ok']
                assert not (await rpc('codex_shell',command='whoami'))['ok']
                assert (await rpc('codex_handoff_archive',handoff_id=value['id']))['ok']
                assert (await rpc('codex_handoff_list',archived=True))['result']['items'][0]['id']==value['id']
                assert not server.store.all('run') and not server.store.all('approval')
            finally:writer.close();await writer.wait_closed();await server.close()
    asyncio.run(scenario())
