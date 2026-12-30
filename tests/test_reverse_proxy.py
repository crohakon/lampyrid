"""Phase 4.4: forwarded-address headers are not trusted; README explains reverse proxies."""
import re
from pathlib import Path

from aiohttp import web

from tests.conftest import ROOT, run, server


class FakeRequest:
    def __init__(self, remote, path="/api/public", headers=None):
        self.remote = remote
        self.path = path
        self.headers = headers or {}


def test_forwarded_address_headers_are_not_trusted(ctrl):
    guard = server.make_app(ctrl).middlewares[0]

    async def handler(_request):
        return web.Response(text="ok")

    async def go():
        spoofed = FakeRequest("203.0.113.5", headers={
            "X-Forwarded-For": "127.0.0.1",
            "X-Real-IP": "127.0.0.1",
            "Forwarded": "for=127.0.0.1",
        })
        resp = await guard(spoofed, handler)
        assert resp.status == 403, \
            f"forwarded header bypassed the source check ({resp.status})"
        local = FakeRequest("127.0.0.1")
        resp = await guard(local, handler)
        assert resp.status == 200
    run(go())


def test_readme_explains_reverse_proxy_limitation():
    text = (Path(ROOT) / "README.md").read_text()
    m = re.search(r"reverse proxy", text, re.I)
    assert m, "README does not mention reverse proxies"
    section = text[max(0, m.start() - 400): m.end() + 400]
    assert "X-Forwarded-For" in section, "README does not say forwarded headers are ignored"
    assert re.search(r"proxy.{0,80}address|address.{0,80}proxy", section, re.I | re.S), \
        "README does not explain that the server only sees the proxy's address"
