const DEFAULTS = { apiBase: 'http://127.0.0.1:8787', enabled: true, foldRead: true };

async function load() {
  const s = { ...DEFAULTS, ...(await chrome.storage.local.get(DEFAULTS)) };
  document.getElementById('apiBase').value = s.apiBase;
  document.getElementById('enabled').checked = s.enabled;
  document.getElementById('foldRead').checked = s.foldRead;
}

document.getElementById('save').addEventListener('click', async () => {
  const apiBase = document.getElementById('apiBase').value.trim().replace(/\/$/, '')
    || DEFAULTS.apiBase;
  await chrome.storage.local.set({
    apiBase,
    enabled: document.getElementById('enabled').checked,
    foldRead: document.getElementById('foldRead').checked,
  });
  const tag = document.getElementById('saved');
  tag.textContent = '已保存';
  setTimeout(() => { tag.textContent = ''; }, 1800);
});

load();
