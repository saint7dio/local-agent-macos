"""Versioned, explicit local inference profiles; never installs or unloads models."""
import asyncio
import http.client
import json
from .store import StoreError, identifier, uid, now, serialize

DEFAULT_MODEL='qwen2.5-coder:7b-instruct-q4_K_M'
LARGE_MODEL='qwen2.5-coder:14b-instruct-q4_K_M'
PROFILES={
 DEFAULT_MODEL:dict(id=DEFAULT_MODEL,title='Qwen2.5-Coder 7B',profile_version=1,capabilities=['chat','analysis','coding'],warning='Empfohlener Standard. Kleiner Kontext; wichtige Ergebnisse prüfen.'),
 LARGE_MODEL:dict(id=LARGE_MODEL,title='Qwen2.5-Coder 14B',profile_version=1,capabilities=['chat','analysis'],warning='Hoher Speicherbedarf: beim bisherigen Test etwa 9 GB Modellbelegung und zusätzlicher Swap. Langsamer; zunächst nur Chat und Analyse. Keine 10-GB-Gesamtgarantie.'),
}

def validate_model(value,capability='chat',store=None,allow_archived=False):
 if isinstance(value,str) and value.startswith('local-profile:') and store is not None:
  profile=Profiles(store).get(value)
  if capability not in {'chat','analysis'} or (profile['is_archived'] and not allow_archived):raise StoreError('Dieses lokale Profil ist archiviert oder nicht für Coding freigegeben.')
  return value
 if not isinstance(value,str) or value not in PROFILES or capability not in PROFILES[value]['capabilities']:
  raise StoreError('Modell für diesen Ablauf nicht freigegeben. Für Python-Coding bleibt 7B erforderlich.')
 return value

def _installed():
 conn=http.client.HTTPConnection('127.0.0.1',11436,timeout=3)
 try:
  conn.request('GET','/api/tags');response=conn.getresponse();raw=response.read(1048577)
  if response.status!=200 or len(raw)>1048576:raise ValueError()
  value=json.loads(raw);rows=value['models']
  if not isinstance(rows,list) or len(rows)>1000:raise ValueError()
  return {r['name'] for r in rows if isinstance(r,dict) and isinstance(r.get('name'),str) and len(r['name'])<=200}
 except (OSError,ValueError,KeyError,http.client.HTTPException):
  raise StoreError('Modellliste nicht erreichbar. Dienste starten und erneut aktualisieren.') from None
 finally:conn.close()

def _lmstudio_models():
 conn=http.client.HTTPConnection('127.0.0.1',1234,timeout=2)
 try:
  conn.request('GET','/v1/models',headers={'Connection':'close'})
  response=conn.getresponse();raw=response.read(1048577)
  if response.status!=200 or len(raw)>1048576:raise ValueError()
  rows=json.loads(raw)['data']
  if not isinstance(rows,list) or len(rows)>1000:raise ValueError()
  return {r['id'] for r in rows if isinstance(r,dict) and valid_name(r.get('id'))}
 except (OSError,ValueError,KeyError,TypeError,http.client.HTTPException):
  raise StoreError('LM Studio nicht erreichbar. Server auf 127.0.0.1:1234 starten; keine Anmeldung wird übernommen.') from None
 finally:conn.close()

def valid_name(value):
 try:return isinstance(value,str) and 1<=len(value.encode())<=200 and value==value.strip() and not any(ord(c)<32 or ord(c)==127 for c in value)
 except UnicodeError:return False

