def test_demo_static_and_api_routes(client):
    response = client.get('/')
    assert response.status_code == 200
    assert '任务管理台' in response.text
    assert response.headers['X-Request-ID']
    for path, marker in [('/styles.css', '.workspace'), ('/app.js', '/api/v1')]:
        response = client.get(path)
        assert response.status_code == 200
        assert marker in response.text
    assert client.get('/docs').status_code == 200
    assert client.get('/health').json() == {'status': 'ok'}
    assert client.get('/api/v1/tasks').status_code == 401
