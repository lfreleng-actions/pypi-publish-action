# SPDX-License-Identifier: Apache-2.0
# SPDX-FileCopyrightText: 2026 The Linux Foundation

"""Fuzz metadata readers for wheels and source distributions."""

from __future__ import annotations

import gzip
import importlib.util
import io
import sys
import tarfile
import tempfile
import zipfile
from collections.abc import Callable
from pathlib import Path
from typing import Literal, Protocol, cast


class VerifyModule(Protocol):
    MAX_METADATA_BYTES: int
    DistributionError: type[Exception]

    def read_wheel_metadata(self, path: Path) -> bytes: ...

    def read_sdist_metadata(self, path: Path) -> bytes: ...

    def _single(self, members: list[str], kind: str, path: Path) -> str: ...

    def _uploader_wheel_member(
        self, archive: zipfile.ZipFile, path: Path
    ) -> str | None: ...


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

    def expect_archive_error(
        self,
        kind: str,
        data: bytes,
        maximum_diagnostic_chars: int | None = None,
    ) -> None: ...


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


WHEEL_METADATA = b"Metadata-Version: 2.1\nName: demo-project\nVersion: 1.2.3\n\n"


def _wheel(compress_type: int = zipfile.ZIP_STORED) -> bytes:
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=compress_type) as archive:
        archive.writestr(
            "demo_project-1.2.3.dist-info/METADATA",
            WHEEL_METADATA,
        )
    return output.getvalue()


def _oversized_wheel() -> bytes:
    output = io.BytesIO()
    contents = WHEEL_METADATA + b"x" * (
        verify.MAX_METADATA_BYTES + 1 - len(WHEEL_METADATA)
    )
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("demo_project-1.2.3.dist-info/METADATA", contents)
    return output.getvalue()


