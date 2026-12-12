import {readFileSync} from 'node:fs';
import {registerHooks} from 'node:module';
import {createHash} from 'node:crypto';
import {fileURLToPath} from 'node:url';
import path from 'node:path';

if(process.argv[2]!=='--probe'){
  const map=JSON.parse(readFileSync(path.join(process.cwd(),'.local-agent-transforms.json'),'utf8'));
  if(map.version!==1||!Array.isArray(map.records)||map.records.length>4)throw new Error('Invalid transform map');
  const sources=new Map();
  for(const record of map.records){
    if(typeof record.path!=='string'||!/^([A-Za-z_][A-Za-z_0-9]*\/){0,5}[A-Za-z_][A-Za-z_0-9]*(\.test)?\.mts$/.test(record.path)||typeof record.code!=='string')throw new Error('Invalid transform record');
    const name=path.join(process.cwd(),record.path);
    if(createHash('sha256').update(readFileSync(name)).digest('hex')!==record.sha256||sources.has(name))throw new Error('Source changed after parsing');
    sources.set(name,record.code);
  }
  registerHooks({load(url,context,nextLoad){
    const name=url.startsWith('file:')?fileURLToPath(url):null;
    if(name&&sources.has(name))return {format:'module',source:sources.get(name),shortCircuit:true};
    return nextLoad(url,context);
  }});
  process.argv[3]='typescript-v1';
}
await import('./javascript_test_runner.mjs');
