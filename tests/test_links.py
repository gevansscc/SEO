import gzip
import random

import pytest

from app import links
from app.db import UserError, one, rows


def pack(lines):
    # Two gzip members, as large published files often have.
    half = len(lines) // 2
    return b"".join(gzip.compress("".join(x + "\n" for x in part).encode()) for part in (lines[:half], lines[half:]))


def publish(serve, monkeypatch, release, names, edges, ranked, drop=True):
    """A fake Common Crawl. The first request for each file is cut halfway."""
    names = sorted(names, key=links.reverse)
    ident = {n: i for i, n in enumerate(names)}
    files = {
        "vertices": pack([f"{i}\t{links.reverse(n)}\t1" for i, n in enumerate(names)]),
        "edges": pack([f"{a}\t{b}" for a, b in sorted((ident[a], ident[b]) for a, b in edges)]),
        "ranks": pack(["#harmonicc_pos\t#harmonicc_val\t#pr_pos\t#pr_val\t#host_rev\t#n_hosts"] + [f"{i}\t1.0E7\t{i}\t0.1\t{links.reverse(n)}\t1" for i, n in enumerate(ranked, 1)])}
    seen = []

    def handler(path, headers):
        name = path.rsplit("-", 1)[1].split(".")[0]
        assert path == f"/{release}/domain/{release}-domain-{name}.txt.gz"
        body, start = files[name], int(headers.get("Range", "bytes=0-")[6:-1])
        first = (name, start) not in seen
        seen.append((name, start))
        reply = (206 if start else 200, {}, body[start:])
        return (*reply, len(body) // 2) if drop and first and not start else reply
    monkeypatch.setattr(links, "BASE", serve(handler))
    monkeypatch.setattr(links.time, "sleep", lambda s: None)
    return seen


SITES = ["me.com", "rival.co.uk", "blog.org", "news.net", "small.io", "alone.dev"]


def test_scan_survives_dropped_connections(serve, monkeypatch):
    noise = [f"n{random.Random(i).getrandbits(60):x}.com" for i in range(3000)]
    seen = publish(serve, monkeypatch, "cc-main-a", SITES + noise,
                   [("blog.org", "me.com"), ("news.net", "me.com"), ("news.net", "rival.co.uk"), ("small.io", "rival.co.uk"), ("me.com", "blog.org")]
                   + [(noise[i], noise[-i - 1]) for i in range(1000)],
                   ["news.net", "blog.org", "rival.co.uk", "me.com"] + noise)
    links.scan(["me.com", "shop.rival.co.uk", "unknown.xyz", "alone.dev"], "cc-main-a")
    assert any(start for _, start in seen), "the download should have resumed"
    assert links.compare("me.com") | {"scanned": 0} == {"release": "cc-main-a", "domain": "me.com", "matched": "me.com", "rank": 4, "score": 83,
                                                        "ref_domains": 2, "listed": 2, "stored": 2, "scanned": 0, "gained": None, "lost": None}
    assert [r["source"] for r in rows("SELECT source FROM ref_domain WHERE domain='me.com' ORDER BY rank")] == ["news.net", "blog.org"]
    rival = links.compare("shop.rival.co.uk")
    assert rival["matched"] == "rival.co.uk" and rival["ref_domains"] == 2
    assert links.compare("unknown.xyz")["matched"] is None
    alone = links.compare("alone.dev")
    assert alone["matched"] == "alone.dev" and alone["ref_domains"] == 0 and alone["rank"] is None


def test_second_release_shows_new_and_lost(serve, monkeypatch):
    publish(serve, monkeypatch, "cc-main-a", SITES, [("blog.org", "me.com"), ("news.net", "me.com")], SITES, drop=False)
    links.scan(["me.com"], "cc-main-a")
    publish(serve, monkeypatch, "cc-main-b", SITES, [("news.net", "me.com"), ("small.io", "me.com")], SITES, drop=False)
    links.scan(["me.com"], "cc-main-b")
    now = links.compare("me.com")
    assert [x["source"] for x in now["gained"]] == ["small.io"] and [x["source"] for x in now["lost"]] == ["blog.org"]


def test_missing_file_fails_without_saving(serve, monkeypatch):
    monkeypatch.setattr(links, "BASE", serve(lambda p, h: (404, {}, b"")))
    with pytest.raises(UserError, match="404"):
        links.scan(["me.com"], "cc-main-a")
    assert one("SELECT count(*) n FROM graph_release")["n"] == 0


def test_corrupt_file_is_reported(serve, monkeypatch):
    monkeypatch.setattr(links, "BASE", serve(lambda p, h: (200, {}, b"not gzip at all")))
    with pytest.raises(UserError, match="unpacked"):
        links.scan(["me.com"], "cc-main-a")


def test_newest_release_first(serve, monkeypatch):
    body = b'[{"id":"cc-main-2026-feb-mar-apr","crawls":["CC-MAIN-2026-08"]},{"id":"cc-main-2026-aug-sep-oct","crawls":["CC-MAIN-2026-34","CC-MAIN-2026-43"]}]'
    monkeypatch.setattr(links, "INDEX", serve(lambda p, h: (200, {}, body)))
    assert links.releases()[0] == "cc-main-2026-aug-sep-oct"


def test_metadata_retries_and_skips_unpublished_release(serve, monkeypatch):
    monkeypatch.setattr(links.time, "sleep", lambda s: None)
    calls = []
    index = b'[{"id":"cc-main-new","crawls":["CC-MAIN-2026-51"]},{"id":"cc-main-old","crawls":["CC-MAIN-2026-40"]}]'

    def handler(path, headers):
        calls.append(path)
        if path == "/index":
            return (200, {}, index) if calls.count("/index") > 1 else (503, {}, b"")
        return (404, {}, b"") if "cc-main-new" in path else (200, {}, b"12345")
    base = serve(handler)
    monkeypatch.setattr(links, "INDEX", base + "/index")
    monkeypatch.setattr(links, "BASE", base)
    assert links.newest() == ("cc-main-old", {"vertices": 5, "edges": 5, "ranks": 5})
