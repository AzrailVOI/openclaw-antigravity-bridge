# Restricted multi-tenant ComfyUI image-generation broker. Fixed local workflows only.
import argparse, base64, ctypes, hmac, io, ipaddress, json, os, re, secrets, shutil, ssl, subprocess, threading, time, urllib.error, urllib.request, uuid, warnings
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
Image = None  # Pillow is loaded before the listener starts; offline lock tests need no image runtime.

CONFIG = None
BASE = JOB_DIR = CERT_FILE = KEY_FILE = GPU_TOOL = None
COMFY = ''
GPU_INDEX = 0
LISTEN = None
TENANTS = {}
TENANT_NAMES = set()
TENANT_LOCKS = {}
HTTP_SLOTS = threading.BoundedSemaphore(4)
LOCK_WAIT_SECONDS = 90
QUEUE_WAIT_SECONDS = 120
GENERATION_LIMIT_SECONDS = 480
SETTLE_WAIT_SECONDS = 25
DEFAULT_MODELS = {
    'flux_unet':'flux-2-klein-4b-fp8.safetensors',
    'flux_clip':'qwen_3_4b.safetensors',
    'flux_vae':'flux2-vae.safetensors',
    'realvis_checkpoint':'RealVisXL_V5.0_fp16.safetensors',
}
MODEL_FILES = DEFAULT_MODELS.copy()
CONFIG_KEYS = {'listen_host','listen_port','comfy_root','comfy_port','state_dir','certificate_file','private_key_file','gpu_index','nvidia_smi','tenants','models'}
def absolute_path(raw, *, file=False):
    if not isinstance(raw,str) or not raw or len(raw)>1000:raise ValueError('Expected absolute configured path')
    p=Path(raw)
    if not p.is_absolute():raise ValueError('Configured paths must be absolute')
    p=p.resolve(strict=True)
    if file and not p.is_file():raise ValueError('Configured file missing')
    if not file and not p.is_dir():raise ValueError('Configured directory missing')
    return p
def exact_ip(value):
    if not isinstance(value,str):raise ValueError('Expected exact IPv4 address')
    a=ipaddress.IPv4Address(value)
    if a.is_unspecified or a.is_multicast or not a.is_private:raise ValueError('Use an exact private/loopback IPv4 address, never a public or wildcard listener')
    return str(a)
def port(value):
    if type(value) is not int or not(1<=value<=65535):raise ValueError('Invalid port')
    return value
