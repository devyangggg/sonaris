import hashlib
import http.client
import io
import socket
from urllib.error import URLError

import pytest

from sonaris.downloader import download


class Response:
    def __init__(self, body=b"", status=200, headers=None):
        self.status = status
        self.headers = headers or {}
        self.body = io.BytesIO(body)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.body.close()

    def read(self, size):
        return self.body.read(size)


def transfer(tmp_path, responses, url="https://audio.example/file", **kwargs):
    calls = []
    responses = iter(responses)

    def opener(request, timeout):
        calls.append((request.full_url, timeout))
        response = next(responses)
        if isinstance(response, Exception):
            raise response
        return response

    options = {
        "allowed_hosts": {"audio.example", "other.example"},
        "max_bytes": 100,
        "min_free_bytes": 10,
        "resolver": lambda host: ["8.8.8.8"],
        "free_bytes": lambda path: 1000,
        "opener": opener,
    }
    options.update(kwargs)
    return download(url, tmp_path / "stage", **options), calls


def test_default_transport_pins_address_and_preserves_tls_hostname(tmp_path, monkeypatch):
    calls = []

    class FakeSocket:
        def setsockopt(self, *args):
            pass

        def sendall(self, data):
            calls.append(("request", data))

        def makefile(self, mode):
            return io.BytesIO(b"HTTP/1.1 200 OK\r\nContent-Length: 3\r\n\r\nabc")

        def close(self):
            pass

    class FakeContext:
        def wrap_socket(self, sock, server_hostname):
            calls.append(("sni", server_hostname))
            return sock

    def connect(address, timeout, source_address):
        calls.append(("connect", address, timeout))
        return FakeSocket()

    monkeypatch.setattr(socket, "create_connection", connect)
    monkeypatch.setattr(http.client, "_create_https_context", lambda *args: FakeContext())
    result = download(
        "https://audio.example/file",
        tmp_path / "stage",
        allowed_hosts={"audio.example"},
        max_bytes=10,
        min_free_bytes=0,
        resolver=lambda host: ["8.8.8.8"],
        free_bytes=lambda path: 1000,
    )
    assert result == (hashlib.sha256(b"abc").hexdigest(), 3)
    assert calls[0] == ("connect", ("8.8.8.8", 443), 15.0)
    assert calls[1] == ("sni", "audio.example")
    assert b"Host: audio.example\r\n" in calls[2][1]


def test_identified_requests_are_accepted_by_approved_hosts(tmp_path):
    def identified_opener(request, timeout):
        if not request.get_header("User-agent", "").startswith("SonarisPortfolio/"):
            raise ValueError("Host refuses unidentified transfer")
        return Response(b"approved-bytes")

    destination = tmp_path / "stage"
    digest, size = download(
        "https://audio.example/approved.ogg", destination,
        allowed_hosts={"audio.example"}, max_bytes=100, min_free_bytes=0,
        opener=identified_opener, resolver=lambda host: ["8.8.8.8"],
        free_bytes=lambda path: 1000,
    )
    assert destination.read_bytes() == b"approved-bytes"
    assert (digest, size) == (hashlib.sha256(b"approved-bytes").hexdigest(), len(b"approved-bytes"))


def test_checksum_and_redirect(tmp_path):
    payload = bytes(range(50))
    result, calls = transfer(
        tmp_path,
        [Response(status=302, headers={"Location": "https://other.example/next"}),
         Response(payload, headers={"Content-Length": "50"})],
        timeout=2.5,
    )
    assert result == (hashlib.sha256(payload).hexdigest(), len(payload))
    assert (tmp_path / "stage").read_bytes() == payload
    assert calls == [("https://audio.example/file", 2.5), ("https://other.example/next", 2.5)]


@pytest.mark.parametrize(
    "response",
    [Response(b"12345", headers={"Content-Length": "101"}),
     Response(b"123456", headers={"Content-Length": "5"}),
     Response(b"12345", headers={"Content-Length": "6"}),
     Response(b""), Response(status=404)],
)
def test_bad_response_removes_partial_file(tmp_path, response):
    with pytest.raises(ValueError):
        transfer(tmp_path, [response])
    assert not (tmp_path / "stage").exists()


def test_actual_size_limit_without_content_length(tmp_path):
    with pytest.raises(ValueError):
        transfer(tmp_path, [Response(b"123456")], max_bytes=5)
    assert not (tmp_path / "stage").exists()


@pytest.mark.parametrize(
    "url,addresses",
    [("http://audio.example/file", ["8.8.8.8"]),
     ("https://user:pass@audio.example/file", ["8.8.8.8"]),
     ("https://audio.example:444/file", ["8.8.8.8"]),
     ("https://unlisted.example/file", ["8.8.8.8"]),
     ("https://audio.example/file", ["8.8.8.8", "127.0.0.1"]),
     ("https://audio.example/file", ["::ffff:127.0.0.1"]),
     ("https://audio.example/file", ["224.0.0.1"])],
)
def test_rejects_unsafe_urls(tmp_path, url, addresses):
    with pytest.raises(ValueError):
        transfer(tmp_path, [], url=url, resolver=lambda host: addresses)
    assert not (tmp_path / "stage").exists()


@pytest.mark.parametrize("location", ["http://audio.example/file", "https://evil.example/file",
                                      "https://127.0.0.1/file"])
def test_rejects_unsafe_redirect(tmp_path, location):
    with pytest.raises(ValueError):
        transfer(tmp_path, [Response(status=302, headers={"Location": location})],
                 allowed_hosts={"audio.example", "127.0.0.1"})
    assert not (tmp_path / "stage").exists()


def test_relative_redirect_rechecks_dns(tmp_path):
    answers = iter([["8.8.8.8"], ["10.0.0.1"]])
    with pytest.raises(ValueError):
        transfer(tmp_path, [Response(status=301, headers={"Location": "/next"})],
                 resolver=lambda host: next(answers))
    assert not (tmp_path / "stage").exists()


def test_redirect_limit(tmp_path):
    with pytest.raises(ValueError):
        transfer(tmp_path, [Response(status=302, headers={"Location": "/again"})], max_redirects=0)
    assert not (tmp_path / "stage").exists()


def test_timeout_cleans_up(tmp_path):
    with pytest.raises(URLError):
        transfer(tmp_path, [URLError(TimeoutError())])
    assert not (tmp_path / "stage").exists()


def test_interrupted_stream_removes_partial_file(tmp_path):
    class Interrupted(Response):
        def read(self, size):
            chunk = super().read(size)
            if not chunk:
                raise TimeoutError("interrupted")
            return chunk

    with pytest.raises(TimeoutError):
        transfer(tmp_path, [Interrupted(b"partial")])
    assert not (tmp_path / "stage").exists()


@pytest.mark.parametrize("space", [[9], [1000, 12]])
def test_insufficient_space(tmp_path, space):
    values = iter(space)
    with pytest.raises(OSError, match="Insufficient"):
        transfer(tmp_path, [Response(b"123")], free_bytes=lambda path: next(values))
    assert not (tmp_path / "stage").exists()


def test_existing_file_is_never_removed(tmp_path):
    path = tmp_path / "stage"
    path.write_bytes(b"original")
    with pytest.raises(FileExistsError):
        transfer(tmp_path, [Response(b"new")])
    assert path.read_bytes() == b"original"
