'use strict';

/* NewSight dashboard. Reading happens in-app: clicking an entry opens the answer
   in the right-hand reader panel instead of navigating to zhihu.com. */

const VIEWS = [
  { id: 'latest', label: '最新发现', hint: '尚未读过、此刻最值得看的内容' },
  { id: 'external', label: '外部热点', hint: '外网先出现、知乎尚未充分覆盖的事件及其站内回答' },
  { id: 'new_answers', label: '新回答', hint: '你还没读过的回答' },
  { id: 'topic_updates', label: '话题更新', hint: '已读回答出现实质更新，或话题被重新激活' },
  { id: 'high_quality', label: '高质量回答', hint: '独立于点赞的质量评估，B 级以上' },
  { id: 'all', label: '全部候选', hint: '含已读内容，用于复核过滤是否合理' },
];

const SORT_LABEL = {
  rank: '综合', freshness: '新鲜度', information_gain: '信息增量',
  quality: '质量', topic: '话题',
};

const STATE_LABEL = {
  NEW: '新发现', ACTIVE: '活跃', STALE: '停滞', EXHAUSTED: '已读尽', REACTIVATED: '重新激活',
};

const DATA_SOURCE_LABEL = {
  live: '真实实时数据', cache: '缓存数据', fixture: '测试样本', unavailable: '不可用',
};

const state = {
  view: 'latest',
  sort: 'rank',
  apiBase: '',
  feed: null,
  digest: null,
  activeId: null,
  activeKind: null,
};

const $ = (sel) => document.querySelector(sel);

function el(tag, props, ...kids) {
  const node = document.createElement(tag);
  const p = props || {};
  for (const key of Object.keys(p)) {
    const val = p[key];
    if (key === 'class') node.className = val;
    else if (key === 'html') node.innerHTML = val;
    else if (key.slice(0, 2) === 'on' && typeof val === 'function') {
      node.addEventListener(key.slice(2), val);
    } else if (val !== null && val !== undefined && val !== false) {
      node.setAttribute(key, val);
    }
  }
  for (const kid of kids.flat()) {
    if (kid === null || kid === undefined || kid === false) continue;
    node.append(kid.nodeType ? kid : document.createTextNode(String(kid)));
  }
  return node;
}

function fmtTime(iso, ts) {
  let d = null;
  if (iso) d = new Date(String(iso).replace(' ', 'T'));
  else if (ts) d = new Date(ts * 1000);
  if (!d || isNaN(d.getTime())) return '时间未知';
  const diff = (Date.now() - d.getTime()) / 1000;
  if (diff < 90) return '刚刚';
  if (diff < 3600) return Math.round(diff / 60) + ' 分钟前';
  if (diff < 86400) return Math.round(diff / 3600) + ' 小时前';
  if (diff < 86400 * 7) return Math.round(diff / 86400) + ' 天前';
  return d.toISOString().slice(0, 10);
}

function gradeClass(g) {
  return (g || '').toLowerCase();
}

async function api(path, opts) {
  opts = opts || {};
  const ctrl = new AbortController();
  const ms = opts.timeout || 20000;
  const timer = setTimeout(() => ctrl.abort(), ms);
  let res;
  try {
    res = await fetch(state.apiBase + path, Object.assign({
      headers: { 'Content-Type': 'application/json' },
      signal: ctrl.signal,
    }, opts));
  } finally {
    clearTimeout(timer);
  }
  let body = {};
  try { body = await res.json(); } catch (e) { body = {}; }
  if (!res.ok && !body.items && !body.answer_id) {
    throw new Error(body.error || body.detail || ('HTTP ' + res.status));
  }
  return body;
}

function toast(msg, ms) {
  const t = $('#toast');
  t.textContent = msg;
  t.classList.add('show');
  clearTimeout(toast._t);
  toast._t = setTimeout(() => t.classList.remove('show'), ms || 2600);
}

function pill(kind) {
  return el('span', { class: 'pill ' + kind }, DATA_SOURCE_LABEL[kind] || kind);
}

