"""Bounded, data-only OOXML/text readers and basic document writers.

No archive extraction, macros, external fetches, formula evaluation or HTML.
Source labels refer to actual paragraphs, table rows, pages and cell ranges.
"""
import csv
import io
import json
import posixpath
import re
import zipfile
import xml.etree.ElementTree as ET
from xml.sax.saxutils import escape

MAX_TEXT=512*1024
MAX_SECTIONS=2000
MAX_PART=4*1024*1024
MAX_UNPACKED=32*1024*1024


class FormatError(ValueError):pass


def section(label,text,method='text'):
    return dict(label=label,text=text,method=method)


def report(sections,warnings=None):
    sections=[dict(s,id='s'+str(i+1)) for i,s in enumerate(sections)]
    if len(sections)>MAX_SECTIONS or sum(len(s['text'].encode()) for s in sections)>MAX_TEXT:
        raise FormatError('Extrahierter Inhalt zu groß. Dokument aufteilen (höchstens 512 KiB und 2.000 Quellenabschnitte).')
    if not sections or not any(s['text'].strip() for s in sections):raise FormatError('Kein lesbarer Text gefunden.')
    return dict(version=1,sections=sections,warnings=list(warnings or []))


def xml(data):
    try:
        source=data.decode('utf-16') if data.startswith((b'\xff\xfe',b'\xfe\xff')) else data.decode('utf-8-sig')
        if '<!DOCTYPE' in source.upper() or '<!ENTITY' in source.upper():raise FormatError('XML-Deklarationen mit DTD/Entitäten werden nicht verarbeitet.')
        return ET.fromstring(source)
    except (UnicodeError,ET.ParseError):raise FormatError('Ungültiger oder nicht unterstützter XML-Inhalt.') from None


class Package:
    def __init__(self,path):
        try:
            self.archive=zipfile.ZipFile(path)
            files=self.archive.infolist()
            if len(files)>2000 or len({p.filename for p in files})!=len(files):raise FormatError('Zu viele oder doppelte Archivteile.')
            if sum(p.file_size for p in files)>MAX_UNPACKED:raise FormatError('Office-Archiv entpackt zu groß.')
            for p in files:
                if p.filename.startswith('/') or '\\' in p.filename or '..' in p.filename.split('/') or p.flag_bits & 1:
                    raise FormatError('Unsicherer oder verschlüsselter Archivteil.')
                if p.file_size>MAX_PART or (p.file_size>100000 and p.file_size>max(1,p.compress_size)*200):raise FormatError('Archivteil überschreitet Größen-/Kompressionsgrenze.')
                if 'vbaproject' in p.filename.casefold() or '/activex/' in p.filename.casefold():raise FormatError('Makro-/ActiveX-Inhalte sind nicht zugelassen.')
            self.names={p.filename for p in files}
        except (zipfile.BadZipFile,OSError):raise FormatError('Keine gültige DOCX-/XLSX-Datei.') from None
        except BaseException:
            if hasattr(self,'archive'):self.archive.close()
            raise
    def close(self):self.archive.close()
    def read(self,name):
        if name not in self.names:raise FormatError('Erforderlicher Office-Teil fehlt.')
        try:
            with self.archive.open(name) as stream:
                data=stream.read(MAX_PART+1)
            if len(data)>MAX_PART:raise FormatError('Archivteil zu groß.')
            return xml(data)
        except (zipfile.BadZipFile,RuntimeError,NotImplementedError):raise FormatError('Office-Teil konnte nicht gelesen werden.') from None
    def warnings(self):
        result=[]
        for name in sorted(self.names):
            if name.endswith('.rels'):
                for item in self.read(name):
                    if item.get('TargetMode')=='External':
                        result.append('Externe Links und verknüpfte Inhalte wurden nicht geladen.');break
        if any('/embeddings/' in n or '/media/' in n for n in self.names):result.append('Bilder und eingebettete Objekte werden hier nicht als Office-Text ausgewertet.')
        return list(dict.fromkeys(result))


W='{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
S='{http://schemas.openxmlformats.org/spreadsheetml/2006/main}'
R='{http://schemas.openxmlformats.org/officeDocument/2006/relationships}'


def word_text(node):
    out=[]
    for child in node.iter():
        if child.tag==W+'t':out.append(child.text or '')
        elif child.tag==W+'tab':out.append('\t')
        elif child.tag in {W+'br',W+'cr'}:out.append('\n')
    return ''.join(out)


