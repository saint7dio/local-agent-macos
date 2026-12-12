"""Descriptor-relative, hash-checked writes for explicitly selected text files."""
import hashlib
import os
import stat
import unicodedata
from .policy import open_directory,relative_path,protected
from .store import StoreError,uid


def sha(data):return hashlib.sha256(data).hexdigest()


def path_key(path):return unicodedata.normalize('NFC',path).casefold()


def parent(root,path):
    parts=relative_path(path)
    if protected(path,rules=True):raise StoreError('Geschützter Pfad ist nicht schreibbar.')
    fd=open_directory(root)
    try:
        for part in parts[:-1]:
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd);fd=child
        return fd,parts[-1]
    except BaseException:os.close(fd);raise


def current(fd,name,limit=16384):
    try:source=os.open(name,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK,dir_fd=fd)
    except FileNotFoundError:return None,None
    with os.fdopen(source,'rb') as stream:
        info=os.fstat(source)
        if not stat.S_ISREG(info.st_mode) or info.st_nlink!=1 or info.st_size>limit:
            raise StoreError('Keine unabhängige reguläre Codedatei innerhalb der Größenbegrenzung.')
        data=stream.read(limit+1)
        if len(data)>limit:raise StoreError('Codedatei zu groß.')
        after=os.fstat(source)
        if (info.st_size,info.st_mtime_ns,info.st_ctime_ns)!=(after.st_size,after.st_mtime_ns,after.st_ctime_ns):
            raise StoreError('Datei wurde während des Lesens verändert.')
        return data,info


def read(root,path):
    try:fd,name=parent(root,path)
    except OSError:raise StoreError('Dateiordner ist nicht sicher lesbar.') from None
    try:return current(fd,name)
    except OSError:raise StoreError('Dateipfad ist nicht sicher lesbar.') from None
    finally:os.close(fd)


def replace(root,path,data,expected):
    try:fd,name=parent(root,path)
    except OSError:raise StoreError('Dateiordner ist nicht sicher beschreibbar.') from None
    temporary='.local-agent-'+uid()+'.tmp'
    try:
        before,info=current(fd,name)
        if (sha(before) if before is not None else None)!=expected:
            raise StoreError('Datei wurde inzwischen verändert. Änderungen erneut prüfen.')
        mode=(info.st_mode & 0o777) if info else 0o600
        out=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,mode,dir_fd=fd)
        with os.fdopen(out,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        check,check_info=current(fd,name)
        if (sha(check) if check is not None else None)!=expected or (info is not None and check_info.st_ino!=info.st_ino):
            raise StoreError('Datei wurde während der Übernahme verändert.')
        os.rename(temporary,name,src_dir_fd=fd,dst_dir_fd=fd)
        os.fsync(fd)
    except OSError:raise StoreError('Datei konnte nicht sicher ersetzt werden.') from None
    finally:
        try:os.unlink(temporary,dir_fd=fd)
        except FileNotFoundError:pass
        os.close(fd)


def read_optional(root,path):
    """Missing ancestors mean absent; symlinks and other failures remain errors."""
    try:fd,name=parent(root,path)
    except FileNotFoundError:return None,None
    except OSError:raise StoreError('Dateiordner ist nicht sicher lesbar.') from None
    try:return current(fd,name)
    except OSError:raise StoreError('Dateipfad ist nicht sicher lesbar.') from None
    finally:os.close(fd)


def create(root,path,data):
    """Descriptor-relative directories and atomic no-clobber new-file creation."""
    parts=relative_path(path)
    if protected(path,rules=True):raise StoreError('Geschützter Zielpfad.')
    fd=open_directory(root);temporary='.local-agent-'+uid()+'.tmp'
    try:
        for part in parts[:-1]:
            try:os.mkdir(part,0o700,dir_fd=fd);os.fsync(fd)
            except FileExistsError:pass
            child=os.open(part,os.O_RDONLY|os.O_DIRECTORY|os.O_NOFOLLOW,dir_fd=fd)
            os.close(fd);fd=child
        out=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600,dir_fd=fd)
        with os.fdopen(out,'wb') as stream:stream.write(data);stream.flush();os.fsync(stream.fileno())
        os.link(temporary,parts[-1],src_dir_fd=fd,dst_dir_fd=fd,follow_symlinks=False)
        os.unlink(temporary,dir_fd=fd);os.fsync(fd)
    except OSError:raise StoreError('Neue Datei konnte nicht exklusiv angelegt werden. Ziel und Review erneut prüfen.') from None
    finally:
        try:os.unlink(temporary,dir_fd=fd)
        except FileNotFoundError:pass
        os.close(fd)


def remove_created(root,path,expected):
    try:fd,name=parent(root,path)
    except OSError:raise StoreError('Dateiordner ist nicht sicher erreichbar.') from None
    try:
        data,info=current(fd,name)
        if data is None or sha(data)!=expected:raise StoreError('Neue Kopiedatei inzwischen geändert. Nicht entfernt.')
        os.unlink(name,dir_fd=fd);os.fsync(fd)
    except OSError:raise StoreError('Neue Kopiedatei konnte nicht sicher entfernt werden.') from None
    finally:os.close(fd)
