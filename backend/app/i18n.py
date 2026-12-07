# P2: cross-language radar queries + multi-source read memory.
#
# Cross-language: English heads from Hacker News rarely match Chinese Zhihu
# content by keyword, so we translate the *keywords* we search with. This is a
# curated bilingual lexicon, not a translator: it covers the recurring technical
# vocabulary of our feeds. Unmatched words stay as-is, so a miss degrades to the
# original behaviour instead of producing nonsense.
#
# Every call is labelled so the UI can say whether a query was translated.
from __future__ import annotations

import re

# ordered longest-first at match time so "large language model" beats "model"
LEXICON = {
    'large language model': '大模型',
    'language model': '语言模型',
    'open weight': '开源权重',
    'open weights': '开源权重',
    'quantum': '量子',
    'post-quantum': '后量子',
    'encryption': '加密',
    'cryptography': '密码学',
    'key exchange': '密钥交换',
    'tls': 'TLS',
    'https': 'HTTPS',
    'browser': '浏览器',
    'chrome': 'Chrome',
    'cloudflare': 'Cloudflare',
    'tailscale': 'Tailscale',
    'nvidia': '英伟达',
    'gpu': '显卡',
    'memory bandwidth': '显存带宽',
    'bandwidth': '带宽',
    'chip': '芯片',
    'semiconductor': '半导体',
    'inference': '推理',
    'training': '训练',
    'benchmark': '基准测试',
    'dataset': '数据集',
    'open source': '开源',
    'release': '发布',
    'released': '发布',
    'launch': '发布',
    'model': '模型',
    'agent': '智能体',
    'robotics': '机器人',
    'robot': '机器人',
    'startup': '创业',
    'funding': '融资',
    'acquisition': '收购',
    'regulation': '监管',
    'policy': '政策',
    'tariff': '关税',
    'sanction': '制裁',
    'election': '选举',
    'climate': '气候',
    'energy': '能源',
    'battery': '电池',
    'semiconductor': '半导体',
    'ai': 'AI',
    'llm': '大模型',
}

# words that must never be translated on their own (too generic to help)
NO_TRANSLATE = {'the', 'and', 'for', 'with', 'that', 'this', 'from', 'are', 'was',
                'has', 'had', 'not', 'but', 'you', 'will', 'can', 'how', 'why'}


def _has_cjk(text: str) -> bool:
    return bool(re.search(r'[\u4e00-\u9fff]', text or ''))


def translate_terms(title: str) -> tuple[list[str], bool]:
    """Return (translated keywords, did_translate)."""
    src = (title or '').lower()
    if _has_cjk(src):
        return [], False
    hits = []
    used = src
    for phrase in sorted(LEXICON, key=len, reverse=True):
        if phrase in used:
            hits.append(LEXICON[phrase])
            used = used.replace(phrase, ' ')
    # keep obvious technical tokens verbatim (model names, versions)
    for tok in re.findall(r'[A-Za-z][A-Za-z0-9\-]{2,}\d[A-Za-z0-9\-\.]*', title or ''):
        if tok.lower() not in NO_TRANSLATE:
            hits.append(tok)
    seen, out = set(), []
    for h in hits:
        if h.lower() in seen:
            continue
        seen.add(h.lower())
        out.append(h)
    return out[:6], bool(out)


def cross_language_query(title: str, fallback: str) -> tuple[str, bool]:
    """Zhihu search phrase for an external title.

    Returns (query, translated). The translated term is *appended* to the
    fallback rather than replacing it: Zhihu search matches on either, so keeping
    the original model name ("Qwen4-35B-A3B") preserves recall while the Chinese
    term adds reach for material written in Chinese.
    """
    terms, translated = translate_terms(title)
    if not translated:
        return fallback, False
    joined = ' '.join(terms)
    if not fallback or fallback.lower() == joined.lower():
        return joined[:120].strip(), True
    return (fallback + ' ' + joined)[:120].strip(), True


# ------------------------------------------------------------ multi-source
SOURCE_LABELS = {
    'extension': 'Chrome 扩展',
    'manual': '手动标记',
    'api': '接口写入',
    'fixture': '测试样本',
    'import': '导入',
}


def source_label(source: str) -> str:
    return SOURCE_LABELS.get(source or '', source or '未知来源')


def normalize_import_row(row: dict) -> dict:
    """Validate one row of an exported read-memory file.

    We accept only the fields we own; unknown keys are dropped rather than
    silently persisted. Missing required fields raise ValueError so a bad import
    fails loudly instead of writing partial data.
    """
    if not isinstance(row, dict):
        raise ValueError('每行必须是对象')
    aid = str(row.get('answer_id') or '').strip()
    if not aid:
        raise ValueError('缺少 answer_id')
    qid = str(row.get('question_id') or '').strip()
    body = row.get('body')
    if body is not None and not isinstance(body, str):
        raise ValueError('body 必须是字符串')
    return {
        'answer_id': aid,
        'question_id': qid,
        'title': str(row.get('title') or '')[:300],
        'url': str(row.get('url') or '')[:500],
        'author': str(row.get('author') or '')[:120],
    }