def docx(package):
    root=package.read('word/document.xml');body=root.find(W+'body')
    if body is None:raise FormatError('Word-Dokument ohne Textkörper.')
    parts=[];paragraph=0;table=0
    for node in body:
        if node.tag==W+'p':
            paragraph+=1;value=word_text(node)
            if value.strip():parts.append(section('Absatz '+str(paragraph),value))
        elif node.tag==W+'tbl':
            table+=1
            for index,row in enumerate(node.findall(W+'tr'),1):
                values=[' | '.join(word_text(p) for p in cell.findall('.//'+W+'p')) for cell in row.findall(W+'tc')]
                parts.append(section('Tabelle '+str(table)+' · Zeile '+str(index),' | '.join(values)))
    warnings=package.warnings()+['Nur Haupttext und Tabellen: Kopf-/Fußzeilen, Fußnoten, Kommentare und visuelles Layout werden nicht vollständig rekonstruiert. Quellen beziehen sich auf Absätze und Tabellenzeilen.']
    if root.find('.//'+W+'del') is not None or root.find('.//'+W+'ins') is not None:warnings.append('Änderungsverfolgung vorhanden: sichtbarer eingefügter Text ausgewertet, gelöschter Text ausgelassen. Keine Annahme von Änderungen.')
    return report(parts,warnings)


def xlsx(package):
    workbook=package.read('xl/workbook.xml');rels=package.read('xl/_rels/workbook.xml.rels')
    targets={p.get('Id'):p.get('Target') for p in rels if p.get('TargetMode')!='External'}
    shared=[]
    if 'xl/sharedStrings.xml' in package.names:
        shared=[''.join(n.text or '' for n in item.iter(S+'t')) for item in package.read('xl/sharedStrings.xml')]
    parts=[];warnings=package.warnings();cells=0;formulas=0
    sheets=workbook.find(S+'sheets')
    if sheets is None:raise FormatError('Excel-Datei ohne Tabellenblätter.')
    for sheet in sheets:
        name=sheet.get('name','Tabelle');target=targets.get(sheet.get(R+'id'))
        if not target:raise FormatError('Nicht unterstützte externe oder fehlende Tabelle.')
        path=posixpath.normpath(target.lstrip('/') if target.startswith('/') else posixpath.join('xl',target))
        if not path.startswith('xl/worksheets/') or not path.endswith('.xml'):raise FormatError('Ungültiger Tabellenpfad.')
        root=package.read(path)
        for row in root.findall('.//'+S+'sheetData/'+S+'row'):
            values=[];refs=[]
            for cell in row.findall(S+'c'):
                cells+=1
                if cells>20000:raise FormatError('Zu viele Tabellenzellen. Ausschnitt als eigene Datei speichern.')
                ref=cell.get('r','')
                if not re.fullmatch('[A-Z]{1,3}[1-9][0-9]{0,6}',ref):raise FormatError('Ungültiger Excel-Zellbezug.')
                value=cell.findtext(S+'v');kind=cell.get('t')
                if kind=='s':
                    try:value=shared[int(value)] if value is not None and int(value)>=0 else ''
                    except (ValueError,IndexError):raise FormatError('Ungültige Shared-String-Referenz.') from None
                elif kind=='inlineStr':value=''.join(n.text or '' for n in cell.iter(S+'t'))
                elif kind=='b' and value is not None:value='WAHR' if value=='1' else 'FALSCH'
                formula=cell.find(S+'f')
                if formula is not None:
                    formulas+=1
                    value='Formel: '+(formula.text or '[geteilte/Matrixformel]')+'; gespeicherter Wert: '+(value if value is not None else '[nicht vorhanden]')
                if value is not None and value!='':values.append(ref+': '+value);refs.append(ref)
            if values:parts.append(section(name+'!'+refs[0]+(':'+refs[-1] if len(refs)>1 else ''),' | '.join(values)))
        if sheet.get('state') not in {None,'visible'}:warnings.append('Verstecktes Blatt enthalten: '+name)
    if formulas:warnings.append('Formeln wurden nur gelesen. Gespeicherte Ergebniswerte können veraltet sein; fehlende Werte wurden nicht berechnet.')
    warnings.append('Datums-/Zahlenformate und Diagramme werden nicht nachgebildet; Zellwerte können rohe Excel-Seriennummern enthalten.')
    return report(parts,list(dict.fromkeys(warnings)))


def parse(path,extension):
    if extension in {'.docx','.xlsx'}:
        package=Package(path)
        try:return docx(package) if extension=='.docx' else xlsx(package)
        finally:package.close()
    try:data=open(path,'rb').read(MAX_TEXT+1)
    except OSError:raise FormatError('Datei nicht lesbar.') from None
    if len(data)>MAX_TEXT or b'\0' in data:raise FormatError('Textdatei zu groß oder binär.')
    try:source=data.decode('utf-8-sig')
    except UnicodeError:raise FormatError('Textdatei benötigt UTF-8.') from None
    lines=source.splitlines();sections=[];buffer=[];start=1;size=0
    for number,line in enumerate(lines,1):
        # Split huge lines without losing their exact source line association.
        for offset in range(0,max(1,len(line)),1800):
            piece=line[offset:offset+1800]
            if buffer and size+len(piece.encode())>1800:
                sections.append(section('Zeilen '+str(start)+'–'+str(number-1 if offset==0 else number),'\n'.join(buffer)));buffer=[];size=0;start=number
            buffer.append(piece);size+=len(piece.encode())+1
    if buffer:sections.append(section('Zeilen '+str(start)+'–'+str(len(lines)),'\n'.join(buffer)))
    return report(sections)


