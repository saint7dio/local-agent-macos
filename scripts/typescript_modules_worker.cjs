// Explicit additional readonly modules, up to twelve fixed roots. Separate in-memory build. Never writes files or evaluates project code/config.
'use strict';
const fs=require('node:fs'),path=require('node:path'),crypto=require('node:crypto');
const root=process.argv[2],names=JSON.parse(process.argv[3]);
if(!Array.isArray(names)||names.length<1||names.length>12||new Set(names).size!==names.length||names.some(n=>typeof n!=='string'||!/^([A-Za-z_][A-Za-z_0-9]*\/){0,5}[A-Za-z_][A-Za-z_0-9]*(\.test)?\.mts$/.test(n)))throw new Error('Invalid fixed roots');
const ts=require(path.join(root,'node_modules/typescript/lib/typescript.js'));
if(ts.version!=='6.0.3')throw new Error('Wrong compiler');
const view=process.cwd(),roots=names.map(n=>path.join(view,n));
const manifest=JSON.parse(fs.readFileSync(path.join(root,'manifest.json'),'utf8'));
const known=new Set(roots);const hashes={};let bytes=0,count=0;
const under=(value,parent)=>value===parent||value.startsWith(parent+path.sep);
function allowed(file){return known.has(file)||(under(file,root)&&Object.hasOwn(manifest.files,path.relative(root,file)));}
function read(file){
 file=path.resolve(file);if(!allowed(file))return undefined;
 const stat=fs.lstatSync(file);if(!stat.isFile()||stat.nlink!==1||stat.size>(known.has(file)?16384:2097152))throw new Error('Invalid compiler input');
 const raw=fs.readFileSync(file);count++;bytes+=raw.length;if(count>600||bytes>33554432)throw new Error('Compiler input limit');
 const digest=crypto.createHash('sha256').update(raw).digest('hex');
 if(known.has(file))hashes[path.relative(view,file)]=digest;
 else if(manifest.files[path.relative(root,file)]!==digest)throw new Error('Compiler dependency changed');
 return raw.toString('utf8');
}
const outputRoot=path.join(view,'.compiled'),emitted=[];let outputBytes=0;
const options={noEmit:false,noEmitOnError:true,strict:true,noCheck:false,skipLibCheck:false,skipDefaultLibCheck:false,
 target:ts.ScriptTarget.ES2022,module:ts.ModuleKind.NodeNext,moduleResolution:ts.ModuleResolutionKind.NodeNext,
 allowImportingTsExtensions:true,rewriteRelativeImportExtensions:true,rootDir:view,outDir:outputRoot,
 declaration:false,sourceMap:false,inlineSourceMap:false,verbatimModuleSyntax:true,erasableSyntaxOnly:true,isolatedModules:true,
 incremental:false,resolveJsonModule:false,types:['node'],typeRoots:[path.join(root,'node_modules/@types')],lib:['lib.es2022.d.ts']};
const host=ts.createCompilerHost(options);const cache=new Map();
host.readFile=file=>{const key=path.resolve(file);if(!cache.has(key))cache.set(key,read(key));return cache.get(key);};
host.fileExists=file=>{const key=path.resolve(file);return allowed(key)&&fs.existsSync(key);};
host.directoryExists=dir=>under(path.resolve(dir),root)||path.resolve(dir)===view||roots.some(f=>under(f,path.resolve(dir))&&under(path.resolve(dir),view));
host.getDirectories=dir=>under(path.resolve(dir),root)?fs.readdirSync(dir,{withFileTypes:true}).filter(e=>e.isDirectory()).map(e=>path.join(dir,e.name)):[];
host.realpath=file=>path.resolve(file);
host.getCurrentDirectory=()=>view;
host.writeFile=(file,code,bom,onError,sourceFiles)=>{
 const name=path.relative(outputRoot,path.resolve(file));
 const source=sourceFiles?.length===1?path.relative(view,sourceFiles[0].fileName):null;
 if(!source||!names.includes(source)||name!==source.replace(/\.mts$/,'.mjs')||emitted.some(r=>r.path===name)||bom)throw new Error('Unexpected compiler output');
 const raw=Buffer.from(code,'utf8');outputBytes+=raw.length;
 if(raw.length>32768||outputBytes>131072)throw new Error('Build output limit');
 emitted.push({path:name,source,code,sha256:crypto.createHash('sha256').update(raw).digest('hex')});
};
let forbidden=[];
for(const file of roots){
 const text=host.readFile(file),scanner=ts.createScanner(ts.ScriptTarget.Latest,false,ts.LanguageVariant.Standard,text);
 const sf=ts.createSourceFile(file,text,ts.ScriptTarget.Latest,true);
 // Parser-collected directives are authoritative even after template literals,
 // whose tail tokens a standalone lexical scanner does not re-scan correctly.
 let position=sf.checkJsDirective?.enabled===false?sf.checkJsDirective.pos:
  sf.commentDirectives?.length?sf.commentDirectives[0].range.pos:
  (sf.hasNoDefaultLib||sf.referencedFiles.length||sf.typeReferenceDirectives.length||sf.libReferenceDirectives.length)?0:null;
 for(let kind=scanner.scan();kind!==ts.SyntaxKind.EndOfFileToken;kind=scanner.scan()){
  if((kind===ts.SyntaxKind.SingleLineCommentTrivia||kind===ts.SyntaxKind.MultiLineCommentTrivia)&&(/@ts-(?:nocheck|ignore|expect-error)\b/i.test(scanner.getTokenText())||/<reference\b/i.test(scanner.getTokenText()))){
   position=scanner.getTokenPos();break;
  }
 }
 if(position!==null)forbidden.push({file:sf,start:position,category:ts.DiagnosticCategory.Error,code:90001,messageText:'Prüfunterdrückung und Triple-Slash-Referenzen sind in diesem festen Profil nicht erlaubt.'});
}
const program=ts.createProgram(roots,options,host);
const diagnostics=forbidden.concat(ts.getPreEmitDiagnostics(program)).filter(d=>d.category===ts.DiagnosticCategory.Error);
if(diagnostics.length===0){const result=program.emit();if(result.emitSkipped||result.diagnostics.some(d=>d.category===ts.DiagnosticCategory.Error)||emitted.length!==names.length)throw new Error('Incomplete compiler emission');}
const records=diagnostics.slice(0,20).map(d=>{
 const source=d.file?.fileName,location=d.file&&typeof d.start==='number'?d.file.getLineAndCharacterOfPosition(d.start):null;
 return {code:d.code,path:source?(under(source,view)?path.relative(view,source):'<Standardtypen>'):null,line:location?location.line+1:null,column:location?location.character+1:null,message:ts.flattenDiagnosticMessageText(d.messageText,' ').slice(0,400)};
});
process.stdout.write(JSON.stringify({version:1,compiler:'6.0.3',status:diagnostics.length?'failed':'passed',diagnostic_count:diagnostics.length,diagnostics:records,emitted_files:emitted,file_hashes:hashes,read_bytes:bytes,rss_bytes:process.memoryUsage().rss})+'\n');
process.exitCode=diagnostics.length?1:0;