/* ------------------------------------------------------------------ nav */
function renderNav() {
  const nav = $('#nav-views');
  nav.replaceChildren(el('p', { class: 'nav-title' }, '视角'));
  VIEWS.forEach((v) => {
    nav.append(el('button', {
      class: 'nav-item',
      'data-view': v.id,
      'aria-current': String(state.view === v.id),
      title: v.hint,
      onclick: () => setView(v.id),
    }, el('span', {}, v.label), el('span', { class: 'count', id: 'cnt-' + v.id }, '')));
  });
  nav.append(el('button', {
    class: 'nav-item',
    'data-view': 'radar',
    'aria-current': String(state.view === 'radar'),
    title: '外部热点扫描结果与判定理由',
    onclick: () => setView('radar'),
  }, el('span', {}, '雷达日志'), el('span', { class: 'count', id: 'cnt-radar' }, '')));

  document.querySelectorAll('[data-view="profile"],[data-view="links"],[data-view="read"],[data-view="filtered"]')
    .forEach((b) => b.addEventListener('click', () => setView(b.dataset.view)));
}

function setView(view) {
  state.view = view;
  const meta = VIEWS.find((v) => v.id === view);
  const titles = {
    radar: ['雷达日志', '外部热点扫描结果与每条的判定理由'],
    profile: ['阅读画像', '从你读过的内容归纳的关注点，仅用于排序加成，不参与质量评分'],
    links: ['知识关联', '基于正文指纹的跨话题相似，帮你发现相邻的知识'],
    read: ['已读与更新', '读过的回答；实质更新会重新浮现'],
    filtered: ['被过滤内容', '已读且无实质更新，已从主列表淡出'],
  };
  const t = meta ? [meta.label, meta.hint] : titles[view] || [view, ''];
  $('#view-title').textContent = t[0];
  $('#view-hint').textContent = t[1] || '';
  document.querySelectorAll('[data-view]').forEach((b) => {
    b.setAttribute('aria-current', String(b.dataset.view === view));
  });
  const feedView = VIEWS.some((v) => v.id === view);
  $('#sort-seg').style.display = feedView ? '' : 'none';
  load();
}

/* --------------------------------------------------------------- loading */
async function load() {
  try {
    if (VIEWS.some((v) => v.id === state.view)) await loadFeed();
    else if (state.view === 'radar') await loadRadar();
    else if (state.view === 'profile') await loadProfile();
    else if (state.view === 'links') await loadLinks();
    else if (state.view === 'read' || state.view === 'filtered') await loadReadList();
    await refreshChrome();
  } catch (err) {
    showError(err);
  }
}

function showError(err) {
  $('#entries').replaceChildren();
  $('#empty').hidden = false;
  $('#empty').innerHTML = '<strong>后端没有响应</strong>' + (err.message || err) +
    '<br/>请确认 <code>uvicorn backend.app.main:app</code> 已在 127.0.0.1:8787 运行。';
}

async function loadFeed() {
  const qs = new URLSearchParams({ mode: state.view, sort: state.sort, limit: '120' });
  // "latest" now excludes read items: once you finish reading something it leaves
  // the main列表 (still visible under 已读与更新). topic_updates keeps read rows
  // because a read answer with a substantive update must resurface there.
  if (state.view === 'all' || state.view === 'topic_updates') qs.set('include_read', 'true');
  state.feed = await api('/api/feed?' + qs.toString());
  renderFeed(state.feed.items || []);
}

async function loadReadList() {
  const data = await api('/api/read?include_hidden=true&limit=200');
  let items = data.items || [];
  if (state.view === 'filtered') items = items.filter((r) => r.hidden);
  renderReadRows(items);
}

/* ------------------------------------------------------------------ feed */
function renderFeed(items) {
  const srcCounts = {};
  items.forEach((i) => { srcCounts[i.data_source] = (srcCounts[i.data_source] || 0) + 1; });
  const notice = $('#notice');
  notice.replaceChildren(el('span', {}, state.feed.total + ' 条候选'));
  Object.keys(srcCounts).forEach((k) => {
    notice.append(el('span', {}, pill(k), ' ' + srcCounts[k]));
  });
  notice.append(el('span', { class: 'push' }));
  notice.append(el('span', {}, '排序 · ' + (SORT_LABEL[state.sort] || state.sort)));

  const list = $('#entries');
  if (!items.length) {
    list.replaceChildren();
    $('#empty').hidden = false;
    $('#empty').innerHTML = '<strong>这个视角暂时是空的</strong>' +
      '先点右上角“同步热榜”，或“扫描外部热点”。';
    return;
  }
  $('#empty').hidden = true;
  list.replaceChildren(...items.map(renderEntry));
  if (state.activeId) markActive(state.activeId);
}

