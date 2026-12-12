"""Bounded static HTML/plain-text extraction; pure data, no I/O."""
from html.parser import HTMLParser
import re
import unicodedata
from .store import StoreError

MAX_TEXT = 64 * 1024

class TextOnlyHTML(HTMLParser):
    ignored = {'script', 'style', 'noscript', 'template', 'svg', 'canvas', 'iframe', 'object', 'embed', 'form', 'nav', 'footer', 'header', 'aside'}
    blocks = {'p', 'div', 'article', 'section', 'main', 'li', 'h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'pre', 'tr', 'br', 'hr'}
    void = {'br', 'hr', 'img', 'input', 'meta', 'link', 'source', 'area', 'base', 'wbr', 'embed', 'param', 'track', 'col'}
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack = []; self.parts = []; self.title = []; self.events = 0
    def tick(self):
        self.events += 1
        if self.events > 20000: raise StoreError('Webseite zu komplex für die begrenzte Textextraktion.')
    def handle_starttag(self, tag, attrs):
        self.tick()
        if len(self.stack) >= 128: raise StoreError('Webseite zu tief verschachtelt.')
        if tag in self.blocks: self.parts.append('\n\n')
        if tag not in self.void: self.stack.append(tag)
    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)
        if tag not in self.void: self.handle_endtag(tag)
    def handle_endtag(self, tag):
        self.tick()
        if tag in self.stack:
            index = len(self.stack) - 1 - self.stack[::-1].index(tag)
            del self.stack[index:]
        if tag in self.blocks: self.parts.append('\n\n')
    def handle_data(self, data):
        self.tick()
        if any(tag in self.ignored for tag in self.stack): return
        if 'title' in self.stack: self.title.append(data)
        elif 'head' not in self.stack: self.parts.append(data)


def extract(body, content_type):
    parts = content_type.split(';'); media = parts[0].strip().lower(); encoding = 'utf-8'
    if media not in {'text/html', 'text/plain'}: raise StoreError('Zunächst nur frei lesbares HTML und Klartext. Keine Downloads, PDF-Abrufe oder dynamischen Browserseiten.')
    for parameter in parts[1:]:
        name, separator, value = parameter.strip().partition('=')
        if name.lower() == 'charset' and separator: encoding = value.strip('"\'').lower()
    if encoding not in {'utf-8', 'utf8', 'us-ascii', 'ascii', 'iso-8859-1', 'windows-1252'}:
        raise StoreError('Zeichencodierung der Webquelle wird nicht unterstützt.')
    try: text = body.decode(encoding)
    except UnicodeError: raise StoreError('Webtext ist mit der angegebenen Zeichencodierung nicht lesbar.') from None
    title = ''
    if media == 'text/html':
        parser = TextOnlyHTML()
        try: parser.feed(text); parser.close()
        except (AssertionError, RecursionError): raise StoreError('Webmarkup konnte nicht sicher als statischer Text gelesen werden.') from None
        text = ''.join(parser.parts); title = ' '.join(''.join(parser.title).split())
    def clean(value):
        return ''.join(c for c in value if c in '\n\t' or not unicodedata.category(c).startswith('C'))
    text = clean(text).replace('\r\n', '\n')
    text = re.sub(r'\n[ \t]*\n(?:[ \t]*\n)+', '\n\n', text).strip() if media == 'text/html' else text.strip()
    raw = text.encode('utf-8'); truncated = len(raw) > MAX_TEXT
    text = raw[:MAX_TEXT].decode('utf-8', errors='ignore').strip()
    if not text: raise StoreError('Keine lesbaren Webtexte gefunden. JavaScript, Anmeldungen und Bilder werden nicht ausgeführt.')
    return dict(text=text, title=clean(title).encode()[:160].decode('utf-8', errors='ignore'), truncated=truncated, media_type=media)
