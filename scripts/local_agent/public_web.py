"""Bounded user-initiated public HTTP(S) text reads. Never a browser/tool bridge.

All DNS answers must be public. Connect to the checked numeric address, keeping
the original hostname for TLS verification and Host. No proxy, cookies, auth,
JavaScript, subresources or automatic cross-host redirects are supported.
"""
import asyncio
import hashlib
import ipaddress
import re
import socket
import ssl
import unicodedata
from urllib.parse import quote, urljoin, urlsplit, urlunsplit
from .local_provider import Body
from .store import StoreError

MAX_BODY = 512 * 1024
from .web_text import extract, MAX_TEXT
MAX_BODY_WIRE = MAX_BODY + 64 * 1024
TIMEOUT = 20
REDIRECTS = {301, 302, 303, 307, 308}
DENIED_V4 = tuple(ipaddress.ip_network(v) for v in (
    '0.0.0.0/8', '10.0.0.0/8', '100.64.0.0/10', '127.0.0.0/8',
    '169.254.0.0/16', '172.16.0.0/12', '192.0.0.0/24', '192.0.2.0/24',
    '192.88.99.0/24', '192.168.0.0/16', '198.18.0.0/15',
    '198.51.100.0/24', '203.0.113.0/24', '224.0.0.0/4', '240.0.0.0/4'))
DENIED_V6 = tuple(ipaddress.ip_network(v) for v in (
    '2001::/23',
    '2001:db8::/32', '2002::/16', '3fff::/20'))


def public_address(value):
    try:
        if not isinstance(value, str) or '%' in value: return False
        address = ipaddress.ip_address(value)
        if not address.is_global or address.is_multicast or address.is_reserved: return False
        if address.version == 4: return not any(address in net for net in DENIED_V4)
        return address in ipaddress.ip_network('2000::/3') and not any(address in net for net in DENIED_V6)
    except ValueError:
        return False


def target(value):
    try:
        if (not isinstance(value, str) or not 1 <= len(value.encode('utf-8')) <= 2048 or
            any(c.isspace() or unicodedata.category(c).startswith('C') for c in value) or '\\' in value):
            raise ValueError()
        parts = urlsplit(value)
        if parts.scheme not in {'http', 'https'} or not parts.netloc or parts.username is not None or parts.password is not None:
            raise ValueError()
        # Queries/fragments often contain signed links, tokens or account state.
        # This first reader deliberately supports public path-only URLs.
        if parts.query or parts.fragment or '?' in value or '#' in value: raise ValueError()
        host = parts.hostname
        if not host or '%' in host or host.endswith('.'): raise ValueError()
        host = host.encode('idna').decode('ascii').lower()
        port = 443 if parts.scheme == 'https' else 80
        if parts.port not in {None, port}: raise ValueError()
        try:
            address = ipaddress.ip_address(host)
        except ValueError:
            labels = host.split('.')
            if (len(host) > 253 or len(labels) < 2 or
                any(not re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label) for label in labels) or
                labels[-1].isdigit() or labels[-1] in {'localhost', 'local', 'internal', 'lan', 'home', 'test', 'invalid', 'example', 'onion'} or
                host.endswith('.home.arpa')): raise ValueError()
        else:
            if not public_address(host): raise ValueError()
            host = address.compressed
        path = quote(parts.path or '/', safe="/%:@!$&'()*+,;=-._~")
        if re.search(r'%(?![0-9a-fA-F]{2})', path): raise ValueError()
        authority = '[' + host + ']' if ':' in host else host
        url = urlunsplit((parts.scheme, authority, path, '', ''))
        if len(url.encode()) > 2048: raise ValueError()
        return dict(url=url, host=host, port=port, path=path, scheme=parts.scheme, authority=authority)
    except (ValueError, UnicodeError):
        raise StoreError('Nur öffentliche HTTP-/HTTPS-URLs ohne Anmeldung, Suchparameter, Anker oder Sonderports verwenden. Lokale und geschützte Ziele sind gesperrt.') from None


async def resolve(host, port):
    try:
        rows = await asyncio.wait_for(asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM), 3)
    except (OSError, asyncio.TimeoutError):
        raise StoreError('Öffentliches Webziel konnte nicht rechtzeitig aufgelöst werden.') from None
    if not rows or len(rows) > 64: raise StoreError('Ungewöhnliche oder leere Webziel-Auflösung; kein Abruf.')
    addresses = []
    for family, _, _, _, sockaddr in rows:
        if family not in {socket.AF_INET, socket.AF_INET6} or not public_address(sockaddr[0]):
            raise StoreError('Webziel verweist auf eine private, lokale oder geschützte Adresse. Kein Abruf.')
        item = (family, str(ipaddress.ip_address(sockaddr[0])))
        if item not in addresses: addresses.append(item)
    return sorted(addresses, key=lambda item: item[0] != socket.AF_INET)


class BoundedBodyReader:
    """Bound chunk extensions/framing as well as decoded payload bytes."""
    def __init__(self, reader):
        self.reader = reader; self.total = 0
    def checked(self, data):
        self.total += len(data)
        if self.total > MAX_BODY_WIRE: raise StoreError('Webübertragung überschreitet die Grenze für Inhalt und HTTP-Zusatzdaten.')
        return data
    async def read(self, count): return self.checked(await self.reader.read(count))
    async def readexactly(self, count): return self.checked(await self.reader.readexactly(count))
    async def readline(self): return self.checked(await self.reader.readline())


