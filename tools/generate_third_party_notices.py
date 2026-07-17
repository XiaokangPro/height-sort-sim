"""Generate distribution notices from the exact installed wheel metadata."""

from __future__ import annotations

import argparse
import hashlib
import json
from importlib import metadata
from pathlib import Path
from typing import Any


PACKAGES = {
    "fastjsonschema": {
        "version": "2.21.2",
        "license": "BSD-3-Clause",
        "url": "https://github.com/horejsek/python-fastjsonschema",
    },
    "lark": {
        "version": "1.3.1",
        "license": "MIT",
        "url": "https://github.com/lark-parser/lark",
    },
    "pyglet": {
        "version": "2.1.15",
        "license": "BSD-3-Clause",
        "url": "https://github.com/pyglet/pyglet",
    },
    "pyzmq": {
        "version": "27.1.0",
        "license": "BSD-3-Clause; bundled libzmq MPL-2.0; libsodium ISC; Tornado Apache-2.0",
        "url": "https://github.com/zeromq/pyzmq",
        "source_offer": (
            "The distributed pyzmq wheel contains libzmq 4.3.5. "
            "Corresponding source is available at "
            "https://github.com/zeromq/libzmq/releases/tag/v4.3.5 . "
            "No libzmq source file was modified by this project."
        ),
    },
    "ruckig": {
        "version": "0.19.4",
        "license": "MIT; bundled cpp-httplib MIT; nlohmann/json MIT",
        "url": "https://github.com/pantor/ruckig",
    },
}


def _license_files(distribution: metadata.Distribution) -> list[Path]:
    result: list[Path] = []
    for entry in distribution.files or []:
        name = Path(str(entry)).name.casefold()
        if any(token in name for token in ("license", "notice", "copying", "authors")):
            path = Path(distribution.locate_file(entry))
            if path.is_file():
                result.append(path)
    return sorted(set(result), key=lambda item: str(item).casefold())


def generate(output: Path, manifest_output: Path | None = None) -> dict[str, Any]:
    sections = [
        "THIRD-PARTY SOFTWARE NOTICES",
        "============================",
        "",
        "This distribution does not include the CPython interpreter. The operator must",
        "install CPython 3.13.14 x64 separately and accept its PSF license.",
        "No external CAD model, texture, font, audio, or video asset is distributed.",
        "",
    ]
    manifest: dict[str, Any] = {"schema_version": "1.0", "packages": []}
    for package_name, expected in PACKAGES.items():
        distribution = metadata.distribution(package_name)
        if distribution.version != expected["version"]:
            raise RuntimeError(
                f"{package_name} version {distribution.version} does not match "
                f"{expected['version']}"
            )
        license_paths = _license_files(distribution)
        if not license_paths:
            raise RuntimeError(f"{package_name} wheel contains no license file")
        sections.extend(
            [
                "-" * 78,
                f"{package_name} {distribution.version}",
                f"Project: {expected['url']}",
                f"License summary: {expected['license']}",
            ]
        )
        source_offer = expected.get("source_offer")
        if source_offer:
            sections.extend([f"Source availability: {source_offer}"])
        package_row: dict[str, Any] = {
            "name": package_name,
            "version": distribution.version,
            "license": expected["license"],
            "url": expected["url"],
            "license_files": [],
        }
        for index, license_path in enumerate(license_paths, start=1):
            content = license_path.read_text(encoding="utf-8", errors="replace").strip()
            digest = hashlib.sha256(license_path.read_bytes()).hexdigest()
            sections.extend(
                [
                    "",
                    f"[{package_name} license file {index}: {license_path.name}]",
                    content,
                    "",
                ]
            )
            package_row["license_files"].append(
                {"name": license_path.name, "sha256": digest}
            )
        manifest["packages"].append(package_row)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text("\n".join(sections).rstrip() + "\n", encoding="utf-8")
    manifest["notices_sha256"] = hashlib.sha256(output.read_bytes()).hexdigest()
    if manifest_output is not None:
        manifest_output.parent.mkdir(parents=True, exist_ok=True)
        manifest_output.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
    return manifest


def main() -> int:
    parser = argparse.ArgumentParser(prog="generate_third_party_notices")
    parser.add_argument("--output", type=Path, default=Path("THIRD_PARTY_NOTICES.txt"))
    parser.add_argument("--manifest", type=Path)
    args = parser.parse_args()
    manifest = generate(args.output, args.manifest)
    print(
        json.dumps(
            {
                "status": "passed",
                "packages": len(manifest["packages"]),
                "output": str(args.output.resolve()),
                "sha256": manifest["notices_sha256"],
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