def configure(config_path):
    """Read operator-only configuration before any network service is started."""
    global CONFIG,BASE,JOB_DIR,CERT_FILE,KEY_FILE,GPU_TOOL,GPU_INDEX,LISTEN,TENANTS,TENANT_NAMES,TENANT_LOCKS,COMFY,MODEL_FILES
    cfgpath=absolute_path(str(config_path),file=True)
    if cfgpath.stat().st_size>64*1024:raise ValueError('Config too large')
    cfg=json.loads(cfgpath.read_text(encoding='utf-8-sig'))
    if not isinstance(cfg,dict) or set(cfg)-CONFIG_KEYS:raise ValueError('Unknown config fields')
    required={'listen_host','listen_port','comfy_root','state_dir','certificate_file','private_key_file','tenants'}
    if not required<=set(cfg):raise ValueError('Missing required config fields')
    listen=(exact_ip(cfg['listen_host']),port(cfg['listen_port']))
    comfy_port=port(cfg.get('comfy_port',8188))
    if listen[1]==comfy_port:raise ValueError('Broker and Comfy ports must differ')
    base=absolute_path(cfg['comfy_root'])
    for child in ('input','output'):
        p=base/child
        if not p.is_dir() or p.is_symlink() or p.resolve().parent!=base:raise ValueError('Comfy root must contain real input/output directories')
    state=absolute_path(cfg['state_dir'])
    if state==base or base in state.parents:raise ValueError('Broker state must be outside ComfyUI tree')
    cert=absolute_path(cfg['certificate_file'],file=True);key=absolute_path(cfg['private_key_file'],file=True)
    if cert==key:raise ValueError('Separate certificate and private key required')
    idx=cfg.get('gpu_index',0)
    if type(idx) is not int or not(0<=idx<=31):raise ValueError('Invalid GPU index')
    gpu=cfg.get('nvidia_smi') or shutil.which('nvidia-smi')
    if not gpu:raise ValueError('nvidia-smi is required for fail-closed thermal guard')
    gpu=absolute_path(gpu,file=True)
    tenants=cfg['tenants']
    if not isinstance(tenants,list) or not 1<=len(tenants)<=8:raise ValueError('Configure 1 to 8 tenants')
    result={};names=set();tokens=set();paths=set()
    for t in tenants:
        if not isinstance(t,dict) or set(t)!={'source_ip','namespace','token_file'}:raise ValueError('Invalid tenant fields')
        source=exact_ip(t['source_ip']);name=t['namespace'];tokenpath=absolute_path(t['token_file'],file=True)
        if not isinstance(name,str) or not re.fullmatch(r'OpenClawBroker-[A-Za-z0-9][A-Za-z0-9_-]{0,31}',name):raise ValueError('Namespace must be OpenClawBroker-<safe-name>')
        if tokenpath.stat().st_size>128:raise ValueError('Token file too large')
        token=tokenpath.read_text(encoding='ascii').strip()
        if not re.fullmatch(r'[0-9a-f]{64}',token):raise ValueError('Token must be 32 random bytes, lowercase hex')
        if source in result or name in names or token in tokens or tokenpath in paths:raise ValueError('Tenant source IP, namespace and token must be unique')
        if tokenpath in (cert,key):raise ValueError('Do not reuse TLS files as tokens')
        result[source]=(name,token);names.add(name);tokens.add(token);paths.add(tokenpath)
    models=cfg.get('models',{})
    if not isinstance(models,dict) or set(models)-set(DEFAULT_MODELS):raise ValueError('Unknown model file field')
    model_files=DEFAULT_MODELS.copy()
    for k,v in models.items():
        if not isinstance(v,str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._ -]{0,150}\.safetensors',v):raise ValueError('Model file must be a basename ending .safetensors')
        model_files[k]=v
    BASE=base;JOB_DIR=state/'jobs';CERT_FILE=cert;KEY_FILE=key;GPU_TOOL=gpu;GPU_INDEX=idx;LISTEN=listen
    COMFY='http://127.0.0.1:'+str(comfy_port)
    TENANTS=result;TENANT_NAMES=names;TENANT_LOCKS={n:threading.BoundedSemaphore(1) for n in names}
    MODEL_FILES=model_files;CONFIG=cfgpath
def directories(tenant):
    if tenant not in TENANT_NAMES:raise Failure(403,'Unknown tenant')
    return BASE/'input'/tenant, BASE/'output'/tenant
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))
MAX_REF = 10 * 1024 * 1024
MAX_BODY = 29 * 1024 * 1024
MAX_IMAGE = 8 * 1024 * 1024
def load_image_runtime():
    global Image
    from PIL import Image as image_module
    Image=image_module
    Image.MAX_IMAGE_PIXELS=20_000_000
    warnings.simplefilter('error',Image.DecompressionBombWarning)
LOCK = threading.Lock()

class Failure(Exception):
    def __init__(self,status,reason): self.status,self.reason=status,reason

def call(route, payload=None):
    data = None if payload is None else json.dumps(payload).encode('utf-8')
    req = urllib.request.Request(COMFY+route, data=data, headers={'Content-Type':'application/json'} if data is not None else {})
    with OPENER.open(req, timeout=15) as response:
        b=response.read(12*1024*1024+1)
        if len(b)>12*1024*1024: raise Failure(502,'ComfyUI response too large')
        return json.loads(b) if b else {}
