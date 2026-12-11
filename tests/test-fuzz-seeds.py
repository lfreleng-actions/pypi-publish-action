# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Replay fuzzer seeds and exercise each oracle's negative control."""

from __future__ import annotations

import importlib.util
import json
import subprocess
import sys
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast

ROOT = Path(__file__).resolve().parents[1]


class VersionHarness(Protocol):
    VERSION_SEEDS: tuple[bytes, ...]
    METADATA_SEEDS: tuple[bytes, ...]

    def check_version(self, raw: str, expected: str | None = None) -> None: ...

    def check_metadata(
        self, raw: bytes, expected: tuple[str, str] | None = None
    ) -> None: ...

    def check_invalid_version(self, raw: str) -> None: ...

    def TestOneInput(self, data: bytes) -> None: ...

    def check_version_result(
        self, result: object, expected: str | None = None
    ) -> None: ...

    def check_metadata_result(self, result: object) -> None: ...


class IndexHarness(Protocol):
    def TestOneInput(self, data: bytes) -> None: ...

    def seed_inputs(self) -> tuple[bytes, ...]: ...

    def check_index_url(self, url: str) -> None: ...

    def check_valid_index_url(self, url: str) -> None: ...

    def expect_index_url_error(self, url: str) -> None: ...

    def check_remote_files_expected(
        self, data: object, expected: dict[str, str]
    ) -> None: ...

    def expect_remote_error(self, data: object) -> None: ...

    def check_files_result(self, result: object) -> None: ...

    def check_url_result(self, result: object) -> None: ...


class ArchiveHarness(Protocol):
    WHEEL_METADATA: bytes
    WHEEL_SEEDS: tuple[bytes, ...]
    SDIST_SEEDS: tuple[bytes, ...]
    REPEATED_PAX_PATH_SDIST: bytes
    COMMONPATH_MEMORY_SDIST: bytes
    PARENT_COMPONENT_SDIST: bytes

    def TestOneInput(self, data: bytes) -> None: ...

    def seed_inputs(self) -> tuple[bytes, ...]: ...

    def check_archive_result(self, result: object) -> None: ...

    def check_valid_archive(self, kind: str, data: bytes, expected: bytes) -> None: ...

    def expect_archive_error(self, kind: str, data: bytes) -> None: ...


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
    for seed in harness.VERSION_SEEDS + harness.METADATA_SEEDS:
        harness.TestOneInput(seed)
    long_version = "1." + "9" * 5000
    harness.check_version(long_version, long_version)
    harness.check_invalid_version("1.0prev\u0130ew1")
    harness.check_invalid_version("1.0+\u017f")
    harness.check_metadata(
        harness.METADATA_SEEDS[0], expected=("demo-project", "1.2.3")
    )
    harness.check_metadata(
        harness.METADATA_SEEDS[1], expected=("demo-project", long_version)
    )
    _must_reject(harness.check_version_result, "1.0.0", "1.0")
    _must_reject(harness.check_metadata_result, ("_", "1.0"))


def replay_index_response() -> None:
    harness = cast(
        IndexHarness,
        _load_harness("fuzz-index-response.py", "fuzz_index_response"),
    )
    for seed in harness.seed_inputs():
        harness.TestOneInput(seed)
    harness.TestOneInput(b"9" * 5000)
    expected = {"demo-1.2.3.whl": "a" * 64}
    harness.check_remote_files_expected(
        cast(object, json.loads(harness.seed_inputs()[0])), expected
    )
    harness.expect_remote_error(cast(object, json.loads(harness.seed_inputs()[1])))
    for seed in harness.seed_inputs()[2:4]:
        harness.expect_remote_error(cast(object, json.loads(seed)))
    harness.check_valid_index_url("https://pypi.org/")
    harness.check_valid_index_url("http://localhost/")
    harness.expect_index_url_error("https://[::1")
    harness.expect_index_url_error("http://example.com")
    _must_reject(harness.check_files_result, {"demo.whl": "not-a-digest"})
    _must_reject(harness.check_url_result, "http://example.com")


