#!/usr/bin/env python3
"""
Cross-platform Jupyter launcher.
This is compatible with the existing Windows-style start_jupyter.py, but the
recommended Linux entry point is ./start.sh.
"""
import os
import sys
import subprocess
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
WORK_DIR = BASE_DIR
VENV_DIR = BASE_DIR / ".venv"
REQUIREMENTS = BASE_DIR / "requirements.txt"

def in_venv() -> bool:
    return getattr(sys, "base_prefix", sys.prefix) != sys.prefix

def venv_python() -> Path:
    return VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")

def create_venv() -> None:
    if not venv_python().exists():
        print(f"[start] Creating venv: {VENV_DIR}")
        subprocess.check_call([sys.executable, "-m", "venv", str(VENV_DIR)])

def restart_in_venv() -> None:
    py = venv_python()
    result = subprocess.run([str(py), str(Path(__file__).resolve())] + sys.argv[1:])
    sys.exit(result.returncode)

def install_dependencies(force: bool = False) -> None:
    stamp = VENV_DIR / ".deps_installed"
    if not force and stamp.exists() and (not REQUIREMENTS.exists() or stamp.stat().st_mtime >= REQUIREMENTS.stat().st_mtime):
        print("[start] Dependencies are up to date.")
        return
    subprocess.check_call([sys.executable, "-m", "pip", "install", "--upgrade", "pip", "wheel", "setuptools"])
    subprocess.check_call([sys.executable, "-m", "pip", "install", "-r", str(REQUIREMENTS)])
    stamp.write_text("ok\n", encoding="utf-8")

def main() -> None:
    args = sys.argv[1:]
    if not in_venv():
        create_venv()
        restart_in_venv()
    if args and args[0] == "setup":
        install_dependencies(force=True)
        print("[start] Setup complete.")
        return
    install_dependencies()
    cmd = [
        sys.executable, "-m", "notebook",
        f"--ServerApp.root_dir={WORK_DIR}",
        "--NotebookApp.open_browser=True",
        "--ServerApp.open_browser=True",
    ] + args
    sys.exit(subprocess.run(cmd, cwd=str(WORK_DIR)).returncode)

if __name__ == "__main__":
    main()
