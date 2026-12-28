import importlib.util,time,threading,uuid
from pathlib import Path
p=Path(__file__).with_name('broker.py')
spec=importlib.util.spec_from_file_location('broker3',p);m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)
# Tests use generated ephemeral credentials and simulated GPU/backend; never call a real ComfyUI.
import json, tempfile, secrets, sys, copy
tmp=tempfile.TemporaryDirectory()
root=Path(tmp.name).resolve();comfy=root/'comfy';comfy.mkdir();(comfy/'input').mkdir();(comfy/'output').mkdir()
state=root/'state';state.mkdir()
cert=root/'certificate.test';key=root/'private-key.test';cert.write_text('test certificate placeholder');key.write_text('test key placeholder')
ta=root/'token-a';tb=root/'token-b';ta.write_text(secrets.token_hex(32));tb.write_text(secrets.token_hex(32))
config={
 'listen_host':'127.0.0.1','listen_port':18791,'comfy_root':str(comfy),'comfy_port':8188,
 'state_dir':str(state),'certificate_file':str(cert),'private_key_file':str(key),'nvidia_smi':str(Path(sys.executable).resolve()),
 'tenants':[
  {'source_ip':'127.0.0.2','namespace':'OpenClawBroker-a','token_file':str(ta)},
  {'source_ip':'127.0.0.3','namespace':'OpenClawBroker-b','token_file':str(tb)}
 ]}
cfg=root/'config.test.json'
def load(c):
 cfg.write_text(json.dumps(c));m.configure(str(cfg))
load(config)
assert m.COMFY=='http://127.0.0.1:8188' and set(m.TENANT_NAMES)=={'OpenClawBroker-a','OpenClawBroker-b'}
config_tests=1
def reject(mutator):
 global config_tests
 c=copy.deepcopy(config);mutator(c)
 try:load(c)
 except (ValueError,OSError):config_tests+=1
 else:raise AssertionError('unsafe config accepted')
reject(lambda c:c.update(listen_host='0.0.0.0'))
reject(lambda c:c.update(listen_host='8.8.8.8'))
reject(lambda c:c['tenants'][1].update(source_ip=c['tenants'][0]['source_ip']))
reject(lambda c:c['tenants'][1].update(namespace=c['tenants'][0]['namespace']))
reject(lambda c:c['tenants'][1].update(token_file=c['tenants'][0]['token_file']))
reject(lambda c:c['tenants'][1].update(namespace='../outside'))
reject(lambda c:c.update(models={'flux_unet':'../outside.safetensors'}))
reject(lambda c:c.update(state_dir=str(comfy)))
reject(lambda c:c.update(extra_field=True))
load(config)
a={'prompt':'neutral synthetic unit test','width':256,'height':256}
passed=[]
def expect(status,f,fragment=None):
    try:f()
    except m.Failure as e:
        assert e.status==status,(e.status,e.reason)
        if fragment:assert fragment in e.reason,e.reason
    else:raise AssertionError('Expected failure')
def available(lock):
    assert lock.acquire(blocking=False);lock.release()
m.recover=lambda:True
m.call=lambda route,payload=None:{'queue_running':[],'queue_pending':[]}
m.safe_temp=lambda _:False
for i in range(3):expect(503,lambda:m.generate(a,'OpenClawBroker-a'),'GPU cooling')
available(m.LOCK);available(m.TENANT_LOCKS['OpenClawBroker-a']);passed.append('no-cooldown-on-retry')
m.TENANT_LOCKS['OpenClawBroker-a'].acquire()
try:expect(429,lambda:m.generate(a,'OpenClawBroker-a'),'already generating')
finally:m.TENANT_LOCKS['OpenClawBroker-a'].release()
passed.append('same-tenant-no-duplicate')
m.LOCK_WAIT_SECONDS=.05;m.LOCK.acquire()
try:expect(429,lambda:m.generate(a,'OpenClawBroker-b'),'queue wait exceeded')
finally:m.LOCK.release()
available(m.TENANT_LOCKS['OpenClawBroker-b']);passed.append('bounded-global-lock-wait')
m.LOCK_WAIT_SECONDS=.4;m.LOCK.acquire()
threading.Timer(.06,m.LOCK.release).start();start=time.monotonic()
expect(503,lambda:m.generate(a,'OpenClawBroker-b'),'GPU cooling')
assert time.monotonic()-start>=.05
passed.append('different-tenant-waits')
m.QUEUE_WAIT_SECONDS=.04;m.call=lambda route,payload=None:{'queue_running':[[0,'unrelated']],'queue_pending':[]}
expect(429,lambda:m.generate(a,'OpenClawBroker-a'),'queue is still busy')
available(m.LOCK);available(m.TENANT_LOCKS['OpenClawBroker-a']);passed.append('bounded-external-queue')
m.QUEUE_WAIT_SECONDS=1;m.GENERATION_LIMIT_SECONDS=.01;m.safe_temp=lambda _:True
submitted=[];settled=[];entered=threading.Event();finished=[]
def fake_call(route,payload=None):
    if route=='/queue':return {'queue_running':[],'queue_pending':[]}
    if route=='/prompt':
        submitted.append(payload['prompt_id']);entered.set();return {'prompt_id':payload['prompt_id']}
    if route.startswith('/history/'):return {}
    raise AssertionError(route)
m.call=fake_call;m.record_job=lambda *x:None; real_settle=m.settle;m.settle=lambda *x:settled.append(x) or True
def run():
    try:m.generate(a,'OpenClawBroker-a')
    except m.Failure as e:finished.append((e.status,e.reason))
t=threading.Thread(target=run);t.start();assert entered.wait(1)
expect(429,lambda:m.generate(a,'OpenClawBroker-a'),'already generating')
t.join(4);assert not t.is_alive() and len(submitted)==1 and len(settled)==1 and finished[0][0]==504
assert settled[0][2]==submitted[0] and settled[0][3] is False
available(m.LOCK);available(m.TENANT_LOCKS['OpenClawBroker-a']);passed.append('one-submission-and-timeout-finally')
m.settle=real_settle; stopped=[];cleaned=[];m.cancel=lambda pid:stopped.append(pid);m.own_present=lambda pid:False;m.clean=lambda *x:cleaned.append(x);j=uuid.uuid4().hex;pid=str(uuid.UUID(j))
assert m.settle('OpenClawBroker-a',j,pid,False);assert stopped==[pid] and cleaned==[('OpenClawBroker-a',j,pid)]
passed.append('timeout-cancel-and-clean-own-id')
m.SETTLE_WAIT_SECONDS=0;m.own_present=lambda pid:True;cleaned.clear()
assert not m.settle('OpenClawBroker-b',j,pid,False) and not cleaned
passed.append('running-job-not-cleaned-prematurely')
print('PASS',len(passed)+config_tests,'tests:',config_tests,'config,',len(passed),'queue/cleanup:',','.join(passed));tmp.cleanup()
