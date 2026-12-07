import importlib
import sys
import time

import pytest

NOW = int(time.time())
SQL = (
    'INSERT INTO answers_seen(answer_id, question_id, topic_id, author, title, url, '
    'excerpt, vote_count, comment_count, created_at, quality, quality_grade, '
    'quality_detail, first_seen_at, data_source, body) '
    'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)'
)


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSIGHT_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('NEWSIGHT_DATA_MODE', 'fixture')
    monkeypatch.delenv('ZHIHU_ACCESS_SECRET', raising=False)
    for name in [m for m in list(sys.modules) if m.startswith('backend.app')]:
        sys.modules.pop(name, None)
    from fastapi.testclient import TestClient
    main = importlib.import_module('backend.app.main')
    return TestClient(main.app), main


def seed(main, aid, body=None):
    row = (aid, 'q1', 'q1', '作者甲', '测试问题', 'https://www.zhihu.com/question/q1/answer/' + aid,
           '<p>这是摘要正文</p>', 12, 3, NOW - 3600, 0.7, 'B', '{}', NOW, 'live', body)
    main.db.execute(SQL, row)


def test_reader_returns_excerpt_with_notice(env):
    client, main = env
    seed(main, 'a1')
    data = client.get('/api/answer/a1').json()
    assert data['is_excerpt'] is True
    assert '摘要' in data['notice']
    assert data['text'] == '这是摘要正文'
    assert data['url'].startswith('https://www.zhihu.com/')


def test_reader_prefers_full_body_when_present(env):
    client, main = env
    seed(main, 'a2', body='<p>完整正文第一段</p><p>第二段</p>')
    data = client.get('/api/answer/a2').json()
    assert data['is_excerpt'] is False
    assert '完整正文第一段' in data['text']
    assert '扩展' in data['notice']


def test_cached_generated_text_requires_explicit_expansion(env):
    client, main = env
    seed(main, 'generated', body='[zhida]生成的解读')
    original = client.get('/api/answer/generated').json()
    assert original['text'] == '这是摘要正文'
    assert original['content_kind'] == 'excerpt'
    expanded = client.get('/api/answer/generated?expand=1').json()
    assert expanded['text'] == '生成的解读'
    assert expanded['content_kind'] == 'zhida'
    assert expanded['original_excerpt'] == '这是摘要正文'


def test_extension_read_makes_captured_body_available_to_reader(env):
    client, main = env
    seed(main, 'from_extension')
    response = client.post('/api/read', json={
        'answer_id': 'from_extension', 'question_id': 'q1',
        'body': '扩展采集的正文内容', 'source': 'extension',
    })
    assert response.status_code == 200
    data = client.get('/api/answer/from_extension').json()
    assert data['content_kind'] == 'body'
    assert data['text'] == '扩展采集的正文内容'


def test_reader_unknown_answer_is_404(env):
    client, _ = env
    assert client.get('/api/answer/nope').status_code == 404


def test_reader_does_not_mark_read_by_itself(env):
    client, main = env
    seed(main, 'a3')
    data = client.get('/api/answer/a3').json()
    assert data['read'] is None
