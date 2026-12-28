// Offline reference parsing and configuration tests; no HTTP calls.
const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs/promises'),fss=require('node:fs'),path=require('node:path'),os=require('node:os'),crypto=require('node:crypto');
const {configure,ref,schema}=require('./mcp.cjs');
test('explicit attachment references and source-root confinement',async()=>{
 const root=await fs.mkdtemp(path.join(os.tmpdir(),'oc-comfy-public-test-'));
 try{
  const state=path.join(root,'state'),inbound=path.join(state,'media','inbound'),work=path.join(state,'workspace');
  await fs.mkdir(inbound,{recursive:true});await fs.mkdir(work,{recursive:true});
  const ca=path.join(root,'ca.test'),token=path.join(root,'token.test'),cfg=path.join(root,'client.test.json');
  await fs.writeFile(ca,'offline certificate placeholder');await fs.writeFile(token,crypto.randomBytes(32).toString('hex'));
  const conf={broker_url:'https://127.0.0.1:18791',ca_file:ca,token_file:token,state_dir:state,output_dir_name:'Comfy-Image-Results'};
  const load=async c=>{await fs.writeFile(cfg,JSON.stringify(c));configure(cfg)};
  await load(conf);
  const a=crypto.randomUUID(),b=crypto.randomUUID(),name='synthetic-'+a+'.png',x=path.join(inbound,name),y=path.join(work,name),stage=path.join(state,'media','turn-input-'+a,'media','inbound','openclaw-staged-'+b,'input-'+name);
  const data=Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVQIHWP4z8DwHwAFgAI/ScLttAAAAABJRU5ErkJggg==','base64');
  await fs.writeFile(x,data);await fs.mkdir(path.dirname(stage),{recursive:true});await fs.writeFile(stage,data);
  for(const v of ['media://inbound/'+name,'MEDIA: media://inbound/'+name,name,'media/inbound/'+name,x,require('node:url').pathToFileURL(x).href,stage,'media/turn-input-'+a+'/media/inbound/openclaw-staged-'+b+'/input-'+name])assert.equal(await ref(v),data.toString('base64'),v);
  const remote=path.join(state,'media','remote-cache','agent-test-session','media','inbound','openclaw-staged-'+b,'input-'+name);
  await fs.mkdir(path.dirname(remote),{recursive:true});await fs.writeFile(remote,data);
  assert.equal(await ref(remote),data.toString('base64'));assert.equal(await ref('media/remote-cache/agent-test-session/media/inbound/openclaw-staged-'+b+'/input-'+name),data.toString('base64'));
  await fs.writeFile(y,data);
  for(const v of [name,'media://inbound/../'+name,'media://inbound/%2E%2E%2F'+name,'media://other/'+name,'../'+name,ca,path.join(root,'outside.png')])await assert.rejects(ref(v));
  const outside=path.join(root,'outside.png'),link=path.join(inbound,'link.png');await fs.writeFile(outside,data);
  try{await fs.symlink(outside,link);await assert.rejects(ref(link))}catch(e){if(!['EPERM','EACCES','ENOSYS'].includes(e.code))throw e}
  assert.equal(schema.name,'generate_local_image');
  await assert.rejects(load({...conf,broker_url:'http://127.0.0.1:18791'}));
  await assert.rejects(load({...conf,broker_url:'https://example.invalid/path'}));
  await assert.rejects(load({...conf,output_dir_name:'../outside'}));
  await assert.rejects(load({...conf,token_file:ca}));
  await assert.rejects(load({...conf,unrecognized:true}));
  // A relative or untrusted root is never inferred.
  await assert.rejects(load({...conf,state_dir:'../state'}));
 }finally{await fs.rm(root,{recursive:true,force:true})}
});