async def request(destination):
    addresses = await resolve(destination['host'], destination['port'])
    writer = None
    try:
        for family, address in addresses[:3]:
            options = dict(family=family, flags=socket.AI_NUMERICHOST, limit=16384)
            if destination['scheme'] == 'https':
                options.update(ssl=ssl.create_default_context(), server_hostname=destination['host'])
            try:
                reader, writer = await asyncio.wait_for(asyncio.open_connection(address, destination['port'], **options), 4)
                break
            except (OSError, asyncio.TimeoutError):
                continue
        if writer is None: raise StoreError('Öffentliche Webverbindung fehlgeschlagen. Kein Browser- oder Proxy-Ersatzweg.')
        peer = writer.get_extra_info('peername')
        if not peer or ipaddress.ip_address(peer[0]) != ipaddress.ip_address(address) or peer[1] != destination['port']:
            raise StoreError('Webverbindung entspricht nicht dem geprüften Ziel. Kein Abruf.')
        header = ('GET ' + destination['path'] + ' HTTP/1.1\r\nHost: ' + destination['authority'] +
                  '\r\nUser-Agent: LocalAgent-PublicReader/1\r\nAccept: text/html, text/plain\r\n'
                  'Accept-Encoding: identity\r\nConnection: close\r\n\r\n').encode('ascii')
        writer.write(header); await writer.drain()
        raw = await reader.readuntil(b'\r\n\r\n')
        lines = raw[:-4].split(b'\r\n')
        status_line = lines[0].split(b' ', 2)
        if (len(raw) > 16384 or len(lines) > 128 or len(status_line) < 2 or
            status_line[0] not in {b'HTTP/1.0', b'HTTP/1.1'} or not re.fullmatch(rb'[0-9]{3}', status_line[1])):
            raise StoreError('Ungültige öffentliche HTTP-Antwort.')
        status = int(status_line[1]); headers = {}
        important = {'content-type', 'content-length', 'transfer-encoding', 'content-encoding', 'location'}
        for line in lines[1:]:
            name, value = line.split(b':', 1)
            if not re.fullmatch(rb"[!#$%&'*+.^_`|~0-9A-Za-z-]+", name): raise ValueError()
            name = name.decode('ascii').lower()
            if name not in important: continue  # Includes cookies and auth headers.
            if name in headers: raise StoreError('Mehrdeutige öffentliche HTTP-Kopfzeilen.')
            headers[name] = value.decode('ascii').strip()
        if status in REDIRECTS: return status, headers, b''
        if status != 200: raise StoreError('Die öffentliche Seite lieferte keinen frei lesbaren Text (HTTP ' + str(status) + '). Keine Anmeldung oder Schutzumgehung.')
        if headers.get('content-type', '').split(';')[0].strip().lower() not in {'text/html', 'text/plain'}:
            raise StoreError('Nur öffentliche HTML-/Klartextseiten werden gelesen. Keine Downloads oder anderen Medien.')
        if headers.get('content-encoding', 'identity').lower() != 'identity':
            raise StoreError('Komprimierte Webantwort wird in diesem begrenzten Leser nicht verarbeitet.')
        if 'content-length' in headers and (not headers['content-length'].isascii() or not headers['content-length'].isdecimal() or int(headers['content-length']) > MAX_BODY):
            raise StoreError('Webantwort überschreitet das Limit von 512 KiB.')
        body = Body(BoundedBodyReader(reader), headers); result = bytearray()
        while True:
            block = await body.read()
            if not block: break
            result.extend(block)
            if len(result) > MAX_BODY: raise StoreError('Webantwort überschreitet das Limit von 512 KiB.')
        return status, headers, bytes(result)
    finally:
        if writer:
            writer.close()
            try: await asyncio.wait_for(writer.wait_closed(), 1)
            except (OSError, asyncio.TimeoutError): pass


async def download(url):
    original = target(url)
    async def operation():
        current = original; chain = []; seen = set()
        for hop in range(4):
            if current['url'] in seen: raise StoreError('Weiterleitungsschleife; kein weiterer Abruf.')
            seen.add(current['url'])
            status, headers, body = await request(current)
            if status not in REDIRECTS:
                from .web_parse import parse_body
                value = await parse_body(body, headers.get('content-type', ''))
                return dict(value, requested_url=original['url'], url=current['url'], redirects=chain,
                            response_bytes=len(body), response_sha256=hashlib.sha256(body).hexdigest())
            if hop == 3: raise StoreError('Zu viele Weiterleitungen; Ziel direkt prüfen und freigeben.')
            location = headers.get('location')
            if not location: raise StoreError('Weiterleitung ohne gültiges Ziel.')
            next_target = target(urljoin(current['url'], location))
            if next_target['host'] != original['host'] or (current['scheme'] == 'https' and next_target['scheme'] != 'https'):
                raise StoreError('Weiterleitung zu einem anderen Host oder unverschlüsseltem Ziel gesperrt. Die gewünschte Ziel-URL separat prüfen und freigeben.')
            chain.append(dict(url=current['url'], status=status)); current = next_target
    try: return await asyncio.wait_for(operation(), TIMEOUT)
    except asyncio.CancelledError: raise
    except StoreError: raise
    except (OSError, ValueError, UnicodeError, IndexError, asyncio.TimeoutError, asyncio.IncompleteReadError):
        raise StoreError('Öffentliche Webquelle konnte nicht sicher innerhalb der Grenzen gelesen werden. Keine Teilantwort als erfolgreiche Quelle gespeichert.') from None
