"""Bounded, text-only LM Studio adapter. No redirects, credentials or tool bridge.

Only the literal IPv4 loopback endpoint is used; proxy environment variables and
model output cannot choose the destination. HTTP transfer chunks and SSE events
are independent of socket reads. Cancellation closes the owned connection.
"""
import asyncio
import json
from .protocol import reject_constant
from .store import StoreError

HOST = '127.0.0.1'
PORT = 1234
MAX_LINE = 65536
MAX_STREAM = 2 * 1024 * 1024


class Body:
    def __init__(self, reader, headers):
        self.reader = reader
        self.chunked = headers.get('transfer-encoding', '').lower() == 'chunked'
        if 'transfer-encoding' in headers and not self.chunked:
            raise StoreError('Nicht unterstützte lokale HTTP-Übertragung.')
        if self.chunked and 'content-length' in headers:
            raise StoreError('Mehrdeutige lokale HTTP-Übertragung.')
        length = headers.get('content-length')
        if length is not None and (not length.isascii() or not length.isdecimal()):
            raise StoreError('Ungültige lokale HTTP-Länge.')
        self.remaining = int(length) if length is not None else None
        if self.remaining is not None and self.remaining > MAX_STREAM:
            raise StoreError('Lokale Antwort überschreitet das Übertragungslimit.')
        self.chunk_remaining = 0
        self.total = 0
        self.finished = False

    async def read(self):
        if self.finished: return b''
        if self.chunked:
            if not self.chunk_remaining:
                line = await self.reader.readline()
                raw = line[:-2].split(b';', 1)[0]
                if not line.endswith(b'\r\n') or not 1 <= len(raw) <= 8 or any(c not in b'0123456789abcdefABCDEF' for c in raw):
                    raise StoreError('Ungültiger lokaler HTTP-Chunk.')
                self.chunk_remaining = int(raw, 16)
                if self.chunk_remaining > MAX_STREAM - self.total:
                    raise StoreError('Lokale Antwort überschreitet das Übertragungslimit.')
                if not self.chunk_remaining:
                    # Trailers carry no application data. Bound and discard them.
                    trailer_size = 0
                    while True:
                        trailer = await self.reader.readline()
                        trailer_size += len(trailer)
                        if trailer_size > 16384 or not trailer.endswith(b'\r\n'):
                            raise StoreError('Ungültiger lokaler HTTP-Abschluss.')
                        if trailer == b'\r\n': break
                    self.finished = True
                    return b''
            data = await self.reader.readexactly(min(4096, self.chunk_remaining))
            self.chunk_remaining -= len(data)
            if not self.chunk_remaining and await self.reader.readexactly(2) != b'\r\n':
                raise StoreError('Ungültige lokale HTTP-Chunkgrenze.')
        else:
            if self.remaining == 0:
                self.finished = True
                return b''
            data = await self.reader.read(min(4096, self.remaining) if self.remaining is not None else 4096)
            if not data:
                if self.remaining: raise StoreError('Unvollständige lokale HTTP-Antwort.')
                self.finished = True
                return b''
            if self.remaining is not None: self.remaining -= len(data)
        self.total += len(data)
        if self.total > MAX_STREAM: raise StoreError('Lokale Antwort überschreitet das Übertragungslimit.')
        return data


