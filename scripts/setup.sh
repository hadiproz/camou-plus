#!/usr/bin/env bash
set -euo pipefail
_ROOT="$(dirname -- "$(dirname -- "$(readlink -f -- "$0")")")"
if [[ -n ${CAMOU_PYTHON:-} ]]; then
    PYTHON_BIN="$CAMOU_PYTHON"
else
    PYTHON_BIN=""
    for candidate in python3.14 python3.13 python3.12 python3.11 python3; do
        if command -v "$candidate" >/dev/null 2>&1; then
            PYTHON_BIN="$candidate"
            break
        fi
    done
    if [[ -z $PYTHON_BIN ]]; then
        echo "Error: Python 3.11-3.14 not found in PATH (set CAMOU_PYTHON to specify)." >&2
        exit 1
    fi
fi
PYTHON_BIN="$(command -v "$PYTHON_BIN")"
source "$_ROOT/env.sh"
export PIP_NO_CACHE_DIR=1 PIP_DISABLE_PIP_VERSION_CHECK=1

if (( $# > 1 )) || [[ $# == 1 && ${1:-} != --recreate ]]; then
    echo "Usage: scripts/setup.sh [--recreate]" >&2
    exit 2
fi
"$PYTHON_BIN" -c 'import sys
if not (3, 11) <= sys.version_info < (3, 15):
    sys.exit("camou-plus requires Python 3.11 through 3.14")'

if [[ ${1:-} == --recreate ]]; then
    "$PYTHON_BIN" -m venv --clear "$_ROOT/.venv"
elif [[ ! -x $_ROOT/.venv/bin/python ]]; then
    "$PYTHON_BIN" -m venv "$_ROOT/.venv"
fi
python="$_ROOT/.venv/bin/python"
"$_ROOT/.venv/bin/pip" install --no-cache-dir -e "$_ROOT[dev]" --quiet

camoucat=("$python" -m camoucore.camoucat)
"${camoucat[@]}" --help >/dev/null
stable=official/stable/159.0-beta.43

# Reuse the cached model after recreating the virtual environment.
model="$XDG_CACHE_HOME/camoucat/fpgen"
data="$("$python" -c 'from camoucore.fpgen_model import fpgen_data_dir; print(fpgen_data_dir())')"
if [[ -d $model && ! -e $data && ! -L $data ]]; then
    ln -s -- "$model" "$data"
fi
# Avoid re-downloading the GeoIP database on every setup run.
if ! "$python" - "$stable" <<'PY'
import sys

from camoucore.camoucat.multiversion import get_active_path, load_config
from camoucore.camoucat.pkgman import Version
from camoucore.fpgen_model import is_pinned
from camoucore.geolocation import MMDB_DIR

config = load_config()
active = get_active_path()
ready = (
    active and f"{config.get('channel')}/{config.get('pinned')}" == sys.argv[1]
    and Version.from_path(active).full_string == config['pinned']
    and is_pinned() and any(MMDB_DIR.glob("*.mmdb"))
)
sys.exit(0 if ready else 1)
PY
then
    "${camoucat[@]}" fetch "$stable" </dev/null
    # A named fetch installs the build. The launcher needs an explicit active pin.
    "${camoucat[@]}" sync
    "${camoucat[@]}" set "$stable"
fi

# fpgen expects its model beside its package. Keep only a link in the venv.
if [[ -d $data && ! -L $data && ! -e $model ]]; then
    mv -- "$data" "$model"
    ln -s -- "$model" "$data"
fi
"$python" - "$stable" "$model" <<'PY'
import platform
import sys
from pathlib import Path

from camoucore.camoucat.multiversion import load_config
from camoucore.camoucat.pkgman import INSTALL_DIR, installed_verstr
from camoucore.fpgen_model import fpgen_data_dir, is_pinned
from camoucore.geolocation import GEOIP_DIR

version = installed_verstr()
if f"{load_config().get('channel')}/{version}" != sys.argv[1]:
    sys.exit("Failed to activate the requested stable Camoucat build")
if fpgen_data_dir().resolve() != Path(sys.argv[2]) or not is_pinned():
    sys.exit("Missing or invalid fpgen model in the project cache")
print(f"Python {platform.python_version()}")
print(f"INSTALL_DIR={INSTALL_DIR}")
print(f"GEOIP_DIR={GEOIP_DIR}")
print(f"Camoucat v{version}")
PY
du -sh "$_ROOT/.venv" "$_ROOT/.cache"
