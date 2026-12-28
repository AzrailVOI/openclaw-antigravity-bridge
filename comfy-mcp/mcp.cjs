// Restricted local ComfyUI MCP client. Node.js 20+; no npm dependencies.
const fs=require('node:fs/promises'),fss=require('node:fs'),path=require('node:path'),os=require('node:os'),https=require('node:https'),readline=require('node:readline');
let HOME,OUT,TRUST,KEY,BROKER,roots,staged;
const UUID='[a-fA-F0-9]{8}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{4}-[a-fA-F0-9]{12}';
function posix(p){return p.split(path.sep).join('/')}
function escapeRE(s){return s.replace(/[.*+?^\$\{\}()|[\]\\]/g,'\\$&')}
function abs(p,kind){
 if(typeof p!=='string'||!path.isAbsolute(p)||p.length>1200)throw Error('Configured paths must be absolute');
 const r=fss.realpathSync(p),st=fss.statSync(r);if(kind==='file'&&!st.isFile()||kind==='dir'&&!st.isDirectory())throw Error('Configured path is unavailable');return r
}
function configure(configPath){
 const f=abs(configPath,'file');if(fss.statSync(f).size>64*1024)throw Error('Config too large');
 const d=JSON.parse(fss.readFileSync(f,'utf8').replace(/^\uFEFF/,''));
 const allowedKeys=new Set(['broker_url','ca_file','token_file','state_dir','output_dir_name']);
 if(!d||typeof d!=='object'||Array.isArray(d)||Object.keys(d).some(k=>!allowedKeys.has(k)))throw Error('Unknown client config fields');
 const u=new URL(d.broker_url);if(u.protocol!=='https:'||u.username||u.password||u.search||u.hash||u.pathname!=='/'||!u.hostname)throw Error('Broker URL must be an HTTPS origin');
 const h=abs(d.state_dir,'dir'),trust=abs(d.ca_file,'file'),key=abs(d.token_file,'file');
 if(trust===key||fss.statSync(trust).size>64*1024||fss.statSync(key).size>128)throw Error('Invalid TLS/token configuration');
 if(!/^[a-f0-9]{64}$/.test(fss.readFileSync(key,'utf8').trim()))throw Error('Token must be 32 random bytes, lowercase hex');
 const n=d.output_dir_name||'Comfy-Image-Results';if(typeof n!=='string'||!/^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$/.test(n))throw Error('Output directory must be a basename');
 HOME=h;TRUST=trust;KEY=key;BROKER=u;OUT=path.join(HOME,'workspace',n);
 roots=[path.join(HOME,'workspace'),path.join(HOME,'media','inbound')];
 staged=new RegExp('^'+escapeRE(posix(HOME))+'/media/(?:turn-input-'+UUID+'|remote-cache/[A-Za-z0-9._-]{1,180})/media/inbound/openclaw-staged-'+UUID+'/input-[^/]+$');
}
const schema={name:'generate_local_image',description:'Generate a photo or illustration with the local ComfyUI, or edit using up to two explicitly selected images already uploaded into this chat (media://inbound URI, staged attachment path, or exact unambiguous filename). For visual requests call this tool, then deliver the resulting PNG as a chat attachment (use a standalone MEDIA: line with the exact returned local_path). No external image generator. Never provide filenames from other accounts.',inputSchema:{type:'object',properties:{prompt:{type:'string',minLength:1,maxLength:6000},model:{type:'string',enum:['flux','realvisxl'],default:'flux'},width:{type:'integer',minimum:256,maximum:1024,default:768},height:{type:'integer',minimum:256,maximum:1024,default:768},reference_files:{type:'array',items:{type:'string'},maxItems:2},negative_prompt:{type:'string',maxLength:2000}},required:['prompt'],additionalProperties:false},annotations:{title:'Generate with local ComfyUI',readOnlyHint:false,destructiveHint:false,idempotentHint:false,openWorldHint:false}};
async function request(payload){
 const ca=await fs.readFile(TRUST), token=(await fs.readFile(KEY,'utf8')).trim(), body=Buffer.from(JSON.stringify(payload)); if(!/^[a-f0-9]{64}$/.test(token))throw Error('Invalid broker token');
 return new Promise((resolve,reject)=>{
  const req=https.request({hostname:BROKER.hostname,port:BROKER.port||443,path:'/v1/generate',method:'POST',ca,rejectUnauthorized:true,headers:{'Authorization':'Bearer '+token,'Content-Type':'application/json','Content-Length':body.length},timeout:720000},res=>{
   let bytes=0; const chunks=[]; res.on('data',c=>{bytes+=c.length;if(bytes>13*1024*1024){req.destroy(Error('Broker response too large'));return}chunks.push(c)});res.on('error',reject);res.on('end',()=>{try{const result=JSON.parse(Buffer.concat(chunks).toString('utf8'));if(res.statusCode!==200)return reject(Error(typeof result.error==='string'?result.error.slice(0,200):'Local image broker HTTP '+res.statusCode));resolve(result)}catch(e){reject(e)}});
  });req.on('timeout',()=>req.destroy(Error('Local image broker timed out')));req.on('error',reject);req.end(body)
 })
}
// OpenClaw 2026.12 attachments use media://inbound IDs or explicit
// turn-input / remote-cache / workspace staging paths. Never scan directories.
function allowed(p){
 return roots.some(r=>p.startsWith(r+path.sep))||staged.test(posix(p))
}
function candidates(input){
 if(typeof input!=='string'||input.length>1200||input.includes('\0'))throw Error('Use an image reference uploaded to this chat');
 let v=input.trim(); if(!/^media:\/\//i.test(v))v=v.replace(/^\s*MEDIA\s*:\s*/i,'');
 if(/^media:\/\//i.test(v)){
  const m=/^media:\/\/inbound\/([^/?#]+)$/i.exec(v);
  if(!m)throw Error('Only media://inbound attachment references are allowed');
  let name;try{name=decodeURIComponent(m[1])}catch{throw Error('Invalid attachment ID')}
  if(!name||name==='.'||name==='..'||/[/\\\0]/.test(name))throw Error('Invalid attachment ID');
  return [path.join(HOME,'media','inbound',name)]
 }
 if(/^file:/i.test(v)){try{v=require('node:url').fileURLToPath(v)}catch{throw Error('Invalid local attachment URI')}}
 if(v.startsWith('~/'))v=path.join(os.homedir(),v.slice(2));
 if(v.split(/[\\/]/).includes('..')||(!path.isAbsolute(v)&&v.includes('\\')))throw Error('Invalid attachment path');
 if(path.isAbsolute(v))return [path.normalize(v)];
 if(!v||v.startsWith('.')&&!v.startsWith('./'))throw Error('Invalid attachment path');
 v=v.replace(/^\.\//,'');
 if(v.startsWith('workspace/'))return [path.join(HOME,v)];
 if(v.startsWith('media/turn-input-')||v.startsWith('media/remote-cache/'))return [path.join(HOME,v)];
 if(v.startsWith('media/inbound/'))return [path.join(HOME,'workspace',v),path.join(HOME,v)];
 // A basename is accepted only if it resolves unambiguously to an exact file
 // in the workspace root or own inbound root; no recursive/history search.
 if(!v.includes('/'))return roots.map(r=>path.join(r,v));
 // Explicit relative paths are always workspace relative.
 return [path.join(HOME,'workspace',v)]
}
async function ref(input){
 const found=[];
 for(const p of new Set(candidates(input))){
  if(!allowed(p)||!/\.(png|jpe?g|webp)$/i.test(p))continue;
  try{
   const resolved=await fs.realpath(p);
   if(resolved!==p||!allowed(resolved))continue;
   const st=await fs.stat(resolved);
   if(st.isFile())found.push(resolved);
  }catch(e){if(e.code!=='ENOENT'&&e.code!=='ENOTDIR')throw Error('Reference image unavailable')}
 }
 if(found.length!==1)throw Error(found.length?'Reference filename is ambiguous; use the exact attachment URI':'Reference is not an allowed uploaded image; use the exact media://inbound URI or staged attachment path');
 const f=await fs.open(found[0],require('node:fs').constants.O_RDONLY|require('node:fs').constants.O_NOFOLLOW);
 try{
  const st=await f.stat();if(!st.isFile()||st.size<1||st.size>10*1024*1024)throw Error('Reference must be an image <=10 MiB');
  return (await f.readFile()).toString('base64')
 }finally{await f.close()}
}
let busy=false;
async function generate(a){
 if(busy)throw Error('Local generation already in progress');busy=true;
 try{
  if(typeof a.prompt!=='string'||!a.prompt.trim()||a.prompt.length>6000)throw Error('Prompt required');
  if(a.reference_files&&(!Array.isArray(a.reference_files)||a.reference_files.length>2))throw Error('At most two uploaded references');
  const references=[];for(const f of a.reference_files||[])references.push(await ref(f));
  const result=await request({prompt:a.prompt,model:a.model||'flux',width:a.width||768,height:a.height||768,negative_prompt:a.negative_prompt||'',references});
  if(!/^[a-f0-9]{32}$/.test(result.id)||result.mime!=='image/png'||typeof result.image!=='string')throw Error('Invalid image result');
  const data=Buffer.from(result.image,'base64');if(data.length>8*1024*1024||!data.subarray(0,8).equals(Buffer.from('89504e470d0a1a0a','hex')))throw Error('Invalid PNG');
  await fs.mkdir(OUT,{recursive:true,mode:0o700});
  if(await fs.realpath(OUT)!==OUT)throw Error('Image output directory must not be a symlink');
  const local=path.join(OUT,result.id+'.png');await fs.writeFile(local,data,{mode:0o600,flag:'wx'});
  const content=[{type:'text',text:'Local image generated and saved to '+local+'\nReturn the PNG as a chat attachment alongside relevant text. Include a standalone line exactly: MEDIA: '+local+'\nDo not link to private ComfyUI or regenerate elsewhere.'}];
  if(typeof result.preview==='string'&&result.preview.length<800000)content.push({type:'image',mimeType:'image/jpeg',data:result.preview});
  return {content,structuredContent:{filename:path.basename(local),local_path:local}}
 }finally{busy=false}
}
function write(id,result,error){process.stdout.write(JSON.stringify({jsonrpc:'2.0',id,...(error?{error}:{result})})+'\n')}
async function handle(q){if(q.id===undefined)return;try{switch(q.method){case 'initialize':return write(q.id,{protocolVersion:q.params?.protocolVersion||'2024-11-05',capabilities:{tools:{}},serverInfo:{name:'azrail-comfy',version:'1.0.0'},instructions:'Use generate_local_image for image requests. Use only explicit uploaded reference image paths. Attach the returned local_path with a standalone MEDIA: line.'});case 'ping':return write(q.id,{});case 'tools/list':return write(q.id,{tools:[schema]});case 'tools/call':if(q.params?.name!==schema.name)throw Error('Unknown tool');try{return write(q.id,await generate(q.params.arguments||{}))}catch(e){return write(q.id,{isError:true,content:[{type:'text',text:String(e.message).slice(0,200)}]})}default:return write(q.id,undefined,{code:-32601,message:'Method not found'})}}catch(e){write(q.id,undefined,{code:-32603,message:String(e.message).slice(0,200)})}}
if(require.main===module){
 const args=process.argv.slice(2);let configPath=process.env.COMFY_MCP_CONFIG;if(args.length===2&&args[0]==='--config')configPath=args[1];else if(args.length)throw Error('Use --config <absolute client config>');if(!configPath)throw Error('COMFY_MCP_CONFIG or --config is required');
 configure(configPath);
 readline.createInterface({input:process.stdin,crlfDelay:Infinity}).on('line',l=>{try{handle(JSON.parse(l))}catch{console.error('Invalid MCP request')}});
}
module.exports={configure,generate,schema,ref}