class Profiles:
 """Immutable local profile records. Archiving affects new selections only."""
 def __init__(self,store):self.store=store
 def get(self,model):
  if not isinstance(model,str) or not model.startswith('local-profile:'):raise StoreError('Ungültige lokale Profil-ID.')
  value=self.store.get('model_profile',identifier(model[14:]))
  if value.get('scope')!='local_text' or value.get('profile_version')!=1 or value.get('provider')!='lmstudio' or not valid_name(value.get('model_name')) or not valid_name(value.get('title')):
   raise StoreError('Lokales Modellprofil nicht unterstützt.')
  return value
 def register(self,provider,model_name,title,confirmed):
  if provider!='lmstudio' or not valid_name(model_name) or not valid_name(title) or confirmed is not True:
   raise StoreError('Nur ausdrücklich bestätigte lokale LM-Studio-Textprofile sind hier möglich.')
  with self.store.transaction():
   rows=self.store.db.execute("SELECT id FROM entities WHERE kind='model_profile' AND json_extract(data,'$.scope')='local_text' ORDER BY rowid").fetchall()
   for row in rows:
    old=self.get('local-profile:'+row['id'])
    if old['provider']==provider and old['model_name']==model_name:
     if old['is_archived']:raise StoreError('Dieses Profil existiert bereits im Archiv. Zuerst wiederherstellen.')
     return self.public(old)
   if len(rows)>=20:raise StoreError('Bis zu 20 unveränderliche lokale Profile einschließlich Archiv.')
   value=dict(id=uid(),scope='local_text',profile_version=1,provider=provider,model_name=model_name,title=title,created_at=now())
   self.store.db.execute('INSERT INTO entities(id,kind,data) VALUES(?,?,?)',(value['id'],'model_profile',serialize(value)))
   self.store._event('model_profile.created',dict(id=value['id']))
  return self.public(self.get('local-profile:'+value['id']))
 def archive(self,model,restore=False):
  with self.store.transaction():
   value=self.get(model);target=not restore
   if value['is_archived']!=target:
    self.store.db.execute("UPDATE entities SET is_archived=?,archived_at=? WHERE kind='model_profile' AND id=?",(int(target),now() if target else None,value['id']))
    self.store._event('model_profile.restored' if restore else 'model_profile.archived',dict(id=value['id']))
  return self.public(self.get(model))
 def public(self,value):
  return dict(id='local-profile:'+value['id'],title=value['title'],provider='LM Studio · lokal',model_name=value['model_name'],
              is_archived=value['is_archived'],installed=False,experimental=True,capabilities=['chat','analysis'],profile_version=1,
              warning='Experimentelles Textprofil: Qualität, Kontext und Speicher noch nicht gemessen. Keine Coding-Werkzeuge. LM Studio kann Modelle selbst laden; gesamte Speicherbelegung dort prüfen.',
              context_tokens=4096,input_bytes=2400,output_tokens=1024)
 def list(self):
  rows=self.store.db.execute("SELECT id FROM entities WHERE kind='model_profile' AND json_extract(data,'$.scope')='local_text' ORDER BY rowid DESC LIMIT 20").fetchall()
  return [self.public(self.get('local-profile:'+r['id'])) for r in rows]

def model_snapshot(store,model,capability='chat',allow_archived=False):
 validate_model(model,capability,store,allow_archived)
 if model in PROFILES:return None  # Legacy built-ins remain byte/hash compatible.
 value=Profiles(store).get(model)
 return dict(id=model,provider=value['provider'],model_name=value['model_name'],title=value['title'],profile_version=1)

def check_snapshot(store,model,snapshot,capability='chat'):
 expected=model_snapshot(store,model,capability,allow_archived=True)
 if expected!=snapshot:raise StoreError('Modellprofil stimmt nicht mit dem gespeicherten Plan beziehungsweise Chat überein.')
 return model

async def infer(engine,messages,delta,model,snapshot=None):
 # Keep deterministic test injection and the existing validated Ollama adapter.
 from .chat import ollama
 check_snapshot(engine.store,model,snapshot)
 if engine.inference is not ollama or snapshot is None:
  return await engine.inference(messages,delta,**({'model':model} if engine.inference is ollama or model!=DEFAULT_MODEL else {}))
 from .local_provider import lmstudio
 return await lmstudio(messages,delta,model_name=snapshot['model_name'])

async def catalog(store=None):
 results=await asyncio.gather(asyncio.to_thread(_installed),asyncio.to_thread(_lmstudio_models),return_exceptions=True)
 installed=results[0] if isinstance(results[0],set) else set()
 studio=results[1] if isinstance(results[1],set) else set()
 custom=Profiles(store).list() if store is not None else []
 items=[dict(p,installed=p['id'] in installed,is_archived=False,experimental=False,context_tokens=4096,input_bytes=2400,output_tokens=1024,provider='Ollama · lokal') for p in PROFILES.values()]
 items.extend(dict(p,installed=p['model_name'] in studio) for p in custom)
 return dict(items=items,other_installed=sorted(installed-PROFILES.keys())[:100],lmstudio_models=sorted(studio)[:100],
             providers=[dict(id='ollama',title='Ollama',endpoint='127.0.0.1:11436',available=isinstance(results[0],set)),
                        dict(id='lmstudio',title='LM Studio',endpoint='127.0.0.1:1234',available=isinstance(results[1],set))])