function renderEntry(item) {
  const q = item.quality;
  const read = item.read && item.change_kind !== 'substantive';
  const cls = ['entry'];
  if (read) cls.push('is-read');
  if (item.tags && item.tags.indexOf('updated') >= 0) cls.push('is-updated');
  if (item.tags && item.tags.indexOf('external') >= 0) cls.push('is-external');

  const eyebrow = el('div', { class: 'eyebrow' },
    el('span', {}, item.source),
    item.tags && item.tags.indexOf('uncovered') >= 0
      ? el('span', {}, '· 知乎未收录') : null);

  const meter = el('div', { class: 'meter' },
    el('span', { class: 'q' }, q === null || q === undefined ? '–' : q.toFixed(2)),
    el('span', { class: 'grade ' + gradeClass(item.quality_grade) },
      q === null || q === undefined ? '雷达' : (item.quality_grade || '')),
    el('span', { class: 'bar' }, el('i', { style: 'width:' + Math.round((q || 0) * 100) + '%' })));

  const meta = el('div', { class: 'meta' },
    el('span', {}, fmtTime(item.published_at_iso, item.published_at)),
    item.author ? [el('span', { class: 'dot' }), el('span', {}, item.author)] : null,
    item.votes ? [el('span', { class: 'dot' }), el('span', {}, '赞同 ' + item.votes)] : null,
    item.topic_state ? [el('span', { class: 'dot' }),
      el('span', { class: 'state ' + item.topic_state }, item.topic_state_label || STATE_LABEL[item.topic_state] || item.topic_state)] : null,
    item.read ? [el('span', { class: 'dot' }),
      el('b', {}, item.change_kind === 'substantive' ? '已读·有新版本' : '已读')] : null,
    el('span', { class: 'push' }),
    el('div', { class: 'row-actions' },
      item.read
        ? el('button', {
            title: '恢复到热榜',
            onclick: (e) => { e.stopPropagation(); toggleRead(item.id, true); },
          }, '恢复')
        : el('button', {
            title: '标记已读并折叠',
            onclick: (e) => { e.stopPropagation(); markRead(item); },
          }, '标为已读')));

  const why = el('div', { class: 'why' }, el('span', { class: 'label' }, '为什么'));
  (item.reasons || []).slice(0, 3).forEach((r) => why.append(el('span', { class: 'r' }, r)));

  const body = el('div', {},
    eyebrow,
    el('h2', {}, item.title || '(无标题)'),
    item.excerpt ? el('p', { class: 'excerpt' }, item.excerpt) : null,
    meta,
    why);

  const row = el('li', {
    class: cls.join(' '),
    'data-id': item.id,
    tabindex: '0',
    role: 'button',
    onclick: () => openReader(item),
    onkeydown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); openReader(item); } },
  }, meter, body);
  return row;
}

function markActive(id) {
  document.querySelectorAll('.entry.is-active').forEach((n) => n.classList.remove('is-active'));
  const node = document.querySelector('.entry[data-id="' + cssEscape(id) + '"]');
  if (node) node.classList.add('is-active');
}

