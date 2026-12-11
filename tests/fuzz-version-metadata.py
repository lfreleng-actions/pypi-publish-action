# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Fuzz version normalisation and core metadata validation."""

from __future__ import annotations

import importlib.util
import re
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast


class VerifyModule(Protocol):
    DistributionError: type[Exception]

    def canonical_version(self, version: str) -> str | None: ...

    def parse_metadata(self, path: Path, raw: bytes) -> tuple[str, str]: ...


class VersionHarness(Protocol):
    VERSION_SEEDS: tuple[bytes, ...]
    METADATA_SEEDS: tuple[bytes, ...]

    def TestOneInput(self, data: bytes) -> None: ...

    def check_version(self, raw: str, expected: str | None = None) -> None: ...

    def check_metadata(
        self, raw: bytes, expected: tuple[str, str] | None = None
    ) -> None: ...

    def check_invalid_version(self, raw: str) -> None: ...

    def check_version_result(
        self, result: object, expected: str | None = None
    ) -> None: ...

    def check_metadata_result(self, result: object) -> None: ...


def _load_module(name: str, path: Path) -> object:
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {path}")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _get_callable(module: object, name: str) -> Callable[..., object]:
    return cast(Callable[..., object], getattr(module, name))


ROOT = Path(__file__).resolve().parents[1]
verify = cast(
    VerifyModule,
    _load_module("verify_distributions", ROOT / "scripts/verify-distributions.py"),
)
VERSION_SEEDS = (
    b"1.2.3",
    b"v1.02.0-RC01",
    b"1." + b"9" * 5000,
    "1.0prev\u0130ew1".encode("utf-8"),
    "1.0+\u017f".encode("utf-8"),
)
METADATA_SEEDS = (
    b"Metadata-Version: 2.1\nName: demo-project\nVersion: 1.2.3\n\n",
    b"Metadata-Version: 2.1\nName: demo-project\nVersion: 1." + b"9" * 5000 + b"\n\n",
    "Metadata-Version: 2.1\nName: \u017f\nVersion: 1.2.3\n\n".encode("utf-8"),
)
_ASCII_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?\Z")


def check_version_result(result: object, expected: str | None = None) -> None:
    """Check PEP 440 result properties and any known-by-construction answer."""
    if result is None:
        if expected is not None:
            raise AssertionError("valid seeded version was rejected")
        return
    if not isinstance(result, str) or not result.isascii():
        raise AssertionError("version result is not an ASCII string")
    if expected is not None and result != expected:
        raise AssertionError("version result differs from the seeded answer")
    if verify.canonical_version(result) != result:
        raise AssertionError("version result is not a fixed point")


def check_metadata_result(result: object) -> None:
    """Check the documented shape and ASCII project-name constraints."""
    if type(result) is not tuple:
        raise AssertionError("metadata result is not a two-item tuple")
    items = cast(tuple[object, ...], result)
    if len(items) != 2:
        raise AssertionError("metadata result is not a two-item tuple")
    name, version = items
    if not isinstance(name, str) or not name.isascii():
        raise AssertionError("metadata name is not an ASCII string")
    if _ASCII_NAME.fullmatch(name) is None:
        raise AssertionError("metadata name does not match the ASCII name rule")
    if not isinstance(version, str) or not version.isascii():
        raise AssertionError("metadata version is not an ASCII string")
    if verify.canonical_version(version) != version:
        raise AssertionError("metadata version is not normalised")


def check_version(raw: str, expected: str | None = None) -> None:
    check_version_result(verify.canonical_version(raw), expected)


def check_metadata(raw: bytes, expected: tuple[str, str] | None = None) -> None:
    try:
        result = verify.parse_metadata(Path("metadata"), raw)
    except verify.DistributionError as exc:
        if expected is not None:
            raise AssertionError("valid seeded metadata was rejected") from exc
        return
    check_metadata_result(result)
    if expected is not None and result != expected:
        raise AssertionError("metadata differs from its seeded answer")


def check_invalid_version(raw: str) -> None:
    if verify.canonical_version(raw) is not None:
        raise AssertionError("invalid version was accepted")


def TestOneInput(data: bytes) -> None:
    text = data.decode("utf-8", "surrogateescape")
    check_version(text)
    check_metadata(data)


def seed_cases() -> tuple[tuple[str, bytes], ...]:
    return tuple(("version", seed) for seed in VERSION_SEEDS) + tuple(
        ("metadata", seed) for seed in METADATA_SEEDS
    )


def main() -> None:
    import atheris  # type: ignore[import-not-found]  # pyright: ignore[reportMissingModuleSource]

    instrument = cast(
        Callable[[Callable[..., object]], Callable[..., object]],
        _get_callable(atheris, "instrument_func"),
    )
    for function in (
        TestOneInput,
        verify.canonical_version,
        verify.parse_metadata,
        _get_callable(verify, "_normalise_number"),
    ):
        _ = instrument(function)
    with tempfile.TemporaryDirectory(prefix="fuzz-version-seeds-") as directory:
        seed_dir = Path(directory)
        for index, (_, seed) in enumerate(seed_cases()):
            _ = (seed_dir / f"seed-{index}").write_bytes(seed)
        arguments = list(sys.argv)
        if not any(argument.startswith("-max_len=") for argument in arguments):
            arguments.append("-max_len=65536")
        if not any(Path(argument).is_file() for argument in arguments[1:]):
            arguments.append(str(seed_dir))
        _ = atheris.Setup(arguments, TestOneInput)
        atheris.Fuzz()


if __name__ == "__main__":
    main()