def thermal():
    raw = subprocess.check_output([str(GPU_TOOL),'--id='+str(GPU_INDEX),'--query-gpu=temperature.gpu','--format=csv,noheader,nounits'], timeout=3, creationflags=0x08000000 if os.name=='nt' else 0)
    t=float(raw.decode('ascii').strip())
    if os.name=='nt':
        class MEMORY(ctypes.Structure):
            _fields_=[('length',ctypes.c_ulong),('memoryLoad',ctypes.c_ulong)]+[(k,ctypes.c_ulonglong) for k in ('totalPhys','availPhys','totalPageFile','availPageFile','totalVirtual','availVirtual','availExtendedVirtual')]
        m=MEMORY();m.length=ctypes.sizeof(m)
        if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):raise OSError('RAM probe failed')
        ram=m.availPhys
    else:
        ram=os.sysconf('SC_PAGE_SIZE')*os.sysconf('SC_AVPHYS_PAGES')
    return t,ram
def safe_temp(maximum):
    try: t,ram=thermal()
    except Exception: return False
    return 0<t<maximum and ram>=3*1024**3
def field(o,key,limit,default=None):
    s=o.get(key,default)
    if not isinstance(s,str) or len(s)>limit or (key=='prompt' and not s.strip()): raise Failure(400,'Invalid '+key)
    return s
