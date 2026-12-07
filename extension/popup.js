const DEFAULTS = { apiBase: 'http://127.0.0.1:8787' };
const $ = (id) => document.getElementById(id);

async function settings() {
  return { ...DEFAULTS, ...(await chrome.storage.local.get(DEFAULTS)) };
}

async function activeTab() {
  const [tab] = await chrome.tabs.query({ active: true, currentWindow: true });
  return tab;
}

async function init() {
  const s = await settings();
  const tab = await activeTab();
  const onZhihu = /zhihu\.com/.test(tab?.url || '');

  if (onZhihu) {
    try {
      const info = await chrome.tabs.sendMessage(tab.id, { type: 'page-info' });
      $('page').textContent = info.questionId ? `问题 ${info.questionId}` : '非问题页';
      $('answers').textContent = info.answers;
      $('folded').textContent = info.answers ? '同页面折叠见正文' : '0';
    } catch {
      $('page').textContent = '需要刷新页面';
      $('status').textContent = '打开或刷新知乎问题页后，脚本才会生效。';
    }
  } else {
    $('page').textContent = '非知乎页面';
    $('answers').textContent = '—';
  }

  try {
    const res = await fetch(s.apiBase + '/api/digest');
    const d = await res.json();
    $('backend').textContent = '在线';
    $('backend').style.background = '#eaf3ec';
    $('backend').style.color = '#2f6b46';
    $('total').textContent = d.read.total;
    $('resurfaced').textContent = d.read.resurfaced;
  } catch {
    $('backend').textContent = '未连接';
    $('backend').style.background = '#fbe9e9';
    $('backend').style.color = '#a13b3b';
    $('status').textContent = `无法连接 ${s.apiBase}，请先启动本地服务。`;
  }
}

$('scan').addEventListener('click', async () => {
  const tab = await activeTab();
  try {
    await chrome.tabs.sendMessage(tab.id, { type: 'manual-scan' });
    $('status').textContent = '已重新扫描。';
    setTimeout(init, 700);
  } catch {
    $('status').textContent = '当前页面不支持扫描。';
  }
});

$('open').addEventListener('click', async () => {
  const s = await settings();
  chrome.tabs.create({ url: s.apiBase });
});

$('options').addEventListener('click', () => chrome.runtime.openOptionsPage());

init();
