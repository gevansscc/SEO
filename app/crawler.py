"""Polite site crawler plus the technical and on-page checks."""
import asyncio
import ipaddress
import json
import os
import re
import socket
import time
import zlib
from collections import Counter, deque
from dataclasses import dataclass, field
from urllib.parse import urldefrag, urljoin, urlsplit, urlunsplit

import httpx
from bs4 import BeautifulSoup
from lxml import etree
from protego import Protego

from .db import UserError

AGENT = "SEODashboardBot/1.0"
MAX_BYTES = 4_000_000
CONCURRENCY = 4
SKIP = re.compile(r"\.(jpe?g|png|gif|webp|avif|svg|ico|css|js|mjs|json|xml|pdf|zip|gz|mp[34]|webm|woff2?|ttf|docx?|xlsx?|pptx?|dmg|exe)$", re.I)
TRACKING = re.compile(r"^(utm_\w+|gclid|fbclid|msclkid)=", re.I)

# code: (severity, title, how to fix it)
CHECKS = {
    "http_5xx": ("error", "Pages returning a server error", "Check the server logs for these URLs. Search engines drop pages that keep failing."),
    "http_4xx": ("error", "Pages not found or refused", "Restore the page, redirect it to the closest match, or remove links to it."),
    "unreachable": ("error", "Pages that did not load", "The request timed out or the connection failed. Check hosting and firewall rules."),
    "broken_link": ("error", "Pages with broken internal links", "Update or remove the links listed beside each page."),
    "no_https": ("error", "Site is not served over HTTPS", "Install a TLS certificate and redirect all HTTP traffic to HTTPS."),
    "title_missing": ("error", "Missing title tag", "Add a unique title that names what the page is about."),
    "title_duplicate": ("error", "Duplicate title tags", "Give each page its own title so search engines can tell them apart."),
    "redirect_bad": ("error", "Redirect chains and loops", "Point the first URL straight at the final destination."),
    "canonical_bad": ("error", "Canonical points to a broken or redirecting page", "Point the canonical tag at a live, final URL."),
    "description_missing": ("warning", "Missing meta description", "Write a one or two sentence summary that earns the click."),
    "description_duplicate": ("warning", "Duplicate meta descriptions", "Write a description specific to each page."),
    "h1_missing": ("warning", "Missing H1 heading", "Add one main heading that describes the page."),
    "thin": ("warning", "Thin content (under 200 words)", "Expand the page, merge it with a related one, or leave it out of the index."),
    "slow": ("warning", "Slow to respond (over 2 seconds)", "Add caching, and check slow database queries or third-party calls."),
    "alt_missing": ("warning", "Images without alt text", "Describe each meaningful image. Use an empty alt for decorative ones."),
    "viewport_missing": ("warning", "No mobile viewport tag", "Add a viewport meta tag so the page scales on phones."),
    "mixed": ("warning", "HTTPS page loading HTTP files", "Load every image, script and stylesheet over HTTPS."),
    "sitemap_missing": ("warning", "No XML sitemap found", "Publish a sitemap and reference it from robots.txt."),
    "title_long": ("notice", "Title longer than 65 characters", "Move the important words to the front. Long titles get cut off in results."),
    "description_long": ("notice", "Meta description longer than 165 characters", "Shorten it so the full text can show."),
    "h1_multiple": ("notice", "More than one H1 heading", "Keep one H1 and turn the others into H2s."),
    "canonical_missing": ("notice", "No canonical tag", "Add a canonical tag that points to the preferred URL."),
    "schema_missing": ("notice", "No structured data", "Add schema.org markup that fits the page, such as Product, Article or LocalBusiness."),
    "lang_missing": ("notice", "No language set", "Add a lang attribute to the html tag."),
    "noindex": ("notice", "Blocked from indexing (noindex)", "Expected for private pages. Remove the tag if the page should rank."),
    "deep": ("notice", "More than 3 clicks from the homepage", "Link to important pages from higher up in the site."),
    "orphan": ("notice", "In the sitemap but not linked", "Link to these pages from related content."),
    "redirect": ("notice", "Internal links that redirect", "Update links to the final URL to save a hop."),
}
WEIGHT = {"error": 0.5, "warning": 0.12, "notice": 0}


@dataclass
class Page:
    url: str
    depth: int
    status: int = 0
    ms: int = 0
    location: str = ""
    error: str = ""
    html: bool = False
    title: str = ""
    description: str = ""
    h1: list = field(default_factory=list)
    headings: list = field(default_factory=list)
    words: int = 0
    canonical: str = ""
    noindex: bool = False
    schema: list = field(default_factory=list)
    links: set = field(default_factory=set)
    no_alt: int = 0
    viewport: bool = False
    lang: bool = False
    mixed: int = 0


