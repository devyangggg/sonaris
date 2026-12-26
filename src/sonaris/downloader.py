"""Guarded HTTPS transfers into a caller-owned local staging file."""

import hashlib
import http.client
import ipaddress
import shutil
import socket
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urljoin, urlsplit
from urllib.request import HTTPRedirectHandler, HTTPSHandler, ProxyHandler, Request, build_opener


_USER_AGENT = "SonarisPortfolio/0.1 (https://github.com/devyangggg/sonaris; curator-approved local research)"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class _PinnedHTTPSHandler(HTTPSHandler):
    def __init__(self, address):
        super().__init__()
        self.address = address

    def https_open(self, req):
        return self.do_open(self._connection, req, context=self._context)

    def _connection(self, host, **kwargs):
        connection = http.client.HTTPSConnection(host, **kwargs)

        def connect(address, timeout, source_address):
            return socket.create_connection((self.address, address[1]), timeout, source_address)

        connection._create_connection = connect
        return connection


def _resolve(hostname):
    return {item[4][0] for item in socket.getaddrinfo(hostname, 443, type=socket.SOCK_STREAM)}


def _validate_url(url, allowed_hosts, resolver):
    parts = urlsplit(url)
    try:
        hostname, port = parts.hostname, parts.port
    except ValueError as exc:
        raise ValueError("Invalid URL authority") from exc
    if (
        parts.scheme != "https"
        or not hostname
        or hostname not in allowed_hosts
        or parts.username is not None
        or parts.password is not None
        or port not in (None, 443)
    ):
        raise ValueError("URL is not an allowed HTTPS host")
    try:
        literal = ipaddress.ip_address(hostname)
    except ValueError:
        addresses = resolver(hostname)
    else:
        addresses = [str(literal)]
    checked = []
    for address in addresses:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError as exc:
            raise ValueError("Host resolved to an invalid address") from exc
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped
        if not ip.is_global or ip.is_multicast or ip.is_reserved:
            raise ValueError("Host resolves to a non-public address")
        checked.append(str(ip))
    if not checked:
        raise ValueError("Host has no addresses")
    return checked[0]


def download(
    url: str,
    destination: Path,
    *,
    allowed_hosts: set[str],
    max_bytes: int,
    min_free_bytes: int,
    timeout: float = 15.0,
    max_redirects: int = 3,
    opener=None,
    resolver=None,
    free_bytes=None,
) -> tuple[str, int]:
    """Stream an allowlisted HTTPS response, removing our staging file on failure."""
    if max_bytes <= 0 or min_free_bytes < 0 or max_redirects < 0 or timeout <= 0:
        raise ValueError("Invalid download limits")
    resolver = resolver if resolver is not None else _resolve
    free_bytes = free_bytes if free_bytes is not None else lambda path: shutil.disk_usage(path).free
    destination = Path(destination)
    if free_bytes(destination.parent) < min_free_bytes:
        raise OSError("Insufficient free disk space")

    # Exclusive creation ensures a failed download never removes an existing file.
    output = destination.open("xb", buffering=0)
    try:
        with output:
            for redirects in range(max_redirects + 1):
                address = _validate_url(url, allowed_hosts, resolver)
                request = Request(url, headers={"Accept-Encoding": "identity", "User-Agent": _USER_AGENT})
                open_request = opener
                if open_request is None:
                    open_request = build_opener(
                        ProxyHandler({}), _NoRedirect(), _PinnedHTTPSHandler(address)
                    ).open
                try:
                    response = open_request(request, timeout=timeout)
                except HTTPError as exc:
                    response = exc
                with response:
                    status = response.status
                    if status in (301, 302, 303, 307, 308):
                        location = response.headers.get("Location")
                        if not location or redirects == max_redirects:
                            raise ValueError("Invalid or excessive redirect")
                        url = urljoin(url, location)
                        continue
                    if status != 200:
                        raise ValueError(f"Unexpected HTTP status: {status}")
                    length = response.headers.get("Content-Length")
                    if length is not None:
                        try:
                            length = int(length)
                        except ValueError as exc:
                            raise ValueError("Invalid Content-Length") from exc
                        if length < 0 or length > max_bytes:
                            raise ValueError("Invalid or excessive Content-Length")
                    digest = hashlib.sha256()
                    size = 0
                    while chunk := response.read(min(65536, max_bytes - size + 1)):
                        size += len(chunk)
                        if size > max_bytes:
                            raise ValueError("Download exceeds maximum size")
                        if free_bytes(destination.parent) - len(chunk) < min_free_bytes:
                            raise OSError("Insufficient free disk space")
                        remaining = memoryview(chunk)
                        while remaining:
                            written = output.write(remaining)
                            if not written:
                                raise OSError("Failed to write download")
                            remaining = remaining[written:]
                        digest.update(chunk)
                    if not size or (length is not None and size != length):
                        raise ValueError("Empty or incomplete download")
                    return digest.hexdigest(), size
    except BaseException:
        destination.unlink()
        raise
    raise AssertionError("unreachable")
