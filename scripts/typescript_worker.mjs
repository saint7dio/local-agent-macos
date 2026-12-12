// Parse text only. Never import, evaluate or resolve project modules.
import {readFileSync,lstatSync} from 'node:fs';
import {stripTypeScriptTypes} from 'node:module';
import {createHash} from 'node:crypto';
import path from 'node:path';

const names=JSON.parse(process.argv[2]);
if(!Array.isArray(names)||names.length<1||names.length>4||new Set(names).size!==names.length)throw new Error('Invalid source selection');
const records=[];
for(const name of names){
  if(typeof name!=='string'||!/^([A-Za-z_][A-Za-z_0-9]*\/){0,5}[A-Za-z_][A-Za-z_0-9]*(\.test)?\.mts$/.test(name))throw new Error('Invalid TypeScript source path');
  const file=path.join(process.cwd(),name);const stat=lstatSync(file);
  if(!stat.isFile()||stat.nlink!==1||stat.size>16384)throw new Error('Invalid source file');
  const raw=readFileSync(file);const code=raw.toString('utf8');
  if(code.includes('\0')||!Buffer.from(code).equals(raw))throw new Error('Invalid source encoding');
  const transformed=stripTypeScriptTypes(code,{mode:'strip'});
  records.push({path:name,sha256:createHash('sha256').update(raw).digest('hex'),code:transformed});
}
process.stdout.write(JSON.stringify({version:1,records})+'\n');