def host_of(url):
    return (urlsplit(url).hostname or "").removeprefix("www.")


def normalize(base, href):
    """Absolute URL without fragment or tracking parameters, or None if it is not a crawlable page."""
    try:
        parts = urlsplit(urldefrag(urljoin(base, href.strip()))[0])
        parts.port  # noqa: B018 - raises ValueError on a malformed port
    except ValueError:
        return None
    if parts.scheme not in ("http", "https") or not parts.hostname or len(href) > 1000:
        return None
    query = "&".join(q for q in parts.query.split("&") if q and not TRACKING.match(q))
    return urlunsplit((parts.scheme, parts.netloc.lower(), parts.path or "/", query, ""))


def parse(page: Page, body: bytes, headers):
    soup = BeautifulSoup(body, "lxml")
    text = lambda el: re.sub(r"\s+", " ", el.get_text(" ")).strip() if el else ""
    meta = {(m.get("name") or m.get("property") or "").lower(): m.get("content") or "" for m in soup.find_all("meta")}
    page.html = True
    page.title = text(soup.title)[:300]
    page.description = meta.get("description", "").strip()[:600]
    page.h1 = [text(h)[:200] for h in soup.find_all("h1")]
    page.headings = [t for t in (text(h)[:200] for h in soup.find_all(["h1", "h2", "h3"])[:60]) if t]
    robots = meta.get("robots", "") + "," + headers.get("x-robots-tag", "")
    page.noindex = "noindex" in robots.lower() or "none" in re.split(r"[\s,]+", robots.lower())
    page.viewport = "viewport" in meta
    page.lang = bool(soup.html and soup.html.get("lang"))
    canonical = soup.find("link", rel="canonical")
    page.canonical = normalize(page.url, canonical.get("href") or "") or "" if canonical else ""
    page.no_alt = sum(1 for i in soup.find_all("img") if i.get("alt") is None)
    if page.url.startswith("https:"):
        page.mixed = sum(1 for e in soup.find_all(["img", "script", "iframe"], src=re.compile("^http:", re.I))) + sum(
            1 for e in soup.find_all("link", rel="stylesheet", href=re.compile("^http:", re.I)))
    kinds = set()
    for block in soup.find_all("script", type="application/ld+json"):
        try:
            stack = [json.loads(block.string or "")]
        except (ValueError, RecursionError):
            continue
        while stack:
            node = stack.pop()
            if isinstance(node, list):
                stack += node
            elif isinstance(node, dict):
                kind = node.get("@type")
                kinds.update(str(k) for k in (kind if isinstance(kind, list) else [kind]) if k)
                stack += [v for v in node.values() if isinstance(v, (dict, list))]
    kinds.update(e["itemtype"].rsplit("/", 1)[-1] for e in soup.find_all(itemtype=True) if e["itemtype"])
    page.schema = sorted(kinds)[:20]
    for a in soup.find_all("a", href=True):
        url = normalize(page.url, a["href"])
        if url and host_of(url) == host_of(page.url) and not SKIP.search(urlsplit(url).path):
            page.links.add(url)
    for junk in soup(["script", "style", "noscript", "template"]):
        junk.decompose()
    page.words = len(re.findall(r"\w+", soup.get_text(" ")))


