#!/usr/bin/env bash
# Linux/macOS launcher for the ThermoProvider Jupyter workspace.
# Usage:
#   ./start.sh              # create .venv, install requirements, run Jupyter
#   ./start.sh setup        # only create .venv and install Python requirements
#   ./start.sh install-pep  # also download/build CPROPEP into ./external/cpropep
#   ./start.sh --port=8899  # pass args to Jupyter

set -Eeuo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")"

PYTHON_BIN="${PYTHON_BIN:-python3}"
VENV_DIR=".venv"
VENV_PY="$VENV_DIR/bin/python"

if ! command -v "$PYTHON_BIN" >/dev/null 2>&1; then
  echo "[start] ERROR: python3 not found. Install Python 3.10+ first." >&2
  exit 1
fi

if [[ ! -x "$VENV_PY" ]]; then
  echo "[start] Creating virtual environment: $VENV_DIR"
  "$PYTHON_BIN" -m venv "$VENV_DIR"
fi

# shellcheck disable=SC1091
source "$VENV_DIR/bin/activate"

python -m pip install --upgrade pip wheel setuptools
python -m pip install -r requirements.txt

case "${1:-}" in
  setup)
    echo "[start] Setup complete. Run ./start.sh to launch Jupyter."
    exit 0
    ;;
  install-pep)
    python tools/install_propep.py --yes
    echo "[start] CPROPEP install step complete."
    exit 0
    ;;
esac

mkdir -p notebooks data external
python -m notebook --ServerApp.root_dir="$PWD" --NotebookApp.open_browser=True --ServerApp.open_browser=True "$@"
