import pathlib

ROOT = pathlib.Path(__file__).resolve().parent.parent

# 1) "latest" keeps read items (faded) instead of dropping them
p = ROOT / "backend/app/feed.py"
s = p.read_text(encoding="utf-8")
s = s.replace(
    '        if not include_read:\n'
    '            entries = [e for e in entries if not (e.read and e.change_kind != "substantive")]',
    '        # "latest" 是默认阅读视图：已读内容淡出，而不是直接消失\n'
    '        if not include_read and mode != "latest":\n'
    '            entries = [e for e in entries if not (e.read and e.change_kind != "substantive")]')
s = s.replace(
    '        events = self.radar.recent_events(200)\n        return {',
    '        events = self.radar.recent_events(200)\n'
    '        counts = {"latest": len(topic_rows),\n'
    '                  "external": sum(1 for e in events if e["decision_kind"] == "inject"),\n'
    '                  "all": len(self.db.query("SELECT 1 FROM answers_seen"))}\n'
    '        for mode in ("new_answers", "high_quality", "topic_updates"):\n'
    '            counts[mode] = self.build(mode=mode, limit=500)["total"]\n'
    '        return {\n'
    '            "counts": counts,')
p.write_text(s, encoding="utf-8")

# 2) favicon 404
p = ROOT / "backend/app/main.py"
s = p.read_text(encoding="utf-8")
s = s.replace(
    '    @app.get("/app.js")\n',
    '    @app.get("/favicon.ico")\n'
    '    def favicon():\n'
    '        from fastapi import Response\n'
    '        svg = (b\'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32">\'\n'
    '               b\'<rect width="32" height="32" rx="6" fill="#1c1b1a"/>\'\n'
    '               b\'<circle cx="16" cy="16" r="7" fill="none" stroke="#fbfaf8" stroke-width="2"/>\'\n'
    '               b\'<path d="M21 21 L26 26" stroke="#fbfaf8" stroke-width="2"/></svg>\')\n'
    '        return Response(content=svg, media_type="image/svg+xml")\n\n'
    '    @app.get("/app.js")\n', 1)
p.write_text(s, encoding="utf-8")

# 3) dashboard tweaks
p = ROOT / "dashboard/app.js"
s = p.read_text(encoding="utf-8")
s = s.replace("      if (state.view === 'all') qs.set('include_read', 'true');",
              "      if (state.view === 'all' || state.view === 'latest') qs.set('include_read', 'true');")
s = s.replace(
    "  set('cnt-latest', tot);\n"
    "  set('cnt-external', digest.radar.injected);\n"
    "  set('cnt-new_answers', '');\n"
    "  set('cnt-high_quality', '');\n"
    "  set('cnt-topic_updates', '');\n"
    "  set('cnt-all', digest.topics.total);",
    "  const c = digest.counts || {};\n"
    "  set('cnt-latest', c.latest ?? tot);\n"
    "  set('cnt-external', c.external ?? digest.radar.injected);\n"
    "  set('cnt-new_answers', c.new_answers ?? '');\n"
    "  set('cnt-high_quality', c.high_quality ?? '');\n"
    "  set('cnt-topic_updates', c.topic_updates ?? '');\n"
    "  set('cnt-all', c.all ?? digest.topics.total);")
p.write_text(s, encoding="utf-8")
print("patched ok")
