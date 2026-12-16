import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.bootstrap import initialize
from app.core.database import Base, engine, SessionLocal
from app.core import cache
from app.oj_catalog import decode_submission, encode_submission, version, load_catalog
from app.service import tasks, processor, oj
from scripts.oj_judge import judge, normalize
from sqlalchemy import select
from app.models import Task, TaskEvent


@pytest.fixture
def ojclient():
    Base.metadata.drop_all(engine)
    initialize('TestAdmin_123')
    with TestClient(app) as c:
        yield c
    Base.metadata.drop_all(engine)


def login(c, username='admin', password='TestAdmin_123'):
    r=c.post('/api/v1/auth/login',json={'username':username,'password':password})
    assert r.status_code == 200
    return {'Authorization':'Bearer '+r.json()['access_token']}


@pytest.fixture
def headers(ojclient):
    return login(ojclient)


@pytest.fixture
def alice(ojclient,headers):
    assert ojclient.post('/api/v1/users',headers=headers,json={'username':'alice','password':'Alice_1234','role':'member'}).status_code==201
    return login(ojclient,'alice','Alice_1234')


BASE='/api/v1/submissions'
CODE='a, b = map(int, input().split())\nprint(a + b)\n'


def submit(c,h,code=CODE,pid='sum-two'):
    r=c.post(BASE,headers=h,json={'problem_id':pid,'code':code})
    assert r.status_code==202,r.text
    return r.json()


def fake_judge(text, verdict='AC'):
    data=decode_submission(text)
    return {'judge':{'problem_id':data['problem_id'],'version':data['version'],'verdict':verdict,'passed':3 if verdict=='AC' else 0,'total':3}}


def test_catalog_no_hidden_cases(ojclient):
    r=ojclient.get('/api/v1/problems?limit=1'); assert r.json()['total']>=3
    p=ojclient.get('/api/v1/problems/sum-two').json()
    assert set(p)=={'id','title','difficulty','description','examples','version'}
    assert len(p['examples'])==1
    assert ojclient.get('/api/v1/problems/bad').status_code==404
    assert ojclient.get('/api/v1/problems?q=not-a-question').json()['total']==0


def test_oj_lifecycle(ojclient,alice,monkeypatch,redis_cache):
    sent=[];monkeypatch.setattr(tasks,'publish',lambda *a:sent.append(a))
    monkeypatch.setattr(processor,'judge_submission',fake_judge)
    s=submit(ojclient,alice); sid=s['id']; assert s['status']=='queued' and s['dispatch_confirmed']
    assert s['code']==CODE
    assert ojclient.get(f'{BASE}/{sid}',headers=alice).json()['status']=='queued'
    assert redis_cache.get(cache.task_key(sid)) is None
    assert processor.process_task(*sent[0])=='succeeded'
    assert processor.process_task(*sent[0])=='ignored'
    detail=ojclient.get(f'{BASE}/{sid}',headers=alice).json()
    assert detail['result']['judge']['verdict']=='AC'
    assert redis_cache.get(cache.task_key(sid)) is not None
    assert ojclient.get(f'{BASE}/{sid}',headers=alice).json()==detail
    assert 'code' not in ojclient.get(BASE,headers=alice).json()[0]
    assert [e['action'] for e in ojclient.get(f'{BASE}/{sid}/events',headers=alice).json()]==['created','queued','succeeded']
    assert ojclient.post(f'{BASE}/{sid}/retry',headers=alice).status_code==409
    assert ojclient.put(f'{BASE}/{sid}',headers=alice,json={'title':'changed'}).status_code==405


def test_auth_owner_cache(ojclient,headers,alice,monkeypatch):
    sent=[];monkeypatch.setattr(tasks,'publish',lambda *a:sent.append(a));monkeypatch.setattr(processor,'judge_submission',fake_judge)
    s=submit(ojclient,headers);sid=s['id'];processor.process_task(*sent[0])
    assert ojclient.get(f'{BASE}/{sid}',headers=alice).status_code==404
    assert ojclient.get(f'{BASE}/{sid}',headers=headers).status_code==200
    assert ojclient.get(f'{BASE}/{sid}',headers=alice).status_code==404
    assert ojclient.get(f'{BASE}/{sid}/events',headers=alice).status_code==404
    assert ojclient.post(f'{BASE}/{sid}/retry',headers=alice).status_code==404
    assert ojclient.get(BASE,headers=alice).json()==[]
    assert ojclient.post(BASE,json={'problem_id':'sum-two','code':CODE}).status_code==401


def test_broker_retry_preserves_id(ojclient,alice,monkeypatch):
    def fail(*a):raise OSError('broker offline')
    monkeypatch.setattr(tasks,'publish',fail)
    s=submit(ojclient,alice); assert not s['dispatch_confirmed']
    with SessionLocal() as db: old=db.get(Task,s['id']).dispatch_id
    sent=[];monkeypatch.setattr(tasks,'publish',lambda *a:sent.append(a))
    r=ojclient.post(f'{BASE}/{s["id"]}/retry',headers=alice)
    assert r.status_code==202 and sent==[(s['id'],old)]


