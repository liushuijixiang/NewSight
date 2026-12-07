# P2: reading profile + cross-topic knowledge links.
# Honesty rules:
#   * The profile only re-ranks. It never touches a quality score.
#   * Links are content similarity, not "semantic understanding": the basis field
#     says exactly which signal produced the pair.
from __future__ import annotations

import math
import re

from .fingerprint import _shingles, _simhash, _tokens, hamming, normalize_text

TOKEN_RE = re.compile(r"[a-z][a-z0-9\-]{2,}|[\u4e00-\u9fff]{2,}")
STOP = {
    'the', 'and', 'for', 'with', 'that', 'this', 'from', 'have', 'will', 'are', 'was',
    'not', 'but', 'you', 'your', 'they', 'them', 'their', 'what', 'when', 'why', 'how',
    '一个', '我们', '他们', '这个', '那个', '问题', '回答', '什么', '怎么', '为什么',
    '可以', '就是', '还是', '没有', '已经', '如果', '因为', '所以', '但是', '而且',
    '自己', '这样', '那样', '一些', '很多', '这种', '其实', '然后', '现在', '最近',
    '以及', '或者', '并且', '不是', '可能', '需要', '知道', '觉得', '认为',
}


def terms(text):
    out = []
    for tok in TOKEN_RE.findall(normalize_text(text)):
        if tok in STOP or len(tok) < 2:
            continue
        if tok.isascii() and tok.isdigit():
            continue
        out.append(tok)
    return out


def build_profile(db, read_limit=200, top_n=18, min_docs=3):
    rows = db.query(
        'SELECT question_title, summary, normalized_body FROM read_answers '
        'WHERE normalized_body IS NOT NULL ORDER BY last_read_at DESC LIMIT ?',
        (read_limit,))
    read_count = len(rows)
    if read_count < min_docs:
        return {
            'read_count': read_count,
            'interests': [],
            'confidence': '样本不足（少于 %d 条已读），暂不生成画像' % min_docs,
            'note': '不参与质量评分，也不改变任何回答的质量分。',
        }

    title_freq = {}
    body_freq = {}
    for row in rows:
        title_terms = set(terms(row.get('question_title') or ''))
        body_terms = set(terms(row.get('normalized_body') or '') + terms(row.get('summary') or ''))
        for t in title_terms:
            title_freq[t] = title_freq.get(t, 0) + 1
        for t in body_terms:
            body_freq[t] = body_freq.get(t, 0) + 1

    total = float(read_count)
    scores = {}
    for term, n in body_freq.items():
        idf = math.log((total + 1.0) / (n + 0.5))
        tf = n / total
        title_boost = 1.6 if title_freq.get(term) else 1.0
        scores[term] = tf * idf * title_boost

    ranked = sorted(scores.items(), key=lambda kv: -kv[1])[:top_n]
    max_score = ranked[0][1] if ranked else 1.0
    interests = [
        {'term': t, 'weight': round(s / max_score, 4), 'count': body_freq.get(t, 0)}
        for t, s in ranked
    ]
    confidence = '样本充足（%d 条已读）' % read_count if read_count >= 20 else \
        '样本偏少（%d 条已读），仅供方向参考' % read_count
    return {
        'read_count': read_count,
        'interests': interests,
        'confidence': confidence,
        'note': '只用于排序加成：画像里的词出现在标题/摘要时，该条内容排序略提，质量分不变。',
    }


def profile_boost(profile, text, weight_cap=0.12):
    """Small re-ranking bonus in [0, weight_cap]. Never used inside quality scoring."""
    if not profile or not profile.get('interests'):
        return 0.0
    hay = normalize_text(text)
    if not hay:
        return 0.0
    hits = sum(it['weight'] for it in profile['interests'] if it['term'] in hay)
    total = sum(it['weight'] for it in profile['interests']) or 1.0
    return round(min(weight_cap, weight_cap * (hits / total) * 4.0), 4)


def _answer_meta(db, topic_ids):
    if not topic_ids:
        return {}
    marks = ','.join('?' * len(topic_ids))
    rows = db.query(
        'SELECT answer_id, topic_id, title, excerpt FROM answers_seen '
        'WHERE topic_id IN (%s) ORDER BY quality DESC' % marks, tuple(topic_ids))
    out = {}
    for r in rows:
        out.setdefault(r['topic_id'], r)
    return out


def build_links(db, topic_limit=60, max_pairs=25, sim_floor=0.42, ham_max=10):
    topics = db.query(
        'SELECT topic_id, title, state FROM topics ORDER BY score DESC LIMIT ?',
        (topic_limit,))
    if len(topics) < 2:
        return {'links': [], 'note': '话题数量不足，暂无法建立跨话题关联'}

    meta = _answer_meta(db, [t['topic_id'] for t in topics])
    vectors = {}
    for t in topics:
        base = meta.get(t['topic_id'])
        text = (t['title'] or '') + ' ' + ((base or {}).get('excerpt') or '')
        toks = _tokens(normalize_text(text))
        if len(toks) < 6:
            continue
        vec = _simhash(_shingles(toks))
        vectors[t['topic_id']] = (vec, set(toks), t)

    ids = list(vectors)
    pairs = []
    for i in range(len(ids)):
        for j in range(i + 1, len(ids)):
            va, sa, ta = vectors[ids[i]]
            vb, sb, tb = vectors[ids[j]]
            shared = len(sa & sb)
            if shared < 5:
                continue
            sim = shared / float(min(len(sa), len(sb)))
            ham = hamming(va, vb)
            if sim < sim_floor and ham > ham_max:
                continue
            basis = '共享 %d 个正文词' % shared
            if ham <= ham_max:
                basis += '，SimHash 距离 %d' % ham
            pairs.append({
                'a_topic': ta['topic_id'],
                'a_title': ta['title'],
                'b_topic': tb['topic_id'],
                'b_title': tb['title'],
                'answer_id': (meta.get(tb['topic_id']) or {}).get('answer_id'),
                'similarity': round(min(1.0, sim), 4),
                'basis': basis,
            })

    pairs.sort(key=lambda p: -p['similarity'])
    return {
        'links': pairs[:max_pairs],
        'note': '相似度来自正文词重合与 SimHash 距离，属于内容层面的关联，不是语义推理。',
    }
