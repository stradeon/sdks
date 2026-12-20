"""Synchronous Python SDK for the Stradeon Execution Engine."""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from types import TracebackType
from typing import BinaryIO
from uuid import UUID

from ._http import STXError, Transport

__all__ = ["STX", "STXError", "Sandbox", "CommandResult"]

_CHUNK = 48 * 1024


@dataclass(frozen=True, slots=True)
class CommandResult:
    """Output combines stdout and stderr. Check exit and timeout independently."""

    output: str
    exit: int
    timeout: bool
    truncated: bool


def _items(data: dict, key: str) -> list[dict]:
    items = data.get(key)
    if not isinstance(items, list) or not all(isinstance(i, dict) for i in items):
        raise STXError("invalid_response")
    return items


class STX:
    """Use an explicit API key and endpoint or STX_API_KEY and STX_BASE_URL."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float = 330,
    ):
        self._http = Transport(api_key, base_url, timeout)

    def list_images(self) -> list[dict]:
        """Return the available image profiles and their resources."""
        return _items(self._http.json("GET", "/images"), "images")

    def list_sandboxes(self) -> list[Sandbox]:
        """Return handles for the active sandboxes visible to this credential."""
        data = self._http.json("GET", "/sandboxes")
        return [Sandbox(self._http, item) for item in _items(data, "sandboxes")]

    def get_sandbox(self, sandbox_id: str) -> Sandbox:
        """Fetch current usage and attach to an existing sandbox."""
        run_id = str(UUID(sandbox_id))
        info = self._http.json("GET", f"/sandboxes/{run_id}")
        if info.get("id") != run_id:
            raise STXError("invalid_response")
        return Sandbox(self._http, info)

    def create_sandbox(
        self,
        *,
        image: str | None = None,
        archive: bytes | BinaryIO | None = None,
        repository_id: int | None = None,
        revision: str | None = None,
        tree: str | None = None,
    ) -> Sandbox:
        """Create an empty sandbox or stream a gzip archive pinned to a Git tree."""
        query: dict[str, object] = {} if image is None else {"image": image}
        source = {"repository_id": repository_id, "revision": revision, "tree": tree}
        if archive is not None:
            if None in source.values():
                raise ValueError("An archive requires repository_id, revision and tree")
            query.update(source)
        elif any(value is not None for value in source.values()):
            raise ValueError("Source parameters require an archive")
        info = self._http.json(
            "POST", "/sandboxes", expected=201, query=query, body=archive,
            content_type="application/gzip" if archive is not None else None,
        )
        return Sandbox(self._http, info)


class Sandbox:
    """A sandbox handle. Use a with block to close the sandbox on exit."""

    def __init__(self, transport: Transport, info: dict):
        self._http = transport
        try:
            self.id = str(UUID(info["id"]))
        except (KeyError, TypeError, ValueError, AttributeError):
            raise STXError("invalid_response") from None
        self.info = info
        self._path = f"/sandboxes/{self.id}"
        self._close_attempted = False
        self.receipt: dict | None = None

    def __enter__(self) -> Sandbox:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        if self._close_attempted:
            return
        try:
            self.close()
        except STXError as cleanup:
            if exc is None:
                raise
            exc.add_note(f"Cleanup unconfirmed for {self.id} ({cleanup.code})")

    def run(self, argv: Sequence[str], *, seconds: int = 30) -> CommandResult:
        """Run an executable and arguments directly, without a shell."""
        if isinstance(argv, (str, bytes)):
            raise ValueError("Pass arguments separately, without a shell command string")
        args = list(argv)
        if not args or not all(isinstance(a, str) for a in args):
            raise ValueError("Pass an executable and arguments as a sequence of strings")
        data = self._http.json(
            "POST", self._path + "/exec", content_type="application/json",
            body=json.dumps({"argv": args, "seconds": seconds}).encode(),
        )
        if (
            not isinstance(data.get("output"), str)
            or type(data.get("exit")) is not int
            or type(data.get("timeout")) is not bool
            or type(data.get("truncated")) is not bool
        ):
            raise STXError("invalid_response")
        return CommandResult(data["output"], data["exit"], data["timeout"], data["truncated"])

    def write_file(self, path: str, data: bytes, *, offset: int = 0) -> int:
        """Replace a file or append at its exact byte length. Return bytes written."""
        if not isinstance(data, bytes):
            raise TypeError("Pass bytes to write_file")
        # Empty uploads still need a PUT to create or truncate the file.
        for start in range(0, max(1, len(data)), _CHUNK):
            chunk = data[start : start + _CHUNK]
            result = self._http.json(
                "PUT", self._path + "/files",
                query={"path": path, "offset": offset + start},
                content_type="application/octet-stream", body=chunk,
            )
            written = result.get("written")
            if type(written) is not int or written != len(chunk):
                raise STXError("write_count_mismatch")
        return len(data)

    def read_file(self, path: str, *, offset: int = 0) -> bytes:
        """Return file bytes from offset through the last chunk."""
        data = bytearray()
        while True:
            chunk, headers = self._http.request(
                "GET", self._path + "/files",
                query={"path": path, "offset": offset + len(data)},
            )
            more = headers.get("x-stx-truncated")
            if more not in ("true", "false") or (more == "true" and not chunk):
                raise STXError("invalid_response")
            data.extend(chunk)
            if more == "false":
                return bytes(data)

    def close(self) -> dict:
        """Return a matching cleanup receipt. A pending cancellation raises STXError."""
        if self.receipt is not None:
            return self.receipt
        self._close_attempted = True
        receipt = self._http.json("DELETE", self._path)
        if receipt.get("closed") is not True or receipt.get("run_id") != self.id:
            raise STXError("cleanup_unconfirmed")
        self.receipt = receipt
        return receipt
