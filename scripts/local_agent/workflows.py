"""Reusable task text, not reusable authority. Never starts runs or executes tools."""
from .store import StoreError,identifier,uid,now,serialize

BUILTINS={
 '82bfb3a1-1b64-4651-8ea6-f19dfaf93c01':dict(name='Projekt erklären',title='Projekt verstehen',coding=False,context='project',steps=['Erkläre die ausdrücklich ausgewählten Projektdateien und ihr Zusammenspiel. Benenne fehlenden Kontext.','Fasse die wichtigsten Funktionen und sinnvolle nächste Schritte zusammen.']),
 '82bfb3a1-1b64-4651-8ea6-f19dfaf93c02':dict(name='Fehler reparieren',title='Python-Fehler reparieren',coding=True,context='project',steps=['Behebe den durch die vorhandenen Tests beschriebenen Fehler in den ausgewählten Modulen. Tests unverändert lassen.']),
 '82bfb3a1-1b64-4651-8ea6-f19dfaf93c03':dict(name='Dokument auswerten',title='Dokument verstehen',coding=False,context='documents',steps=['Fasse die ausgewählten Dokumentauszüge mit Quellenmarkierungen zusammen. Weise auf fehlende oder unlesbare Angaben hin.','Nenne offene Fragen und konkrete nächste Schritte anhand der verfügbaren Quellen.']),
}
REF_FIELDS={'id','revision','name','context','modified'}


def validate(name,title,steps,coding,context):
 for value in (name,title):
  if not isinstance(value,str) or not value.strip() or len(value.encode())>160 or any(ord(c)<32 for c in value):raise StoreError('Rezeptname und Titel benötigen je 1–160 UTF-8-Bytes ohne Steuerzeichen.')
 if type(coding) is not bool or not isinstance(context,str) or context not in {'none','project','documents'} or (coding and context!='project'):
  raise StoreError('Coding-Rezepte benötigen Projektkontext; Analysekontext: frei, Projekt oder Dokumente.')
 if not isinstance(steps,list) or not 1<=len(steps)<=(1 if coding else 8) or any(not isinstance(s,str) or not s.strip() or len(s.encode())>1200 or any(ord(c)<32 for c in s) for s in steps):
  raise StoreError('Ein kurzer Schritt pro Zeile; Analyse bis acht Schritte, Coding genau einen; je höchstens 1.200 UTF-8-Bytes.')
 return dict(name=name.strip(),title=title.strip(),steps=[s.strip() for s in steps],coding=coding,context=context)


def validate_reference(ref,plan):
 if not isinstance(ref,dict) or set(ref)!=REF_FIELDS or type(ref.get('revision')) is not int or ref['revision']<1 or type(ref.get('modified')) is not bool or not isinstance(ref.get('name'),str) or len(ref['name'].encode())>160:
  raise StoreError('Ungültiger Rezeptbezug im Plan.')
 identifier(ref['id'])
 context=ref['context']
 if not isinstance(context,str) or context not in {'none','project','documents'}:raise StoreError('Ungültiger Rezeptkontext.')
 if context=='project' and (not plan.get('workspace_id') or not plan['paths']):raise StoreError('Dieses Rezept benötigt eine Projektkopie und ausdrücklich ausgewählte Dateien beziehungsweise Tests.')
 if context=='documents' and not plan.get('document_ids'):raise StoreError('Dieses Rezept benötigt ausdrücklich ausgewählte Bibliotheksdokumente.')


class Workflows:
 def __init__(self,store):self.store=store
 def get(self,workflow_id):
  workflow_id=identifier(workflow_id)
  if workflow_id in BUILTINS:return dict(BUILTINS[workflow_id],id=workflow_id,scope='task_recipe',version=1,revision=1,builtin=True,is_archived=False)
  value=self.store.get('workflow',workflow_id)
  if value.get('scope')!='task_recipe' or value.get('version')!=1:raise StoreError('Kein unterstütztes Aufgabenrezept.')
  validate(**{k:value[k] for k in ('name','title','steps','coding','context')})
  return dict(value,builtin=False)
 def list(self):
  rows=self.store.db.execute("SELECT id FROM entities WHERE kind='workflow' AND json_extract(data,'$.scope')='task_recipe' ORDER BY rowid DESC LIMIT 51").fetchall()
  return dict(items=[self.get(key) for key in BUILTINS]+[self.get(r['id']) for r in rows[:50]],limit=50)
 def save(self,name,title,steps,coding,context,workflow_id=None,expected_revision=None):
  fields=validate(name,title,steps,coding,context)
  if workflow_id is None and expected_revision is not None:raise StoreError('Eine Revision benötigt ein bestehendes eigenes Rezept.')
  with self.store.transaction():
   if workflow_id is not None:
    old=self.get(workflow_id)
    if old['builtin']:raise StoreError('Mitgelieferte Rezepte bleiben unverändert. Als eigenes Rezept speichern.')
    if old['is_archived']:raise StoreError('Rezept zuerst wiederherstellen.')
    if type(expected_revision) is not int or expected_revision!=old['revision']:raise StoreError('Rezept inzwischen geändert. Neu laden, damit keine Änderung überschrieben wird.')
    if all(old[k]==v for k,v in fields.items()):return old
    value=dict(fields,id=old['id'],scope='task_recipe',version=1,revision=old['revision']+1,created_at=old['created_at'],updated_at=now())
    self.store.db.execute("UPDATE entities SET data=? WHERE kind='workflow' AND id=?",(serialize(value),value['id']))
   else:
    count=self.store.db.execute("SELECT count(*) FROM entities WHERE kind='workflow' AND json_extract(data,'$.scope')='task_recipe'").fetchone()[0]
    if count>=50:raise StoreError('Bis zu 50 eigene Rezepte einschließlich Archiv. Bestehendes Rezept bearbeiten.')
    value=dict(fields,id=uid(),scope='task_recipe',version=1,revision=1,created_at=now(),updated_at=now())
    self.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(value['id'],'workflow',serialize(value)))
   self.store._event('workflow.saved',dict(id=value['id'],revision=value['revision']))
  return self.get(value['id'])
 def archive(self,workflow_id,restore=False):
  with self.store.transaction():
   value=self.get(workflow_id)
   if value['builtin']:raise StoreError('Mitgelieferte Rezepte können nicht archiviert werden.')
   target=not restore
   if value['is_archived']!=target:
    self.store.db.execute("UPDATE entities SET is_archived=?,archived_at=? WHERE kind='workflow' AND id=?",(int(target),now() if target else None,value['id']))
    self.store._event('workflow.restored' if restore else 'workflow.archived',dict(id=value['id']))
  return self.get(value['id'])
 def require(self,workflow_id,revision):
  value=self.get(workflow_id)
  if value['is_archived'] or type(revision) is not int or value['revision']!=revision:raise StoreError('Rezept geändert oder archiviert. Aktuelles Rezept erneut laden.')
  return value
 def reference(self,workflow_id,revision,title,steps,coding,plan):
  value=self.require(workflow_id,revision)
  if value['coding']!=coding:raise StoreError('Aufgabenart stimmt nicht mit dem geladenen Rezept überein.')
  ref=dict(id=value['id'],revision=value['revision'],name=value['name'],context=value['context'],modified=value['title']!=title or value['steps']!=steps)
  validate_reference(ref,plan)
  return ref
