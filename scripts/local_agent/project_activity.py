"""Project-scoped navigation metadata; never grants model file access."""
from .store import StoreError,identifier

def activity(store,workspaces,workspace_id,offset=0):
 workspace_id=identifier(workspace_id)
 if type(offset) is not int or offset<0:raise StoreError('Ungültige Projektseite.')
 workspaces._data(workspace_id)
 chats=store.db.execute("SELECT e.* FROM entities e WHERE e.kind='conversation' AND e.is_archived=0 AND json_extract(e.data,'$.mode')='chat' AND json_extract(e.data,'$.workspace_id')=? ORDER BY e.rowid DESC LIMIT 51 OFFSET ?",(workspace_id,offset)).fetchall()
 runs=store.db.execute("SELECT r.* FROM entities r JOIN entities p ON p.id=json_extract(r.data,'$.plan_id') AND p.kind='plan' JOIN entities c ON c.id=r.conversation_id AND c.kind='conversation' WHERE r.kind='run' AND r.is_archived=0 AND c.is_archived=0 AND json_extract(p.data,'$.workspace_id')=? ORDER BY r.rowid DESC LIMIT 51 OFFSET ?",(workspace_id,offset)).fetchall()
 def summary(row):
  value=store._value(row)
  return dict(id=value['id'],title=value.get('title','Ohne Titel'),state=value.get('state','chat'),model=value.get('model'),model_title=value.get('model_title'),coding=bool(value.get('plan_id') and store.get('plan',value['plan_id']).get('coding')))
 return dict(workspace_id=workspace_id,chats=[summary(r) for r in chats[:50]],runs=[summary(r) for r in runs[:50]],has_more=len(chats)>50 or len(runs)>50)
