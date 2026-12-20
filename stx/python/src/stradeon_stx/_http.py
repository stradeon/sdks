"""HTTP transport for STX. Each request is sent once, without redirects."""

import http.client as http
import json
import os
import socket
from collections.abc import Callable
from typing import BinaryIO
from urllib.parse import unquote, urlencode, urlsplit


class STXError(Exception):
    """An API, transport, or response error. No request headers or bodies are stored."""

    def __init__(self, code: str, status: int | None = None):
        self.code = code
        self.status = status
        super().__init__(f"STX {status}: {code}" if status else f"STX: {code}")


class _UnixConnection(http.HTTPConnection):
    def __init__(self, path: str, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self.path = path

    def connect(self) -> None:
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


class Transport:
    def __init__(self, api_key: str | None, base_url: str | None, timeout: float):
        key = os.getenv("STX_API_KEY") if api_key is None else api_key
        url = os.getenv("STX_BASE_URL") if base_url is None else base_url
        if not key or not key.isascii() or not key.isprintable() or " " in key:
            raise ValueError("Provide an STX API key via api_key or STX_API_KEY")
        if not url:
            raise ValueError("Provide the STX endpoint via base_url or STX_BASE_URL")
        endpoint = urlsplit(url)
        if endpoint.username is not None or endpoint.query or endpoint.fragment:
            raise ValueError("Remove credentials, query and fragment from the STX URL")
        self._connect: Callable[[], http.HTTPConnection]
        if endpoint.scheme == "unix" and not endpoint.netloc and endpoint.path.startswith("/"):
            self._connect = lambda: _UnixConnection(unquote(endpoint.path), timeout)
            self._prefix = ""
        elif endpoint.scheme == "https" and endpoint.hostname:
            self._connect = lambda: http.HTTPSConnection(endpoint.netloc, timeout=timeout)
            self._prefix = endpoint.path.rstrip("/")
        elif endpoint.scheme == "http" and endpoint.hostname in {"localhost", "127.0.0.1", "::1"}:
            self._connect = lambda: http.HTTPConnection(endpoint.netloc, timeout=timeout)
            self._prefix = endpoint.path.rstrip("/")
        else:
            raise ValueError("Use HTTPS, a unix:/// socket, or a loopback HTTP endpoint")
        self._key = key

    def request(
        self,
        method: str,
        path: str,
        *,
        query: dict | None = None,
        body: bytes | BinaryIO | None = None,
        content_type: str | None = None,
        expected: int = 200,
    ) -> tuple[bytes, http.HTTPMessage]:
        target = self._prefix + "/v1" + path
        if query:
            target += "?" + urlencode(query)
        headers = {"Authorization": f"Bearer {self._key}"}
        if content_type:
            headers["Content-Type"] = content_type
        conn = self._connect()
        try:
            conn.request(method, target, body=body, headers=headers)
            with conn.getresponse() as response:
                status = response.status
                data = response.read()
                response_headers = response.headers
        except (OSError, http.HTTPException) as exc:
            raise STXError("transport_error") from exc
        finally:
            conn.close()

        if status != expected:
            if method == "DELETE" and status == 202:
                raise STXError("cleanup_unconfirmed", status)
            try:
                error = json.loads(data)
            except ValueError:
                error = None
            code = error.get("error") if isinstance(error, dict) else None
            if not isinstance(code, str) or not code or self._key in code:
                code = "unexpected_response"
            raise STXError(code, status)
        return data, response_headers

    def json(self, method: str, path: str, **options) -> dict:
        data, _ = self.request(method, path, **options)
        try:
            result = json.loads(data)
        except ValueError:
            raise STXError("invalid_response") from None
        if not isinstance(result, dict):
            raise STXError("invalid_response")
        return result
