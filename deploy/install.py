"""Install into one fresh root. Never modifies system services or shell startup."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import venv
from client import install_client

SOURCE = Path(__file__).resolve().parents[1]


def install(root, *, wheel=None, node_archive=None):
    root = root.expanduser().absolute()
    if root.is_symlink() or root.resolve() == SOURCE or SOURCE.is_relative_to(root.resolve()) or root.resolve().is_relative_to(SOURCE):
        raise ValueError("Choose an installation root outside the source repository, without a symlink root")
    if root.exists() and any(root.iterdir()):
        raise ValueError("Initial installer requires an empty root; it will not overwrite an existing installation")
    root.mkdir(parents=True, exist_ok=True)
    root = root.resolve()
    environment = root / ".venv"
    venv.EnvBuilder(with_pip=True).create(environment)
    python = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    cache = root / "var/cache"
    cache.mkdir(parents=True, exist_ok=True)
    # Build from a disposable copy; leave no build or egg-info directories in the source checkout.
    with tempfile.TemporaryDirectory(prefix="install-", dir=cache) as staging:
        staging = Path(staging)
        if wheel:
            package = wheel.resolve()
        else:
            package = staging / "source"
            package.mkdir()
            for name in ("pyproject.toml", "README.md", "MANIFEST.in"):
                shutil.copyfile(SOURCE / name, package / name)
            for name in ("agentic", "apps", "skills", "config", "deploy"):
                shutil.copytree(SOURCE / name, package / name,
                     ignore=shutil.ignore_patterns("__pycache__", "*.pyc", "secrets.env", "agentic.toml", ".env", ".gitkeep"))
        subprocess.run([str(python), "-m", "pip", "install", "--no-cache-dir", str(package)], check=True)
    subprocess.run([str(python), "-m", "agentic", "--root", str(root), "init"], check=True, cwd=root)
    client=install_client(root,SOURCE/'client',node_archive=node_archive)
    binaries = root / "bin"
    binaries.mkdir()
    for name, module in (("agentic", "agentic.cli.main"), ("agentic-kernel", "agentic.kernel.server")):
        if os.name == "nt":
            # Launcher binds all state to its own parent folder, independent of current directory.
            launcher = binaries / (name + ".cmd")
            launcher.write_text('@echo off\r\n"%~dp0..\\.venv\\Scripts\\python.exe" -m ' + module
                                + ' --root "%~dp0.." %*\r\n', encoding="utf-8")
        else:
            launcher = binaries / name
            launcher.write_text('#!/bin/sh\nROOT=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)\n'
                                + 'exec "$ROOT/.venv/bin/python" -m ' + module + ' --root "$ROOT" "$@"\n')
            launcher.chmod(0o755)
    (root / "var/install.json").write_text(json.dumps({"format": 1, "version": "0.4.1.dev1", "sdk_contract_version": 5, **client,
              "managed_apps": ["inspect_station","pick_block"], "managed_skills": ["sdk/core", "sdk/robot", "sdk/system", "sdk/llm", "sdk/memory", "app/inspect_station","app/pick_block"]}, indent=2), encoding="utf-8")
    return root


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path)
    parser.add_argument("--wheel", type=Path, help="Install a prebuilt project wheel; App/Skill resources come from this source distribution")
    parser.add_argument('--node-archive',type=Path,help='Use a downloaded official Node archive; checksum is still verified')
    args = parser.parse_args()
    try:
        print(install(args.root, wheel=args.wheel,node_archive=args.node_archive))
    except (ValueError, OSError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"Installation failed: {error}\n")


if __name__ == "__main__":
    main()
