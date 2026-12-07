import importlib
import json
import sys
import time

import pytest

NOW = int(time.time())


@pytest.fixture()
def mod(tmp_path, monkeypatch):
    monkeypatch.setenv('NEWSIGHT_DATA_DIR', str(tmp_path / 'data'))
    monkeypatch.setenv('NEWSIGHT_DATA_MODE', 'fixture')
    monkeypatch.delenv('ZHIHU_ACCESS_SECRET', raising=False)
    for name in [m for m in list(sys.modules) if m.startswith('backend.app')]:
        sys.modules.pop(name, None)
    from fastapi.testclient import TestClient
    main = importlib.import_module('backend.app.main')
    return main, TestClient(main.app)


def add_topic(main, tid, title, excerpt, state='ACTIVE', quality=0.7):
    from backend.app.db import now as _now
    main.db.execute(
        'INSERT OR REPLACE INTO topics(topic_id, title, url, origin, state, score, '
        'first_seen_at, last_seen_at, valid_new_answers, known_answers, '
        'read_coverage, avg_quality) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)',
        (tid, title, 'https://www.zhihu.com/question/' + tid, 'hot_list', state, 0.5,
         _now(), _now(), 1, 1, 0.0, quality))
    main.db.execute(
        'INSERT OR REPLACE INTO answers_seen(answer_id, question_id, topic_id, author, '
        'title, url, excerpt, vote_count, comment_count, created_at, quality, '
        'quality_grade, quality_detail, first_seen_at, data_source) '
        'VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)',
        ('a-' + tid, tid, tid, '作者', title, 'https://www.zhihu.com/question/' + tid,
         excerpt, 10, 2, NOW - 3600, quality, 'B', '{}', NOW, 'live'))


def add_read(main, aid, qid, title, body):
    from backend.app.memory import ReadMemory
    from backend.app.quality import Answer
    memory = ReadMemory(main.db)
    memory.record_read(Answer(answer_id=aid, question_id=qid, title=title,
                              excerpt=body, url='u'), body=body)


def test_profile_needs_enough_reads(mod):
    main, client = mod
    data = client.get('/api/profile').json()
    assert data['interests'] == []
    assert '样本不足' in data['confidence']


def test_profile_extracts_terms_and_stays_out_of_quality(mod):
    main, client = mod
    body = ('量子计算 纠错 码 是 关键 瓶颈。量子计算 的 纠错 需要 大量 物理 比特。'
            '量子计算 纠错 方案 目前 有 表面码 与 拓扑 码 两条 路线。')
    for i in range(4):
        add_read(main, 'r%d' % i, 'q%d' % i, '量子计算纠错进展', body)
    data = client.get('/api/profile').json()
    terms = [i['term'] for i in data['interests']]
    assert terms, data
    assert any('量子' in t for t in terms)

    # quality is a pure function of the answer; the profile must not touch it
    from backend.app.config import settings
    from backend.app.quality import Answer, score_answer
    ans = Answer(answer_id='x', question_id='q', title='t', excerpt=body, url='u',
                 author='a', authority='2', votes=5)
    before = score_answer(ans, settings=settings, now_ts=NOW).score
    client.get('/api/profile')
    after = score_answer(ans, settings=settings, now_ts=NOW).score
    assert before == after


def test_profile_boost_is_capped(mod):
    main, _ = mod
    from backend.app.p2 import profile_boost
    prof = {'interests': [{'term': '量子', 'weight': 1.0, 'count': 5}]}
    assert profile_boost(prof, '量子计算') > 0
    assert profile_boost(prof, '量子计算') <= 0.12
    assert profile_boost(prof, '完全无关的文本') == 0.0
    assert profile_boost(None, '量子') == 0.0


def test_feed_rank_exposes_interest_boost(mod):
    main, client = mod
    add_topic(main, 'q1', '量子计算纠错', '量子 纠错 表面码 拓扑 码 物理 比特 方案')
    for i in range(4):
        add_read(main, 'pb%d' % i, 'pq%d' % i, '量子计算讨论', '量子 纠错 表面码 拓扑 码 讨论')
    feed = client.get('/api/feed?mode=all&include_read=true').json()
    item = next(i for i in feed['items'] if i['id'] == 'a-q1')
    assert 'interest_boost' in item['rank_components']
    assert item['rank_components']['interest_boost'] >= 0


def test_links_need_two_topics(mod):
    main, client = mod
    add_topic(main, 'q1', '话题一', '价格 成本 下降 推理 成本 下降 百分之十 数据 报告')
    data = client.get('/api/links').json()
    assert data['links'] == []


def test_links_find_related_topics_with_basis(mod):
    main, client = mod
    shared = '推理 成本 下降 百分之十 数据 报告 显卡 显存 带宽 瓶颈 压测'
    add_topic(main, 'q1', '推理成本为什么下降', shared)
    add_topic(main, 'q2', '显存带宽瓶颈在哪里', shared)
    add_topic(main, 'q3', '足球联赛赛程安排', '足球 联赛 赛程 球队 积分 排名 主客场')
    data = client.get('/api/links').json()
    pairs = {(l['a_topic'], l['b_topic']) for l in data['links']}
    assert ('q1', 'q2') in pairs
    assert not any('q3' in p for p in pairs)
    link = next(l for l in data['links'] if l['a_topic'] == 'q1')
    assert '共享' in link['basis']
    assert link['answer_id']
