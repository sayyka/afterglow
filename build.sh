#!/bin/bash
# bash build.sh         builds Afterglow and installs it on this Mac
# bash build.sh --dmg   builds a .dmg to share instead
set -euo pipefail
cd "$(dirname "$0")"

if [ "$(uname)" != "Darwin" ]; then
  echo "This builds a Mac app, so it has to run on a Mac."; exit 1
fi
MODE="${1:-install}"

PY="${AFTERGLOW_PYTHON:-}"
if [ -z "$PY" ]; then
  for name in python3.12 python3.13 python3.14 python3.11; do
    for dir in "" /opt/homebrew/bin/ /usr/local/bin/; do
      if command -v "$dir$name" >/dev/null 2>&1; then PY="$dir$name"; break 2; fi
    done
  done
fi
if [ -z "$PY" ]; then
  echo "Afterglow needs Python 3.12. Install it with:  brew install python@3.12"; exit 1
fi
echo "Using $("$PY" --version)"

echo "1/4  Getting the pieces (a minute or two the first time)"
"$PY" -m venv .build-env
pip() { .build-env/bin/python -m pip "$@"; }
pip install --quiet --upgrade pip
pip install --quiet --prefer-binary -r requirements.txt "pyinstaller==6.22.3"

echo "2/4  Building the app"
.build-env/bin/python packaging/notices.py build/Licenses.txt
.build-env/bin/python -m PyInstaller --noconfirm --log-level ERROR Afterglow.spec
APP="dist/Afterglow.app"

echo "3/4  Checking it"
"$APP/Contents/MacOS/Afterglow" --selftest

if [ "$MODE" = "--dmg" ]; then
  echo "4/4  Making the disk image"
  codesign --verify --deep --strict "$APP"  # a broken seal shows up as "damaged" on other Macs
  VERSION=$(/usr/libexec/PlistBuddy -c "Print CFBundleShortVersionString" "$APP/Contents/Info.plist")
  case "$(uname -m)" in arm64) CHIP="Apple-silicon" ;; *) CHIP="Intel" ;; esac
  DMG="dist/Afterglow-$VERSION-$CHIP.dmg"
  rm -f "$DMG"
  pip install --quiet "dmgbuild==2.0.0"
  if ! .build-env/bin/python -m dmgbuild -s packaging/dmg.py -D app="$APP" -D here="$PWD/packaging" "Afterglow" "$DMG"; then
    echo "The styled window didn't work, so making a plain one."
    rm -rf dist/plain "$DMG"; mkdir dist/plain
    ditto "$APP" dist/plain/Afterglow.app
    ln -s /Applications dist/plain/Applications
    hdiutil create -quiet -volname Afterglow -srcfolder dist/plain -format UDZO "$DMG"
    rm -rf dist/plain
  fi
  hdiutil verify -quiet "$DMG"
  echo "Done: $PWD/$DMG"
  if [ -z "${CI:-}" ]; then open -R "$DMG"; fi
  exit 0
fi

echo "4/4  Installing"
DEST="/Applications"
[ -w "$DEST" ] || { DEST="$HOME/Applications"; mkdir -p "$DEST"; }
if pgrep -xq Afterglow; then
  echo "Quit Afterglow first, then run this again."; exit 1
fi
rm -rf "$DEST/Afterglow.app"
ditto "$APP" "$DEST/Afterglow.app"
echo "Done. Afterglow is in $DEST"
open "$DEST/Afterglow.app"
