"""Local development judge. Run on a dedicated trusted Docker host, not in API/worker.
Linux/WSL recommended. Never expose to public internet. No Docker socket in job containers.
"""
import argparse, hmac, json, os, selectors, subprocess, tempfile, time, uuid
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import BoundedSemaphore
from app.oj_catalog import load_catalog, version, decode_submission, PREFIX
from dotenv import load_dotenv
load_dotenv()

ROOT = Path(__file__).resolve().parents[1]
IMAGE = os.environ.get('OJ_IMAGE', 'python:3.12-slim')
OUTPUT_LIMIT = 65536
MAX_BODY = 65536
CASE_TIMEOUT = 5
MAX_CASES = 10

def normalize(s):
    return '\n'.join(line.rstrip() for line in s.strip().splitlines())

def run_case(code, case):
    name='fba-oj-'+uuid.uuid4().hex
    cmd=['docker','run','--rm','--pull=never','--name',name,'--network=none','--read-only',
         '--cap-drop=ALL','--security-opt=no-new-privileges','--user=65534:65534',
         '--memory=128m','--memory-swap=128m','--cpus=0.5','--pids-limit=32',
         '--ulimit','nofile=64:64','--tmpfs','/tmp:rw,noexec,nosuid,nodev,size=16m',
         '--log-driver=none','-i',IMAGE,'python','-I','-B','-c',code]
    # No host bind mounts, no Docker socket inside the sandbox. Never use shell=True.
    with tempfile.TemporaryFile() as inp:
        inp.write(case['input'].encode()); inp.seek(0)
        proc=subprocess.Popen(cmd,stdin=inp,stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        verdict=None; output=bytearray(); errors=bytearray(); start=time.monotonic()
        try:
            with selectors.DefaultSelector() as sel:
                sel.register(proc.stdout,selectors.EVENT_READ,output)
                sel.register(proc.stderr,selectors.EVENT_READ,errors)
                while sel.get_map():
                    left=CASE_TIMEOUT-(time.monotonic()-start)
                    if left<=0: verdict='TLE'; break
                    for key,_ in sel.select(left):
                        chunk=os.read(key.fileobj.fileno(),8192)
                        if not chunk: sel.unregister(key.fileobj); continue
                        key.data.extend(chunk)
                        if len(output)+len(errors)>OUTPUT_LIMIT: verdict='OLE'; break
                    if verdict: break
            if not verdict:
                try: rc=proc.wait(timeout=max(.01,CASE_TIMEOUT-(time.monotonic()-start)))
                except subprocess.TimeoutExpired: verdict='TLE'
                else:
                    if rc in (125,126,127): raise RuntimeError('Docker infrastructure failed')
                    verdict='RE' if rc else ('AC' if normalize(output.decode('utf-8',errors='replace'))==normalize(case['output']) else 'WA')
        finally:
            if proc.poll() is None: proc.kill()
            proc.wait()
            try:
                subprocess.run(['docker','rm','-f',name],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,timeout=10)
            finally:
                proc.stdout.close(); proc.stderr.close()
        return verdict

def judge(payload,catalog,runner=run_case):
    data=decode_submission(PREFIX+json.dumps(payload))
    pid,code=data['problem_id'],data['code']
    if pid not in catalog or version(catalog[pid]) != data['version']:
        raise ValueError('unknown problem or catalog version mismatch')
    cases=catalog[pid]['tests']; passed=0; verdict='AC'
    for case in cases:
        verdict=runner(code,case)
        if verdict!='AC': break
        passed+=1
    # Do not return hidden test content, stdout or stderr to clients.
    return {'problem_id':pid,'verdict':verdict,'passed':passed,'total':len(cases),'language':'python3','version':data['version']}

def main():
    p=argparse.ArgumentParser(); p.add_argument('--bind',default='127.0.0.1'); p.add_argument('--port',type=int,default=8091); p.add_argument('--catalog',type=Path,default=Path(os.environ.get('OJ_CATALOG_PATH',ROOT/'data/oj_problems.json'))); p.add_argument('--concurrency',type=int,default=2); a=p.parse_args()
    if not 1<=a.concurrency<=8:p.error('concurrency must be 1..8')
    if a.bind != '127.0.0.1': p.error('Judge must bind loopback only')
    token=os.environ.get('OJ_JUDGE_TOKEN','')
    if len(token)<32 or token.startswith('CHANGE_ME'): p.error('Set OJ_JUDGE_TOKEN to a random secret of at least 32 characters')
    if os.name!='posix': p.error('Use Linux/WSL for Docker pipe handling')
    subprocess.run(['docker','image','inspect',IMAGE],check=True,stdout=subprocess.DEVNULL)
    catalog=load_catalog(a.catalog.resolve())
    slots=BoundedSemaphore(a.concurrency)
    class Handler(BaseHTTPRequestHandler):
        def reply(self,status,obj):
            body=json.dumps(obj).encode(); self.send_response(status); self.send_header('Content-Type','application/json'); self.send_header('Content-Length',str(len(body))); self.end_headers(); self.wfile.write(body)
        def do_POST(self):
            if self.path!='/judge': return self.reply(404,{'error':'not found'})
            if not hmac.compare_digest(self.headers.get('Authorization','').encode(),('Bearer '+token).encode()): return self.reply(401,{'error':'unauthorized'})
            try:
                self.connection.settimeout(10)
                n=int(self.headers.get('Content-Length','0'))
                if not 0<n<=MAX_BODY: raise ValueError('bad body')
                payload=json.loads(self.rfile.read(n))
                if not slots.acquire(blocking=False): return self.reply(503,{'error':'judge busy'})
                try: result=judge(payload,catalog)
                finally: slots.release()
            except (ValueError,KeyError,TypeError): return self.reply(400,{'error':'invalid submission'})
            except Exception: return self.reply(503,{'error':'judge unavailable'})
            return self.reply(200,result)
    ThreadingHTTPServer((a.bind,a.port),Handler).serve_forever()
if __name__=='__main__': main()
