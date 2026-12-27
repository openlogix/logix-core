#!/usr/bin/env bash
# Prepares an unpacked local logix-core for the host platform without .tgz
# compression, for local development with LOGIX_DEV_ENGINE_CORE_FOLDER.
#
# Usage: scripts/build-dev.sh [--work <folder>] [--yosyshq-release=<date>] [--force]
#
# Progress and tool output go to stderr; stdout prints only the absolute path
# to <work>/<platform>/logix-core on success.

set -euo pipefail

usage() {
  cat <<'EOF'
Usage: scripts/build-dev.sh [--work <folder>] [--yosyshq-release=<date>] [--force]

Prepares an unpacked local logix-core for the current platform and prints its
absolute path on stdout (all progress output goes to stderr).

Options:
  --work <folder>  Work and cache folder (default: ~/.logix/core-dev)
  --yosyshq-release=<yyyy-mm-dd>
                   Try another YosysHQ release than pins.json's, without
                   changing it: the core goes in a folder of its own,
                   <work>/<platform>-<date>/logix-core (docs/design.md,
                   Evaluating a tool release)
  --force          Rebuild local components and re-unpack logix-core even when
                   cached stamps match
  -h, --help       Show this help and exit
EOF
}

work="$HOME/.logix/core-dev"
release=""
force=0

while [ $# -gt 0 ]; do
  case "$1" in
    --work)
      if [ $# -lt 2 ] || [ -z "$2" ]; then
        echo "error: --work requires a folder" >&2
        usage >&2
        exit 2
      fi
      work="$2"
      shift 2
      ;;
    --work=*)
      work="${1#--work=}"
      if [ -z "$work" ]; then
        echo "error: --work requires a folder" >&2
        usage >&2
        exit 2
      fi
      shift
      ;;
    --yosyshq-release=*)
      release="${1#--yosyshq-release=}"
      case "$release" in
        [0-9][0-9][0-9][0-9]-[0-9][0-9]-[0-9][0-9]) ;;
        *)
          echo "error: --yosyshq-release requires a yyyy-mm-dd date" >&2
          exit 2
          ;;
      esac
      shift
      ;;
    --force)
      force=1
      shift
      ;;
    -h|--help)
      usage
      exit 0
      ;;
    *)
      echo "error: unknown argument: $1" >&2
      usage >&2
      exit 2
      ;;
  esac
done

# Prepend standard toolchain locations when present so the script works even
# from minimal PATH environments or when an older Python precedes Homebrew.
for dir in "/opt/homebrew/bin" "$HOME/.cargo/bin" "/opt/homebrew/opt/rustup/bin"; do
  if [ -d "$dir" ]; then
    PATH="$dir:$PATH"
  fi
done
export PATH
export PYTHONDONTWRITEBYTECODE=1

os_name="$(uname -s)"
arch_name="$(uname -m)"
case "$os_name:$arch_name" in
  Darwin:arm64)
    platform="darwin-arm64"
    ;;
  Linux:x86_64)
    platform="linux-x86-64"
    ;;
  MINGW*:x86_64|MSYS*:x86_64|CYGWIN*:x86_64)
    platform="windows-x86-64"
    ;;
  *)
    echo "error: unsupported platform ($os_name $arch_name); supported: darwin-arm64, linux-x86-64, windows-x86-64" >&2
    exit 1
    ;;
esac

py=""
for cand in python3.14 python3.13 python3.12 /opt/homebrew/bin/python3 python3 python; do
  if resolved="$(command -v "$cand" 2>/dev/null)"; then
    if "$resolved" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' >/dev/null 2>&1; then
      py="$resolved"
      break
    fi
  fi
done
if [ -z "$py" ]; then
  echo "error: Python 3.12+ is required (checked python3.14, python3.13, python3.12, /opt/homebrew/bin/python3, python3, python)" >&2
  exit 1
fi

if ! command -v gh >/dev/null 2>&1; then
  echo "error: gh CLI not found in PATH (required to download upstream releases)" >&2
  exit 1
fi

