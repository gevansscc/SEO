"""Backlinks and authority from Common Crawl's domain-level web graph.

The graph is three gzipped text files per release:
  vertices  id <tab> reversed domain <tab> number of hosts      (sorted by id)
  edges     from id <tab> to id                                 (billions of lines)
  ranks     harmonic position, value, pagerank position, value, reversed domain, hosts (best first)

Nothing large is kept on disk. Each file is streamed through gzip, and the edges through mawk,
which filters several million lines a second. A dropped connection resumes from the last byte.
"""
import math
import os
import re
import subprocess
import threading
import time
from array import array

import httpx

from .db import UserError, connect, now, rows

BASE = os.environ.get("GRAPH_BASE", "https://data.commoncrawl.org/projects/hyperlinkgraph")
INDEX = os.environ.get("GRAPH_INDEX", "https://index.commoncrawl.org/graphinfo.json")
KEEP = 5000          # referring domains stored per site, strongest first
TOO_MANY = 500_000   # above this only the count is kept
RETRIES = 30


def request(method, url):
    """Common Crawl's servers often drop or refuse a request that works a moment later."""
    for attempt in range(5):
        try:
            r = httpx.request(method, url, timeout=30, follow_redirects=True)
            if r.status_code < 500 and r.status_code != 429:
                return r
            problem = httpx.HTTPError(f"HTTP {r.status_code}")
        except httpx.HTTPError as e:
            problem = e
        time.sleep(2 ** attempt)
    raise problem


def releases():
    """Release ids, newest first."""
    try:
        r = request("GET", INDEX)
        r.raise_for_status()
        found = [(max(e.get("crawls") or [""]), e["id"]) for e in r.json()]
    except (httpx.HTTPError, ValueError, KeyError, TypeError) as e:
        raise UserError(f"Could not read Common Crawl's release list: {e}") from e
    found = [i for _, i in sorted(found, reverse=True) if re.fullmatch(r"cc-main-[a-z0-9-]+", i)]
    if not found:
        raise UserError("Common Crawl's release list was empty.")
    return found


def file_url(release, name):
    return f"{BASE}/{release}/domain/{release}-domain-{name}.txt.gz"


def newest():
    """(release, bytes per file) for the newest release whose files are all published."""
    problem = None
    for release in releases()[:3]:
        try:
            return release, sizes(release)
        except UserError as e:
            problem = problem or e
    raise problem


def sizes(release):
    out = {}
    for name in ("vertices", "edges", "ranks"):
        try:
            r = request("HEAD", file_url(release, name))
            r.raise_for_status()
        except httpx.HTTPError as e:
            raise UserError(f"Common Crawl's {name} file for {release} is not available: {e}") from e
        out[name] = int(r.headers.get("content-length", 0))
    return out


def _pump(url, sink, progress, failure, stop):
    """Download into a pipe, resuming with a Range request after every dropped connection."""
    done, tries, total = 0, 0, None
    try:
        while total is None or done < total:
            try:
                headers = {"Range": f"bytes={done}-"} if done else {}
                with httpx.stream("GET", url, headers={**headers, "Accept-Encoding": "identity"},
                                  timeout=60, follow_redirects=True) as r:
                    if r.status_code in (403, 404):
                        raise UserError(f"Common Crawl returned HTTP {r.status_code} for {url}")
                    r.raise_for_status()
                    if done and r.status_code != 206:
                        raise UserError("The download server does not support resuming.")
                    if total is None:
                        total = int(r.headers.get("content-length", 0)) or None
                    for chunk in r.iter_raw():
                        if stop.is_set():
                            return
                        sink.write(chunk)
                        done += len(chunk)
                        tries = 0
                        progress(done, total)
                if total is None:
                    return
                if done < total:
                    raise httpx.ReadError("connection closed early")
            except httpx.HTTPError as e:
                tries += 1
                if tries > RETRIES:
                    raise UserError(f"The download kept failing: {e}") from e
                time.sleep(min(60, 2 ** min(tries, 6)))
    except BrokenPipeError:
        pass  # the reader has everything it needs
    except Exception as e:  # handed to the reading thread, which raises it
        failure.append(e)
    finally:
        try:
            sink.close()
        except BrokenPipeError:
            pass


