/**
 * Parity check: the extension's in-page normalisation must produce the same
 * SHA-256 fingerprint as backend/app/fingerprint.py.
 *
 * Run: node scripts/fp_parity.mjs
 * It exits non-zero if any case diverges, so it can gate CI.
 */
import { createHash } from 'node:crypto';
import { readFileSync } from 'node:fs';

const CASES = [
  '<p>这是一段文字，包含标点。</p>',
  '<div><p>先说结论：短期冲击有限！！！</p><br/><p>依据是三点：第一，份额不足 1%；第二，产能可转移。</p></div>',
  '<p>参考：https://example.com/report-2025 与公司公告。</p>',
  '<p>Hello, World! 这是 Mixed 中英 文本 2025 年 12 月。</p>',
  '<p>符号：— “引号” … 全角！？以及　全角空格</p>',
  '',
];

// mirrors normalize_text() in backend/app/fingerprint.py
const normalize = (raw) => {
  let t = (raw || '').replace(/<(script|style)[^>]*>.*?<\/\1>/gis, ' ');
  t = t.replace(/<\s*br\s*\/?>|<\/p>|<\/div>|<\/li>/gi, '\n');
  t = t.replace(/<[^>]+>/g, ' ');
  t = t
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/&#39;/g, "'");
  t = t.replace(/\[(图片|视频|公式|动图|image|video)\]/gi, ' ');
  t = t.normalize('NFKC').toLowerCase();
  t = t.replace(/[\s!-/:-@[-`{-~\u2000-\u206f\u3000-\u303f\uff00-\uffef\u00b7\u2026]+/g, ' ');
  return t.trim();
};

const sha = (t) => createHash('sha256').update(t, 'utf8').digest('hex');

if (process.argv.includes('--emit')) {
  console.log(JSON.stringify(CASES.map((c) => ({ raw: c, norm: normalize(c), sha: sha(normalize(c)) })), null, 1));
  process.exit(0);
}

const expected = JSON.parse(readFileSync(new URL('./fp_expected.json', import.meta.url)));
let bad = 0;
for (let i = 0; i < CASES.length; i += 1) {
  const norm = normalize(CASES[i]);
  const okNorm = norm === expected[i].norm;
  const okSha = sha(norm) === expected[i].sha;
  if (!okNorm || !okSha) {
    bad += 1;
    console.error(`✗ case ${i}\n  got norm: ${JSON.stringify(norm)}\n  exp norm: ${JSON.stringify(expected[i].norm)}`);
  } else {
    console.log(`✓ case ${i}  ${sha(norm).slice(0, 16)}…`);
  }
}
console.log(bad ? `\n${bad} mismatch(es)` : '\nall cases match the Python backend');
process.exit(bad ? 1 : 0);
