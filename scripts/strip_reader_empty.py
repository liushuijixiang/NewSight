import pathlib
import re

p = pathlib.Path("dashboard/styles.css")
s = p.read_text(encoding="utf-8")

# Remove every CSS rule whose selector list mentions .reader-empty, but keep the
# .reader-doc[hidden] fallback (re-add it standalone).
pattern = re.compile(r"\.reader-empty[^{]*\{[^}]*\}\s*", re.S)
s2 = pattern.sub("", s)

# ensure reader-doc[hidden] still hides the panel content
if ".reader-doc[hidden]" not in s2:
    anchor = ".reader-doc { padding: 20px 22px 64px; }"
    rule = ".reader-doc[hidden] { display: none !important; }\n"
    if anchor in s2:
        s2 = s2.replace(anchor, rule + anchor)
    else:
        s2 = rule + s2

p.write_text(s2, encoding="utf-8")
left = s2.count(".reader-empty")
print("remaining .reader-empty refs:", left)
print("reader-doc[hidden] present:", ".reader-doc[hidden]" in s2)
print("braces balanced:", s2.count("{") == s2.count("}"), s2.count("{"), s2.count("}"))