def test_system_failure_retry_and_wrong_answer(ojclient,alice,monkeypatch):
    sent=[];monkeypatch.setattr(tasks,'publish',lambda *a:sent.append(a))
    def fail(_):raise RuntimeError('judge unavailable')
    monkeypatch.setattr(processor,'judge_submission',fail)
    s=submit(ojclient,alice);assert processor.process_task(*sent[0])=='failed'
    r=ojclient.post(f'{BASE}/{s["id"]}/retry',headers=alice); assert r.status_code==202
    assert sent[0]!=sent[1]
    monkeypatch.setattr(processor,'judge_submission',lambda t:fake_judge(t,'WA'))
    assert processor.process_task(*sent[0])=='ignored'
    assert processor.process_task(*sent[1])=='succeeded'
    assert ojclient.get(f'{BASE}/{s["id"]}',headers=alice).json()['result']['judge']['verdict']=='WA'


def test_validation_and_immutable_source(ojclient,alice,monkeypatch):
    monkeypatch.setattr(tasks,'publish',lambda *a:None)
    for payload in [{'problem_id':'sum-two','code':' '},{'problem_id':'sum-two','code':CODE,'owner_id':1},{'problem_id':'sum-two','code':CODE,'language':'cpp'}]:
        assert ojclient.post(BASE,headers=alice,json=payload).status_code==422
    assert ojclient.post(BASE,headers=alice,json={'problem_id':'missing','code':CODE}).status_code==404
    s=submit(ojclient,alice,code='\n    # leading spaces\nprint(1)\n');assert s['code']=='\n    # leading spaces\nprint(1)\n'
    assert ojclient.get(f'{BASE}/{s["id"]}',headers=alice).json()['code']==s['code']


def test_oj_negative_cache_and_sql(ojclient,alice,monkeypatch):
    calls=[]; original=tasks.tasks.get
    def counted(db,sid):calls.append(sid);return original(db,sid)
    monkeypatch.setattr(tasks.tasks,'get',counted)
    for _ in range(4):assert ojclient.get(BASE+'/999999',headers=alice).status_code==404
    assert calls==[999999]


def test_judge_verdicts_without_execution():
    catalog=load_catalog();p=catalog['sum-two'];payload=decode_submission(encode_submission(p,CODE))
    r=judge(payload,catalog,runner=lambda *_:'AC');assert r['passed']==r['total']==3
    for verdict in ['WA','RE','TLE','OLE']:
        r=judge(payload,catalog,runner=lambda *_:verdict);assert r['verdict']==verdict and r['passed']==0
    with pytest.raises(ValueError):judge(dict(payload,version='0'*64),catalog,runner=lambda *_:'AC')
    assert normalize('5\n')==normalize('5  \n')


def test_concurrent_oj_delivery(ojclient,alice,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    from threading import Barrier
    sent=[];monkeypatch.setattr(tasks,'publish',lambda *a:sent.append(a));s=submit(ojclient,alice)
    barrier=Barrier(2,timeout=5)
    def run(t):barrier.wait();return fake_judge(t)
    monkeypatch.setattr(processor,'judge_submission',run)
    with ThreadPoolExecutor(max_workers=2) as pool:
        assert sorted(pool.map(lambda _:processor.process_task(*sent[0]),range(2)))==['ignored','succeeded']
    with SessionLocal() as db:
        assert len(list(db.scalars(select(TaskEvent).where(TaskEvent.task_id==s['id'],TaskEvent.action=='succeeded'))))==1


def test_sql_metric_headers(ojclient,alice,monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings,'benchmark_sql_metrics',True)
    first=ojclient.get(BASE+'/999999',headers=alice);second=ojclient.get(BASE+'/999999',headers=alice)
    assert first.headers['X-Task-Selects']=='1' and second.headers['X-Task-Selects']=='0'
    assert int(first.headers['X-SQL-Selects'])==int(second.headers['X-SQL-Selects'])+1


def test_import_filters():
    from scripts.import_apps import convert
    valid={'inputs':['1','2'],'outputs':['1','2']}
    assert convert('x','desc',valid,'Easy','test')['tests'][1]['output']=='2'
    assert convert('x','desc',dict(valid,fn_name='f'),'Easy','test') is None
    assert convert('x','desc',{'inputs':['1','2'],'outputs':[['1'],['2']]},'Easy','test') is None


def test_cache_disabled(ojclient,alice,monkeypatch):
    from app.core.config import settings
    monkeypatch.setattr(settings,'task_cache_enabled',False)
    monkeypatch.setattr(settings,'benchmark_sql_metrics',True)
    for _ in range(2):assert ojclient.get(BASE+'/999999',headers=alice).headers['X-Task-Selects']=='1'
