# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Fuzz package-index JSON and URL validation."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
import tempfile
import urllib.parse
from collections.abc import Callable
from pathlib import Path
from typing import Protocol, cast


class VerifyModule(Protocol):
    def canonical_version(self, version: str) -> str | None: ...


class ReleaseModule(Protocol):
    LOOPBACK_HOSTS: set[str]
    ReleaseError: type[Exception]

    def remote_files(
        self,
        data: object,
        name: str,
        version: str,
        canonical_version: Callable[[str], str | None],
    ) -> dict[str, str]: ...

    def check_index_url(self, index_url: str) -> str: ...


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
RELEASE = cast(
    ReleaseModule,
    _load_module("compare_release", ROOT / "scripts/compare-release.py"),
)
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_VALID_DOCUMENT = (
    b'{"info":{"name":"demo-project","version":"1.2.3"},'
    + b'"urls":[{"filename":"demo-1.2.3.whl","digests":{"sha256":"'
    + b"a" * 64
    + b'"}}]}'
)
SEEDS = (
    _VALID_DOCUMENT,
    b'{"info":{"name":"demo-project","version":"2.0"},"urls":[]}',
    b'{"info":{"name":"demo-project","version":"1.' + b"9" * 5000 + b'"},"urls":[]}',
    b"URL:https://[::1",
    b"URL:https://pypi.org/",
    b"URL:http://localhost/",
)


def check_files_result(result: object) -> None:
    """Check the complete filename-to-digest mapping returned by the parser."""
    if type(result) is not dict:
        raise AssertionError("remote file result is not a dictionary")
    files = cast(dict[object, object], result)
    for filename, digest in files.items():
        if not isinstance(filename, str) or not filename:
            raise AssertionError("remote file name is not a non-empty string")
        if not isinstance(digest, str) or _DIGEST.fullmatch(digest) is None:
            raise AssertionError("remote file digest is not lowercase SHA-256")


def check_url_result(result: object) -> None:
    """Check a returned URL has a safe scheme and no trailing slash."""
    if not isinstance(result, str):
        raise AssertionError("index URL result is not a string")
    try:
        parts = urllib.parse.urlsplit(result)
    except ValueError as exc:
        raise AssertionError("returned index URL cannot be parsed") from exc
    safe = parts.scheme == "https" or (
        parts.scheme == "http" and parts.hostname in RELEASE.LOOPBACK_HOSTS
    )
    if not parts.hostname or not safe or result.endswith("/"):
        raise AssertionError("returned index URL does not satisfy its contract")


def check_remote_files(data: object) -> None:
    try:
        result = RELEASE.remote_files(
            data, "demo-project", "1.2.3", VERIFY.canonical_version
        )
    except RELEASE.ReleaseError:
        return
    check_files_result(result)


def check_index_url(url: str) -> None:
    try:
        result = RELEASE.check_index_url(url)
    except RELEASE.ReleaseError:
        return
    check_url_result(result)


def TestOneInput(data: bytes) -> None:
    if data.startswith(b"URL:"):
        check_index_url(data[4:].decode("utf-8", "surrogateescape"))
        return
    try:
        parsed = cast(object, json.loads(data))
    except (ValueError, RecursionError):
        return
    check_remote_files(parsed)


def seed_inputs() -> tuple[bytes, ...]:
    return SEEDS


def main() -> None:
    import atheris  # type: ignore[import-not-found]  # pyright: ignore[reportMissingModuleSource]

    with tempfile.TemporaryDirectory(prefix="fuzz-index-seeds-") as directory:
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
