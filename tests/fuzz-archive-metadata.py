# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Fuzz metadata readers for wheels and source distributions."""

from __future__ import annotations

import importlib.util
import io
import sys
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast


class VerifyModule(Protocol):
    MAX_METADATA_BYTES: int
    DistributionError: type[Exception]

    def read_wheel_metadata(self, path: Path) -> bytes: ...

    def read_sdist_metadata(self, path: Path) -> bytes: ...


def _load_module(name: str, path: Path) -> object:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


ROOT = Path(__file__).resolve().parents[1]
VERIFY = cast(
    VerifyModule,
    _load_module("verify_distributions", ROOT / "scripts/verify-distributions.py"),
)


def _wheel(compress_type: int = zipfile.ZIP_STORED) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=compress_type) as archive:
        archive.writestr(
            "demo_project-1.2.3.dist-info/METADATA",
            b"Metadata-Version: 2.1\nName: demo-project\nVersion: 1.2.3\n\n",
        )
    return output.getvalue()


def _corrupt_wheel(kind: str) -> bytes:
    data = bytearray(_wheel(zipfile.ZIP_DEFLATED))
    local = data.index(b"PK\x03\x04")
    central = data.index(b"PK\x01\x02")
    if kind == "encrypted":
        data[local + 6] |= 1
        data[central + 8] |= 1
    elif kind == "unsupported":
        data[local + 8 : local + 10] = (99).to_bytes(2, "little")
        data[central + 10 : central + 12] = (99).to_bytes(2, "little")
    elif kind == "deflate":
        name_length = int.from_bytes(data[local + 26 : local + 28], "little")
        extra_length = int.from_bytes(data[local + 28 : local + 30], "little")
        compressed = local + 30 + name_length + extra_length
        data[compressed] = 0xFF
    else:
        raise ValueError(f"unknown wheel mutation: {kind}")
    return bytes(data)


WHEEL_SEEDS = (
    _wheel(),
    _corrupt_wheel("encrypted"),
    _corrupt_wheel("unsupported"),
    _corrupt_wheel("deflate"),
)
SDIST_SEEDS = (b"not a gzip archive",)


def check_archive_result(result: object) -> None:
    """Check the documented metadata bytes and archive-size limit."""
    if not isinstance(result, bytes):
        raise AssertionError("archive reader did not return bytes")
    if len(result) > VERIFY.MAX_METADATA_BYTES:
        raise AssertionError("archive reader returned oversized metadata")


def check_archive(kind: str, data: bytes) -> None:
    suffix = ".whl" if kind == "wheel" else ".tar.gz"
    reader: Callable[[Path], bytes] = (
        VERIFY.read_wheel_metadata if kind == "wheel" else VERIFY.read_sdist_metadata
    )
    with tempfile.TemporaryDirectory(prefix="fuzz-archive-") as directory:
        path = Path(directory) / f"x{suffix}"
        _ = path.write_bytes(data)
        try:
            result = reader(path)
        except VERIFY.DistributionError:
            return
        check_archive_result(result)


def TestOneInput(data: bytes) -> None:
    if len(data) > 65536:
        return
    check_archive("wheel", data)
    check_archive("sdist", data)


def seed_inputs() -> tuple[bytes, ...]:
    return WHEEL_SEEDS + SDIST_SEEDS


def main() -> None:
    import atheris  # type: ignore[import-not-found]  # pyright: ignore[reportMissingModuleSource]

    with tempfile.TemporaryDirectory(prefix="fuzz-archive-seeds-") as directory:
        seed_dir = Path(directory)
        for index, seed in enumerate(seed_inputs()):
            _ = (seed_dir / f"seed-{index}").write_bytes(seed)
        arguments = list(sys.argv)
        if not any(Path(argument).is_file() for argument in arguments[1:]):
            arguments.append(str(seed_dir))
        _ = atheris.Setup(arguments, TestOneInput)
        _ = atheris.Fuzz()


if __name__ == "__main__":
    main()