async def lmstudio(messages, on_delta, *, model_name):
    # This adapter accepts text messages only; it never sends tools or file paths.
    body = json.dumps(dict(model=model_name, messages=messages, stream=True,
                           max_tokens=1024, temperature=0.1), ensure_ascii=False, allow_nan=False).encode()
    if len(body) > 65536: raise StoreError('Lokale Anfrage zu groß.')
    writer = None
    try:
        reader, writer = await asyncio.wait_for(asyncio.open_connection(HOST, PORT, limit=MAX_LINE), 3)
        header = ('POST /v1/chat/completions HTTP/1.1\r\nHost: 127.0.0.1:1234\r\n'
                  'Content-Type: application/json\r\nAccept: text/event-stream\r\n'
                  'Connection: close\r\nContent-Length: ' + str(len(body)) + '\r\n\r\n').encode()
        writer.write(header + body)
        await asyncio.wait_for(writer.drain(), 5)
        response = await asyncio.wait_for(reader.readuntil(b'\r\n\r\n'), 10)
        lines = response[:-4].split(b'\r\n')
        if len(response) > 16384 or lines[0].split()[1] != b'200':
            raise StoreError('LM Studio nicht verfügbar. Lokalen Server und Modell prüfen; kein Ersatzmodell wird verwendet.')
        headers = {}
        for line in lines[1:]:
            name, value = line.decode('ascii').split(':', 1)
            name = name.lower()
            if name in headers: raise StoreError('Mehrdeutige lokale HTTP-Kopfzeilen.')
            headers[name] = value.strip()
        if headers.get('content-type', '').split(';')[0].lower() != 'text/event-stream':
            raise StoreError('LM Studio lieferte keinen Text-Event-Stream.')
        source = Body(reader, headers)
        pending = b''
        event = []
        event_size = 0
        finish = None
        while True:
            block = await asyncio.wait_for(source.read(), 120)
            if not block: raise StoreError('LM-Studio-Verbindung endete ohne bestätigten Abschluss.')
            pending += block
            while b'\n' in pending:
                raw, pending = pending.split(b'\n', 1)
                if len(raw) > MAX_LINE: raise StoreError('Lokales Stream-Ereignis zu groß.')
                line = raw.rstrip(b'\r').decode('utf-8')
                if line.startswith('data:'):
                    value = line[5:]
                    if value.startswith(' '): value = value[1:]
                    event.append(value)
                    event_size += len(raw)
                    if event_size > MAX_LINE: raise StoreError('Lokales Stream-Ereignis zu groß.')
                elif not line and event:
                    data = '\n'.join(event)
                    event = []; event_size = 0
                    if data == '[DONE]':
                        if finish not in {'stop', 'length'}:
                            raise StoreError('LM Studio hat keinen gültigen Textabschluss bestätigt.')
                        return dict(done_reason=finish)
                    value = json.loads(data, parse_constant=reject_constant)
                    if not isinstance(value, dict) or value.get('error'):
                        raise StoreError('LM Studio konnte die Textanfrage nicht beantworten.')
                    choices = value.get('choices', [])
                    if not isinstance(choices, list) or len(choices) > 1:
                        raise StoreError('Unerwartete lokale Antwortauswahl.')
                    for choice in choices:
                        if not isinstance(choice, dict) or choice.get('index', 0) != 0:
                            raise StoreError('Ungültige lokale Antwortauswahl.')
                        delta = choice.get('delta', {})
                        if not isinstance(delta, dict) or delta.get('tool_calls') or delta.get('function_call'):
                            raise StoreError('Dieses Modellprofil darf keine Werkzeuge aufrufen.')
                        text = delta.get('content')
                        if text is not None:
                            if not isinstance(text, str) or finish is not None:
                                raise StoreError('Ungültiger lokaler Text-Stream.')
                            if text: await on_delta(text)
                        reason = choice.get('finish_reason')
                        if reason is not None:
                            if reason not in {'stop', 'length'} or finish is not None:
                                raise StoreError('Dieses Modellprofil unterstützt nur Textantworten.')
                            finish = reason
            if len(pending) > MAX_LINE: raise StoreError('Lokale Stream-Zeile zu groß.')
    except (OSError, ValueError, IndexError, KeyError, asyncio.TimeoutError,
            asyncio.IncompleteReadError, asyncio.LimitOverrunError) as exc:
        if isinstance(exc, StoreError): raise
        raise StoreError('Lokale LM-Studio-Verbindung ungültig oder nicht erreichbar.') from None
    finally:
        if writer:
            writer.close()
            try: await asyncio.wait_for(writer.wait_closed(), 0.5)
            except (OSError, asyncio.TimeoutError): pass
