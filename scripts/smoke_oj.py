"""Actual HTTP -> Redis/Celery -> Docker judge -> DB round trip. Local host only."""
import argparse, json, os, time
from getpass import getpass
from pathlib import Path
from urllib.parse import urlparse
import httpx


def main():
    p=argparse.ArgumentParser();p.add_argument('--base',default='http://127.0.0.1:8000');p.add_argument('--problem',default='sum-two');p.add_argument('--refs',type=Path,default=Path('data/demo_solutions.json'));p.add_argument('--out',type=Path,default=Path('results/smoke_oj.json'));a=p.parse_args()
    if urlparse(a.base).hostname not in ('127.0.0.1','localhost','::1'):p.error('local only')
    refs=json.loads(a.refs.read_text());code=refs[a.problem];code=code[0] if isinstance(code,list) else code
    with httpx.Client(base_url=a.base.rstrip('/')+'/api/v1',timeout=20,trust_env=False) as c:
        token=os.environ.get('OJ_BENCH_TOKEN')
        if not token:
            r=c.post('auth/login',json={'username':os.environ.get('OJ_BENCH_USER','admin'),'password':os.environ.get('OJ_BENCH_PASSWORD') or getpass('Password: ')});r.raise_for_status();token=r.json()['access_token']
        c.headers['Authorization']='Bearer '+token
        r=c.get('problems/'+a.problem);r.raise_for_status();assert 'tests' not in r.json()
        start=time.perf_counter();r=c.post('submissions',json={'problem_id':a.problem,'code':code});r.raise_for_status();s=r.json();sid=s['id'];assert s['dispatch_confirmed'],f'broker failed; submission {sid}'
        deadline=time.monotonic()+180
        while time.monotonic()<deadline:
            r=c.get(f'submissions/{sid}');r.raise_for_status();s=r.json()
            if s['status'] in ('succeeded','failed'):break
            time.sleep(1)
        r=c.get(f'submissions/{sid}/events');r.raise_for_status();events=[x['action'] for x in r.json()]
        report={'submission_id':sid,'status':s['status'],'result':s['result'],'events':events,'observed_elapsed_seconds':time.perf_counter()-start}
        a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(report,indent=2)+'\n');print(json.dumps(report,indent=2))
        assert s['status']=='succeeded' and s['result']['judge']['verdict']=='AC',report
        assert events==['created','queued','succeeded'],events
        print('Real smoke test passed; use --ids',sid,'for cache benchmark.')
if __name__=='__main__':main()
