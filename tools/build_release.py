"""Build a deterministic Windows A0 deployment ZIP without redistributing Python."""

from __future__ import annotations

import argparse
import hashlib
import json
import platform
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any

from shared.config import PROJECT_ROOT
from tools.generate_third_party_notices import generate as generate_notices


RELEASE_VERSION = "0.6.0-a0"
RELEASE_NAME = f"height-sort-sim-{RELEASE_VERSION}-win11-x64"
COPY_DIRECTORIES = ("shared", "plc_app", "robot_app", "visual_app", "config", "tools")
ROOT_FILES = (
    "README.md",
    "LICENSE",
    "requirements.lock",
    "pyproject.toml",
)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _ignore(_directory: str, names: list[str]) -> set[str]:
    return {
        name
        for name in names
        if name == "__pycache__"
        or name.endswith((".pyc", ".pyo"))
        or name in {"build_release.py"}
    }


def _safe_remove(path: Path, allowed_parent: Path) -> None:
    resolved = path.resolve()
    parent = allowed_parent.resolve()
    if resolved.parent != parent:
        raise RuntimeError(f"refusing to remove path outside {parent}: {resolved}")
    if resolved.exists():
        shutil.rmtree(resolved)


def _copy_runtime(staging: Path) -> None:
    for directory in COPY_DIRECTORIES:
        shutil.copytree(
            PROJECT_ROOT / directory,
            staging / directory,
            ignore=_ignore,
        )
    docs_target = staging / "docs"
    docs_target.mkdir()
    for path in sorted((PROJECT_ROOT / "docs").glob("*.md")):
        shutil.copy2(path, docs_target / path.name)
    for file_name in ROOT_FILES:
        shutil.copy2(PROJECT_ROOT / file_name, staging / file_name)
    scripts_target = staging / "scripts"
    shutil.copytree(PROJECT_ROOT / "deployment" / "windows", scripts_target)
    (staging / "logs" / "messages").mkdir(parents=True)
    (staging / "run").mkdir()
    (staging / "VERSION.txt").write_text(RELEASE_VERSION + "\n", encoding="utf-8")


def _download_wheels(staging: Path) -> list[Path]:
    wheelhouse = staging / "wheelhouse"
    wheelhouse.mkdir()
    command = [
        sys.executable,
        "-m",
        "pip",
        "download",
        "--disable-pip-version-check",
        "--only-binary=:all:",
        "--require-hashes",
        "--dest",
        str(wheelhouse),
        "-r",
        str(PROJECT_ROOT / "requirements.lock"),
    ]
    subprocess.run(command, cwd=PROJECT_ROOT, check=True)
    wheels = sorted(wheelhouse.glob("*.whl"))
    if len(wheels) != 5:
        raise RuntimeError(f"expected 5 runtime wheels, found {len(wheels)}")
    return wheels


def _write_manifest(staging: Path, wheels: list[Path]) -> Path:
    files: list[dict[str, Any]] = []
    for path in sorted(item for item in staging.rglob("*") if item.is_file()):
        if path.name == "release-manifest.json":
            continue
        files.append(
            {
                "path": path.relative_to(staging).as_posix(),
                "size": path.stat().st_size,
                "sha256": _sha256(path),
            }
        )
    manifest = {
        "schema_version": "1.0",
        "product": "PLC高度分拣系统A0",
        "version": RELEASE_VERSION,
        "platform": "Windows 11 x64",
        "required_python": "CPython 3.13.14 x64 (not redistributed)",
        "build_python": platform.python_version(),
        "runtime_dependencies": 5,
        "wheel_files": [path.name for path in wheels],
        "file_count": len(files),
        "files": files,
    }
    output = staging / "release-manifest.json"
    output.write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return output


def _deterministic_zip(staging: Path, output: Path) -> None:
    if output.exists():
        output.unlink()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(item for item in staging.rglob("*") if item.is_file()):
            relative = Path(staging.name) / path.relative_to(staging)
            info = zipfile.ZipInfo(relative.as_posix(), date_time=(2026, 7, 17, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, path.read_bytes(), compress_type=zipfile.ZIP_DEFLATED, compresslevel=9)


def build(output_root: Path) -> dict[str, Any]:
    if platform.python_version() != "3.13.14" or sys.maxsize <= 2**32:
        raise RuntimeError("release build requires CPython 3.13.14 x64")
    output_root = output_root.resolve()
    output_root.mkdir(parents=True, exist_ok=True)
    staging = output_root / RELEASE_NAME
    _safe_remove(staging, output_root)
    staging.mkdir()
    _copy_runtime(staging)
    wheels = _download_wheels(staging)
    generate_notices(
        staging / "THIRD_PARTY_NOTICES.txt",
        staging / "docs" / "third-party-manifest.json",
    )
    manifest = _write_manifest(staging, wheels)
    archive = output_root / f"{RELEASE_NAME}.zip"
    _deterministic_zip(staging, archive)
    archive_sha256 = _sha256(archive)
    checksum = output_root / f"{archive.name}.sha256"
    checksum.write_text(
        f"{archive_sha256} *{archive.name}\n",
        encoding="ascii",
    )
    return {
        "status": "passed",
        "release_directory": str(staging),
        "archive": str(archive),
        "archive_size": archive.stat().st_size,
        "archive_sha256": archive_sha256,
        "checksum_file": str(checksum),
        "manifest_sha256": _sha256(manifest),
        "wheels": [path.name for path in wheels],
    }


def main() -> int:
    parser = argparse.ArgumentParser(prog="build_release")
    parser.add_argument("--output", type=Path, default=PROJECT_ROOT / "dist")
    args = parser.parse_args()
    report = build(args.output)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
