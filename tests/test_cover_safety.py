"""B59: cover downloads only fetch images from public addresses, with a size cap."""
import asyncio
import io
from contextlib import asynccontextmanager

import pytest
from PIL import Image

from app import lookup


def png_bytes(size=(40, 60)):
    buf = io.BytesIO()
    Image.new("RGB", size, "red").save(buf, "PNG")
    return buf.getvalue()


class Resp:
    def __init__(self, status=200, ctype="image/png", body=b"", headers=None, location=None):
        self.status_code = status
        self.headers = {"content-type": ctype, **(headers or {})}
        if location:
            self.headers["location"] = location
        self.is_redirect = status in (301, 302, 303, 307, 308)
        self._body = body

    async def aiter_bytes(self):
        for i in range(0, len(self._body), 65536):
            yield self._body[i:i + 65536]


class FakeClient:
    """Serves canned responses by URL and records every request."""

    def __init__(self, routes):
        self.routes, self.requested = routes, []

    @asynccontextmanager
    async def stream(self, method, url, **kwargs):
        assert kwargs.get("follow_redirects") is False   # redirects are followed by hand, hop by hop
        self.requested.append(url)
        yield self.routes[url]


@pytest.fixture
def fetch(monkeypatch):
    async def public(host):
        return not host.startswith(("10.", "127.", "169.254.", "192.168.", "localhost", "internal"))

    def run(routes, url):
        client = FakeClient(routes)
        monkeypatch.setattr(lookup, "_client", lambda: client)
        monkeypatch.setattr(lookup, "_is_public", public)
        return asyncio.run(lookup._fetch_image(url)), client

    return run


def test_a_normal_public_image_is_fetched(fetch):
    data, _ = fetch({"https://img.example/c.png": Resp(body=png_bytes())}, "https://img.example/c.png")
    assert data == png_bytes()


@pytest.mark.parametrize("url", ["http://127.0.0.1:8765/api/export.csv", "http://10.0.0.5/x.png",
                                 "http://169.254.169.254/latest/meta-data", "http://localhost/x.png",
                                 "http://internal.corp/x.png", "file:///etc/passwd", "ftp://img.example/c.png"])
def test_private_and_non_http_addresses_are_refused_without_a_request(fetch, url):
    data, client = fetch({}, url)
    assert data is None and client.requested == []


def test_literal_ip_checks_are_real(monkeypatch):
    for bad in ("127.0.0.1", "10.1.2.3", "192.168.0.9", "169.254.169.254", "::1", "0.0.0.0"):
        assert asyncio.run(lookup._is_public(bad)) is False
    assert asyncio.run(lookup._is_public("8.8.8.8")) is True


def test_a_redirect_to_a_private_address_is_refused(fetch):
    routes = {"https://img.example/c": Resp(302, location="http://169.254.169.254/secret"),
              "http://169.254.169.254/secret": Resp(body=png_bytes())}
    data, client = fetch(routes, "https://img.example/c")
    assert data is None and client.requested == ["https://img.example/c"]   # the second hop was never requested


def test_redirects_to_public_hosts_are_followed_but_not_forever(fetch):
    routes = {"https://a.example/1": Resp(301, location="https://b.example/2"),
              "https://b.example/2": Resp(body=png_bytes())}
    assert fetch(routes, "https://a.example/1")[0] == png_bytes()
    loop = {"https://a.example/x": Resp(302, location="https://a.example/x")}
    assert fetch(loop, "https://a.example/x")[0] is None


def test_only_images_within_the_size_cap_are_accepted(fetch, monkeypatch):
    assert fetch({"https://x.example/p": Resp(ctype="text/html", body=b"<html>")}, "https://x.example/p")[0] is None
    monkeypatch.setattr(lookup, "MAX_COVER_BYTES", 1000)
    big_declared = Resp(headers={"content-length": "5000"}, body=b"x" * 10)
    assert fetch({"https://x.example/p": big_declared}, "https://x.example/p")[0] is None
    big_streamed = Resp(body=b"x" * 5000)   # no honest content-length: cut off while reading
    assert fetch({"https://x.example/p": big_streamed}, "https://x.example/p")[0] is None
    assert fetch({"https://x.example/p": Resp(status=404)}, "https://x.example/p")[0] is None


def test_download_cover_saves_a_good_image_and_returns_empty_for_a_refusal(fetch, tmp_path):
    from app import db

    good = {"https://img.example/c.png": Resp(body=png_bytes())}
    fetch(good, "https://img.example/c.png")   # installs the fake client
    name = asyncio.run(lookup.download_cover("https://img.example/c.png"))
    assert name.endswith(".jpg") and (db.COVERS_DIR / name).exists()
    assert asyncio.run(lookup.download_cover("http://127.0.0.1/x.png")) == ""
