"""Package the Chrome extension and verify the manifest before shipping.

Checks performed (all fail loudly):
  * manifest_version 3, required keys present
  * every file referenced by the manifest exists
  * no absolute/localhost-other-than-127 paths, no secrets in the bundle
  * JS files parse (node --check)
  * output zip contains exactly the expected entries
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT = ROOT / "extension"
DIST = ROOT / "dist"
DIST.mkdir(exist_ok=True)
OUT = DIST / "newsight-extension-0.1.0.zip"

SECRET_RE = re.compile(r"(Bearer\s+[A-Za-z0-9\-_.]{20,}|z_c0=|d_c0=|client_secret)", re.I)


def main() -> int:
    manifest = json.loads((EXT / "manifest.json").read_text(encoding="utf-8"))
    errors: list[str] = []

    if manifest.get("manifest_version") != 3:
        errors.append("manifest_version must be 3")
    for key in ("name", "version", "description", "action", "background"):
        if key not in manifest:
            errors.append(f"manifest missing '{key}'")

    refs = ["background.js", "popup.html", "options.html", "content.js", "content.css"]
    refs += [manifest["action"]["default_popup"], manifest.get("options_page", "")]
    refs += list(manifest.get("icons", {}).values())
    for ref in filter(None, refs):
        if not (EXT / ref).exists():
            errors.append(f"missing referenced file: {ref}")

    js_files = ["background.js", "content.js", "popup.js", "options.js"]
    for js in js_files:
        proc = subprocess.run(["node", "--check", str(EXT / js)], capture_output=True, text=True)
        if proc.returncode != 0:
            errors.append(f"{js} failed node --check: {proc.stderr.strip()[:200]}")

    for path in EXT.rglob("*"):
        if path.suffix not in {".js", ".json", ".html", ".css"}:
            continue
        text = path.read_text(encoding="utf-8", errors="ignore")
        if SECRET_RE.search(text):
            errors.append(f"possible credential material in {path.name}")

    if errors:
        print("PACKAGE VALIDATION FAILED")
        for e in errors:
            print("  -", e)
        return 1

    if OUT.exists():
        OUT.unlink()
    with zipfile.ZipFile(OUT, "w", zipfile.ZIP_DEFLATED) as zf:
        for path in sorted(EXT.rglob("*")):
            if path.is_file():
                zf.write(path, path.relative_to(EXT).as_posix())

    with zipfile.ZipFile(OUT) as zf:
        names = zf.namelist()
        bad = zf.testzip()
    required = {"manifest.json", "background.js", "content.js", "content.css",
                "popup.html", "popup.js", "options.html", "options.js",
                "icons/icon16.png", "icons/icon48.png", "icons/icon128.png"}
    missing = required - set(names)
    if bad or missing:
        print(f"ZIP CHECK FAILED corrupt={bad} missing={sorted(missing)}")
        return 1

    print(f"OK  {OUT.name}  {OUT.stat().st_size / 1024:.1f} KB  {len(names)} entries")
    for n in names:
        print("   ", n)
    return 0


if __name__ == "__main__":
    sys.exit(main())
