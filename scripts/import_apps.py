"""Import local APPS files; never run dataset solutions during import."""
import argparse
import json
from pathlib import Path
from app.oj_catalog import load_catalog, MAX_OUTPUT, MAX_CASES


def stdin_stdout_compatible(io):
    if not isinstance(io, dict) or io.get('fn_name'):
        return False
    ins, outs = io.get('inputs'), io.get('outputs')
    if not isinstance(ins, list) or not isinstance(outs, list) or len(ins) != len(outs) or len(ins) < 2:
        return False
    cases = list(zip(ins[:MAX_CASES], outs[:MAX_CASES]))
    return all(isinstance(i, str) and isinstance(o, str)
               and max(len(i.encode()), len(o.encode())) <= MAX_OUTPUT for i, o in cases)


def convert(pid, desc, io, difficulty, source):
    if not stdin_stdout_compatible(io) or not isinstance(desc, str) or not 1 <= len(desc) <= 40000:
        return None
    ins, outs = io['inputs'], io['outputs']
    cases = list(zip(ins[:MAX_CASES], outs[:MAX_CASES]))
    tests = [{'input': i, 'output': o} for i,o in cases]
    return {'id':pid,'title':f'APPS {pid}', 'description':desc,'difficulty':str(difficulty)[:32] or 'Dataset',
            'examples':tests[:1],'tests':tests,'source':source}


def records(source, split):
    if source == 'hf':
        from datasets import load_dataset
        for row in load_dataset('codeparrot/apps', split=split, streaming=True):
            try:
                if row.get('starter_code'): continue
                pid=str(row['problem_id']); io=json.loads(row['input_output']); desc=row['question']
                sols=json.loads(row.get('solutions') or '[]')
                yield f'apps-{split}-{pid}', desc, io, row.get('difficulty','Dataset'), f'APPS/{split}/{pid}', sols
            except (ValueError,KeyError,TypeError): continue
    else:
        for d in sorted(Path(source).iterdir()):
            if not d.is_dir() or not d.name.isdecimal(): continue
            try:
                if (d/'starter_code.py').exists() and (d/'starter_code.py').read_text().strip(): continue
                io=json.loads((d/'input_output.json').read_text());desc=(d/'question.txt').read_text()
                if not stdin_stdout_compatible(io) or not 1 <= len(desc) <= 40000: continue
                meta=json.loads((d/'metadata.json').read_text()) if (d/'metadata.json').exists() else {}
                sols=json.loads((d/'solutions.json').read_text()) if (d/'solutions.json').exists() else []
                yield f'apps-{split}-{d.name}',desc,io,meta.get('difficulty','Dataset'),f'APPS/{split}/{d.name}',sols
            except (OSError,ValueError,KeyError,TypeError):continue


def main():
    p=argparse.ArgumentParser();p.add_argument('source',help='APPS train/test directory or hf');p.add_argument('--split',choices=['train','test'],default='train');p.add_argument('--limit',type=int,default=100);p.add_argument('--out',type=Path,default=Path('data/apps_problems.json'));p.add_argument('--refs',type=Path,default=Path('data/raw/apps_reference_solutions.json'));a=p.parse_args()
    if not 1<=a.limit<=1000:p.error('limit 1..1000')
    rows=[];refs={}
    for pid,desc,io,diff,source,sols in records(a.source,a.split):
        row=convert(pid,desc,io,diff,source)
        if row:
            rows.append(row);refs[pid]=[s for s in sols if isinstance(s,str) and 0<len(s.encode())<=10000 and '\x00' not in s][:3] if isinstance(sols,list) else []
        if len(rows)>=a.limit:break
    if not rows:raise SystemExit('No compatible problems found')
    a.out.parent.mkdir(parents=True,exist_ok=True);a.out.write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n');load_catalog(a.out.resolve())
    a.refs.parent.mkdir(parents=True,exist_ok=True);a.refs.write_text(json.dumps(refs,ensure_ascii=False)+'\n');print(f'Imported {len(rows)} candidate problems; reference solutions saved privately. Must verify before claiming correctness.')
if __name__=='__main__':main()