def replay_archive_metadata() -> None:
    harness = cast(
        ArchiveHarness,
        _load_harness("fuzz-archive-metadata.py", "fuzz_archive_metadata"),
    )
    commonpath_memory_seed = harness.COMMONPATH_MEMORY_SDIST
    long_diagnostic_seed = harness.REPEATED_PAX_PATH_SDIST
    for seed in harness.seed_inputs():
        if seed in (long_diagnostic_seed, commonpath_memory_seed):
            continue
        harness.TestOneInput(seed)
    harness.TestOneInput(b"x" * 65537)
    harness.check_valid_archive("wheel", harness.WHEEL_SEEDS[0], harness.WHEEL_METADATA)
    harness.check_valid_archive("sdist", harness.SDIST_SEEDS[0], harness.WHEEL_METADATA)
    for seed in harness.WHEEL_SEEDS[1:]:
        harness.expect_archive_error("wheel", seed)
    for seed in harness.SDIST_SEEDS[1:]:
        if seed not in (commonpath_memory_seed, harness.PARENT_COMPONENT_SDIST):
            harness.expect_archive_error("sdist", seed)
    harness.expect_archive_error("sdist", harness.PARENT_COMPONENT_SDIST)
    with tempfile.TemporaryDirectory(prefix="fuzz-large-diagnostic-") as directory:
        seed_path = Path(directory) / "seed.tar.gz"
        _ = seed_path.write_bytes(long_diagnostic_seed)
        code = """\
import importlib.util
import resource
import sys
from pathlib import Path
limit = 1 << 30
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
spec = importlib.util.spec_from_file_location("fuzz_archive_metadata", sys.argv[1])
if spec is None or spec.loader is None:
    raise ImportError("cannot load archive harness")
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)
seed = Path(sys.argv[2]).read_bytes()
harness.TestOneInput(seed)
harness.expect_archive_error("sdist", seed, maximum_diagnostic_chars=1024)
"""
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                code,
                str(ROOT / "tests/fuzz-archive-metadata.py"),
                str(seed_path),
            ],
            capture_output=True,
            check=False,
        )
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace")
            raise AssertionError(
                f"memory-limited archive seed replay failed with exit {result.returncode}: {detail[-2000:]}"
            )
    with tempfile.TemporaryDirectory(prefix="fuzz-commonpath-memory-") as directory:
        seed_path = Path(directory) / "seed.tar.gz"
        _ = seed_path.write_bytes(commonpath_memory_seed)
        code = """\
import importlib.util
import resource
import sys
import tarfile
from pathlib import Path
limit = 1 << 30
resource.setrlimit(resource.RLIMIT_AS, (limit, limit))
with tarfile.open(sys.argv[2], "r:gz") as archive:
    names = [member.name for member in archive.getmembers()]
    metadata = [
        name for name in names if name.count("/") == 1 and name.endswith("/PKG-INFO")
    ]
    long_paths = [
        name for name in names if len(name) == 1 << 20 and name.endswith("/file")
    ]
    if len(metadata) != 1 or len(long_paths) != 4096:
        raise AssertionError("commonpath regression seed has the wrong layout")
spec = importlib.util.spec_from_file_location("fuzz_archive_metadata", sys.argv[1])
if spec is None or spec.loader is None:
    raise ImportError("cannot load archive harness")
harness = importlib.util.module_from_spec(spec)
spec.loader.exec_module(harness)
seed = Path(sys.argv[2]).read_bytes()
harness.TestOneInput(seed)
harness.check_valid_archive("sdist", seed, harness.WHEEL_METADATA)
"""
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-c",
                code,
                str(ROOT / "tests/fuzz-archive-metadata.py"),
                str(seed_path),
            ],
            capture_output=True,
            check=False,
        )
        if result.returncode:
            detail = result.stderr.decode("utf-8", errors="replace")
            raise AssertionError(
                f"commonpath memory seed replay failed with exit {result.returncode}: {detail[-2000:]}"
            )
    _must_reject(harness.check_archive_result, b"x" * (16 * 1024 * 1024 + 1))


def main() -> None:
    replay_version_metadata()
    replay_index_response()
    replay_archive_metadata()
    print("All fuzz seeds and oracle negative controls passed")


if __name__ == "__main__":
    main()
