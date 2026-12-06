from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STATIC = ROOT / "salih_ai" / "static"
INDEX = STATIC / "index.html"
CSS = (STATIC / "style.css").read_text(encoding="utf-8")
JS = (STATIC / "app.js").read_text(encoding="utf-8")
HTML = INDEX.read_text(encoding="utf-8")
HTML = HTML.replace('<link rel="stylesheet" href="/static/style.css">', f'<style>\n{CSS}\n</style>')
HTML = HTML.replace('<script src="/static/app.js" defer></script>', f'<script defer>\n{JS}\n</script>')
OUT = ROOT / "SALIH_AI_v3.3.html"
OUT.write_text(HTML, encoding="utf-8")
print(f"Built {OUT.name}: {OUT.stat().st_size} bytes")