class stream:
    """Iterate over the decompressed lines of a graph file, optionally filtered by a command."""

    def __init__(self, url, progress=lambda done, total: None, filter_cmd=None):
        self.url, self.progress, self.cmd = url, progress, filter_cmd

    def __enter__(self):
        self.failure, self.stop, self.closed_early = [], threading.Event(), False
        self.gzip = subprocess.Popen(["gzip", "-dc"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=subprocess.DEVNULL, bufsize=0)
        self.last = self.gzip
        if self.cmd:
            self.last = subprocess.Popen(self.cmd, stdin=self.gzip.stdout, stdout=subprocess.PIPE)
            self.gzip.stdout.close()
        self.thread = threading.Thread(target=_pump, daemon=True,
                                       args=(self.url, self.gzip.stdin, self.progress, self.failure, self.stop))
        self.thread.start()
        return self

    def __iter__(self):
        reader = open(self.last.stdout.fileno(), "rb", buffering=1 << 20, closefd=False)
        yield from reader
        self.thread.join()
        if self.failure:
            raise self.failure[0]
        if self.gzip.wait() or self.last.wait():
            raise UserError("A Common Crawl file could not be unpacked. Try the scan again.")

    def __exit__(self, *exc):
        self.stop.set()
        self.last.stdout.close()
        for p in {self.last, self.gzip}:
            if p.poll() is None:
                p.terminate()
            p.wait()
        self.thread.join(timeout=90)


def reverse(domain):
    return ".".join(reversed(domain.split(".")))


def candidates(domain):
    """shop.example.co.uk -> itself, example.co.uk, co.uk. The graph only holds registered domains."""
    parts = domain.split(".")
    return [".".join(parts[i:]) for i in range(len(parts) - 1)]


def authority(rank, total):
    """0-100 on a log scale: rank 1 scores 100, last place scores 0."""
    return round(100 * (1 - math.log(rank) / math.log(total))) if rank and total > 1 else 0


def scan(domains, release, progress=lambda text: None):
    """Read one release and store results for every domain."""
    domains = sorted(set(domains))
    label = {"vertices": "Finding your sites (1 of 4)", "edges": "Reading links (2 of 4)",
             "names": "Naming linking sites (3 of 4)", "ranks": "Scoring authority (4 of 4)"}

    def report(step):
        last = [0.0]

        def inner(done, total):
            if time.monotonic() - last[0] > 2:
                last[0] = time.monotonic()
                progress(f"{label[step]}: {done / 1e9:.1f}" + (f" of {total / 1e9:.1f} GB" if total else " GB"))
        return inner

    # 1. ids for every name a tracked site could be filed under
    wanted = {reverse(c).encode() for d in domains for c in candidates(d)}
    ids, total = {}, 0
    with stream(file_url(release, "vertices"), report("vertices")) as lines:
        for line in lines:
            total += 1
            name = line.split(b"\t", 2)[1].rstrip()
            if name in wanted:
                ids[name] = int(line.split(b"\t", 1)[0])
    if not total:
        raise UserError("Common Crawl's domain list was empty.")
    matched = {}
    for d in domains:
        hit = next((c for c in candidates(d) if reverse(c).encode() in ids), None)
        if hit:
            matched[d] = hit
    targets = {ids[reverse(m).encode()]: m for m in matched.values()}

    # 2. every edge that ends at a target
    sources = {t: array("I") for t in targets}
    counts = dict.fromkeys(targets, 0)
    if targets:
        program = "BEGIN{FS=OFS=\"\\t\";" + "".join(f't["{t}"];' for t in targets) + "} ($2 in t) && $1!=$2"
        with stream(file_url(release, "edges"), report("edges"), ["mawk", program]) as lines:
            for line in lines:
                a, b = line.split(b"\t")
                b = int(b)
                counts[b] += 1
                if counts[b] <= TOO_MANY:
                    sources[b].append(int(a))
        for t, n in counts.items():
            if n > TOO_MANY:
                sources[t] = array("I")

    # 3. names for the linking ids: both sides are sorted, so one pass is enough
    need = sorted({i for s in sources.values() for i in s})
    names = {}
    if need:
        at = 0
        with stream(file_url(release, "vertices"), report("names")) as lines:
            for line in lines:
                i, name, *_ = line.split(b"\t", 2)
                i = int(i)
                while at < len(need) and need[at] < i:
                    at += 1
                if at == len(need):
                    break
                if need[at] == i:
                    names[i] = name.rstrip()

    # 4. ranks for targets and linking sites
    lookup = set(names.values()) | {reverse(m).encode() for m in matched.values()}
    ranks, left = {}, len(lookup)
    if lookup:
        with stream(file_url(release, "ranks"), report("ranks")) as lines:
            for line in lines:
                if line.startswith(b"#"):
                    continue
                cols = line.split(b"\t")
                name = cols[4].strip()
                if name in lookup:
                    ranks[name] = int(cols[0])
                    left -= 1
                    if not left:
                        break

    with connect() as c:
        c.execute("DELETE FROM graph_domain WHERE release=?", (release,))
        c.execute("DELETE FROM ref_domain WHERE release=?", (release,))
        for d in domains:
            m = matched.get(d)
            if not m:
                c.execute("INSERT INTO graph_domain VALUES(?,?,NULL,NULL,NULL,0,0)", (release, d))
                continue
            key = reverse(m).encode()
            t, rank = ids[key], ranks.get(key)
            found = [(reverse(names[i].decode("ascii", "replace")), ranks.get(names[i])) for i in sources[t] if i in names]
            found.sort(key=lambda x: x[1] or 1 << 40)
            found = found[:KEEP]
            c.execute("INSERT INTO graph_domain VALUES(?,?,?,?,?,?,?)",
                      (release, d, m, rank, authority(rank, total), counts[t], len(found)))
            c.executemany("INSERT OR IGNORE INTO ref_domain VALUES(?,?,?,?,?)",
                          [(release, d, s, r, authority(r, total)) for s, r in found])
        seq = c.execute("SELECT max(0,coalesce(max(seq),0))+1 FROM graph_release").fetchone()[0]
        c.execute("INSERT INTO graph_release VALUES(?,?,?) ON CONFLICT(release) DO UPDATE SET scanned=excluded.scanned",
                  (release, seq, now()))
        # Counts stay for the trend. Full lists are only needed for the newest two releases.
        c.execute("""DELETE FROM ref_domain WHERE release NOT LIKE 'sample-%' AND release NOT IN
                     (SELECT release FROM graph_release WHERE release NOT LIKE 'sample-%' ORDER BY seq DESC LIMIT 2)""")
    return len(matched), total


def recent():
    return [r["release"] for r in rows("SELECT release FROM graph_release WHERE release NOT LIKE 'sample-%' ORDER BY seq DESC LIMIT 2")]


def compare(domain):
    """Newest result for a domain, with new and lost linking sites where both lists are complete."""
    found = rows("""SELECT g.*, r.scanned, (SELECT count(*) FROM ref_domain x WHERE x.release=g.release AND x.domain=g.domain) stored
                    FROM graph_domain g JOIN graph_release r USING(release) WHERE domain=? ORDER BY r.seq DESC LIMIT 2""", domain)
    if not found:
        return None
    current = found[0]
    current["gained"] = current["lost"] = None
    # Older lists are deleted and huge ones are cut short. Neither can show what changed.
    if len(found) == 2 and all(g["matched"] and g["stored"] == g["ref_domains"] for g in found):
        diff = "SELECT source, rank, score FROM ref_domain WHERE release=? AND domain=? AND source NOT IN " \
               "(SELECT source FROM ref_domain WHERE release=? AND domain=?) ORDER BY rank IS NULL, rank"
        a, b = found[0]["release"], found[1]["release"]
        current["gained"] = rows(diff, a, domain, b, domain)
        current["lost"] = rows(diff, b, domain, a, domain)
    return current
