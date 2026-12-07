/**
 * NewSight content script.
 *
 * Responsibilities, strictly limited to what the user is already viewing:
 *  1. read the answer bodies rendered on the current Zhihu page,
 *  2. compute a *normalised* SHA-256 fingerprint locally,
 *  3. keep a local cache (chrome.storage.local) so repeated visits are cheap,
 *  4. POST the read event to the local NewSight backend (127.0.0.1) only,
 *  5. fold answers the backend says are already read without a substantive edit,
 *  6. never touch cookies, tokens, or credentials.
 */
const DEFAULTS = { apiBase: 'http://127.0.0.1:8787', enabled: true, foldRead: true };
const ANSWER_SEL = '.AnswerItem, .List-item[data-za-detail-view-path-module="AnswerItem"]';
// Only reuse a server-confirmed result for the lifetime of this page.
const pageResults = new Map();
const inFlight = new Set();
const expandedNodes = new WeakSet();

const getSettings = async () => ({ ...DEFAULTS, ...(await chrome.storage.local.get(DEFAULTS)) });

/* --------------------------------------------------------------- fingerprint */
const stripMarkup = (raw) => {
  const doc = new DOMParser().parseFromString(raw || '', 'text/html');
  doc.querySelectorAll('script, style, noscript').forEach((n) => n.remove());
  doc.querySelectorAll('img, video, figure, .RichText-figure').forEach((n) => {
    n.replaceWith(' ');            // image loading / CDN rotation must not count
  });
  return (doc.body?.innerText || doc.body?.textContent || '');
};

const normalize = (raw) =>
  stripMarkup(raw)
    .normalize('NFKC')
    .toLowerCase()
    .replace(/[\s!-\/:-@\[-`{-~\u2000-\u206f\u3000-\u303f\uff00-\uffef\u00b7\u2026]+/g, ' ')
    .trim();

const sha256 = async (text) => {
  const buf = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(text));
  return [...new Uint8Array(buf)].map((b) => b.toString(16).padStart(2, '0')).join('');
};

/* ------------------------------------------------------------------- parsing */
function pageContext() {
  const m = location.pathname.match(/\/question\/(\d+)/);
  const qid = m ? m[1] : (document.querySelector('[data-question-id]')?.dataset.questionId || '');
  const title = (document.querySelector('h1.QuestionHeader-title')?.innerText
    || document.querySelector('h1')?.innerText || document.title).trim();
  return { questionId: qid, title };
}

function answerIdOf(node) {
  const name = node.getAttribute('name');
  if (name) return name;
  const link = node.querySelector('a[href*="/answer/"]');
  const m = link?.getAttribute('href')?.match(/\/answer\/(\d+)/);
  return m ? m[1] : '';
}

function collectAnswers() {
  const { questionId, title } = pageContext();
  const nodes = [...document.querySelectorAll(ANSWER_SEL)];
  return nodes.map((node) => {
    const body = node.querySelector('.RichText') || node;
    const author = node.querySelector('.AuthorInfo-name')?.innerText?.trim()
      || node.querySelector('meta[itemprop="name"]')?.getAttribute('content') || '';
    return {
      answerId: answerIdOf(node),
      questionId,
      title,
      author,
      url: location.origin + location.pathname,
      text: body.innerText || '',
      html: body.innerHTML || '',
      node,
    };
  }).filter((a) => a.answerId);
}

/* ------------------------------------------------------------------- backend */
async function post(path, payload, settings) {
  const res = await fetch(settings.apiBase + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) throw new Error(`${path} -> ${res.status}`);
  return res.json();
}

/* ---------------------------------------------------------------------- fold */
function fold(node, info) {
  if (expandedNodes.has(node)) return;
  node.classList.add('ns-folded');
  if (node.querySelector('.ns-foldbar')) return;
  const bar = document.createElement('div');
  bar.className = 'ns-foldbar';
  bar.innerHTML = `<span>已读过，内容未有实质变化</span>
    <button class="ns-show">仍要展开</button>
    <button class="ns-track">查看记忆</button>`;
  bar.querySelector('.ns-show').addEventListener('click', () => {
    expandedNodes.add(node);
    node.classList.remove('ns-folded');
    bar.remove();
  });
  bar.querySelector('.ns-track').addEventListener('click', () => {
    chrome.runtime.sendMessage({ type: 'open-read-view', answerId: info.answerId });
  });
  node.prepend(bar);
}

/* --------------------------------------------------------------------- loop */
async function scan() {
  const settings = await getSettings();
  if (!settings.enabled) return;
  const answers = collectAnswers();
  const cache = (await chrome.storage.local.get('fp')).fp || {};

  for (const a of answers) {
    const norm = normalize(a.html);
    const hash = await sha256(norm);
    const known = pageResults.get(a.answerId);

    if (known && known.hash === hash) {
      if (settings.foldRead && known.fold) fold(a.node, a);
      continue;
    }
    if (inFlight.has(a.answerId)) continue;
    inFlight.add(a.answerId);
    try {
      const out = await post('/api/read', {
        answer_id: a.answerId,
        question_id: a.questionId,
        title: a.title,
        url: a.url,
        author: a.author,
        body: norm,               // only the normalised text leaves the page
        excerpt: a.text.slice(0, 300),
        source: 'extension',
      }, settings);
      const shouldFold = out.is_new === false && out.hidden;
      pageResults.set(a.answerId, { hash, fold: shouldFold });
      cache[a.answerId] = { hash, at: Date.now() };
      if (shouldFold && settings.foldRead) fold(a.node, a);
      if (out.change && out.change.kind === 'substantive') {
        a.node.classList.add('ns-updated');
        if (!a.node.querySelector('.ns-update-tag')) {
          const tag = document.createElement('div');
          tag.className = 'ns-update-tag';
          tag.textContent = `此回答已更新：${out.change.reason}`;
          a.node.prepend(tag);
        }
      }
    } catch (err) {
      // Retry on the next scan; an unsent read must never enter the cache.
      console.debug('[NewSight] backend unavailable', err.message);
    } finally {
      inFlight.delete(a.answerId);
    }
  }
  await chrome.storage.local.set({ fp: cache });

  const observations = answers.length;
  if (observations) {
    chrome.runtime.sendMessage({ type: 'scan-summary', observed: observations,
      folded: document.querySelectorAll('.ns-folded').length });
  }
}

let timer = null;
const schedule = () => { clearTimeout(timer); timer = setTimeout(scan, 900); };

if (document.readyState === 'complete' || document.readyState === 'interactive') schedule();
document.addEventListener('DOMContentLoaded', schedule);
// Zhihu renders answers lazily; watch for new ones without polling aggressively
new MutationObserver((muts) => {
  if (muts.some((m) => m.addedNodes.length)) schedule();
}).observe(document.body, { childList: true, subtree: true });

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg.type === 'manual-scan') { scan().then(() => reply({ ok: true })); return true; }
  if (msg.type === 'page-info') {
    reply({ ...pageContext(), answers: collectAnswers().length });
    return true;
  }
  return false;
});
