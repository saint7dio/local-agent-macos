"""Read-only native LM Studio metadata; no loading, tokens or permission changes."""
import asyncio
import json
from .models import valid_name
from .local_provider import Body
from .protocol import reject_constant
from .store import StoreError, now

HOST='127.0.0.1'
PORT=1234
MAX_RESPONSE=1024*1024


def number(value,maximum):
    if type(value) is not int or not 0 <= value <= maximum:raise ValueError()
    return value


def optional_text(value):
    if value is None:return None
    if not valid_name(value):raise ValueError()
    return value


def decode(value):
    if not isinstance(value,dict) or not isinstance(value.get('models'),list) or len(value['models'])>1000:raise ValueError()
    items=[];keys=set()
    for row in value['models']:
        if not isinstance(row,dict) or row.get('type') not in {'llm','embedding','decision'} or not valid_name(row.get('key')):raise ValueError()
        key=row['key']
        if key in keys:raise ValueError()
        keys.add(key)
        size=number(row.get('size_bytes'),1024**5)
        context=row.get('max_context_length')
        if context is not None:context=number(context,10**9)
        instances=row.get('loaded_instances')
        if not isinstance(instances,list) or len(instances)>16:raise ValueError()
        loaded=[];ids=set()
        for instance in instances:
            if not isinstance(instance,dict) or not valid_name(instance.get('id')) or instance['id'] in ids:raise ValueError()
            ids.add(instance['id']);config=instance.get('config')
            if not isinstance(config,dict):raise ValueError()
            loaded.append(dict(id=instance['id'],context_tokens=number(config.get('context_length'),10**9)))
        quantization=row.get('quantization')
        if quantization is not None and not isinstance(quantization,dict):raise ValueError()
        capabilities=row.get('capabilities')
        if capabilities is not None and not isinstance(capabilities,dict):raise ValueError()
        capabilities=capabilities or {}
        for name in ('vision','trained_for_tool_use'):
            if name in capabilities and type(capabilities[name]) is not bool:raise ValueError()
        format_=row.get('format')
        if format_ not in {None,'gguf','mlx'}:raise ValueError()
        items.append(dict(key=key,type=row['type'],title=optional_text(row.get('display_name')) or key,
                          size_bytes=size,format=format_,quantization=optional_text((quantization or {}).get('name')),
                          params=optional_text(row.get('params_string')),max_context_tokens=context,loaded_instances=loaded,
                          vision=capabilities.get('vision'),trained_for_tool_use=capabilities.get('trained_for_tool_use')))
    items.sort(key=lambda row:(not bool(row['loaded_instances']),row['key']))
    return dict(items=items[:100],total_models=len(items),has_more=len(items)>100,
                loaded_instances_count=sum(len(row['loaded_instances']) for row in items),
                checked_at=now(),endpoint='127.0.0.1:1234',source='/api/v1/models')


async def fetch():
    async def exchange():
        writer=None
        try:
            reader,writer=await asyncio.open_connection(HOST,PORT,limit=16384)
            writer.write(b'GET /api/v1/models HTTP/1.1\r\nHost: 127.0.0.1:1234\r\nConnection: close\r\nAccept: application/json\r\n\r\n')
            await writer.drain()
            response=await reader.readuntil(b'\r\n\r\n')
            lines=response[:-4].split(b'\r\n')
            if len(response)>16384 or lines[0].split()[1]!=b'200':raise ValueError()
            headers={}
            for line in lines[1:]:
                name,value=line.decode('ascii').split(':',1);name=name.lower()
                if name in headers:raise ValueError()
                headers[name]=value.strip()
            if headers.get('content-type','').split(';')[0].lower()!='application/json':raise ValueError()
            source=Body(reader,headers);raw=bytearray()
            while True:
                data=await source.read()
                if not data:break
                raw.extend(data)
                if len(raw)>MAX_RESPONSE:raise ValueError()
            return decode(json.loads(raw.decode('utf-8'),parse_constant=reject_constant))
        finally:
            if writer:
                writer.close()
                try:await asyncio.wait_for(writer.wait_closed(),1)
                except (OSError,asyncio.TimeoutError):pass
    try:return await asyncio.wait_for(exchange(),5)
    except (OSError,ValueError,TypeError,KeyError,IndexError,UnicodeError,StoreError,asyncio.TimeoutError,asyncio.IncompleteReadError):
        raise StoreError('LM-Studio-Metadaten nicht verfügbar. Lokalen Server und API-Unterstützung prüfen. Bei erforderlicher Anmeldung werden keine Zugangsdaten übernommen; keine Lade- oder Entladeaktion wurde ausgelöst.') from None
