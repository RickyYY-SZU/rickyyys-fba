from fastapi.testclient import TestClient
from app.main import app


def test_demo_static_and_api_routes():
    with TestClient(app) as client:
        response = client.get('/')
        assert response.status_code == 200
        assert '在线编程工作台' in response.text
        assert response.headers['X-Request-ID']
        for path, marker in [('/styles.css', '.workspace'), ('/app.js', '/api/v1')]:
            response = client.get(path)
            assert response.status_code == 200 and marker in response.text
        assert client.get('/docs').status_code == 200
        assert client.get('/health').json() == {'status': 'ok'}
        assert client.get('/api/v1/submissions').status_code == 401
        assert client.get('/api/v1/tasks').status_code == 404
        assert client.get('/data/oj_problems.json').status_code == 404
