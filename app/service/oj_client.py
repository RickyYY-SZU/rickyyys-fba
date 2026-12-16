"""Only the isolated judge receives source code; never execute in API or Worker."""
import json
from urllib.request import Request, urlopen
from app.core.config import settings
from app.oj_catalog import decode_submission, VERDICTS


def judge_submission(text):
    data = decode_submission(text)
    if len(settings.oj_judge_token) < 32 or settings.oj_judge_token.startswith('CHANGE_ME'):
        raise RuntimeError('judge token missing')
    req = Request(settings.oj_judge_url.rstrip('/') + '/judge',
                  data=json.dumps(data).encode(),
                  headers={'Authorization': 'Bearer ' + settings.oj_judge_token,
                           'Content-Type': 'application/json'}, method='POST')
    with urlopen(req, timeout=180) as response:
        result = json.loads(response.read(8193))
    if (result.get('verdict') not in VERDICTS or result.get('problem_id') != data['problem_id']
            or result.get('version') != data['version'] or type(result.get('passed')) is not int
            or type(result.get('total')) is not int or not 0 <= result['passed'] <= result['total'] <= 10
            or result['total'] == 0 or (result['verdict'] == 'AC') != (result['passed'] == result['total'])):
        raise RuntimeError('invalid judge response')
    return {'judge': {k: result[k] for k in ('problem_id', 'version', 'verdict', 'passed', 'total')}}
