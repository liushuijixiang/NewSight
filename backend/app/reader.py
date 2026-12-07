# Inline reader: serve answer content inside NewSight instead of linking out.
# Honesty rule: the official search API only returns a body excerpt, so every
# response states whether the text is a full body or an excerpt.
from __future__ import annotations

import json

from fastapi import HTTPException

from .fingerprint import strip_markup

EXCERPT_NOTICE = '官方搜索接口只返回正文摘要，这里展示的是摘要而非完整回答；完整内容请用“在知乎打开”。'
FULL_NOTICE = '正文来自扩展在知乎页面采集并归一化后的文本，原文格式及图片可能未保留。'


def ensure_schema(db):
    cols = [r['name'] for r in db.query('PRAGMA table_info(answers_seen)')]
    if 'body' not in cols:
        db.execute('ALTER TABLE answers_seen ADD COLUMN body TEXT')


def clean(text):
    return strip_markup(text or '').strip()


def split_decision(raw):
    parts = (raw or 'hold|').split('|')
    kind = parts[0]
    reason = parts[1] if len(parts) > 1 else ''
    return kind, reason


def external_for(db, topic_id):
    sql = ('SELECT event_id, title, source_name, source_url, importance, decision, '
           'zhihu_covered, data_source FROM external_events '
           'WHERE linked_topic=? ORDER BY importance DESC')
    rows = db.query(sql, (topic_id,))
    for r in rows:
        kind, reason = split_decision(r.pop('decision'))
        r['decision_kind'] = kind
        r['decision_reason'] = reason
    return rows


def read_state(memory, answer_id):
    row = memory.get(answer_id)
    if row is None:
        return None
    keys = ('first_read_at', 'last_read_at', 'read_count', 'update_state',
            'last_change_kind', 'last_change_reason', 'hidden')
    return {k: row.get(k) for k in keys}


ZHIDA_NOTICE = ('以下为知乎「直答」官方接口针对该问题生成的完整回答，'
                '不是原回答的逐字正文；原文请用“在知乎打开”。')


def expand_with_zhida(client, title: str) -> str:
    """Use the official 直答 API to produce a full answer when only an excerpt
    is available. This is a sanctioned endpoint, not web scraping."""
    q = (title or '').replace(' - 知乎', '').strip()
    if not q:
        return ''
    prompt = ('请就「%s」这个知乎问题，给出一篇结构完整、有依据的中文回答，'
              '包含关键数据、分点论述与结论，不要寒暄或自我介绍。' % q)
    res = client.zhida(prompt, model='zhida-fast-1p5')
    if not res.ok or not res.data:
        return ''
    try:
        return (res.data['choices'][0]['message'].get('content') or '').strip()
    except (KeyError, IndexError, TypeError):
        return ''


def register(app, db, memory, topics, client=None):
    ensure_schema(db)

    @app.get('/api/answer/{answer_id}')
    def get_answer(answer_id: str, expand: bool = False):
        row = db.query_one('SELECT * FROM answers_seen WHERE answer_id=?', (answer_id,))
        if row is None:
            raise HTTPException(404, 'answer not found')
        stored = row.get('body') or ''
        generated_body = stored.startswith('[zhida]')
        full = clean(stored) if not generated_body else ''
        source_kind = 'body' if full else 'excerpt'

        # On demand, synthesise a full answer via 直答 when we only hold an excerpt.
        if not full and expand and client is not None:
            generated = stored[len('[zhida]'):] if generated_body else expand_with_zhida(client, row.get('title') or '')
            if generated:
                db.execute(
                    "UPDATE answers_seen SET body=? WHERE answer_id=?",
                    ('[zhida]' + generated, answer_id))
                full = generated
                source_kind = 'zhida'

        text = full or clean(row.get('excerpt'))
        notice = {'zhida': ZHIDA_NOTICE, 'body': FULL_NOTICE}.get(source_kind, EXCERPT_NOTICE)
        detail = json.loads(row['quality_detail']) if row.get('quality_detail') else {}
        topic_id = row.get('topic_id') or row.get('question_id') or ''
        topic = topics.get(topic_id) if topic_id else None
        return {
            'answer_id': answer_id,
            'title': row.get('title'),
            'author': row.get('author'),
            'url': row.get('url'),
            'text': text,
            'original_excerpt': clean(row.get('excerpt')),
            'is_excerpt': source_kind == 'excerpt',
            'content_kind': source_kind,
            'can_expand': source_kind == 'excerpt' and client is not None,
            'notice': notice,
            'votes': row.get('vote_count'),
            'comments': row.get('comment_count'),
            'created_at': row.get('created_at'),
            'data_source': row.get('data_source'),
            'quality': row.get('quality'),
            'quality_grade': row.get('quality_grade'),
            'quality_detail': detail,
            'topic': topic,
            'external_events': external_for(db, topic_id),
            'read': read_state(memory, answer_id),
        }