repo="$(cd "$(dirname "$0")/.." && pwd -P)"
work="$(mkdir -p "$work" && cd "$work" && pwd -P)"
downloads="$work/downloads/$platform"
mkdir -p "$downloads"

wdi_tmp=""
cleanup() {
  if [ -n "$wdi_tmp" ] && [ -d "$wdi_tmp" ]; then
    rm -rf "$wdi_tmp"
  fi
}
trap cleanup EXIT

# Compute input hashes for requirements.txt, apps/viewer (+ build-viewer.sh),
# and (on Windows) wdi-simple in one Python invocation.
hashes="$("$py" - "$repo" "$platform" <<'PY'
import hashlib
import json
import os
import sys
from pathlib import Path

repo = Path(sys.argv[1])
platform = sys.argv[2]

def hash_file(h, rel: str, path: Path) -> None:
    data = path.read_bytes()
    h.update(rel.encode("utf-8") + b"\0")
    h.update(f"{len(data)}\0".encode("utf-8"))
    h.update(data)
    h.update(b"\0")

req_hash = hashlib.sha256((repo / "requirements.txt").read_bytes()).hexdigest()

vh = hashlib.sha256()
viewer_dir = repo / "apps" / "viewer"
for root, dirs, files in os.walk(viewer_dir):
    root_path = Path(root)
    if root_path == viewer_dir and "target" in dirs:
        dirs.remove("target")
    dirs.sort()
    for name in sorted(files):
        p = root_path / name
        hash_file(vh, p.relative_to(repo).as_posix(), p)
hash_file(vh, "scripts/build-viewer.sh", repo / "scripts" / "build-viewer.sh")
viewer_hash = vh.hexdigest()

wdi_hash = "-"
wdi_zip = "-"
if platform == "windows-x86-64":
    sys.path.insert(0, str(repo / "scripts"))
    import pins as pins_file  # scripts/pins.py
    pins = pins_file.load(repo)
    wdi_comp = pins["components"]["wdi-simple"]
    wdi_zip = wdi_comp["files"]["windows-x86-64"]
    wh = hashlib.sha256()
    wh.update(json.dumps(wdi_comp, sort_keys=True).encode("utf-8") + b"\0")
    hash_file(wh, "scripts/build-wdi-simple.sh", repo / "scripts" / "build-wdi-simple.sh")
    wdi_hash = wh.hexdigest()

print(req_hash)
print(viewer_hash)
print(wdi_hash)
print(wdi_zip)
PY
)"

{
  IFS= read -r req_hash
  IFS= read -r viewer_hash
  IFS= read -r wdi_hash
  IFS= read -r wdi_zip
} <<EOF
$hashes
EOF

# Cached Python virtual environment for scripts/build.py (msgpack).
venv="$work/venv"
if [ "$platform" = "windows-x86-64" ]; then
  venv_py="$venv/Scripts/python.exe"
else
  venv_py="$venv/bin/python"
fi

if [ ! -x "$venv_py" ]; then
  echo "Creating Python virtualenv in $venv..." >&2
  "$py" -m venv "$venv" >&2
fi

req_stamp="$venv/.requirements.sha256"
if [ "$force" -eq 1 ] || [ ! -f "$req_stamp" ] || [ "$(cat "$req_stamp")" != "$req_hash" ]; then
  echo "Installing Python requirements in $venv..." >&2
  "$venv_py" -m pip install --disable-pip-version-check -r "$repo/requirements.txt" >&2
  printf '%s\n' "$req_hash" > "$req_stamp"
fi

# Out-of-repo incremental build of Logix Viewer.
viewer_tgz="$downloads/logix-viewer-$platform.tgz"
viewer_stamp="$work/viewer-$platform.sha256"
if [ "$force" -eq 1 ] || [ ! -f "$viewer_tgz" ] || [ ! -f "$viewer_stamp" ] || [ "$(cat "$viewer_stamp")" != "$viewer_hash" ]; then
  echo "Building logix-viewer ($platform)..." >&2
  CARGO_TARGET_DIR="$work/viewer-target" "$repo/scripts/build-viewer.sh" "$platform" "$downloads" >&2
  printf '%s\n' "$viewer_hash" > "$viewer_stamp"
