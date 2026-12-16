"""Collects the licenses of every library packed into the app into one file."""

import re
import sys
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path

ROOT = Path(__file__).parent.parent
WANTED = re.compile(r"(licen[cs]e|copying|notice|authors)", re.I)


def walk(name: str, seen: dict) -> None:
    key = re.sub(r"[-_.]+", "-", name).lower()
    if key in seen:
        return
    try:
        seen[key] = distribution(name)
    except PackageNotFoundError:
        return  # only needed on another system
    for need in seen[key].requires or []:
        if "extra ==" not in need:
            walk(re.match(r"[\w.-]+", need).group(0), seen)


def main() -> None:
    found: dict = {}
    for line in (ROOT / "requirements.txt").read_text().splitlines():
        if line.strip():
            walk(re.match(r"[\w.-]+", line).group(0), found)
    out = [
        "Afterglow's own code is under the MIT License below. This app also contains the",
        "libraries listed after it. One of them, python-kasa, is under the GNU General",
        "Public License v3 or later, so this packaged app as a whole is distributed under",
        "the GPL v3. Source code: https://github.com/sayyka/afterglow",
        "\n" + "=" * 78 + "\nAfterglow\n" + "=" * 78 + "\n",
        (ROOT / "LICENSE").read_text(),
    ]
    extras = [("Phosphor Icons", ROOT / "design/icons/LICENSE"), ("Mona Sans", ROOT / "design/fonts/OFL.txt")]
    sections = [(name, [path.read_text()]) for name, path in extras]
    for name, dist in sorted(found.items()):
        texts = [
            Path(dist.locate_file(f)).read_text(errors="replace")
            for f in dist.files or []
            if WANTED.search(f.name) and f.suffix not in (".py", ".pyc")
        ]
        meta = dist.metadata
        stated = meta.get("License-Expression") or next(
            (c.split("::")[-1].strip() for c in meta.get_all("Classifier") or [] if c.startswith("License")), "")
        sections.append((f"{meta['Name']} {dist.version} ({stated})", texts))
    for name, texts in sections:
        out += ["\n" + "=" * 78 + f"\n{name}\n" + "=" * 78 + "\n", *texts]
    target = Path(sys.argv[1])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text("\n".join(out))
    if "GNU GENERAL PUBLIC LICENSE" not in target.read_text():
        sys.exit("The GPL text is missing, and the app can't be shared without it.")
    print(f"{len(sections)} licenses collected")


if __name__ == "__main__":
    main()
