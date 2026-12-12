#!/bin/sh
# Ship Gate laptop installer, served by a Ship Gate service. Run it with:
#   curl -fsSL <your gate>/install.sh | sh
# It downloads the shipgate command and the npm install guard from that same service, checks every file
# against the service's SHA-256 manifest, and installs them in ~/.shipgate. It needs no root access, runs nothing
# else from the network, and writes nothing outside ~/.shipgate. It adds ~/.shipgate/bin to your PATH only
# after you say yes; without a terminal to ask in, it prints the line for you to add. Safe to run again.
set -eu

GATE="__SHIPGATE_API_URL__"
DEST="$HOME/.shipgate"
FILES="shipgate.py shipgate_connect.py guard/package.json guard/bin/npm.js guard/bin/npx.js guard/lib/guard.js"

stop() {
  printf 'Ship Gate install stopped: %s\n' "$*" >&2
  exit 1
}

# Only https, or plain http to this machine. Checked before anything is downloaded.
case "$GATE" in
  *[!A-Za-z0-9.:/_~%-]*) stop "the gate address $GATE is not https, so nothing was downloaded" ;;
  https://*) ;;
  http://127.0.0.1 | http://127.0.0.1:[0-9]* | http://localhost | http://localhost:[0-9]*) ;;
  *) stop "the gate address $GATE is not https, so nothing was downloaded" ;;
esac
case "$GATE" in
  http://127.0.0.1:*[!0-9]* | http://localhost:*[!0-9]*) stop "the gate address $GATE is not https, so nothing was downloaded" ;;
esac

command -v curl >/dev/null 2>&1 || stop "curl is needed"
PY=""
for candidate in python3 python; do
  if command -v "$candidate" >/dev/null 2>&1 && "$candidate" -c 'import sys; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
    PY="$candidate"
    break
  fi
done
[ -n "$PY" ] || stop "Python 3.10 or newer is needed (python3)"

echo "Installing Ship Gate from $GATE into $DEST"
STAGE="$DEST/.download"
rm -rf "$STAGE"
mkdir -p "$STAGE"
trap 'rm -rf "$STAGE"' EXIT

curl -fsSL "$GATE/install/manifest.json" -o "$STAGE/manifest.json" || stop "could not read $GATE/install/manifest.json"
for f in $FILES; do
  mkdir -p "$STAGE/$(dirname "$f")"
  curl -fsSL "$GATE/install/$f" -o "$STAGE/$f" || stop "could not download $f"
done

# Every file must match the manifest before any of them is put in place.
"$PY" - "$STAGE" $FILES <<'CHECK' || stop "a file did not match the manifest, so nothing was installed"
import hashlib, json, pathlib, sys
stage = pathlib.Path(sys.argv[1])
want = json.loads((stage / "manifest.json").read_text(encoding="utf-8"))["files"]
for name in sys.argv[2:]:
    if want.get(name) != hashlib.sha256((stage / name).read_bytes()).hexdigest():
        print("sha256 mismatch: " + name, file=sys.stderr)
        sys.exit(1)
CHECK

for f in $FILES; do
  case "$f" in
    guard/*) to="$DEST/$f" ;;
    *) to="$DEST/bin/$f" ;;
  esac
  mkdir -p "$(dirname "$to")"
  mv -f "$STAGE/$f" "$to"
done

# setup stores the gate address (never a key) and writes the shipgate launcher and the guard's npm and npx.
# It asks before it adds the PATH line, so it reads the answer from the terminal, not from this piped script.
if (: </dev/tty) 2>/dev/null; then
  "$PY" "$DEST/bin/shipgate.py" setup --api-url "$GATE" --path </dev/tty
else
  "$PY" "$DEST/bin/shipgate.py" setup --api-url "$GATE" --path </dev/null
fi

echo ""
echo "Done. Next, in a new terminal:"
echo "  shipgate connect https://github.com/OWNER/REPO    (needs the gh command, signed in)"
echo "  shipgate guard on                                 (npm and npx ask the gate first)"
