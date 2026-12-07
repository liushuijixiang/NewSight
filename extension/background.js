chrome.runtime.onInstalled.addListener(async () => {
  const cur = await chrome.storage.local.get('apiBase');
  if (!cur.apiBase) await chrome.storage.local.set({ apiBase: 'http://127.0.0.1:8787' });
});

chrome.runtime.onMessage.addListener((msg, _sender, reply) => {
  if (msg.type === 'open-read-view') {
    chrome.tabs.create({ url: (msg._base || 'http://127.0.0.1:8787') + '/#read' });
  }
  if (msg.type === 'scan-summary') {
    chrome.action.setBadgeText({ text: msg.folded ? String(msg.folded) : '' });
    chrome.action.setBadgeBackgroundColor({ color: '#8a857c' });
  }
  return false;
});
