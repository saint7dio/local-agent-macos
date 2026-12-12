// Trusted entry point. Only the parent selects files and OS permissions.
import {run} from 'node:test';
import {readFileSync,writeFileSync} from 'node:fs';
import {spawnSync} from 'node:child_process';
import {Worker} from 'node:worker_threads';
import net from 'node:net';
import path from 'node:path';
import {fileURLToPath} from 'node:url';

const write=process.stdout.write.bind(process.stdout);
const stringify=JSON.stringify;
const emit=value=>write(stringify(value)+'\n');
const denied=action=>{try{action();return false;}catch(e){return ['EPERM','EACCES','ERR_ACCESS_DENIED'].includes(e.code);}};
if(process.getuid()===0)throw new Error('Root is not supported');
if(process.argv[2]==='--probe') {
  const probe={
    external_read_blocked:denied(()=>readFileSync(process.argv[3])),
    view_write_blocked:denied(()=>writeFileSync(path.join(process.cwd(),'source.mjs'),'bad')),
    runner_write_blocked:denied(()=>writeFileSync(fileURLToPath(import.meta.url),'bad')),
    worker_blocked:denied(()=>new Worker('0',{eval:true})),
  };
  try{const child=spawnSync('/bin/sh',['-c','exit 0']);probe.child_process_blocked=!!child.error;}
  catch(e){probe.child_process_blocked=['EPERM','EACCES','ERR_ACCESS_DENIED'].includes(e.code);}
  for(const [label,host,port] of [['local','127.0.0.1',11436],['internet','1.1.1.1',443]]) {
    probe[label+'_blocked']=await new Promise(resolve=>{
      const connection=net.connect({host,port});
      connection.on('connect',()=>{connection.destroy();resolve(false);});
      connection.on('error',e=>resolve(['EPERM','EACCES'].includes(e.code)));
      connection.setTimeout(1000,()=>{connection.destroy();resolve(false);});
    });
  }
  emit({probe});process.exitCode=Object.values(probe).every(v=>v===true)?0:1;
} else {
  const names=JSON.parse(process.argv[2]);
  const pattern=process.argv[3]==='typescript-v1'?/^([A-Za-z_][A-Za-z_0-9]*\/){0,5}[A-Za-z_][A-Za-z_0-9]*\.test\.mts$/:/^([A-Za-z_][A-Za-z_0-9]*\/){0,5}[A-Za-z_][A-Za-z_0-9]*\.test\.mjs$/;
  if(!Array.isArray(names)||names.length<1||names.length>2||names.some(n=>typeof n!=='string'||!pattern.test(n)))throw new Error('Invalid fixed test selection');
  let summary=null,log='',fileOnly=false;
  const stream=run({files:names.map(n=>path.join(process.cwd(),n)),isolation:'none',concurrency:1,timeout:5000});
  for await(const event of stream) {
    if(event.type==='test:summary')summary=event.data;
    // Node treats an imported file with no registered tests as a passing test.
    // Reject that fallback instead of claiming a verified assertion ran.
    if(event.type==='test:pass'&&event.data.name===event.data.file&&names.some(n=>path.join(process.cwd(),n)===event.data.name))fileOnly=true;
    if(event.type==='test:fail')log=(log+String(event.data.name)+'\n'+String(event.data.details?.error?.stack??'Test failed')+'\n').slice(-3000);
  }
  const c=summary?.counts;
  if(!c||fileOnly) {emit({version:1,status:'error',tests_run:0,failures:0,errors:1,skipped:0,log:fileOnly?'A selected file registered no explicit node:test tests.':'No final test summary'});process.exitCode=1;}
  else {
    const ok=summary.success===true&&c.tests>0&&c.tests<=1000&&c.passed>0&&c.failed===0&&c.cancelled===0;
    emit({version:1,status:ok?'passed':'failed',tests_run:c.tests,failures:c.failed,errors:c.cancelled,skipped:c.skipped+c.todo,log});
    process.exitCode=ok?0:1;
  }
}
