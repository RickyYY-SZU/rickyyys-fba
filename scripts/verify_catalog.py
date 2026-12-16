"""Run known solutions only in configured Docker judge; export verification log and optional accepted subset."""
import argparse,json,time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from app.oj_catalog import load_catalog,encode_submission
from app.service.oj_client import judge_submission


def main():
    p=argparse.ArgumentParser();p.add_argument('--catalog',type=Path,default=Path('data/oj_problems.json'));p.add_argument('--refs',type=Path,default=Path('data/demo_solutions.json'));p.add_argument('--out',type=Path,default=Path('results/catalog_validation.json'));p.add_argument('--accepted-catalog',type=Path);p.add_argument('--offset',type=int,default=0);p.add_argument('--limit',type=int,default=100);p.add_argument('--workers',type=int,default=1);a=p.parse_args()
    if a.offset<0 or not 1<=a.limit<=10000 or not 1<=a.workers<=4:p.error('invalid offset, limit, or workers')
    catalog=load_catalog(a.catalog.resolve());refs=json.loads(a.refs.read_text());results=[];accepted=[]
    items=list(catalog.items())[a.offset:a.offset+a.limit]

    def verify(item):
        pid,problem=item
        codes=refs.get(pid,[]);codes=[codes] if isinstance(codes,str) else codes;attempts=[]
        for code in codes:
            start=time.perf_counter()
            try:r=judge_submission(encode_submission(problem,code))['judge'];attempts.append(dict(verdict=r['verdict'],passed=r['passed'],total=r['total'],seconds=time.perf_counter()-start))
            except Exception as e:attempts.append({'error':type(e).__name__});continue
            if r['verdict']=='AC':return {'problem_id':pid,'attempts':attempts,'accepted':True,'problem':problem}
        return {'problem_id':pid,'attempts':attempts,'accepted':False,'problem':None}

    if a.workers==1:
        verified=[verify(item) for item in items]
        for row in verified:
            print(row['problem_id'],row['attempts'][-1] if row['attempts'] else 'no reference',flush=True)
    else:
        with ThreadPoolExecutor(max_workers=a.workers) as pool:
            verified=list(pool.map(verify,items))
        for row in verified:
            print(row['problem_id'],row['attempts'][-1] if row['attempts'] else 'no reference',flush=True)
    for row in verified:
        results.append({'problem_id':row['problem_id'],'attempts':row['attempts']})
        if row['accepted']:accepted.append(row['problem'])
    a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps({'tested':len(results),'accepted':len(accepted),'offset':a.offset,'workers':a.workers,'results':results},indent=2)+'\n')
    if a.accepted_catalog:
        a.accepted_catalog.parent.mkdir(parents=True,exist_ok=True);a.accepted_catalog.write_text(json.dumps(accepted,ensure_ascii=False,indent=2)+'\n')
    print(f'{len(accepted)}/{len(results)} accepted by this bounded judge; not official APPS score')
if __name__=='__main__':main()
