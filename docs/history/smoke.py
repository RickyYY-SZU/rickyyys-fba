"""真实 API + Celery + Broker 联调：先启动 API 和 Worker，再运行本文件。"""
import json
import time
from getpass import getpass
from urllib.request import Request, urlopen


BASE = 'http://127.0.0.1:8000/api/v1'


def call(method, path, token=None, body=None):
    headers = {'Content-Type': 'application/json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    req = Request(BASE + path, method=method, headers=headers,
                  data=None if body is None else json.dumps(body).encode())
    with urlopen(req, timeout=15) as response:
        return json.load(response)


if __name__ == '__main__':
    token = call('POST', '/auth/login', body={
        'username': 'admin', 'password': getpass('管理员密码：'),
    })['access_token']
    task = call('POST', '/tasks', token, {'title': '联调测试', 'text': 'hello world\nhello'})
    task_id = task['id']
    print('创建任务：', task_id)
    call('POST', f'/tasks/{task_id}/run', token)
    for _ in range(30):
        task = call('GET', f'/tasks/{task_id}', token)
        if task['status'] == 'succeeded':
            assert task['result'] == {'characters': 17, 'words': 3, 'lines': 2}, task
            print('真实 Worker 联调通过：', task['result'])
            break
        if task['status'] == 'failed':
            raise SystemExit(f'任务失败：{task}')
        time.sleep(1)
    else:
        raise SystemExit('30秒内未完成，请检查 Worker、Broker 和数据库。')