def table_rows(content):
    if len(content.encode())>MAX_TEXT:raise FormatError('Tabelle zu groß.')
    try:rows=list(csv.reader(io.StringIO(content),strict=True))
    except csv.Error:raise FormatError('Ungültiges CSV. Komma als Spaltentrenner verwenden.') from None
    if not rows or len(rows)>2000 or any(len(r)>100 for r in rows):raise FormatError('Tabelle benötigt 1–2.000 Zeilen und höchstens 100 Spalten.')
    # No formulas, DDE, links or automatic workbook calculation in output.
    safe=[];escaped=0
    for row in rows:
        values=[]
        for value in row:
            if value.lstrip().startswith(('=','+','-','@','\t','\r')):
                value="'"+value;escaped+=1
            values.append(value)
        safe.append(values)
    return safe,escaped


def write_office(path,kind,title,content):
    if len(content.encode())>65536 or len(title.encode())>160:raise FormatError('Ergebnis zu groß.')
    def clean(value):
        if any(ord(c)<32 and c not in '\n\t\r' for c in value):raise FormatError('Unzulässige Steuerzeichen im Ergebnis.')
        return escape(value)
    warnings=[]
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        if kind=='docx':
            document=''.join('<w:p>'+('<w:pPr><w:pStyle w:val="Title"/></w:pPr>' if i==0 else '')+'<w:r><w:t xml:space="preserve">'+clean(value)+'</w:t></w:r></w:p>' for i,value in enumerate([title]+content.splitlines()))
            archive.writestr('word/document.xml','<?xml version="1.0" encoding="UTF-8"?><w:document xmlns:w="'+W[1:-1]+'"><w:body>'+document+'<w:sectPr><w:pgSz w:w="11906" w:h="16838"/><w:pgMar w:top="1134" w:right="1134" w:bottom="1134" w:left="1134"/></w:sectPr></w:body></w:document>')
            archive.writestr('word/styles.xml','<w:styles xmlns:w="'+W[1:-1]+'"><w:docDefaults><w:rPrDefault><w:rPr><w:rFonts w:ascii="Arial" w:hAnsi="Arial"/><w:sz w:val="22"/></w:rPr></w:rPrDefault></w:docDefaults><w:style w:type="paragraph" w:styleId="Title"><w:name w:val="Title"/><w:rPr><w:b/><w:color w:val="000000"/><w:sz w:val="36"/></w:rPr></w:style></w:styles>')
            archive.writestr('word/_rels/document.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="styles" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/styles" Target="styles.xml"/></Relationships>')
            main='word/document.xml';mime='application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml';extra='<Override PartName="/word/styles.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.styles+xml"/>'
        else:
            rows,escaped=table_rows(content)
            def column(number):
                out=''
                while number:number,r=divmod(number-1,26);out=chr(65+r)+out
                return out
            data=''.join('<row r="'+str(i)+'">'+''.join('<c r="'+column(j)+str(i)+'" t="inlineStr"><is><t xml:space="preserve">'+clean(value)+'</t></is></c>' for j,value in enumerate(row,1))+'</row>' for i,row in enumerate(rows,1))
            archive.writestr('xl/worksheets/sheet1.xml','<worksheet xmlns="'+S[1:-1]+'"><sheetData>'+data+'</sheetData></worksheet>')
            archive.writestr('xl/workbook.xml','<workbook xmlns="'+S[1:-1]+'" xmlns:r="'+R[1:-1]+'"><sheets><sheet name="Ergebnis" sheetId="1" r:id="sheet1"/></sheets></workbook>')
            archive.writestr('xl/_rels/workbook.xml.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="sheet1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/></Relationships>')
            main='xl/workbook.xml';mime='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet.main+xml';extra='<Override PartName="/xl/worksheets/sheet1.xml" ContentType="application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml"/>'
            if escaped:warnings.append(str(escaped)+' mögliche Formeln als wörtlichen Text geschützt.')
        archive.writestr('_rels/.rels','<Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="main" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="'+main+'"/></Relationships>')
        archive.writestr('[Content_Types].xml','<Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/'+main+'" ContentType="'+mime+'"/>'+extra+'</Types>')
    return warnings
