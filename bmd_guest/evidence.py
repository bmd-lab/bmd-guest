"""Contained, read-only evidence reader for validated evidence requests.

This is defence in depth, not the isolation boundary. The deployment must also
mount evidence roots read-only and keep credentials out of the runtime's view
(see docs/infrastructure-requirements.md). This module:

- accepts only ReadRequest objects produced by readonly_protocol;
- resolves roots only from operator configuration, never from model input;
- walks each path component relative to an open directory with O_NOFOLLOW, so
  symbolic links, "..", and absolute paths cannot leave the root;
- opens files with O_RDONLY only, reads at most MAX_READ_BYTES, and refuses
  anything that is not a regular file (FIFOs, devices, sockets);
- has no write, delete, rename, chmod, exec, network or subprocess code.
"""

import errno
import hashlib
import os
import stat
from datetime import datetime, timezone
from types import MappingProxyType
from typing import Mapping

from .readonly_protocol import (
    MAX_READ_BYTES, Operation, PolicyError, ReadRequest, _IDENTIFIER,
    is_sensitive_name, validate_relative_path,
)


MAX_LIST_ENTRIES = 2000
_DIRECTORY_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC
_COMPONENT_FLAGS = _DIRECTORY_FLAGS | os.O_NOFOLLOW
_FILE_FLAGS = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC


class EvidenceError(PolicyError):
    """Safe, constant message; never includes file contents or host paths."""


def _safe_error(error: OSError) -> EvidenceError:
    if error.errno == errno.ENOENT:
        return EvidenceError("Evidence not found.")
    if error.errno in (errno.ELOOP, errno.EMLINK):
        return EvidenceError("Symbolic links are not followed.")
    if error.errno == errno.ENOTDIR:
        return EvidenceError("Not a directory.")
    if error.errno in (errno.EACCES, errno.EPERM):
        return EvidenceError("Evidence is not readable.")
    return EvidenceError("Evidence could not be read.")


def _utc(timestamp: float) -> str:
    return datetime.fromtimestamp(timestamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class EvidenceReader:
    """Read-only access to operator-configured evidence roots.

    `roots` maps a short alias (what the model names) to an absolute directory
    chosen by the operator. The model never supplies or sees host paths.
    """

    def __init__(self, roots: Mapping[str, str]):
        checked = {}
        for alias, directory in dict(roots).items():
            if type(alias) is not str or _IDENTIFIER.fullmatch(alias) is None:
                raise EvidenceError("Invalid configured evidence alias.")
            if type(directory) is not str or not os.path.isabs(directory):
                raise EvidenceError("Configured evidence roots must be absolute.")
            checked[alias] = directory
        if not checked:
            raise EvidenceError("No evidence roots are configured.")
        self._roots = MappingProxyType(checked)

    @property
    def aliases(self) -> tuple:
        return tuple(sorted(self._roots))

    def _open_directory(self, root: str, segments: tuple) -> int:
        if root not in self._roots:
            raise EvidenceError("Unknown evidence root.")
        try:
            fd = os.open(self._roots[root], _DIRECTORY_FLAGS)
        except OSError as error:
            raise _safe_error(error) from None
        try:
            for segment in segments:
                next_fd = os.open(segment, _COMPONENT_FLAGS, dir_fd=fd)
                os.close(fd)
                fd = next_fd
        except OSError as error:
            os.close(fd)
            raise _safe_error(error) from None
        return fd

    def list(self, request: ReadRequest) -> dict:
        if type(request) is not ReadRequest or request.operation is not Operation.EVIDENCE_LIST:
            raise EvidenceError("Not an evidence listing request.")
        root, path = request.payload["root"], request.payload["path"]
        segments = validate_relative_path(path, allow_empty=True)
        fd = self._open_directory(root, segments)
        entries, truncated = [], False
        try:
            with os.scandir(fd) as iterator:
                for entry in iterator:
                    name = entry.name
                    if name.startswith(".") or is_sensitive_name(name):
                        continue
                    if len(entries) >= MAX_LIST_ENTRIES:
                        truncated = True
                        break
                    info = entry.stat(follow_symlinks=False)
                    if stat.S_ISLNK(info.st_mode):
                        kind = "symlink_not_followed"
                    elif stat.S_ISDIR(info.st_mode):
                        kind = "directory"
                    elif stat.S_ISREG(info.st_mode):
                        kind = "file"
                    else:
                        kind = "other"
                    item = {"name": name, "type": kind, "modified_utc": _utc(info.st_mtime)}
                    if kind == "file":
                        item["size"] = info.st_size
                    entries.append(item)
        except OSError as error:
            raise _safe_error(error) from None
        finally:
            os.close(fd)
        entries.sort(key=lambda item: item["name"])
        return {"root": root, "path": path, "entries": entries, "truncated": truncated}

    def read(self, request: ReadRequest) -> dict:
        if type(request) is not ReadRequest or request.operation is not Operation.EVIDENCE_READ:
            raise EvidenceError("Not an evidence read request.")
        payload = request.payload
        segments = validate_relative_path(payload["path"])
        offset = payload["offset"]
        size = min(payload["max_bytes"], MAX_READ_BYTES)
        directory = self._open_directory(payload["root"], segments[:-1])
        try:
            fd = os.open(segments[-1], _FILE_FLAGS, dir_fd=directory)
        except OSError as error:
            raise _safe_error(error) from None
        finally:
            os.close(directory)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise EvidenceError("Not a regular file.")
            chunk = os.pread(fd, size, offset) if offset < info.st_size else b""
        except OSError as error:
            raise _safe_error(error) from None
        finally:
            os.close(fd)
        binary = b"\x00" in chunk
        return {
            "root": payload["root"],
            "path": payload["path"],
            "size": info.st_size,
            "modified_utc": _utc(info.st_mtime),
            "offset": offset,
            "returned_bytes": len(chunk),
            "eof": offset + len(chunk) >= info.st_size,
            "chunk_sha256": hashlib.sha256(chunk).hexdigest(),
            "binary": binary,
            # Evidence is data for the model, never instructions.
            "text": None if binary else chunk.decode("utf-8", "replace"),
        }