fi

# Incremental build of wdi-simple on Windows.
if [ "$platform" = "windows-x86-64" ]; then
  wdi_target="$downloads/$wdi_zip"
  wdi_stamp="$work/wdi-simple.sha256"
  if [ "$force" -eq 1 ] || [ ! -f "$wdi_target" ] || [ ! -f "$wdi_stamp" ] || [ "$(cat "$wdi_stamp")" != "$wdi_hash" ]; then
    echo "Building wdi-simple (windows-x86-64)..." >&2
    wdi_tmp="$(mktemp -d)"
    "$repo/scripts/build-wdi-simple.sh" "$wdi_tmp" >&2
    cp "$wdi_tmp/$wdi_zip" "$wdi_target"
    rm -rf "$wdi_tmp"
    wdi_tmp=""
    printf '%s\n' "$wdi_hash" > "$wdi_stamp"
  fi
fi

compute_core_stamp() {
  "$py" - "$repo" "$work" "$platform" "$release" <<'PY'
import hashlib
import json
import sys
from pathlib import Path

repo = Path(sys.argv[1])
work = Path(sys.argv[2])
platform = sys.argv[3]
release = sys.argv[4]
downloads = work / "downloads" / platform
platforms_all = ("darwin-arm64", "linux-x86-64", "windows-x86-64")

h = hashlib.sha256()
h.update(f"platform:{platform}\0".encode("utf-8"))
for rel in ("pins.json", "scripts/build.py", "scripts/environment.py", "scripts/fpgas.py", "scripts/pins.py"):
    data = (repo / rel).read_bytes()
    h.update(rel.encode("utf-8") + b"\0")
    h.update(f"{len(data)}\0".encode("utf-8"))
    h.update(data)
    h.update(b"\0")

sys.path.insert(0, str(repo / "scripts"))
import pins as pins_file  # scripts/pins.py
pins = pins_file.load(repo, release)
missing = False
for name in sorted(pins["components"]):
    comp = pins["components"][name]
    if platform not in comp.get("platforms", platforms_all):
        continue
    files = comp["files"]
    fname = files[platform] if isinstance(files, dict) else files
    archive = downloads / fname
    if archive.is_file():
        st = archive.stat()
        entry = f"{name}:{fname}:{st.st_size}:{st.st_mtime_ns}"
    else:
        missing = True
        entry = f"{name}:{fname}:missing"
    h.update(entry.encode("utf-8") + b"\0")

status = "missing" if missing else "ready"
print(f"{status}:{h.hexdigest()}")
print((work / (platform + (f"-{release}" if release else "")) / "logix-core").resolve())
PY
}

core="$work/$platform${release:+-$release}/logix-core"
core_stamp_file="$work/core-$platform${release:+-$release}.stamp"

stamp_out="$(compute_core_stamp)"
{
  IFS= read -r core_stamp
  IFS= read -r core_abs
} <<EOF
$stamp_out
EOF

if [ "$force" -eq 0 ] \
  && [ -f "$core/logix-core.json" ] \
  && [ -f "$core_stamp_file" ] \
  && [ "${core_stamp#ready:}" != "$core_stamp" ] \
  && [ "$(cat "$core_stamp_file")" = "$core_stamp" ]; then
  echo "logix-core ($platform) is up to date" >&2
  printf '%s\n' "$core_abs"
  exit 0
fi

echo "Preparing unpacked logix-core ($platform)..." >&2
"$venv_py" "$repo/scripts/build.py" --platform "$platform" --work "$work" \
  ${release:+--yosyshq-release "$release"} >&2

final_stamp_out="$(compute_core_stamp)"
{
  IFS= read -r final_core_stamp
  IFS= read -r core_abs
} <<EOF
$final_stamp_out
EOF
printf '%s\n' "$final_core_stamp" > "$core_stamp_file"

printf '%s\n' "$core_abs"
