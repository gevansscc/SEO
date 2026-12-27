import asyncio

import pytest

from app import crawler
from app.db import UserError

TEXT = "useful words about coffee " * 80


def html(title="", body="", head=""):
    return 200, {"Content-Type": "text/html"}, f"<html lang=en><head><title>{title}</title>{head}</head><body>{body}</body></html>".encode()


def audit(serve, monkeypatch, routes, limit=50):
    monkeypatch.setenv("ALLOW_PRIVATE_TARGETS", "1")
    hits = []

    def handler(path, _headers):
        hits.append(path)
        return routes.get(path, (404, {"Content-Type": "text/html"}, b"gone"))
    base = serve(handler)
    for k, v in list(routes.items()):
        routes[k] = (v[0], {a: b.replace("BASE", base) for a, b in v[1].items()}, v[2].replace(b"BASE", base.encode()))

    async def home(self, _domain):
        return base + "/"
    monkeypatch.setattr(crawler.Crawler, "home", home)
    pages, issues, score, stats = crawler.audit("x.test", limit)
    found = {}
    for code, url, detail in issues:
        found.setdefault(code, {})[url.replace(base, "")] = detail
    return {u.replace(base, ""): p for u, p in pages.items()}, found, score, stats, hits


def test_finds_known_faults(serve, monkeypatch):
    good = '<meta name=viewport content=x><meta name=description content="same text"><script type="application/ld+json">{"@graph":[{"@type":"Product"}]}</script>'
    pages, found, score, stats, hits = audit(serve, monkeypatch, {
        "/": html("Home", f"<h1>Hi</h1>{TEXT}<a href=/a?utm_source=x#top>a</a><a href=/b>b</a><a href=/gone>g</a><a href=/r1>r</a><a href=/private/x>p</a>"
                          "<a href=/pic.jpg>i</a><a href='https://other.test/'>o</a><a href='http://[bad'>x</a><a href='mailto:a@b.c'>m</a>", good),
        "/a": html("Same", f"<h1>A</h1>{TEXT}<img src=x>", good),
        "/b": html("Same", "<h1>B</h1><h1>B2</h1>short"),
        "/r1": (301, {"Location": "/r2"}, b""), "/r2": (302, {"Location": "/a"}, b""),
        "/lonely": html("Lonely", f"<h1>L</h1>{TEXT}<a href=/lonely>self</a>", good + "<meta name=robots content=noindex>"),
        "/robots.txt": (200, {}, b"User-agent: *\nDisallow: /private/\nSitemap: BASE/map.xml"),
        "/map.xml": (200, {}, b'<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9"><url><loc>BASE/lonely</loc></url><url><loc>BASE/a</loc></url></urlset>'),
    })
    assert set(pages) == {"/", "/a", "/b", "/gone", "/r1", "/r2", "/lonely"}
    assert "/private/x" not in hits
    assert set(found["http_4xx"]) == {"/gone"}
    assert set(found["broken_link"]) == {"/"}
    assert set(found["redirect_bad"]) == {"/r1"} and set(found["redirect"]) == {"/r2"}
    assert set(found["title_duplicate"]) == {"/a", "/b"}
    assert set(found["description_duplicate"]) == {"/", "/a"}  # /lonely is noindex, so it does not count
    assert set(found["description_missing"]) == set(found["thin"]) == set(found["h1_multiple"]) == {"/b"}
    assert set(found["orphan"]) == set(found["noindex"]) == {"/lonely"}
    assert set(found["alt_missing"]) == {"/a"}
    assert "no_https" in found and "sitemap_missing" not in found
    assert 0 < score < 90 and stats["schema"] == ["Product"] and not stats["partial"]


def test_limit_stops_the_crawl(serve, monkeypatch):
    routes = {"/": html("Home", "".join(f"<a href=/p{i}>x</a>" for i in range(40)))}
    pages, _, _, stats, _ = audit(serve, monkeypatch, routes, limit=10)
    assert len(pages) == 10 and stats["partial"]


def test_redirect_loop_ends(serve, monkeypatch):
    _, found, *_ = audit(serve, monkeypatch, {"/": html("H", "<a href=/x>x</a>"), "/x": (301, {"Location": "/y"}, b""), "/y": (301, {"Location": "/x"}, b"")})
    assert set(found["redirect_bad"]) == {"/x", "/y"}


@pytest.mark.parametrize("url", ["http://127.0.0.1/", "http://localhost/", "http://192.168.1.1/", "http://[::1]/", "http://169.254.169.254/"])
def test_refuses_private_addresses(url):
    with pytest.raises(crawler.httpx.ConnectError):
        asyncio.run(crawler.Crawler(1).check_host(url))


def test_unreachable_site_has_a_readable_message(monkeypatch):
    async def refuse(self, url):
        raise crawler.httpx.ConnectError("nope")
    monkeypatch.setattr(crawler.Crawler, "get", refuse)
    with pytest.raises(UserError, match="Could not open x.test"):
        crawler.audit("x.test", 5)
