#!/usr/bin/env python3
"""
Download/build CPROPEP for Linux and register its executable for ThermoProvider.

The script tries, in order:
  1. existing CPROPEP_BIN / PATH / external/cpropep executable;
  2. latest Linux release asset from a-lberto/cpropep-git;
  3. git clone + CMake build from a-lberto/cpropep-git;
  4. legacy SourceForge source archive as a last-resort build attempt.

It writes .thermo_tools.json with the discovered executable path.
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import stat
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path
from urllib.request import Request, urlopen

PROJECT_ROOT = Path(__file__).resolve().parents[1]
EXTERNAL_DIR = PROJECT_ROOT / "external"
INSTALL_DIR = EXTERNAL_DIR / "cpropep"
CONFIG_PATH = PROJECT_ROOT / ".thermo_tools.json"

GITHUB_REPO_API = "https://api.github.com/repos/a-lberto/cpropep-git/releases/latest"
GITHUB_REPO_URL = "https://github.com/a-lberto/cpropep-git.git"
SOURCEFORGE_SRC = "https://downloads.sourceforge.net/project/rocketworkbench/rocketworkbench/1.0/cpropep-src-1.0.tar.gz"
SOURCEFORGE_DATA = "https://downloads.sourceforge.net/project/rocketworkbench/rocketworkbench/1.0/cpropep-data-1.0.zip"

NAMES = ["cpropep", "cpropep.exe", "propep", "propep.exe", "pep", "pep.exe"]


def run(cmd: list[str], cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess:
    print("[propep] $", " ".join(cmd))
    return subprocess.run(cmd, cwd=cwd, text=True, check=check)


def find_exe(base: Path | None = None) -> Path | None:
    env = os.environ.get("CPROPEP_BIN")
    if env and Path(env).exists():
        return Path(env).resolve()
    for name in NAMES:
        found = shutil.which(name)
        if found:
            return Path(found).resolve()
    roots = [PROJECT_ROOT, INSTALL_DIR, INSTALL_DIR / "bin", INSTALL_DIR / "build"]
    if base:
        roots.insert(0, base)
    for root in roots:
        if not root.exists():
            continue
        for p in root.rglob("*"):
            if p.is_file() and p.name in NAMES:
                try:
                    p.chmod(p.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
                except Exception:
                    pass
                if os.access(p, os.X_OK):
                    return p.resolve()
    return None


def save_config(exe: Path) -> None:
    data = {}
    if CONFIG_PATH.exists():
        try:
            data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
        except Exception:
            data = {}
    data["CPROPEP_BIN"] = str(exe)
    data["cpropep_bin"] = str(exe)
    CONFIG_PATH.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"[propep] Registered CPROPEP_BIN={exe}")


def download(url: str, dst: Path) -> None:
    print(f"[propep] Downloading: {url}")
    req = Request(url, headers={"User-Agent": "thermo-provider-installer/1.0"})
    with urlopen(req, timeout=60) as r, dst.open("wb") as f:
        shutil.copyfileobj(r, f)


def extract(archive: Path, dst: Path) -> None:
    print(f"[propep] Extracting: {archive.name}")
    dst.mkdir(parents=True, exist_ok=True)
    if archive.suffix == ".zip":
        with zipfile.ZipFile(archive) as z:
            z.extractall(dst)
    elif archive.suffixes[-2:] == [".tar", ".gz"] or archive.suffix == ".tgz":
        with tarfile.open(archive) as t:
            t.extractall(dst)
    else:
        raise RuntimeError(f"Unknown archive format: {archive}")


def try_github_release() -> Path | None:
    try:
        tmp = INSTALL_DIR / "_download"
        tmp.mkdir(parents=True, exist_ok=True)
        req = Request(GITHUB_REPO_API, headers={"User-Agent": "thermo-provider-installer/1.0"})
        with urlopen(req, timeout=30) as r:
            release = json.loads(r.read().decode("utf-8"))
        assets = release.get("assets", [])
        sysname = platform.system().lower()
        machine = platform.machine().lower()
        def score(asset: dict) -> int:
            name = asset.get("name", "").lower()
            s = 0
            if sysname in name or "linux" in name:
                s += 5
            if machine in name or "x86_64" in name or "amd64" in name:
                s += 3
            if name.endswith((".tar.gz", ".tgz", ".zip")):
                s += 2
            return s
        candidates = sorted([a for a in assets if a.get("browser_download_url")], key=score, reverse=True)
        if not candidates or score(candidates[0]) < 5:
            print("[propep] No suitable Linux release asset found; will build from source.")
            return None
        asset = candidates[0]
        url = asset["browser_download_url"]
        archive = tmp / asset["name"]
        download(url, archive)
        extract(archive, INSTALL_DIR)
        return find_exe(INSTALL_DIR)
    except Exception as exc:
        print(f"[propep] GitHub release install failed: {exc}")
        return None


def try_git_cmake_build() -> Path | None:
    if not shutil.which("git") or not shutil.which("cmake"):
        print("[propep] git/cmake not found. On Debian/Ubuntu run: sudo apt install git cmake build-essential")
        return None
    try:
        src_dir = INSTALL_DIR / "src"
        if not src_dir.exists():
            INSTALL_DIR.mkdir(parents=True, exist_ok=True)
            run(["git", "clone", "--depth", "1", GITHUB_REPO_URL, str(src_dir)])
        build_dir = INSTALL_DIR / "build"
        run(["cmake", "-S", str(src_dir), "-B", str(build_dir), "-DCMAKE_BUILD_TYPE=Release"])
        jobs = str(os.cpu_count() or 2)
        run(["cmake", "--build", str(build_dir), "--config", "Release", "-j", jobs])
        return find_exe(INSTALL_DIR)
    except Exception as exc:
        print(f"[propep] Git/CMake build failed: {exc}")
        return None


def try_sourceforge_build() -> Path | None:
    if not shutil.which("make"):
        print("[propep] make not found. On Debian/Ubuntu run: sudo apt install build-essential")
        return None
    try:
        sf_dir = INSTALL_DIR / "sourceforge"
        dl = INSTALL_DIR / "_download"
        dl.mkdir(parents=True, exist_ok=True)
        src_archive = dl / "cpropep-src-1.0.tar.gz"
        data_archive = dl / "cpropep-data-1.0.zip"
        if not src_archive.exists():
            download(SOURCEFORGE_SRC, src_archive)
        if not data_archive.exists():
            download(SOURCEFORGE_DATA, data_archive)
        extract(src_archive, sf_dir)
        extract(data_archive, sf_dir)
        # Try make in every plausible directory.
        for makefile in sf_dir.rglob("Makefile"):
            try:
                run(["make"], cwd=makefile.parent, check=False)
            except Exception:
                pass
        return find_exe(sf_dir)
    except Exception as exc:
        print(f"[propep] SourceForge build failed: {exc}")
        return None


def install(yes: bool = False, prefer_binary: bool = True) -> Path:
    existing = find_exe()
    if existing:
        save_config(existing)
        return existing
    if not yes:
        answer = input("Download/build CPROPEP into ./external/cpropep? [y/N] ").strip().lower()
        if answer not in {"y", "yes", "д", "да"}:
            raise SystemExit("Cancelled")
    EXTERNAL_DIR.mkdir(parents=True, exist_ok=True)
    exe = None
    if prefer_binary:
        exe = try_github_release()
    if exe is None:
        exe = try_git_cmake_build()
    if exe is None:
        exe = try_sourceforge_build()
    if exe is None:
        raise RuntimeError(
            "Unable to install CPROPEP automatically. Install build tools, then retry:\n"
            "  sudo apt install git cmake build-essential\n"
            "  python tools/install_propep.py --yes\n"
            "Or set CPROPEP_BIN=/absolute/path/to/cpropep"
        )
    save_config(exe)
    return exe


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--yes", "-y", action="store_true", help="do not ask before download/build")
    parser.add_argument("--source", action="store_true", help="skip release asset and build from source")
    args = parser.parse_args()
    exe = install(yes=args.yes, prefer_binary=not args.source)
    print(f"[propep] OK: {exe}")


if __name__ == "__main__":
    main()
