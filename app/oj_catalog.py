"""Validated server-side catalog. Never place this file or tests under app/static."""
import hashlib
import json
import re
from pathlib import Path
from functools import lru_cache

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CATALOG = ROOT / 'data/oj_problems.json'
PREFIX = 'FBA_OJ_V1\n'
MAX_CASES = 10
MAX_OUTPUT = 65536
VERDICTS = {'AC', 'WA', 'RE', 'TLE', 'OLE'}


def version(problem):
    return hashlib.sha256(json.dumps(problem, sort_keys=True, ensure_ascii=False,
                                     separators=(',', ':')).encode()).hexdigest()


@lru_cache(maxsize=4)
def load_catalog(path=DEFAULT_CATALOG):
    rows = json.loads(Path(path).read_text(encoding='utf-8'))
    if not isinstance(rows, list) or not rows:
        raise ValueError('empty catalog')
    result = {}
    for p in rows:
        pid = p['id']
        if not isinstance(pid, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', pid) or pid in result:
            raise ValueError('invalid or duplicate problem id')
        for key, limit in [('title', 80), ('difficulty', 32), ('description', 40000)]:
            if not isinstance(p[key], str) or not 1 <= len(p[key]) <= limit:
                raise ValueError(f'invalid {key}: {pid}')
        for key in ('examples', 'tests'):
            cases = p[key]
            if not isinstance(cases, list) or not 1 <= len(cases) <= MAX_CASES:
                raise ValueError('invalid test count')
            for c in cases:
                if set(c) != {'input', 'output'} or any(not isinstance(c[k], str) or len(c[k].encode()) > MAX_OUTPUT for k in c):
                    raise ValueError('invalid case')
        result[pid] = p
    return result


def public_problem(p, *, detail=False):
    result = {k: p[k] for k in ('id', 'title', 'difficulty')}
    if detail:
        result.update({k: p[k] for k in ('description', 'examples')})
        result['version'] = version(p)
    return result


def encode_submission(problem, code):
    return PREFIX + json.dumps({'problem_id': problem['id'], 'version': version(problem), 'code': code}, ensure_ascii=False)


def decode_submission(text):
    if not isinstance(text, str) or not text.startswith(PREFIX):
        raise ValueError('not an OJ submission')
    data = json.loads(text[len(PREFIX):])
    if not isinstance(data, dict) or set(data) != {'problem_id', 'version', 'code'}:
        raise ValueError('bad submission')
    if not isinstance(data['problem_id'], str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', data['problem_id']):
        raise ValueError('invalid id')
    if not isinstance(data['version'], str) or not re.fullmatch('[a-f0-9]{64}', data['version']):
        raise ValueError('invalid version')
    if not isinstance(data['code'], str) or not data['code'].strip() or '\x00' in data['code'] or len(data['code'].encode()) > 10000:
        raise ValueError('invalid code')
    return data
