"""Assemble Pages into a fresh directory and replace a verified previous build."""
from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MARKER = ".whykit-site-build"
STATE_MARKER = ".whykit-site-state"
sys.path.insert(0, str(ROOT / "src"))

from whykit.io import _acquire_exclusive, open_regular_binary  # noqa: E402


def fingerprint(directory: Path) -> str:
    """Include names and bytes: refuse to discard edits or files added after a build."""
    def unreadable(error: OSError) -> None:
        raise error

    digest = hashlib.sha256()
    # rglob can silently skip directories that cannot be read. An incomplete
    # inventory cannot establish that the previous output is safe to replace.
    paths = (Path(parent) / name for parent, directories, files in os.walk(directory, onerror=unreadable)
             for name in (*directories, *files))
    for path in sorted(paths):
        name = path.relative_to(directory).as_posix()
        if path.is_symlink():
            raise ValueError(f"Unexpected symlink in build: {name}")
        if name == MARKER:
            continue
        if path.is_dir():
            entry = "directory"
        elif path.is_file():
            with path.open("rb") as source:
                entry = hashlib.file_digest(source, "sha256").hexdigest()
        else:
            raise ValueError(f"Unexpected file type in build: {name}")
        digest.update(os.fsencode(name) + b"\0" + entry.encode() + b"\0")
    return digest.hexdigest()


def intact_build(out: Path) -> bool:
    if out.is_symlink() or not out.is_dir():
        return False
    marker = out / MARKER
    return (not marker.is_symlink() and marker.is_file() and marker.stat().st_size == 65
            and marker.read_bytes() == (fingerprint(out) + "\n").encode())


def empty_directory(path: Path) -> bool:
    return not path.is_symlink() and path.is_dir() and not any(path.iterdir())


def replaceable(out: Path) -> bool:
    return empty_directory(out) or intact_build(out)


def build_demo(destination: Path) -> None:
    source = ROOT / "apps/explorer"
    # The indexer writes into src/generated and Vite empties dist. A local
    # Explorer or another site build may be using either directory.
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix="whykit-pages-demo-") as work:
        root = Path(work)
        app = root / "apps/explorer"
        app.mkdir(parents=True)
        for name in ("package.json", "tsconfig.json", "vite.config.ts", "index.html"):
            shutil.copyfile(source / name, app / name)
        for directory in ("src", "scripts", "public"):
            if (source / directory).is_dir():
                shutil.copytree(source / directory, app / directory, ignore=shutil.ignore_patterns("generated"))
        # Keep Vite's own caches local as well. Link installed packages and
        # executables individually so node_modules itself stays writable here.
        modules = app / "node_modules"
        modules.mkdir()
        if (source / "node_modules").is_dir():
            for package in (source / "node_modules").iterdir():
                if not package.name.startswith(".") or package.name == ".bin":
                    (modules / package.name).symlink_to(package, target_is_directory=package.is_dir())
        (root / "scripts").mkdir()
        shutil.copyfile(ROOT / "scripts/whykit.py", root / "scripts/whykit.py")
        shutil.copytree(ROOT / "src/whykit", root / "src/whykit", ignore=shutil.ignore_patterns("__pycache__"))
        env = {**os.environ, "WHYKIT_VAULT_DIR": str(ROOT / "examples/payments"),
               "WHYKIT_EXPLORER_PRIVATE": ""}
        subprocess.run(["npm", "run", "build", "--prefix", str(app)], env=env, check=True)
        shutil.copytree(app / "dist", destination)


def recover_previous(out: Path, previous: Path, discarded: Path) -> None:
    if not previous.exists() and not previous.is_symlink():
        return
    if previous.is_symlink() or not previous.is_dir():
        raise ValueError(f"Unexpected previous site: {previous}")
    if empty_directory(out):
        # A placeholder can have appeared after interruption. rmdir refuses
        # to remove it if another process has since populated it.
        out.rmdir()
    if not out.exists() and not out.is_symlink():
        previous.rename(out)
    elif intact_build(out) and replaceable(previous):
        # A stop during deletion must not leave a partial recovery snapshot.
        previous.rename(discarded)
        shutil.rmtree(discarded)
    else:
        raise ValueError(f"Output changed; previous site preserved in {previous}")


def install(stage: Path, out: Path, previous: Path) -> None:
    if not out.exists() and not out.is_symlink():
        stage.rename(out)
        return
    if not replaceable(out):
        raise ValueError(f"Output changed during the build: {out}")
    out.rename(previous)
    try:
        if not replaceable(previous):
            raise ValueError(f"Output changed during replacement: {out}")
        stage.rename(out)
    except (OSError, ValueError) as error:
        if out.exists() or out.is_symlink():
            raise ValueError(f"Output occupied during install. Previous site saved in {previous}") from error
        previous.rename(out)
        raise
    recover_previous(out, previous, stage.parent / "discard")


def build(out: Path) -> None:
    if out.is_symlink():
        raise ValueError(f"Unsafe site output: {out}")
    out = out.resolve()
    if out == ROOT or out in ROOT.parents or out.is_relative_to(ROOT / "site"):
        raise ValueError(f"Unsafe site output: {out}")
    state = out.with_name("." + out.name + ".whykit-build")
    if state.is_symlink():
        raise ValueError(f"Unsafe site build directory: {state}")
    state.mkdir(parents=True, exist_ok=True)
    owner = state / STATE_MARKER
    if not owner.exists() and not owner.is_symlink() and not any(state.iterdir()):
        try:
            owner.touch(exist_ok=False)
        except FileExistsError:
            pass  # Another builder claimed the empty directory.
    if owner.is_symlink() or not owner.is_file() or owner.stat().st_size != 0:
        raise ValueError(f"Directory is not marked as WhyKit site build state: {state}")
    previous = state / "previous"
    # Keep one lock file per output. The OS releases the lock on process exit,
    # including a forced stop. Unlinking the file could split waiting builders.
    with open_regular_binary(state / "lock", write=True) as handle:
        _acquire_exclusive(handle, non_blocking=True)
        scratch = state / "scratch"
        if scratch.is_symlink():
            raise ValueError(f"Unsafe site scratch directory: {scratch}")
        if scratch.exists():
            shutil.rmtree(scratch)
        scratch.mkdir()
        try:
            discarded = scratch / "discard"
            recover_previous(out, previous, discarded)
            if (out.exists() or out.is_symlink()) and not replaceable(out):
                raise ValueError(f"Output contains files outside an intact WhyKit build: {out}")
            stage = scratch / "new"
            shutil.copytree(ROOT / "site", stage)
            (stage / ".nojekyll").touch()
            if os.environ.get("WHYKIT_SITE_DEMO") == "1":
                build_demo(stage / "demo")
            (stage / MARKER).write_bytes((fingerprint(stage) + "\n").encode("ascii"))
            install(stage, out, previous)
        finally:
            shutil.rmtree(scratch)
    print(f"Site assembled in {out}")


if __name__ == "__main__":
    try:
        build(Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "_site")
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(f"Site build failed: {error}")