def shape(o):
    if not isinstance(o,dict) or set(o)-{'prompt','model','width','height','negative_prompt','references'}: raise Failure(400,'Invalid request fields')
    p=field(o,'prompt',6000);m=field(o,'model',30,'flux');neg=field(o,'negative_prompt',2000,'')
    if m not in ('flux','realvisxl'): raise Failure(400,'Invalid model')
    w=o.get('width',768);h=o.get('height',768)
    if type(w) is not int or type(h) is not int or not(256<=w<=1024 and 256<=h<=1024 and w*h<=1024**2): raise Failure(400,'Size must be 256 to 1024')
    refs=o.get('references',[])
    if not isinstance(refs,list) or len(refs)>2 or any(not isinstance(s,str) or len(s)>((MAX_REF+2)//3)*4 for s in refs): raise Failure(400,'At most two reference images <= 10 MiB each')
    return p,m,neg,int(round(w/16))*16,int(round(h/16))*16,refs
def normalize_ref(s,to):
    try:
        b=base64.b64decode(s,validate=True)
        if not b or len(b)>MAX_REF: raise ValueError()
        with Image.open(io.BytesIO(b)) as im:
            if im.format not in ('PNG','JPEG','WEBP') or im.width*im.height>20_000_000: raise ValueError()
            im.thumbnail((1536,1536))
            im.convert('RGB').save(to,format='PNG')
    except Exception: raise Failure(400,'Invalid or oversized reference image')
def graph(prompt,model,negative,w,h,refs,job,tenant):
    g={}
    def n(i,cls,**inputs):g[str(i)]={'class_type':cls,'inputs':inputs}
    def p(i,o=0):return [str(i),o]
    seed=secrets.randbelow(2**31);prefix=tenant+'/'+job
    if model=='realvisxl' and not refs:
        n(1,'CheckpointLoaderSimple',ckpt_name=MODEL_FILES['realvis_checkpoint'])
        n(2,'CLIPTextEncode',clip=p(1,1),text=prompt)
        n(3,'CLIPTextEncode',clip=p(1,1),text=negative or 'cartoon, CGI, distorted objects, text, watermark')
        n(4,'EmptyLatentImage',width=w,height=h,batch_size=1)
        n(5,'KSampler',model=p(1),positive=p(2),negative=p(3),latent_image=p(4),seed=seed,steps=20,cfg=5.5,sampler_name='dpmpp_2m',scheduler='karras',denoise=1)
        n(6,'VAEDecode',samples=p(5),vae=p(1,2))
        n(7,'SaveImage',images=p(6),filename_prefix=prefix);return g
    n(1,'UNETLoader',unet_name=MODEL_FILES['flux_unet'],weight_dtype='default')
    n(2,'CLIPLoader',clip_name=MODEL_FILES['flux_clip'],type='flux2',device='default')
    n(3,'VAELoader',vae_name=MODEL_FILES['flux_vae'])
    n(4,'CLIPTextEncode',clip=p(2),text=prompt)
    n(5,'ConditioningZeroOut',conditioning=p(4));pos=p(4);neg=p(5)
    if refs:
        n(6,'LoadImage',image=refs[0])
        n(7,'ImageScaleToTotalPixels',image=p(6),upscale_method='area',megapixels=0.59,resolution_steps=16)
        n(8,'GetImageSize',image=p(7));n(9,'VAEEncode',pixels=p(7),vae=p(3))
        n(10,'ReferenceLatent',conditioning=pos,latent=p(9));n(11,'ReferenceLatent',conditioning=neg,latent=p(9))
        pos=p(10);neg=p(11);w=p(8);h=p(8,1)
    if len(refs)==2:
        n(12,'LoadImage',image=refs[1]);n(13,'ImageScaleToTotalPixels',image=p(12),upscale_method='area',megapixels=0.45,resolution_steps=16)
        n(14,'VAEEncode',pixels=p(13),vae=p(3));n(15,'ReferenceLatent',conditioning=pos,latent=p(14));n(16,'ReferenceLatent',conditioning=neg,latent=p(14))
        pos=p(15);neg=p(16)
    n(17,'CFGGuider',model=p(1),positive=pos,negative=neg,cfg=1)
    n(18,'RandomNoise',noise_seed=seed);n(19,'KSamplerSelect',sampler_name='euler')
    n(20,'Flux2Scheduler',steps=4,width=w,height=h);n(21,'EmptyFlux2LatentImage',width=w,height=h,batch_size=1)
    n(22,'SamplerCustomAdvanced',noise=p(18),guider=p(17),sampler=p(19),sigmas=p(20),latent_image=p(21))
    n(23,'VAEDecode',samples=p(22),vae=p(3));n(24,'SaveImage',images=p(23),filename_prefix=prefix)
    return g
def cancel(pid):
    # Both operations are scoped to a verified broker-created prompt ID.
    try:call('/queue',{'delete':[pid]})
    except Exception:pass
    try:call('/interrupt',{'prompt_id':pid})
    except Exception:pass
def manifest(tenant,job):
    return JOB_DIR/(tenant+'-'+job+'.json')
def record_job(tenant,job,pid):
    with manifest(tenant,job).open('x',encoding='ascii') as f:
        json.dump({'tenant':tenant,'job':job,'pid':pid},f);f.flush();os.fsync(f.fileno())
def own_present(pid):
    q=call('/queue')
    return any(len(x)>1 and x[1]==pid for key in ('queue_running','queue_pending') for x in q.get(key,[]))
def clean(tenant,job,pid):
    inp,out=directories(tenant)
    # Derive only two potential reference files and UUID-prefixed outputs
    # from the broker's own manifest. Never sweep general ComfyUI folders.
    call('/history',{'delete':[pid]})
    for i in range(2):
        f=inp/(job+'-'+str(i)+'.png');f.unlink(missing_ok=True)
    for f in out.glob(job+'_*'):
        if f.is_file() and re.fullmatch(re.escape(job)+r'_[0-9]+_?\.png',f.name,re.I):f.unlink()
    manifest(tenant,job).unlink(missing_ok=True)
def settle(tenant,job,pid,completed=False):
    if not completed:cancel(pid)
    until=time.monotonic()+SETTLE_WAIT_SECONDS
    while True:
        try:
            if not own_present(pid):
                clean(tenant,job,pid);return True
        except Exception:pass
        if time.monotonic()>=until:return False
        time.sleep(1)
def recover():
    # A crash can only leave broker-created job UUIDs in this private ledger.
    # Retry cleanup if ComfyUI was temporarily unavailable or still cancelling.
    for f in JOB_DIR.glob('*.json'):
        m=re.fullmatch(r'(OpenClawBroker-[A-Za-z0-9][A-Za-z0-9_-]{0,31})-([0-9a-f]{32})\.json',f.name)
        if not m:continue
        tenant,job=m.groups();pid=str(uuid.UUID(job))
        if tenant not in TENANT_NAMES:continue
        try:
            d=json.loads(f.read_text(encoding='ascii'))
            if d!={'tenant':tenant,'job':job,'pid':pid}:continue
            if not settle(tenant,job,pid):return False
        except Exception:return False
    return True
def cleanup_worker():
    while True:
        time.sleep(30)
        if LOCK.acquire(blocking=False):
            try:recover()
            finally:LOCK.release()
def generate(o,tenant):
    prompt,model,negative,w,h,encoded_refs=shape(o)
    tenant_lock=TENANT_LOCKS[tenant]
    if not tenant_lock.acquire(blocking=False):raise Failure(429,'An image is already generating or queued for this account; wait for that result')
    started=time.monotonic(); have_lock=False
    job=uuid.uuid4().hex;pid=str(uuid.UUID(job));refs=[];completed=False;recorded=False
    inp,out=directories(tenant)
    try:
        # One request per account, one actual GPU job globally. A different
        # account can wait briefly in a bounded queue instead of retrying.
        if not LOCK.acquire(timeout=LOCK_WAIT_SECONDS):raise Failure(429,'Other account is using the GPU; queue wait exceeded')
        have_lock=True
        if not recover():raise Failure(503,'Previous temporary job cleanup pending; retry later')
        queue_deadline=started+QUEUE_WAIT_SECONDS
        while True:
            q=call('/queue')
            if not(q.get('queue_running') or q.get('queue_pending')):break
            if time.monotonic()>=queue_deadline:raise Failure(429,'ComfyUI queue is still busy; wait for the existing job')
            time.sleep(min(1.0,max(0,queue_deadline-time.monotonic())))
        if time.monotonic()>=queue_deadline:raise Failure(429,'Image queue wait exceeded; try again when free')
        if not safe_temp(67):raise Failure(503,'GPU cooling or insufficient RAM; retry later')
        record_job(tenant,job,pid);recorded=True
        for i,s in enumerate(encoded_refs):
            f=inp/(job+'-'+str(i)+'.png');refs.append(f);normalize_ref(s,f)
        g=graph(prompt,model,negative,w,h,[tenant+'/'+f.name for f in refs],job,tenant)
        # Keep unrelated clients' images out of this job. Never accept arbitrary graphs.
        response=call('/prompt',{'prompt':g,'client_id':job,'prompt_id':pid})
        if response.get('prompt_id')!=pid:raise Failure(502,'ComfyUI rejected generation')
        deadline=min(time.monotonic()+GENERATION_LIMIT_SECONDS,started+QUEUE_WAIT_SECONDS+GENERATION_LIMIT_SECONDS)
        while time.monotonic()<deadline:
            time.sleep(1.5)
            if not safe_temp(73):
                cancel(pid);raise Failure(503,'Image stopped by GPU temperature or RAM protection')
            history=call('/history/'+pid).get(pid)
            if history:
                if history.get('status',{}).get('status_str')=='error':raise Failure(502,'ComfyUI execution failed')
                images=[img for v in history.get('outputs',{}).values() for img in v.get('images',[])]
                if images:
                    img=images[0];name=img.get('filename','')
                    if img.get('type')!='output' or img.get('subfolder')!=tenant or not re.fullmatch(re.escape(job)+r'_[0-9]+_?\.png',name,re.I):raise Failure(502,'Image ownership validation failed')
                    f=out/name
                    if f.resolve().parent!=out.resolve() or f.stat().st_size>MAX_IMAGE:raise Failure(502,'Image output invalid')
                    data=f.read_bytes()
                    if not data.startswith(b'\x89PNG\r\n\x1a\n'):raise Failure(502,'Invalid PNG output')
                    with Image.open(io.BytesIO(data)) as im:
                        im.thumbnail((640,640));buf=io.BytesIO();im.convert('RGB').save(buf,format='JPEG',quality=78)
                    completed=True
                    return {'image':base64.b64encode(data).decode('ascii'),'preview':base64.b64encode(buf.getvalue()).decode('ascii'),'mime':'image/png','id':job}
        raise Failure(504,'Image generation timed out')
    finally:
        try:
            if recorded and not settle(tenant,job,pid,completed):
                raise Failure(503,'Temporary job cleanup pending; retry later')
        finally:
            if have_lock:LOCK.release()
            tenant_lock.release()
class Server(ThreadingHTTPServer):
    daemon_threads=True
    request_queue_size=8
    allow_reuse_address=True
    def process_request(self,request,address):
        if not HTTP_SLOTS.acquire(blocking=False):self.shutdown_request(request);return
        try:return super().process_request(request,address)
        except Exception:HTTP_SLOTS.release();raise
    def process_request_thread(self,request,address):
        try:super().process_request_thread(request,address)
        finally:HTTP_SLOTS.release()
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def setup(self):super().setup();self.connection.settimeout(20)
    def reply(self,status,data):
        b=json.dumps(data,separators=(',',':')).encode('utf-8')
        self.send_response(status);self.send_header('Content-Type','application/json');self.send_header('Cache-Control','no-store');self.send_header('Content-Length',str(len(b)));self.end_headers();self.wfile.write(b)
    def auth(self):
        scope=TENANTS.get(self.client_address[0])
        if scope is None:raise Failure(403,'Forbidden')
        tenant,token=scope
        if not hmac.compare_digest(self.headers.get('Authorization',''),'Bearer '+token):raise Failure(401,'Unauthorized')
        return tenant
    def do_GET(self):
        try:
            self.auth()
            if self.path!='/health':raise Failure(404,'Not found')
            self.reply(200,{'ok':True,'cool':safe_temp(67)})
        except Failure as e:self.reply(e.status,{'error':e.reason})
    def do_POST(self):
        try:
            tenant=self.auth()
            if self.path!='/v1/generate':raise Failure(404,'Not found')
            if self.headers.get('Transfer-Encoding') or self.headers.get('Content-Type','').split(';')[0]!='application/json':raise Failure(400,'Expected JSON')
            length=int(self.headers.get('Content-Length','0'))
            if not 0<length<=MAX_BODY:raise Failure(413,'Request too large')
            body=json.loads(self.rfile.read(length));self.connection.settimeout(30)
            result=generate(body,tenant);self.reply(200,result)
        except Failure as e:self.reply(e.status,{'error':e.reason})
        except (ValueError,TypeError):self.reply(400,{'error':'Invalid request'})
        except (BrokenPipeError,ConnectionResetError):pass
        except Exception:self.reply(502,{'error':'Local generation unavailable'})
def main():
    parser=argparse.ArgumentParser(description='Restricted source-bound OpenClaw ComfyUI broker')
    parser.add_argument('--config',default=os.getenv('COMFY_BROKER_CONFIG'),help='absolute path to private operator JSON config')
    args=parser.parse_args()
    if not args.config:parser.error('--config or COMFY_BROKER_CONFIG is required')
    configure(args.config)
    load_image_runtime()
    JOB_DIR.mkdir(mode=0o700,exist_ok=True)
    if JOB_DIR.is_symlink() or not JOB_DIR.is_dir():raise ValueError('Unsafe broker job ledger directory')
    for tenant in TENANT_NAMES:
        inp,out=directories(tenant)
        for directory in (inp,out):
            directory.mkdir(exist_ok=True)
            if directory.is_symlink() or not directory.is_dir() or directory.resolve()!=directory:raise ValueError('Unsafe tenant directory')
    recover()
    threading.Thread(target=cleanup_worker,daemon=True).start()
    s=Server(LISTEN,Handler)
    c=ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER);c.minimum_version=ssl.TLSVersion.TLSv1_2
    c.load_cert_chain(str(CERT_FILE),str(KEY_FILE))
    s.socket=c.wrap_socket(s.socket,server_side=True)
    s.serve_forever()
if __name__=='__main__':main()
