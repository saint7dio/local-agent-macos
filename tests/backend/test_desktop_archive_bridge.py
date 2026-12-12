import asyncio
import json
import tempfile
from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.store import Store, StoreError, uid
from local_agent.desktop_bridge import DesktopBridge
from local_agent.server import ArchiveServer


@pytest.fixture
def setup(tmp_path):
    root=tmp_path/'backend';(root/'scripts').mkdir(parents=True);(root/'scripts/desktop_control.py').touch()
    (root/'state/desktop-runs').mkdir(parents=True)
    store=Store(tmp_path/'database');bridge=DesktopBridge(store,root)
    yield root,store,bridge
    store.close()


def record(root,result='passed'):
    value=dict(version=1,id=uid(),kind='job',task='Übernahme prüfen',started_at='2026-10-29T12:00:00+00:00',
               finished_at='2026-10-29T12:00:01+00:00' if result else None,stage='finished' if result else 'coding',
               result=result,response='Echte Antwort',diff='-alt\n+neu',test_result='passed')
    path=root/'state/desktop-runs'/(value['id']+'.json');path.write_text(json.dumps(value,ensure_ascii=False));return path,value


def test_import_is_lossless_idempotent_and_leaves_source_untouched(setup):
    root,store,bridge=setup;path,raw=record(root);original=path.read_bytes()
    assert bridge.sync()=={'changed':1}
    assert bridge.sync()=={'changed':0}
    assert path.read_bytes()==original
    summary=bridge.list()['items'][0]
    assert summary['run_id']==raw['id'] and summary['can_archive']
    assert bridge.get(raw['id'])['record']==raw
    assert len(store.events())==1


def test_archive_survives_reimport_restart_and_source_removal(setup):
    root,store,bridge=setup;path,raw=record(root);bridge.sync()
    store.archive_run(raw['id'])
    other=DesktopBridge(store,root);other.sync()
    assert other.list()['items']==[]
    assert other.list(archived=True)['items'][0]['run_id']==raw['id']
    # The conversation remains available in History, while Sidebar can preserve
    # the old single-turn task's individually archived state.
    assert other.list(kind='conversation')['items'][0]['run_is_archived']
    path.unlink()
    assert other.get(raw['id'])['record']==raw
    store.restore_run(raw['id'])
    assert other.list()['items'][0]['run_id']==raw['id']


def test_archive_conversation_hides_run_and_restore_warns_about_parent(setup):
    root,store,bridge=setup;_,raw=record(root);bridge.sync()
    row=bridge.list(kind='conversation')['items'][0]
    store.archive_conversation(row['id'])
    assert not bridge.list()['items']
    hidden=bridge.list(archived=True)['items'][0]
    assert hidden['conversation_is_archived']
    store.restore_run(raw['id'])
    assert bridge.list()['items']


def test_live_records_are_not_archivable_and_completion_updates(setup):
    root,store,bridge=setup;path,raw=record(root,None)
    with patch.object(bridge,'busy',return_value=True):bridge.sync()
    assert not bridge.list()['items'][0]['can_archive']
    with pytest.raises(StoreError):store.archive_run(raw['id'])
    raw.update(result='passed',stage='finished');path.write_text(json.dumps(raw))
    bridge.sync()
    assert bridge.list()['items'][0]['can_archive']
    assert bridge.get(raw['id'])['record']['result']=='passed'


def test_abandoned_records_are_interrupted_not_claimed_successful(setup):
    root,store,bridge=setup;_,raw=record(root,None)
    with patch.object(bridge,'busy',return_value=False):bridge.sync()
    assert bridge.list()['items'][0]['state']=='interrupted'
    assert bridge.get(raw['id'])['record']['result'] is None


def test_invalid_symlink_and_malformed_records_are_ignored(setup):
    root,store,bridge=setup;path,raw=record(root)
    raw.pop('started_at');path.write_text(json.dumps(raw));assert bridge.sync()['changed']==0
    path.unlink();outside=root/'outside';outside.write_text('private')
    path.symlink_to(outside);assert bridge.sync()['changed']==0
    assert not store.all('run')


def test_import_rolls_back_both_entities_and_event(setup):
    root,store,bridge=setup;record(root)
    with patch.object(store,'_event',side_effect=RuntimeError('injected')),pytest.raises(RuntimeError):bridge.sync()
    assert not store.all('run') and not store.all('conversation') and not store.events()


def test_client_cannot_choose_legacy_source_path(setup):
    root,store,bridge=setup
    service=ArchiveServer(store.root,backend_root=root)
    try:
        with pytest.raises(StoreError):service.dispatch('desktop_list',{'path':'/etc'})
        assert service.dispatch('desktop_info',{})['backend_root']==str(root)
    finally:service.store.close()


def test_mac_decomposed_umlauts_are_searchable(setup):
    root,store,bridge=setup;path,raw=record(root)
    raw['task']='Pru\u0308fe den Code';path.write_text(json.dumps(raw,ensure_ascii=False));bridge.sync()
    store.archive_run(raw['id'])
    assert bridge.list(archived=True,query='PRÜFE')['items'][0]['run_id']==raw['id']


def test_history_is_sorted_by_date_not_import_filename(setup):
    root,store,bridge=setup
    first,a=record(root);second,b=record(root)
    a['started_at']='2026-10-28T12:00:00+00:00';b['started_at']='2026-10-29T12:00:00+00:00'
    first.write_text(json.dumps(a));second.write_text(json.dumps(b));bridge.sync()
    assert [r['run_id'] for r in bridge.list()['items']]==[b['id'],a['id']]


def test_archive_wins_before_import_write_lock_and_snapshot_stays_frozen(setup):
    from contextlib import contextmanager
    root,store,bridge=setup;path,raw=record(root);bridge.sync()
    raw['response']='Changed source after completion';path.write_text(json.dumps(raw))
    other=Store(store.root)
    original=store.transaction
    @contextmanager
    def archive_before_import():
        other.archive_run(raw['id'])
        with original():yield
    try:
        with patch.object(store,'transaction',archive_before_import):bridge.sync()
        assert bridge.get(raw['id'])['record']['response']=='Echte Antwort'
        assert store.get('run',raw['id'])['is_archived']
    finally:other.close()


def test_explicit_sync_reports_actual_import_count(setup):
    root,store,bridge=setup;record(root)
    service=ArchiveServer(store.root,backend_root=root)
    try:
        assert service.dispatch('desktop_sync',{})=={'changed':1}
        assert service.dispatch('desktop_sync',{})=={'changed':0}
    finally:service.store.close()