function cssEscape(s) {
  if (window.CSS && CSS.escape) return CSS.escape(s);
  return String(s).replace(/["\\]/g, '\\$&');
}

/* ------------------------------------------------------- in-app reader */
async function openReader(item) {
  // Switching to a new entry: the previous one has been read, so drop it from the
  // main list and pull in fresh content (including external radar hits).
  const prevId = state.activeId;
  state.activeId = item.id;
  state.activeKind = item.kind;
  markActive(item.id);
  document.querySelector('.shell').classList.remove('no-reader');
  const doc = $('#reader-doc');
  doc.hidden = false;
  doc.innerHTML = '<p class="doc-notice">正在载入正文…（摘要之外会用直答补全完整回答）</p>';
  try {
    if (item.kind === 'external') await renderExternalReader(item);
    else await renderAnswerReader(item.id);
    // The just-opened item is removed from the list by recordReadSilently;
    // pull fresh content (incl. radar) only if the list has shrunk a lot.
    if (prevId && prevId !== item.id &&
        document.querySelectorAll('.entry').length <= 3) {
      reloadListPreservingReader();
    }
  } catch (err) {
    doc.innerHTML = '';
    doc.append(readerBack());
    doc.append(el('p', { class: 'doc-notice' }, '载入失败：' + (err.message || err)));
  }
}

// Re-fetch the current view so a just-read entry leaves the list and any new
// radar content appears, without collapsing the open reader panel.
async function reloadListPreservingReader() {
  const keepId = state.activeId;
  const keepKind = state.activeKind;
  try {
    if (VIEWS.some((v) => v.id === state.view)) await loadFeed();
    else if (state.view === 'radar') await loadRadar();
    else if (state.view === 'read' || state.view === 'filtered') await loadReadList();
    await refreshChrome();
  } catch (e) { /* keep reader intact on refresh failure */ }
  state.activeId = keepId;
  state.activeKind = keepKind;
  markActive(keepId);
}

function readerBack() {
  return el('button', {
    class: 'doc-back',
    onclick: closeReader,
  }, '← 返回列表');
}

function closeReader() {
  state.activeId = null;
  $('#reader-doc').hidden = true;
  $('#reader-empty').hidden = false;
  document.querySelectorAll('.entry.is-active').forEach((n) => n.classList.remove('is-active'));
}

async function renderAnswerReader(answerId) {
  // expand=1: if we only hold an excerpt, the backend synthesises a full answer
  // via the official 直答 API. If that is slow or fails, fall back to the excerpt
  // so the panel always shows something instead of hanging on "loading".
  let data;
  try {
    data = await api('/api/answer/' + encodeURIComponent(answerId) + '?expand=1',
      { timeout: 18000 });
  } catch (e) {
    data = await api('/api/answer/' + encodeURIComponent(answerId), { timeout: 8000 });
  }
  const doc = $('#reader-doc');
  doc.innerHTML = '';
  doc.append(readerBack());

  const badges = el('div', { class: 'doc-badges' }, pill(data.data_source || 'live'));
  if (data.quality !== null && data.quality !== undefined) {
    badges.append(el('span', { class: 'pill soft' },
      '质量 ' + data.quality.toFixed(2) + (data.quality_grade ? ' · ' + data.quality_grade : '')));
  }
  if (data.read) badges.append(el('span', { class: 'pill soft' }, '已读 ' + (data.read.read_count || 1) + ' 次'));
  doc.append(badges);

  doc.append(el('h1', { class: 'doc-title' }, data.title || '(无标题)'));

  const byline = el('div', { class: 'doc-byline' });
  if (data.author) byline.append(el('b', {}, data.author));
  if (data.created_at) { byline.append(el('span', { class: 'dot' })); byline.append(el('span', {}, fmtTime(null, data.created_at))); }
  if (data.votes) { byline.append(el('span', { class: 'dot' })); byline.append(el('span', {}, '赞同 ' + data.votes)); }
  if (data.topic && data.topic.state) {
    byline.append(el('span', { class: 'dot' }));
    byline.append(el('span', { class: 'state ' + data.topic.state }, STATE_LABEL[data.topic.state] || data.topic.state));
  }
  doc.append(byline);

  doc.append(el('div', { class: 'doc-notice' + (data.is_excerpt ? '' : ' full') }, data.notice || ''));
  doc.append(renderBodyText(data.text));

  if (data.quality_detail && data.quality_detail.features) {
    doc.append(renderScoreBlock(data.quality_detail));
  }
  if (data.external_events && data.external_events.length) {
    doc.append(renderLinkedEvents(data.external_events));
  }
  doc.append(renderReaderFoot(data));

  // opening an answer counts as reading it
  recordReadSilently(data);
}

function escapeHtml(s) {
  return String(s)
    .replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;');
}

// Inline markdown: **bold**, *italic*, `code`, [text](url). Input is escaped
// first, so no raw HTML from the source can execute.
function mdInline(raw) {
  let s = escapeHtml(raw);
  s = s.replace(/\[([^\]]+)\]\((https?:\/\/[^\s)]+)\)/g,
    '<a href="$2" target="_blank" rel="noreferrer">$1</a>');
  s = s.replace(/`([^`]+)`/g, '<code>$1</code>');
  s = s.replace(/\*\*([^*]+)\*\*/g, '<strong>$1</strong>');
  s = s.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, '$1<em>$2</em>');
  // bare urls
  s = s.replace(/(^|[\s(])((https?:\/\/)[^\s)]+)/g,
    '$1<a href="$2" target="_blank" rel="noreferrer">$2</a>');
  return s;
}

// Block-level markdown -> HTML. Handles #/##/### headings, -/*/1. lists,
// > quotes, --- rules, and paragraphs. Deliberately small; the 直答 output only
// uses this subset.
function renderBodyText(text) {
  const wrap = el('div', { class: 'doc-body' });
  const src = String(text || '').trim();
  if (!src) {
    wrap.append(el('p', {}, '（没有可展示的正文）'));
    return wrap;
  }
  const lines = src.split(/\r?\n/);
  let html = '';
  let list = null; // 'ul' | 'ol' | null

  const closeList = () => { if (list) { html += '</' + list + '>'; list = null; } };

  for (let raw of lines) {
    const line = raw.replace(/\s+$/, '');
    if (!line.trim()) { closeList(); continue; }

    let m;
    if ((m = line.match(/^(#{1,4})\s+(.*)$/))) {
      closeList();
      const lvl = Math.min(4, m[1].length) + 1; // h2..h5 inside the doc
      html += '<h' + lvl + '>' + mdInline(m[2]) + '</h' + lvl + '>';
      continue;
    }
    if (/^(-{3,}|\*{3,}|_{3,})$/.test(line.trim())) { closeList(); html += '<hr/>'; continue; }
    if ((m = line.match(/^\s*>\s?(.*)$/))) {
      closeList();
      html += '<blockquote>' + mdInline(m[1]) + '</blockquote>';
      continue;
    }
    if ((m = line.match(/^\s*[-*+]\s+(.*)$/))) {
      if (list !== 'ul') { closeList(); html += '<ul>'; list = 'ul'; }
      html += '<li>' + mdInline(m[1]) + '</li>';
      continue;
    }
    if ((m = line.match(/^\s*\d+[.)]\s+(.*)$/))) {
      if (list !== 'ol') { closeList(); html += '<ol>'; list = 'ol'; }
      html += '<li>' + mdInline(m[1]) + '</li>';
      continue;
    }
    closeList();
    html += '<p>' + mdInline(line.trim()) + '</p>';
  }
  closeList();
  wrap.innerHTML = html;
  return wrap;
}

function renderReaderFoot(data) {
  const foot = el('div', { class: 'doc-foot' });
  if (data.can_expand) {
    foot.append(el('button', {
      class: 'btn primary',
      onclick: async (e) => {
        const btn = e.currentTarget;
        btn.disabled = true; btn.textContent = '直答生成中…';
        try { await renderAnswerReader(data.answer_id); }
        catch (err) { toast('展开失败：' + err.message); btn.disabled = false; btn.textContent = '用直答展开全文'; }
      },
    }, '用直答展开全文'));
  }
  if (data.read) {
    foot.append(el('button', {
      class: 'btn',
      onclick: () => toggleRead(data.answer_id, false),
    }, '重新折叠'));
  }
  if (data.url) {
    foot.append(el('a', {
      class: 'btn ghost',
      href: data.url,
      target: '_blank',
      rel: 'noreferrer',
    }, '在知乎打开 ↗'));
  }
  return foot;
}

/* -------------------------------------------------- external hot item */
async function renderExternalReader(item) {
  // The external row links to a Zhihu answer; open that answer inline.
  const events = (state.feed && state.feed.items) || [];
  let answerId = item.linked_answer_id || null;
  if (!answerId) {
    const ext = await api('/api/external?limit=60');
    const match = (ext.items || []).find((e) => e.event_id === item.id);
    if (match && match.linked_topic) {
      const topic = await api('/api/topics/' + encodeURIComponent(match.linked_topic));
      const best = (topic.answers || [])[0];
      if (best) answerId = best.answer_id;
    }
    if (!answerId) {
      const doc = $('#reader-doc');
      doc.innerHTML = '';
      doc.append(readerBack());
      doc.append(el('h1', { class: 'doc-title' }, item.title));
      doc.append(el('p', { class: 'doc-notice' },
        '这条外部热点还没有关联到知乎站内回答（或仅被暂缓/拒绝）。' +
        '去“雷达日志”可以看到它的判定理由。'));
      if (item.url) doc.append(el('div', { class: 'doc-foot' },
        el('a', { class: 'btn ghost', href: item.url, target: '_blank', rel: 'noreferrer' }, '查看外部来源 ↗')));
      return;
    }
  }
  await renderAnswerReader(answerId);
}

function renderScoreBlock(detail) {
  const names = {
    freshness: '新鲜度', information_gain: '信息增量', evidence: '证据质量',
    author: '作者可信度', discussion: '讨论质量',
  };
  const block = el('div', { class: 'doc-score' }, el('h3', {}, '质量评分构成（点赞不参与）'));
  Object.keys(names).forEach((k) => {
    const v = (detail.features && detail.features[k]) || 0;
    block.append(el('div', { class: 'feature' },
      el('span', { class: 'name' }, names[k]),
      el('span', { class: 'track' }, el('i', { class: v < 0.4 ? 'low' : '', style: 'width:' + Math.round(v * 100) + '%' })),
      el('span', { class: 'v' }, v.toFixed(2))));
  });
  if (detail.explanations && detail.explanations.length) {
    const ul = el('ul', { class: 'doc-explain' });
    detail.explanations.forEach((e) => ul.append(el('li', {}, e)));
    block.append(ul);
  }
  return block;
}

function renderLinkedEvents(events) {
  const wrap = el('div', { class: 'doc-events' }, el('h3', {}, '关联的外部热点'));
  events.forEach((e) => {
    wrap.append(el('div', { class: 'doc-event' },
      el('span', {}, e.title),
      el('span', { class: 'src' },
        e.source_name + ' · 重要度 ' + (e.importance || 0).toFixed(2) +
        (e.zhihu_covered ? ' · 知乎已收录' : ' · 知乎未收录') +
        (e.decision_kind ? ' · ' + e.decision_kind : ''))));
  });
  return wrap;
}

/* ---------------------------------------------------------- read actions */
async function recordReadSilently(data) {
  try {
    await api('/api/read', {
      method: 'POST',
      body: JSON.stringify({
        answer_id: data.answer_id,
        question_id: (data.topic && data.topic.topic_id) || '',
        title: data.title || '',
        url: data.url || '',
        author: data.author || '',
        excerpt: (data.text || '').slice(0, 300),
      }),
    });
    // Read now -> remove the row from the main list immediately (no reload race).
    // It stays reachable under 已读与更新 / 全部候选. topic_updates keeps it so a
    // substantive update can still resurface there.
    const keepViews = { topic_updates: 1, read: 1, filtered: 1, all: 1 };
    const row = document.querySelector('.entry[data-id="' + cssEscape(data.answer_id) + '"]');
    if (row && VIEWS.some((v) => v.id === state.view) && !keepViews[state.view]) {
      row.remove();
    }
    refreshChrome().catch(() => {});
  } catch (e) { /* reading view should not fail loudly */ }
}

async function markRead(item) {
  try {
    await api('/api/read', {
      method: 'POST',
      body: JSON.stringify({
        answer_id: item.id,
        question_id: item.topic_id || '',
        title: item.title,
        url: item.url,
        author: item.author,
        excerpt: item.excerpt || '',
      }),
    });
    toast('已记入阅读记忆');
    await load();
  } catch (e) { toast('失败：' + e.message); }
}

async function toggleRead(answerId, restore) {
  try {
    await api('/api/read/' + encodeURIComponent(answerId) + '/' + (restore ? 'restore' : 'hide'),
      { method: 'POST' });
    toast(restore ? '已恢复到热榜' : '已重新折叠');
    if (state.activeId === answerId && !restore) { /* keep reader open */ }
    await load();
  } catch (e) { toast('失败：' + e.message); }
}

/* --------------------------------------------------------- P2 profile */
async function loadProfile() {
  const data = await api('/api/profile');
  $('#notice').replaceChildren(
    el('span', {}, '基于 ' + (data.read_count || 0) + ' 条已读内容归纳'),
    el('span', { class: 'push' }),
    el('span', {}, data.confidence || ''));
  const list = $('#entries');
  list.replaceChildren();
  $('#empty').hidden = true;

  if (!data.interests || !data.interests.length) {
    $('#empty').hidden = false;
    $('#empty').innerHTML = '<strong>还没有足够的阅读记录</strong>' +
      '在站内读几条回答后，这里会归纳出你的关注点。';
    return;
  }

  const head = el('div', { class: 'profile-head' },
    el('p', {}, '这些是从你读过的正文里归纳出的关注点。'),
    el('p', { class: 'muted' },
      '它只用于给相关内容做排序加成，' + (data.note || '不参与质量评分，也不改变任何回答的质量分。')));
  list.append(head);

  const ul = el('ul', { class: 'interest-list' });
  const max = data.interests[0].weight || 1;
  data.interests.forEach((it) => {
    ul.append(el('li', { class: 'interest' },
      el('span', { class: 'term' }, it.term),
      el('span', { class: 'track' }, el('i', { style: 'width:' + Math.round((it.weight / max) * 100) + '%' })),
      el('span', { class: 'n' }, String(it.count))));
  });
  list.append(ul);
}

/* ----------------------------------------------------------- P2 links */
async function loadLinks() {
  const data = await api('/api/links');
  $('#notice').replaceChildren(
    el('span', {}, (data.links || []).length + ' 组相邻话题'),
    el('span', { class: 'push' }),
    el('span', {}, '按正文相似度'));
  const list = $('#entries');
  list.replaceChildren();
  if (!data.links || !data.links.length) {
    $('#empty').hidden = false;
    $('#empty').innerHTML = '<strong>暂时没有发现跨话题关联</strong>' +
      '当不同话题下出现正文相近的内容时，这里会把它们连起来。';
    return;
  }
  $('#empty').hidden = true;
  data.links.forEach((lk) => {
    list.append(el('div', {
      class: 'link-row',
      onclick: () => { if (lk.answer_id) openReader({ id: lk.answer_id, kind: 'answer' }); },
    },
      el('div', { class: 'pair' },
        el('span', {}, lk.a_title),
        el('span', { class: 'arrow' }, '↔'),
        el('span', {}, lk.b_title),
        el('span', { class: 'sim' }, Math.round(lk.similarity * 100) + '%')),
      el('div', { class: 'basis' }, lk.basis || '')));
  });
}

/* ------------------------------------------------------- read list view */
function renderReadRows(rows) {
  $('#notice').replaceChildren(
    el('span', {}, rows.length + ' 条记录'),
    el('span', { class: 'push' }),
    el('span', {}, state.view === 'filtered' ? '已从主列表淡出' : '含已恢复'));
  const list = $('#entries');
  if (!rows.length) {
    list.replaceChildren();
    $('#empty').hidden = false;
    $('#empty').innerHTML = '<strong>还没有阅读记录</strong>在站内读几条回答后再来看。';
    return;
  }
  $('#empty').hidden = true;
  list.replaceChildren(...rows.map((r) => {
    const updated = r.last_change_kind === 'substantive';
    const row = el('li', {
      class: 'entry' + (r.hidden && !updated ? ' is-read' : '') + (updated ? ' is-updated' : ''),
      'data-id': r.answer_id,
      tabindex: '0',
      role: 'button',
      onclick: () => openReader({ id: r.answer_id, kind: 'answer' }),
    },
      el('div', { class: 'meter' },
        el('span', { class: 'q' }, String(r.read_count || 1)),
        el('span', { class: 'grade' }, '次')),
      el('div', {},
        el('div', { class: 'eyebrow' }, r.author || '匿名'),
        el('h2', {}, r.question_title || r.answer_id),
        r.summary ? el('p', { class: 'excerpt' }, r.summary) : null,
        el('div', { class: 'meta' },
          el('span', {}, '首读 ' + fmtTime(null, r.first_read_at)),
          el('span', { class: 'dot' }),
          el('span', {}, updated ? '有实质更新' : (r.last_change_kind === 'cosmetic' ? '仅无意义编辑' : '无变化')),
          el('span', { class: 'push' }),
          el('div', { class: 'row-actions' },
            el('button', {
              onclick: (e) => { e.stopPropagation(); toggleRead(r.answer_id, r.hidden ? true : false); },
            }, r.hidden ? '恢复' : '折叠'),
            el('button', {
              onclick: (e) => { e.stopPropagation(); forget(r.answer_id); },
            }, '删除')))));
    return row;
  }));
}

async function forget(answerId) {
  try {
    await api('/api/read/' + encodeURIComponent(answerId), { method: 'DELETE' });
    toast('已从阅读记忆删除');
    await load();
  } catch (e) { toast('失败：' + e.message); }
}

/* ------------------------------------------------------------ radar log */
async function loadRadar() {
  const data = await api('/api/external?limit=60');
  const items = data.items || [];
  $('#notice').replaceChildren(
    el('span', {}, items.length + ' 个外部事件'),
    el('span', { class: 'push' }),
    el('span', {}, '绿=注入 · 黄=暂缓 · 红=拒绝'));
  const list = $('#entries');
  if (!items.length) {
    list.replaceChildren();
    $('#empty').hidden = false;
    $('#empty').innerHTML = '<strong>还没有扫描过外部热点</strong>点右上角“扫描外部热点”。';
    return;
  }
  $('#empty').hidden = true;
  list.replaceChildren(...items.map((e) => {
    const kindColor = { inject: 'good', reject: 'bad', hold: 'warn' }[e.decision_kind] || 'ink-3';
    const row = el('li', {
      class: 'entry' + (e.linked_topic ? '' : ' is-read'),
      tabindex: '0',
      role: 'button',
      onclick: () => openReader({ id: e.event_id, kind: 'external', url: e.source_url }),
    },
      el('div', { class: 'meter' },
        el('span', { class: 'q' }, (e.importance || 0).toFixed(2)),
        el('span', { class: 'grade' }, '热度')),
      el('div', {},
        el('div', { class: 'eyebrow' }, e.source_name + ' · ' + (e.category_label || e.category)),
        el('h2', {}, e.title),
        el('div', { class: 'meta' },
          el('span', {}, fmtTime(null, e.discovered_at)),
          el('span', { class: 'dot' }),
          el('span', {}, e.zhihu_covered ? '知乎已收录' : '知乎未收录'),
          e.best_quality ? [el('span', { class: 'dot' }),
            el('span', {}, '最佳相关回答 ' + Number(e.best_quality).toFixed(2))] : null,
          el('span', { class: 'push' }),
          el('span', { class: 'pill', style: 'color:var(--' + kindColor + ')' },
            { inject: '已注入', reject: '拒绝', hold: '暂缓' }[e.decision_kind] || e.decision_kind)),
        e.decision_reason ? el('div', { class: 'why' },
          el('span', { class: 'label' }, '判定'),
          el('span', { class: 'r' }, e.decision_reason)) : null));
    return row;
  }));
}

/* ------------------------------------------------------------- chrome */
async function refreshChrome() {
  let digest; let status;
  try { digest = await api('/api/digest'); status = await api('/api/status'); }
  catch (e) { return; }
  state.digest = digest;

  const set = (id, v) => { const n = document.getElementById(id); if (n) n.textContent = v; };
  const c = digest.counts || {};
  set('cnt-latest', c.latest != null ? c.latest : '');
  set('cnt-external', c.external != null ? c.external : digest.radar.injected);
  set('cnt-new_answers', c.new_answers != null ? c.new_answers : '');
  set('cnt-topic_updates', c.topic_updates != null ? c.topic_updates : '');
  set('cnt-high_quality', c.high_quality != null ? c.high_quality : '');
  set('cnt-all', c.all != null ? c.all : digest.topics.total);
  set('cnt-radar', digest.radar.events);
  set('cnt-read', digest.read.total);
  set('cnt-filtered', digest.read.folded);

  $('#rail-stats').replaceChildren(
    statLine('已读回答', digest.read.total),
    statLine('自动折叠', digest.read.folded),
    statLine('因更新重现', digest.read.resurfaced),
    statLine('调用额度', status.api.live_calls_today + '/' + status.api.daily_budget));
}

function statLine(k, v) {
  return el('div', { class: 'stat-line' }, el('span', {}, k), el('b', {}, String(v)));
}

/* ------------------------------------------------------------ controls */
function bind() {
  $('#sort-seg').addEventListener('click', (e) => {
    const b = e.target.closest('button');
    if (!b) return;
    state.sort = b.dataset.sort;
    $('#sort-seg').querySelectorAll('button').forEach((x) =>
      x.setAttribute('aria-pressed', String(x === b)));
    load();
  });

  $('#btn-refresh').addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true; const old = btn.textContent; btn.textContent = '同步中…';
    try {
      const r = await api('/api/refresh/hotlist?limit=30&search_top=3', { method: 'POST' });
      toast('热榜 ' + r.total + ' 条（' + r.source + '），新话题 ' + r.topics_created);
    } catch (err) { toast('同步失败：' + err.message); }
    btn.disabled = false; btn.textContent = old;
    await load();
  });

  $('#btn-radar').addEventListener('click', async (e) => {
    const btn = e.currentTarget;
    btn.disabled = true; const old = btn.textContent; btn.textContent = '扫描中…';
    try {
      const r = await api('/api/radar/scan', {
        method: 'POST',
        body: JSON.stringify({ hn_limit: 10, arxiv_limit: 4, max_events: 6 }),
      });
      toast('外部 ' + r.collected + ' 条 → 注入 ' + r.injected.length +
        ' / 暂缓 ' + r.held.length + ' / 拒绝 ' + r.rejected.length);
    } catch (err) { toast('扫描失败：' + err.message); }
    btn.disabled = false; btn.textContent = old;
    await load();
  });

  $('#sheet-close').addEventListener('click', () => { $('#sheet').hidden = true; });
  $('#sheet').addEventListener('click', (e) => { if (e.target.id === 'sheet') $('#sheet').hidden = true; });
  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { if (!$('#sheet').hidden) $('#sheet').hidden = true; else closeReader(); }
  });
}

renderNav();
bind();
load();
setInterval(() => { if (!document.hidden) load().catch(() => {}); }, 120000);
