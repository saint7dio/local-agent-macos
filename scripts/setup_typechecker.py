"""Install pinned archives locally, without npm, lifecycle scripts or global writes."""
import base64
import hashlib
import io
import json
import os
from pathlib import Path,PurePosixPath
import shutil
import tarfile
import tempfile
import urllib.parse
import urllib.request

ROOT=Path(__file__).resolve().parents[1]
TARGET=ROOT/'runtime/typescript-checker-v1'
LOCK=ROOT/'config/typescript-checker.lock.json'


class FixedRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self,request,fp,code,msg,headers,url):
        if urllib.parse.urlsplit(url).scheme!='https' or urllib.parse.urlsplit(url).netloc!='registry.npmjs.org':raise ValueError('Registry-Weiterleitung verweigert.')
        return super().redirect_request(request,fp,code,msg,headers,url)


def manifest(root,packages):
    files={}
    for path in sorted(root.rglob('*')):
        if path.is_symlink():raise ValueError('Symlinks sind nicht erlaubt.')
        if path.is_file():files[path.relative_to(root).as_posix()]=hashlib.sha256(path.read_bytes()).hexdigest()
    return dict(version=1,packages=[{k:p[k] for k in ('name','version','license','integrity')} for p in packages],files=files)


def setup():
    lock=json.loads(LOCK.read_text());expected=lock.get('manifest_sha256')
    if TARGET.exists() or TARGET.is_symlink():
        from local_agent.typechecker import TypeChecker
        TypeChecker(ROOT).verify()
        print('Lokaler TypeScript-Checker bereits vollständig geprüft.');return
    TARGET.parent.mkdir(parents=True,exist_ok=True)
    stage=Path(tempfile.mkdtemp(prefix='.typescript-checker-',dir=TARGET.parent));total=0;entries=0
    opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),FixedRedirect())
    try:
        for package in lock['packages']:
            with opener.open(package['url'],timeout=20) as response:raw=response.read(16*1024*1024+1)
            if len(raw)>16*1024*1024:raise ValueError('Paketarchiv zu groß.')
            digest='sha512-'+base64.b64encode(hashlib.sha512(raw).digest()).decode()
            if digest!=package['integrity']:raise ValueError('Paketprüfsumme stimmt nicht: '+package['name'])
            destination=stage/package['destination'];destination.mkdir(parents=True)
            seen=set()
            with tarfile.open(fileobj=io.BytesIO(raw),mode='r:gz') as archive:
                for item in archive:
                    entries+=1
                    if entries>1000:raise ValueError('Zu viele Paketdateien.')
                    parts=PurePosixPath(item.name).parts
                    if not parts or parts[0] not in {'package','node'} or any(p in {'.','..'} or '\\' in p or ':' in p for p in parts):raise ValueError('Unsicherer Paketpfad.')
                    if item.isdir():continue
                    if not item.isfile() or len(parts)<2 or item.size>16*1024*1024:raise ValueError('Nur begrenzte reguläre Paketdateien erlaubt.')
                    relative=PurePosixPath(*parts[1:]).as_posix()
                    if relative in seen:raise ValueError('Doppelter Paketpfad.')
                    seen.add(relative);total+=item.size
                    if total>64*1024*1024:raise ValueError('Entpackter Checker zu groß.')
                    path=destination/relative;path.parent.mkdir(parents=True,exist_ok=True)
                    with archive.extractfile(item) as source, path.open('xb') as out:shutil.copyfileobj(source,out)
            info=json.loads((destination/'package.json').read_text())
            if (info['name'],info['version'],info['license'])!=(package['name'],package['version'],package['license']):raise ValueError('Paketidentität passt nicht zum Lock.')
        data=json.dumps(manifest(stage,lock['packages']),sort_keys=True,separators=(',',':')).encode()
        fingerprint=hashlib.sha256(data).hexdigest()
        if expected and fingerprint!=expected:raise ValueError('Entpackte Dateihashes stimmen nicht mit dem Lock überein.')
        (stage/'manifest.json').write_bytes(data)
        os.rename(stage,TARGET)
        print('Lokaler Checker bereit: TypeScript 6.0.3, Node-Typen 24.10.1, undici-types 7.16.0.')
        print('Dateimanifest SHA256:',fingerprint)
        print('Keine Installationsskripte, globalen Pakete oder Projektbefehle ausgeführt.')
    finally:
        if stage.exists():shutil.rmtree(stage)


if __name__=='__main__':setup()
