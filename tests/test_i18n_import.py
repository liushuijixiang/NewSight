import importlib
import sys

import pytest


@pytest.fixture()
def env(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSIGHT_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('NEWSIGHT_DATA_MODE', 'fixture')
    monkeypatch.delenv('ZHIHU_ACCESS_SECRET', raising=False)
    for name in [m for m in list(sys.modules) if m.startswith('backend.app')]:
        sys.modules.pop(name, None)
    from fastapi.testclient import TestClient
    main = importlib.import_module('backend.app.main')
    return main, TestClient(main.app)


def test_cross_language_appends_not_replaces():
    from backend.app.i18n import cross_language_query
    q, translated = cross_language_query('Cloudflare will be fully post-quantum in 2027', 'Cloudflare 2027')
    assert translated is True
    assert 'Cloudflare 2027' in q
    assert '后量子' in q


def test_cross_language_chinese_title_is_untouched():
    from backend.app.i18n import cross_language_query
    q, translated = cross_language_query('国产大模型发布会', '国产 大模型 发布会')
    assert translated is False
    assert q == '国产 大模型 发布会'


def test_cross_language_without_lexicon_falls_back():
    from backend.app.i18n import cross_language_query
    q, translated = cross_language_query('Some Unmapped Thing', 'Some Unmapped')
    assert translated is False
    assert q == 'Some Unmapped'


def test_export_contains_no_secrets(env):
    _, client = env
    client.post('/api/read', json={'answer_id': 'a1', 'question_id': 'q1', 'title': 't',
                                   'url': 'u', 'author': 'x', 'excerpt': 'body'})
    data = client.get('/api/read/export').json()
    assert data['version'] == 1
    assert data['items'][0]['answer_id'] == 'a1'
    blob = str(data)
    for bad in ('z_c0', 'Authorization', 'Bearer', 'cookie'):
        assert bad.lower() not in blob.lower()


def test_import_rejects_bad_rows_atomically(env):
    _, client = env
    resp = client.post('/api/read/import', json={'items': [{'answer_id': 'ok'},
                                                         {'title': 'no id'}]})
    assert resp.status_code == 422
    assert client.get('/api/read').json()['stats']['total'] == 0


def test_import_merges_without_overwriting(env):
    main, client = env
    client.post('/api/read', json={'answer_id': 'a1', 'question_id': 'q1', 'title': '本地',
                                   'url': 'u', 'author': 'x', 'excerpt': 'local body'})
    resp = client.post('/api/read/import', json={
        'items': [{'answer_id': 'a1', 'title': '远程版本'},
                  {'answer_id': 'a2', 'question_id': 'q2', 'title': '新记录'}],
        'source': 'import'}).json()
    assert resp['imported'] == 1
    assert resp['already_present'] == 1
    row = main.db.query_one("SELECT question_title FROM read_answers WHERE answer_id='a1'")
    assert row['question_title'] == '本地'


def test_import_rejects_empty(env):
    _, client = env
    assert client.post('/api/read/import', json={'items': []}).status_code == 422
