"""Packs the window into one file: design/window.html -> afterglow/ui/index.html.

Run after changing window.html:  python design/pack.py
Icons are Phosphor (MIT), the typeface is Mona Sans (OFL).
"""

import base64
import json
import re
from pathlib import Path

HERE = Path(__file__).parent
html = (HERE / "window.html").read_text()
link = lambda f, kind: f"data:{kind};base64,{base64.b64encode((HERE / f).read_bytes()).decode()}"  # noqa: E731

names = sorted(p.stem for p in (HERE / "icons").glob("*.svg"))
used = set(re.findall(r'#([a-z-]+)"', html)) | set(re.findall(r'"([a-z-]+-(?:fill|bold))"', html))
used |= {u.removesuffix("-fill") for u in used}
symbols = "".join(
    re.sub(r"<svg[^>]*>", f'<symbol id="{n}" viewBox="0 0 256 256">', (HERE / f"icons/{n}.svg").read_text())
    .replace("</svg>", "</symbol>")
    for n in names if n in used
)
for mark, value in {
    "%SPRITE%": f'<svg hidden aria-hidden="true" style="position:absolute;width:0;height:0">{symbols}</svg>',
    "%FONT%": link("fonts/mona-sans-latin-wdth-normal.woff2", "font/woff2"),
    "%AMBIENT%": link("lamp_evening.jpg", "image/jpeg"),
    "%LIGHT%": link("lamp_own_light.jpg", "image/jpeg"),
    "%MASK%": link("lamp_sleeve.png", "image/png"),
    "%CORNERS%": json.dumps(json.loads((HERE / "sleeve_corners.json").read_text())),
}.items():
    html = html.replace(mark, value)
out = HERE.parent / "afterglow/ui/index.html"
out.write_text(html)
print(f"{out.name}: {len(html) // 1024} KB")
