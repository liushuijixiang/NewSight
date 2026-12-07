// Exercise the real scan loop with a fake DOM, storage, and backend.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const source = fs.readFileSync(path.join(__dirname, '../extension/content.js'), 'utf8');
const scan = source.slice(source.indexOf('async function scan()'), source.indexOf('let timer = null;'));

async function scenario(backend) {
  let saved = {}, folds = 0, attempts = 0;
  const answer = { answerId: '1', questionId: '2', title: 'title', url: 'url', author: 'author',
    text: 'text', html: 'text', node: { classList: { add() {} } } };
  const context = {
    pageResults: new Map(), inFlight: new Set(),
    getSettings: async () => ({ enabled: true, foldRead: true }),
    collectAnswers: () => [answer], normalize: x => x, sha256: async x => x,
    post: async () => { attempts++; return backend(); }, fold: () => { folds++; },
    console: { debug() {} }, document: { querySelectorAll: () => [] },
    chrome: { storage: { local: { get: async () => ({ fp: saved }),
      set: async v => { saved = v.fp; } } }, runtime: { sendMessage() {} } },
  };
  vm.createContext(context);
  vm.runInContext(scan, context);
  await context.scan();
  await context.scan();
  return { attempts, folds, saved };
}

(async () => {
  const offline = await scenario(() => { throw new Error('offline'); });
  assert.equal(offline.attempts, 2, 'failed sends must be retried');
  assert.equal(offline.folds, 0, 'failed sends must not cause folding');
  assert.equal(Object.keys(offline.saved).length, 0);
  const fresh = await scenario(() => ({ is_new: true, hidden: true, change: {} }));
  assert.equal(fresh.attempts, 1, 'avoid repeated recording on DOM updates');
  assert.equal(fresh.folds, 0, 'a first-seen answer stays visible');
  const known = await scenario(() => ({ is_new: false, hidden: true, change: {} }));
  assert.equal(known.folds, 2, 'previously read content is folded');
  console.log('extension scan cache checks passed');
})().catch(error => { console.error(error); process.exitCode = 1; });