def _sdist() -> bytes:
    output = io.BytesIO()
    with gzip.GzipFile(fileobj=output, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as archive:
            root = tarfile.TarInfo("demo_project-1.2.3/")
            root.type = tarfile.DIRTYPE
            archive.addfile(root)
            member = tarfile.TarInfo("demo_project-1.2.3/PKG-INFO")
            member.size = len(WHEEL_METADATA)
            archive.addfile(member, io.BytesIO(WHEEL_METADATA))
    return output.getvalue()


def _dot_root_sdist() -> bytes:
    output = io.BytesIO()
    with gzip.GzipFile(fileobj=output, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as archive:
            root = tarfile.TarInfo(".")
            root.type = tarfile.DIRTYPE
            archive.addfile(root)
            member = tarfile.TarInfo("./PKG-INFO")
            member.size = len(WHEEL_METADATA)
            archive.addfile(member, io.BytesIO(WHEEL_METADATA))
    return output.getvalue()


def _parent_component_sdist() -> bytes:
    output = io.BytesIO()
    with gzip.GzipFile(fileobj=output, mode="wb", mtime=0) as compressed:
        with tarfile.open(fileobj=compressed, mode="w") as archive:
            metadata = tarfile.TarInfo("demo/PKG-INFO")
            metadata.size = len(WHEEL_METADATA)
            archive.addfile(metadata, io.BytesIO(WHEEL_METADATA))
            sibling = tarfile.TarInfo("other/../demo/file")
            archive.addfile(sibling)
    return output.getvalue()


def _with_tar_checksum(header: bytearray) -> bytes:
    header[148:156] = b"        "
    checksum = sum(header)
    header[148:156] = f"{checksum:06o}\0 ".encode("ascii")
    return bytes(header)


def _tar_header(info: tarfile.TarInfo, archive_format: Literal[0, 1, 2]) -> bytes:
    header = bytearray(info.tobuf(format=archive_format)[:512])
    return _with_tar_checksum(header)


def _longname_sdist() -> bytes:
    header = bytearray(_tar_header(tarfile.TarInfo("x" * 120), tarfile.GNU_FORMAT))
    header[124:136] = b"00000000000\0"
    raw = _with_tar_checksum(header) * 400
    raw += tarfile.TarInfo("demo/PKG-INFO").tobuf(format=tarfile.GNU_FORMAT)
    raw += b"\0" * 1024
    return gzip.compress(raw, mtime=0)


def _oversized_longname_sdist(size: int = 2**63) -> bytes:
    header = bytearray(_tar_header(tarfile.TarInfo("x"), tarfile.GNU_FORMAT))
    header[124:136] = b"\x80" + size.to_bytes(11, "big")
    header[156:157] = tarfile.GNUTYPE_LONGNAME
    raw = _with_tar_checksum(header) + b"\0" * 1024
    return gzip.compress(raw, mtime=0)


def _pax_sdist(key: str, value: str) -> bytes:
    body = f" {key}={value}\n".encode("ascii")
    length = len(body) + 1
    while True:
        record = str(length).encode("ascii") + body
        if len(record) == length:
            break
        length = len(record)

    member = tarfile.TarInfo("PaxHeaders.0/member")
    member.type = tarfile.XHDTYPE
    member.size = len(record)
    raw = _tar_header(member, tarfile.USTAR_FORMAT)
    raw += record + b"\0" * ((-len(record)) % 512)
    raw += tarfile.TarInfo("demo/PKG-INFO").tobuf(format=tarfile.USTAR_FORMAT)
    raw += b"\0" * 1024
    return gzip.compress(raw, mtime=0)


def _repeated_pax_path_sdist() -> bytes:
    value = "x" * (1024 * 1024 - len("/PKG-INFO")) + "/PKG-INFO"
    body = f" path={value}\n".encode("ascii")
    length = len(body) + 1
    while True:
        record = str(length).encode("ascii") + body
        if len(record) == length:
            break
        length = len(record)

    global_header = tarfile.TarInfo("GlobalHead.0")
    global_header.type = tarfile.XGLTYPE
    global_header.size = len(record)
    raw = _tar_header(global_header, tarfile.USTAR_FORMAT)
    raw += record + b"\0" * ((-len(record)) % 512)
    empty_member = _tar_header(tarfile.TarInfo("member"), tarfile.USTAR_FORMAT)
    raw += empty_member * 4096
    raw += b"\0" * 1024
    return gzip.compress(raw, mtime=0)


def _commonpath_memory_sdist() -> bytes:
    directory = "x" * ((1 << 20) - len("/file"))
    value = directory + "/file"
    body = f" path={value}\n".encode("ascii")
    length = len(body) + 1
    while True:
        record = str(length).encode("ascii") + body
        if len(record) == length:
            break
        length = len(record)

    global_header = tarfile.TarInfo("GlobalHead.0")
    global_header.type = tarfile.XGLTYPE
    global_header.size = len(record)
    raw = _tar_header(global_header, tarfile.USTAR_FORMAT)
    raw += record + b"\0" * ((-len(record)) % 512)

    metadata_record = f" path={directory}/PKG-INFO\n".encode("ascii")
    metadata_size = len(metadata_record) + 1
    while True:
        record = str(metadata_size).encode("ascii") + metadata_record
        if len(record) == metadata_size:
            break
        metadata_size = len(record)
    metadata_header = tarfile.TarInfo("PaxHeaders.0/metadata")
    metadata_header.type = tarfile.XHDTYPE
    metadata_header.size = len(record)
    raw += _tar_header(metadata_header, tarfile.USTAR_FORMAT)
    raw += record + b"\0" * ((-len(record)) % 512)
    metadata = tarfile.TarInfo("demo/PKG-INFO")
    metadata.size = len(WHEEL_METADATA)
    raw += _tar_header(metadata, tarfile.USTAR_FORMAT) + WHEEL_METADATA
    raw += b"\0" * ((-len(WHEEL_METADATA)) % 512)

    member = tarfile.TarInfo("member")
    raw += _tar_header(member, tarfile.USTAR_FORMAT) * 4096
    raw += b"\0" * 1024
    return gzip.compress(raw, mtime=0)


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


def _oversized_header_offset_wheel() -> bytes:
    data = bytearray(_wheel())
    central = data.index(b"PK\x01\x02")
    end = data.index(b"PK\x05\x06")
    name_length = int.from_bytes(data[central + 28 : central + 30], "little")
    extra_length = int.from_bytes(data[central + 30 : central + 32], "little")
    if extra_length:
        raise AssertionError("wheel unexpectedly has a central-directory extra")

    extra = b"\x01\x00\x08\x00" + (2**63).to_bytes(8, "little")
    data[central + 30 : central + 32] = len(extra).to_bytes(2, "little")
    data[central + 42 : central + 46] = b"\xff" * 4
    extra_at = central + 46 + name_length
    data[extra_at:extra_at] = extra
    end += len(extra)
    central_size = int.from_bytes(data[end + 12 : end + 16], "little")
    data[end + 12 : end + 16] = (central_size + len(extra)).to_bytes(4, "little")
    return bytes(data)


def _oversized_lzma_dictionary_wheel() -> bytes:
    data = bytearray(_wheel(zipfile.ZIP_LZMA))
    local = data.index(b"PK\x03\x04")
    name_length = int.from_bytes(data[local + 26 : local + 28], "little")
    extra_length = int.from_bytes(data[local + 28 : local + 30], "little")
    lzma_header = local + 30 + name_length + extra_length
    if int.from_bytes(data[lzma_header + 2 : lzma_header + 4], "little") != 5:
        raise AssertionError("wheel unexpectedly has invalid LZMA properties")
    data[lzma_header + 5 : lzma_header + 9] = b"\xff" * 4
    return bytes(data)


WHEEL_SEEDS = (
    _wheel(),
    _corrupt_wheel("encrypted"),
    _corrupt_wheel("unsupported"),
    _corrupt_wheel("deflate"),
    _oversized_wheel(),
    (ROOT / "tests/fuzz-seeds/wheel-invalid-utf8.zip").read_bytes(),
    _oversized_header_offset_wheel(),
    _oversized_lzma_dictionary_wheel(),
)
REPEATED_PAX_PATH_SDIST = _repeated_pax_path_sdist()
COMMONPATH_MEMORY_SDIST = _commonpath_memory_sdist()
PARENT_COMPONENT_SDIST = _parent_component_sdist()
SDIST_SEEDS = (
    _sdist(),
    b"not a gzip archive",
    _longname_sdist(),
    _oversized_longname_sdist(2**40),
    _oversized_longname_sdist(),
    _pax_sdist("GNU.sparse.map", "bad"),
    _pax_sdist("GNU.sparse.size", "9" * 5000),
    REPEATED_PAX_PATH_SDIST,
    _dot_root_sdist(),
    COMMONPATH_MEMORY_SDIST,
    PARENT_COMPONENT_SDIST,
)


def check_archive_result(result: object) -> None:
    """Check the documented metadata bytes and archive-size limit."""
    if not isinstance(result, bytes):
        raise AssertionError("archive reader did not return bytes")
    if len(result) > verify.MAX_METADATA_BYTES:
        raise AssertionError("archive reader returned oversized metadata")


def check_archive(kind: str, data: bytes) -> None:
    suffix = ".whl" if kind == "wheel" else ".tar.gz"
    reader: Callable[[Path], bytes] = (
        verify.read_wheel_metadata if kind == "wheel" else verify.read_sdist_metadata
    )
    with tempfile.TemporaryDirectory(prefix="fuzz-archive-") as directory:
        path = Path(directory) / f"x{suffix}"
        _ = path.write_bytes(data)
        try:
            result = reader(path)
        except verify.DistributionError:
            return
        check_archive_result(result)


def check_valid_archive(kind: str, data: bytes, expected: bytes) -> None:
    suffix = ".whl" if kind == "wheel" else ".tar.gz"
    reader: Callable[[Path], bytes] = (
        verify.read_wheel_metadata if kind == "wheel" else verify.read_sdist_metadata
    )
    with tempfile.TemporaryDirectory(prefix="fuzz-archive-replay-") as directory:
        path = Path(directory) / f"x{suffix}"
        _ = path.write_bytes(data)
        result = reader(path)
    check_archive_result(result)
    if result != expected:
        raise AssertionError("archive metadata differs from its seeded bytes")


def expect_archive_error(
    kind: str,
    data: bytes,
    maximum_diagnostic_chars: int | None = None,
) -> None:
    suffix = ".whl" if kind == "wheel" else ".tar.gz"
    reader: Callable[[Path], bytes] = (
        verify.read_wheel_metadata if kind == "wheel" else verify.read_sdist_metadata
    )
    with tempfile.TemporaryDirectory(prefix="fuzz-archive-replay-") as directory:
        path = Path(directory) / f"x{suffix}"
        _ = path.write_bytes(data)
        try:
            _ = reader(path)
        except verify.DistributionError as exc:
            if (
                maximum_diagnostic_chars is not None
                and len(str(exc)) > maximum_diagnostic_chars
            ):
                raise AssertionError(
                    "archive error diagnostic exceeded its bound"
                ) from exc
            return
    raise AssertionError("corrupt archive was accepted")


def TestOneInput(data: bytes) -> None:
    if len(data) > 65536:
        return
    check_archive("wheel", data)
    check_archive("sdist", data)


def seed_inputs() -> tuple[bytes, ...]:
    return WHEEL_SEEDS + SDIST_SEEDS


def main() -> None:
    import atheris  # type: ignore[import-not-found]  # pyright: ignore[reportMissingModuleSource]

    instrument = cast(
        Callable[[Callable[..., object]], Callable[..., object]],
        _get_callable(atheris, "instrument_func"),
    )
    for function in (
        TestOneInput,
        verify.read_wheel_metadata,
        verify.read_sdist_metadata,
        _get_callable(verify, "_single"),
        _get_callable(verify, "_uploader_wheel_member"),
    ):
        _ = instrument(function)
    with tempfile.TemporaryDirectory(prefix="fuzz-archive-seeds-") as directory:
        seed_dir = Path(directory)
        for index, seed in enumerate(seed_inputs()):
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
