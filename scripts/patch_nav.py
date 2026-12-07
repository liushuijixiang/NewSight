import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent
p = ROOT / "dashboard/app.js"
s = p.read_text(encoding="utf-8")

old = """  const rail = $('#rail-stats');"""
new = """  // radar log count lives in the synthetic nav item
  const rail = $('#rail-stats');"""
s = s.replace(old, new, 1)

# make every view's count node exist: rebuild nav counts from VIEWS + radar
old_nav = """function renderNav() {
  const nav = $('#nav-views');
  VIEWS.forEach((v) => {
    nav.append(el('button', {
      class: 'nav-item',
      'data-view': v.id,
      'aria-current': String(state.view === v.id),
      title: v.hint,
      onclick: () => setView(v.id),
    }, el('span', {}, v.label), el('span', { class: 'count', id: `cnt-${v.id}` }, '')));
  });
  nav.append(el('button', {
    class: 'nav-item', 'data-view': 'radar', title: '外部热点扫描结果与判定理由',
    'aria-current': String(state.view === 'radar'),
    onclick: () => setView('radar'),
  }, el('span', {}, '雷达日志'), el('span', { class: 'count', id: 'cnt-radar' }, '')));
  $('#nav-radar').remove();
  document.querySelectorAll('#nav-read [data-view]').forEach((b) => {
    b.addEventListener('click', () => setView(b.dataset.view));
  });
}"""
new_nav = """function renderNav() {
  const nav = $('#nav-views');
  VIEWS.forEach((v) => {
    nav.append(el('button', {
      class: 'nav-item',
      'data-view': v.id,
      'aria-current': String(state.view === v.id),
      title: v.hint,
      onclick: () => setView(v.id),
    }, el('span', {}, v.label), el('span', { class: 'count', id: `cnt-${v.id}` }, '')));
  });
  nav.append(el('button', {
    class: 'nav-item', 'data-view': 'radar', title: '外部热点扫描结果与判定理由',
    'aria-current': String(state.view === 'radar'),
    onclick: () => setView('radar'),
  }, el('span', {}, '雷达日志'), el('span', { class: 'count', id: 'cnt-radar' }, '')));
  document.querySelectorAll('#nav-read [data-view]').forEach((b) => {
    b.addEventListener('click', () => setView(b.dataset.view));
  });
}"""
s = s.replace(old_nav, new_nav)

# the static HTML has an empty #nav-radar holder; hide it instead of removing it
s = s.replace("""renderNav();
bind();""", """renderNav();
const radarHolder = document.querySelector('#nav-radar');
if (radarHolder) radarHolder.remove();
bind();""")
p.write_text(s, encoding="utf-8")
print("nav patched")
