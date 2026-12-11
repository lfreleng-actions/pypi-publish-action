# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Replay fuzzer seeds and exercise each oracle's negative control."""

from __future__ import annotations

import importlib.util
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast

ROOT = Path(__file__).resolve().parents[1]


class VersionHarness(Protocol):
    VERSION_SEEDS: tuple[bytes, ...]
    METADATA_SEEDS: tuple[bytes, ...]

    def check_version(self, raw: str, expected: str | None = None) -> None: ...

    def check_metadata(self, raw: bytes) -> None: ...

    def check_version_result(
        self, result: object, expected: str | None = None
    ) -> None: ...

    def check_metadata_result(self, result: object) -> None: ...


class IndexHarness(Protocol):
    _VALID_DOCUMENT: bytes
    SEEDS: tuple[bytes, ...]

    def TestOneInput(self, data: bytes) -> None: ...

    def check_index_url(self, url: str) -> None: ...

    def check_files_result(self, result: object) -> None: ...

    def check_url_result(self, result: object) -> None: ...


class ArchiveHarness(Protocol):
    WHEEL_SEEDS: tuple[bytes, ...]
    SDIST_SEEDS: tuple[bytes, ...]

    def TestOneInput(self, data: bytes) -> None: ...

    def check_archive_result(self, result: object) -> None: ...


def _load_harness(filename: str, name: str) -> object:
    spec = importlib.util.spec_from_file_location(name, ROOT / "tests" / filename)
    if spec is None or spec.loader is None:
        raise ImportError(f"cannot load {filename}")
    harness = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(harness)
    return harness


def _must_reject(callback: Callable[..., object], *args: object) -> None:
    try:
        _ = callback(*args)
    except AssertionError:
        return
    raise AssertionError("oracle accepted its deliberately wrong result")


def _expect_known_failure(
    callback: Callable[..., object], expected: type[Exception], *args: object
) -> None:
    try:
        _ = callback(*args)
    except expected:
        return
    raise AssertionError(f"known parser defect did not raise {expected.__name__}")


def replay_version_metadata() -> None:
    harness = cast(
        VersionHarness,
        _load_harness("fuzz-version-metadata.py", "fuzz_version_metadata"),
    )
    for raw, expected in (
        ("1.2.3", "1.2.3"),
        ("v1.02.0-RC01", "1.2.0rc1"),
    ):
        harness.check_version(raw, expected)
    harness.check_metadata(harness.METADATA_SEEDS[0])
    _expect_known_failure(
        harness.check_version, ValueError, harness.VERSION_SEEDS[2].decode()
    )
    _expect_known_failure(
        harness.check_version, KeyError, harness.VERSION_SEEDS[3].decode()
    )
    _expect_known_failure(
        harness.check_version, AssertionError, harness.VERSION_SEEDS[4].decode()
    )
    _expect_known_failure(harness.check_metadata, ValueError, harness.METADATA_SEEDS[1])
    _expect_known_failure(
        harness.check_metadata, AssertionError, harness.METADATA_SEEDS[2]
    )
    _must_reject(harness.check_version_result, "1.0.0", "1.0")
    _must_reject(harness.check_metadata_result, ("_", "1.0"))


def replay_index_response() -> None:
    harness = cast(
        IndexHarness,
        _load_harness("fuzz-index-response.py", "fuzz_index_response"),
    )
    harness.TestOneInput(harness.SEEDS[0])
    harness.TestOneInput(b"9" * 5000)
    harness.check_index_url("https://pypi.org/")
    harness.check_index_url("http://localhost/")
    _expect_known_failure(harness.TestOneInput, ValueError, harness.SEEDS[2])
    _expect_known_failure(harness.TestOneInput, ValueError, harness.SEEDS[3])
    _must_reject(harness.check_files_result, {"demo.whl": "not-a-digest"})
    _must_reject(harness.check_url_result, "http://example.com")


def replay_archive_metadata() -> None:
    harness = cast(
        ArchiveHarness,
        _load_harness("fuzz-archive-metadata.py", "fuzz_archive_metadata"),
    )
    harness.TestOneInput(harness.WHEEL_SEEDS[0])
    harness.TestOneInput(harness.SDIST_SEEDS[0])
    harness.TestOneInput(b"x" * 65537)
    import zlib  # type: ignore[import-not-found]

    _expect_known_failure(harness.TestOneInput, RuntimeError, harness.WHEEL_SEEDS[1])
    _expect_known_failure(
        harness.TestOneInput, NotImplementedError, harness.WHEEL_SEEDS[2]
    )
    _expect_known_failure(harness.TestOneInput, zlib.error, harness.WHEEL_SEEDS[3])
    _must_reject(harness.check_archive_result, b"x" * (16 * 1024 * 1024 + 1))


def main() -> None:
    replay_version_metadata()
    replay_index_response()
    replay_archive_metadata()
    print("All fuzz seeds and oracle negative controls passed")


if __name__ == "__main__":
    main()