class Crawler:
    def __init__(self, limit, progress=lambda done, limit: None):
        self.limit, self.progress = limit, progress
        self.allowed_hosts: dict[str, bool] = {}
        self.private_ok = os.environ.get("ALLOW_PRIVATE_TARGETS") == "1"

    async def check_host(self, url):
        """Refuse addresses inside the home network, including through redirects."""
        host = urlsplit(url).hostname or ""
        if self.private_ok:
            return
        if host not in self.allowed_hosts:
            try:
                found = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
            except (OSError, UnicodeError) as e:
                raise httpx.ConnectError(f"{host} could not be found in DNS") from e
            self.allowed_hosts[host] = all(ipaddress.ip_address(f[4][0].split("%")[0]).is_global for f in found)
        if not self.allowed_hosts[host]:
            raise httpx.ConnectError(f"{host} points to a private network address")

    async def get(self, url):
        """(status, headers, body, ms). Never follows redirects, never reads more than MAX_BYTES."""
        await self.check_host(url)
        start = time.monotonic()
        async with asyncio.timeout(30), self.client.stream("GET", url) as r:
            body = bytearray()
            if r.status_code < 300 or r.status_code >= 400:
                async for chunk in r.aiter_bytes():
                    body += chunk
                    if len(body) > MAX_BYTES:
                        break
            return r.status_code, r.headers, bytes(body), int((time.monotonic() - start) * 1000)

    async def follow(self, url, hops=5):
        for _ in range(hops):
            status, headers, body, _ms = await self.get(url)
            if 300 <= status < 400 and headers.get("location"):
                url = urljoin(url, headers["location"])
                continue
            return url, status, body
        raise httpx.TooManyRedirects("Too many redirects")

    async def fetch(self, url, depth):
        page = Page(url, depth)
        try:
            page.status, headers, body, page.ms = await self.get(url)
            if 300 <= page.status < 400:
                page.location = normalize(url, headers.get("location", "")) or ""
            elif page.status < 300 and "html" in headers.get("content-type", "text/html"):
                await asyncio.to_thread(parse, page, body, headers)
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, OSError) as e:
            page.error = str(e) or type(e).__name__
        return page

    async def home(self, domain):
        """Find the real homepage: HTTPS first, then www, then plain HTTP."""
        reason = ""
        for url in (f"https://{domain}/", f"https://www.{domain}/", f"http://{domain}/"):
            try:
                final, status, _ = await self.follow(url)
            except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, OSError) as e:
                reason = reason or str(e) or type(e).__name__
                continue
            if status in (401, 403, 429, 503):
                raise UserError(f"{domain} refused the crawler (HTTP {status}). It may use bot protection. "
                                f"If you own it, allow the user agent {AGENT}.")
            if status >= 400:
                reason = f"the homepage returned HTTP {status}"
                continue
            if not (host_of(final) == domain or host_of(final).endswith("." + domain)):
                raise UserError(f"{domain} redirects to {host_of(final)}. Track that domain instead.")
            return normalize(final, "")
        raise UserError(f"Could not open {domain}: {reason}")

    async def sitemap_urls(self, robots, origin):
        listed = list(robots.sitemaps) if robots else []
        queue, seen, urls, found = deque(listed or [origin + "/sitemap.xml"]), set(), [], False
        while queue and len(seen) < 8 and len(urls) < self.limit * 3:
            target = queue.popleft()
            if target in seen:
                continue
            seen.add(target)
            try:
                _, status, body = await self.follow(target)
                if status != 200:
                    continue
                if body[:2] == b"\x1f\x8b":
                    body = zlib.decompressobj(31).decompress(body, MAX_BYTES)
                root = etree.fromstring(body, etree.XMLParser(resolve_entities=False, no_network=True, recover=True))
            except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, OSError, etree.XMLSyntaxError, ValueError, zlib.error):
                continue
            if root is None or etree.QName(root).localname not in ("urlset", "sitemapindex"):
                continue
            found = True
            locs = [e.text.strip() for e in root.iter("{*}loc") if e.text and e.getparent().getparent() is root]
            if etree.QName(root).localname == "sitemapindex":
                queue.extend(locs)
            else:
                urls += locs
        return found, urls

    async def crawl(self, domain):
        limits = httpx.Limits(max_connections=CONCURRENCY)
        async with httpx.AsyncClient(headers={"User-Agent": f"Mozilla/5.0 (compatible; {AGENT})"},
                                     timeout=15, limits=limits) as self.client:
            start = await self.home(domain)
            origin = "{0.scheme}://{0.netloc}".format(urlsplit(start))
            robots = None
            try:
                _, status, body = await self.follow(origin + "/robots.txt")
                if status == 200:
                    robots = Protego.parse(body.decode("utf-8", "replace"))
            except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, OSError):
                pass
            allowed = lambda u: robots is None or robots.can_fetch(u, AGENT)
            if not allowed(start):
                raise UserError(f"{domain} blocks crawlers in robots.txt.")
            delay = min(robots.crawl_delay(AGENT) or 0, 10) if robots else 0
            has_sitemap, listed = await self.sitemap_urls(robots, origin)

            pages, seen, queue = {}, {start}, deque([(start, 0)])
            extras = deque()
            for u in listed:
                u = normalize(origin, u)
                if u and host_of(u) == host_of(start) and not SKIP.search(urlsplit(u).path):
                    extras.append(u)
            orphans = set()
            while len(pages) < self.limit:
                if not queue:  # links are used up, so whatever the sitemap still holds is not linked
                    while extras and not queue:
                        u = extras.popleft()
                        if u not in seen and allowed(u):
                            seen.add(u)
                            orphans.add(u)
                            queue.append((u, 0))
                    if not queue:
                        break
                size = 1 if delay else min(CONCURRENCY, self.limit - len(pages))
                batch = [queue.popleft() for _ in range(min(size, len(queue)))]
                for page in await asyncio.gather(*(self.fetch(*item) for item in batch)):
                    pages[page.url] = page
                    onward = page.links | ({page.location} if page.location else set())
                    for u in sorted(onward):
                        if u != page.url:
                            orphans.discard(u)
                        if u not in seen and host_of(u) == host_of(start) and allowed(u):
                            seen.add(u)
                            queue.append((u, page.depth + bool(page.links)))
                self.progress(len(pages), self.limit)
                await asyncio.sleep(delay or 0.15)
            return pages, start, has_sitemap, orphans, bool(queue)


