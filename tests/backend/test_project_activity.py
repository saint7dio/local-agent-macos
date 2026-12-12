from pathlib import Path
from unittest.mock import patch
import pytest
from local_agent.store import Store,StoreError,uid
from local_agent.workspaces import Workspaces
from local_agent.chat import ChatEngine
from local_agent.tasks import TaskEngine
from local_agent.project_activity import activity

@pytest.fixture
def setup(tmp_path):
 base=tmp_path.resolve();store=Store(base/'data');ws=Workspaces(store.root);ids=[]
 for name in ('one','two'):
  source=base/name;source.mkdir();(source/'notes.txt').write_text(name+' 2718');(source/'.env').write_text('blocked');(source/'large.txt').write_text('x'*70000)
  inspected=ws.inspect(str(source));ids.append(ws.create(inspected['ticket'],True)['id'])
 chat=ChatEngine(store,base);tasks=TaskEngine(store,base,ws)
 yield base,store,ws,chat,tasks,ids
 store.close()

def test_project_chat_is_metadata_until_file_selected(setup):
 base,store,ws,chat,tasks,ids=setup
 c=chat.create(workspace_id=ids[0].upper());assert c['workspace_id']==ids[0]
 assert not chat.attachments(c['id']) and not chat.context(c,'Frage')[1]['files']
 row=chat.attach_workspace(c['id'],'notes.txt');assert row['workspace_id']==ids[0]
 _,context=chat.context(c,'Kennzahl');assert 'one 2718' in context['files'][0]['excerpt']
 assert 'two' not in context['files'][0]['excerpt']
 # Frozen attachment survives subsequent copy edits; original is untouched.
 (Path(store.get('workspace',ids[0])['path'])/'notes.txt').write_text('changed')
 assert 'one 2718' in chat.context(c,'Kennzahl')[1]['files'][0]['excerpt']
 assert (base/'one/notes.txt').read_text()=='one 2718'

def test_hub_scopes_chats_plans_and_archives(setup):
 _,store,ws,chat,tasks,ids=setup
 a=chat.create(workspace_id=ids[0]);b=chat.create(workspace_id=ids[1]);chat.create()
 run=tasks.create('Plan',['Step'],workspace_id=ids[0])['run']
 out=activity(store,ws,ids[0].upper());assert [c['id'] for c in out['chats']]==[a['id']]
 assert [r['id'] for r in out['runs']]==[run['id']]
 assert out['runs'][0]['state']=='awaiting_approval' and not out['runs'][0]['coding']
 store.archive_conversation(a['id']);assert not activity(store,ws,ids[0])['chats']
 store.restore_conversation(a['id']);assert activity(store,ws,ids[0])['chats']
 store.close();reopened=Store(ws.root)
 assert activity(reopened,ws,ids[0])['runs'][0]['id']==run['id']
 # Fixture closes its original handle only; double close is supported by sqlite.
 reopened.close()

@pytest.mark.parametrize('path',['../two/notes.txt','.env','large.txt','missing.txt'])
def test_project_attachment_boundaries(setup,path):
 _,store,ws,chat,_,ids=setup;c=chat.create(workspace_id=ids[0])
 with pytest.raises(StoreError):chat.attach_workspace(c['id'],path)
 assert not chat.attachments(c['id'])

def test_wrong_project_invalid_ids_and_archived_chat(setup):
 _,store,ws,chat,_,ids=setup
 before=len(store.all('conversation'))
 with pytest.raises(StoreError):chat.create(workspace_id=uid())
 assert len(store.all('conversation'))==before
 ordinary=chat.create()
 with pytest.raises(StoreError):chat.attach_workspace(ordinary['id'],'notes.txt')
 c=chat.create(workspace_id=ids[0]);store.archive_conversation(c['id'])
 with pytest.raises(StoreError):chat.attach_workspace(c['id'],'notes.txt')
 with pytest.raises(StoreError):activity(store,ws,ids[0],True)

def test_failed_attachment_transaction_cleans_new_file(setup):
 _,store,ws,chat,_,ids=setup;c=chat.create(workspace_id=ids[0])
 with patch.object(store,'_event',side_effect=StoreError('failure')):
  with pytest.raises(StoreError):chat.attach_workspace(c['id'],'notes.txt')
 assert not chat.attachments(c['id'])
 assert not list((store.root/'attachments').glob('*/content.txt'))

def test_hub_pagination(setup):
 _,store,ws,chat,_,ids=setup
 for _ in range(53):chat.create(workspace_id=ids[0])
 page=activity(store,ws,ids[0]);second=activity(store,ws,ids[0],50)
 assert len(page['chats'])==50 and page['has_more'] and len(second['chats'])==3 and not second['has_more']
 assert not {c['id'] for c in page['chats']} & {c['id'] for c in second['chats']}