def evaluate(pages, start, has_sitemap, orphans):
    """Turn crawled pages into [(code, url, detail)] and a 0-100 score."""
    issues = []
    add = lambda code, url, detail="": issues.append((code, url, detail))
    if start.startswith("http:"):
        add("no_https", start)
    if not has_sitemap:
        add("sitemap_missing", start)
    broken = {u for u, p in pages.items() if p.status >= 400 or p.error}
    good = [p for p in pages.values() if p.html]
    index = [p for p in good if not p.noindex]
    for p in pages.values():
        if p.error:
            add("unreachable", p.url, p.error)
        elif p.status >= 400:
            add("http_5xx" if p.status >= 500 else "http_4xx", p.url, f"HTTP {p.status}")
        elif 300 <= p.status < 400:
            hop, path = p, [p.url]
            while hop and hop.location and hop.location not in path and len(path) < 6:
                path.append(hop.location)
                hop = pages.get(hop.location)
            if len(path) > 2 or (hop and hop.location in path):
                add("redirect_bad", p.url, " → ".join(path[1:]) or "Redirects to itself")
            else:
                add("redirect", p.url, f"to {p.location}")
    for p in good:
        bad = sorted(p.links & broken)
        if bad:
            add("broken_link", p.url, ", ".join(bad[:5]) + (f" and {len(bad) - 5} more" if len(bad) > 5 else ""))
        if p.noindex:
            add("noindex", p.url)
        if p.ms > 2000:
            add("slow", p.url, f"{p.ms / 1000:.1f} s")
        if p.url in orphans:
            add("orphan", p.url)
        if p.depth > 3:
            add("deep", p.url, f"{p.depth} clicks")
        if p.mixed:
            add("mixed", p.url, f"{p.mixed} files")
    for p in index:
        if not p.title:
            add("title_missing", p.url)
        elif len(p.title) > 65:
            add("title_long", p.url, f"{len(p.title)} characters")
        if not p.description:
            add("description_missing", p.url)
        elif len(p.description) > 165:
            add("description_long", p.url, f"{len(p.description)} characters")
        if not any(p.h1):
            add("h1_missing", p.url)
        elif len(p.h1) > 1:
            add("h1_multiple", p.url, f"{len(p.h1)} found")
        if p.words < 200:
            add("thin", p.url, f"{p.words} words")
        if p.no_alt:
            add("alt_missing", p.url, f"{p.no_alt} images")
        if not p.viewport:
            add("viewport_missing", p.url)
        if not p.lang:
            add("lang_missing", p.url)
        if not p.schema:
            add("schema_missing", p.url)
        target = pages.get(p.canonical)
        if not p.canonical:
            add("canonical_missing", p.url)
        elif target and p.canonical != p.url and (target.error or target.status >= 300):
            add("canonical_bad", p.url, p.canonical)
    # Pages that hand over to another URL through canonical are allowed to share text with it.
    primary = [p for p in index if p.canonical in ("", p.url)]
    for name, code in (("title", "title_duplicate"), ("description", "description_duplicate")):
        counts = Counter(getattr(p, name).lower() for p in primary if getattr(p, name))
        for p in primary:
            n = counts[getattr(p, name).lower()]
            if n > 1:
                add(code, p.url, f"“{getattr(p, name)[:120]}” on {n} pages")
    penalty = Counter()
    site_wide = 0
    for code, url, _ in issues:
        if code in ("no_https", "sitemap_missing"):
            site_wide += 10 if code == "no_https" else 3
        else:
            penalty[url] += WEIGHT[CHECKS[code][0]]
    mean = sum(min(1, penalty[u]) for u in pages) / max(1, len(pages))
    return issues, max(0, round(100 * (1 - mean) - site_wide))


def summarize(pages, has_sitemap, partial):
    good = [p for p in pages.values() if p.html]
    n = max(1, len(good))
    median = lambda values: sorted(values)[len(values) // 2] if values else 0
    return {
        "partial": partial, "sitemap": has_sitemap, "html": len(good),
        "words": median([p.words for p in good]), "ms": median([p.ms for p in good]),
        "schema": [k for k, _ in Counter(k for p in good for k in p.schema).most_common(12)],
        "schema_share": round(100 * sum(bool(p.schema) for p in good) / n),
        "description_share": round(100 * sum(bool(p.description) for p in good) / n),
    }


def audit(domain, limit, progress=lambda done, limit: None):
    pages, start, has_sitemap, orphans, partial = asyncio.run(Crawler(limit, progress).crawl(domain))
    issues, score = evaluate(pages, start, has_sitemap, set() if partial else orphans)
    return pages, issues, score, summarize(pages, has_sitemap, partial)
