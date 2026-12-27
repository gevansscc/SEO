"""HTTP API and static files."""
import csv
import hashlib
import hmac
import io
import json
import logging
import os
import secrets
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Body, Depends, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from . import crawler, db, demo, jobs, links, sources, topics
from .db import UserError, days_ago, one, rows, run, setting

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)  # its request lines would log API keys in URLs
STATIC = Path(__file__).parent / "static"
PASSWORD = os.environ.get("ADMIN_PASSWORD", "")
SESSION_DAYS = 30
MAX_COMPETITORS = 5
MAX_KEYWORDS = 1000


@asynccontextmanager
async def lifespan(_app):
    if len(PASSWORD) < 8:
        raise SystemExit("Set ADMIN_PASSWORD to at least 8 characters.")
    db.init()
    if not setting("secret"):
        db.set_setting("secret", secrets.token_hex(32))
    if os.environ.get("DISABLE_JOBS") != "1":
        jobs.start(int(os.environ.get("SCHEDULE_HOUR", "4")))
    yield


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


@app.exception_handler(UserError)
def user_error(_req, exc):
    return JSONResponse({"detail": str(exc)}, 400)


@app.middleware("http")
async def headers(request: Request, call_next):
    r = await call_next(request)
    r.headers["Content-Security-Policy"] = "default-src 'self'; img-src 'self' data:; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["Referrer-Policy"] = "no-referrer"
    r.headers["Cache-Control"] = "no-store" if request.url.path.startswith("/api") else "no-cache"
    return r


# ---------- sign-in

def sign(expires):
    key = hashlib.sha256((setting("secret") + PASSWORD).encode()).digest()  # a new password ends old sessions
    return f"{expires}.{hmac.new(key, str(expires).encode(), 'sha256').hexdigest()}"


def signed_in(request: Request):
    token = request.cookies.get("session", "")
    expires = token.split(".")[0]
    if not (expires.isdigit() and hmac.compare_digest(token.encode(), sign(int(expires)).encode()) and int(expires) > time.time()):
        raise HTTPException(401, "Sign in to continue.")


failures: list[float] = []


@app.post("/api/login")
def login(request: Request, password: str = Body(embed=True)):
    cutoff = time.time() - 60
    failures[:] = [t for t in failures if t > cutoff]
    if len(failures) >= 8:
        raise HTTPException(429, "Too many attempts. Wait a minute and try again.")
    if not hmac.compare_digest(password.encode(), PASSWORD.encode()):
        failures.append(time.time())
        raise HTTPException(401, "That password is not right.")
    r = JSONResponse({"ok": True})
    r.set_cookie("session", sign(int(time.time()) + SESSION_DAYS * 86400), max_age=SESSION_DAYS * 86400, httponly=True,
                 samesite="strict", secure=request.url.scheme == "https")
    return r


@app.post("/api/logout")
def logout():
    r = JSONResponse({"ok": True})
    r.delete_cookie("session")
    return r


@app.get("/healthz")
def health():
    one("SELECT 1")
    return {"ok": True}


auth = [Depends(signed_in)]


# ---------- projects

def get_project(pid):
    p = one("SELECT * FROM project WHERE id=?", pid)
    if not p:
        raise HTTPException(404, "That site is no longer tracked.")
    return p


def get_sites(pid):
    return rows("SELECT * FROM site WHERE project_id=? ORDER BY own DESC, slot", pid)


def latest_audit(site_id):
    a = one("SELECT * FROM audit WHERE site_id=? ORDER BY id DESC LIMIT 1", site_id)
    if a:
        a["stats"] = json.loads(a["stats"])
    return a


FIELDS = {"name": str, "country": str, "language": str, "audit_every": str, "crawl_limit": int, "gsc_property": str}


def check_fields(data):
    out = {}
    for k, v in data.items():
        if k not in FIELDS:
            continue
        if not isinstance(v, FIELDS[k]) or isinstance(v, bool):
            raise UserError(f"Unexpected value for {k}.")
        out[k] = v.strip() if isinstance(v, str) else v
    if "name" in out and not 1 <= len(out["name"]) <= 80:
        raise UserError("Give the site a name of up to 80 characters.")
    if "crawl_limit" in out and not 10 <= out["crawl_limit"] <= 5000:
        raise UserError("The page limit must be between 10 and 5,000.")
    if out.get("audit_every", "off") not in (*jobs.EVERY, "off"):
        raise UserError("Unknown audit schedule.")
    if "country" in out and not (len(out["country"]) == 2 and out["country"].isalpha()):
        raise UserError("Unknown country.")
    if "language" in out and not (len(out["language"]) == 2 and out["language"].isalpha()):
        raise UserError("Unknown language.")
    return out


def add_site(pid, domain, own=0):
    domain = db.clean_domain(domain)
    current = get_sites(pid)
    if any(s["domain"] == domain for s in current):
        raise UserError(f"{domain} is already in this project.")
    if len(current) > MAX_COMPETITORS:
        raise UserError(f"You can compare up to {MAX_COMPETITORS} competitors.")
    slot = next(i for i in range(1, 9) if i not in {s["slot"] for s in current})
    sid = run("INSERT INTO site(project_id,domain,own,slot) VALUES(?,?,?,?)", pid, domain, own, slot)
    jobs.enqueue("audit", pid, sid)
    if setting("psi_key"):
        jobs.enqueue("vitals", pid, sid)
    return sid


@app.get("/api/projects", dependencies=auth)
def projects():
    out = []
    for p in rows("SELECT * FROM project ORDER BY name COLLATE NOCASE"):
        sites = get_sites(p["id"])
        own = sites[0]
        g = links.compare(own["domain"])
        out.append(p | {
            "domain": own["domain"], "competitors": len(sites) - 1, "clicks": click_totals(p["id"]),
            "trend": rows("SELECT day, clicks FROM gsc_day WHERE project_id=? AND day>=? ORDER BY day", p["id"], days_ago(92)),
            "health": [a["score"] for a in rows("SELECT score FROM audit WHERE site_id=? ORDER BY id DESC LIMIT 2", own["id"])],
            "ref_domains": g and g["ref_domains"], "authority": g and g["score"],
            "alerts": one("SELECT count(*) n FROM alert WHERE project_id=? AND read=0", p["id"])["n"]})
    return out


@app.post("/api/projects", dependencies=auth)
def create_project(data: dict = Body()):
    domain = db.clean_domain(str(data.get("domain", "")))
    rivals = [db.clean_domain(str(d)) for d in data.get("competitors", []) if str(d).strip()]
    rivals = [d for d in dict.fromkeys(rivals) if d != domain]
    if len(rivals) > MAX_COMPETITORS:
        raise UserError(f"You can compare up to {MAX_COMPETITORS} competitors.")
    fields = {"name": domain} | {k: v for k, v in check_fields({k: v for k, v in data.items() if v != ""}).items()}
    fields["created"] = db.now()
    pid = run(f"INSERT INTO project({','.join(fields)}) VALUES({','.join('?' * len(fields))})", *fields.values())
    add_site(pid, domain, own=1)
    for d in rivals:
        add_site(pid, d)
    if setting("gsc_json"):
        jobs.enqueue("gsc", pid)
    return {"id": pid}


@app.post("/api/demo", dependencies=auth)
def create_demo():
    return {"id": demo.create()}


@app.patch("/api/projects/{pid}", dependencies=auth)
def edit_project(pid: int, data: dict = Body()):
    get_project(pid)
    fields = check_fields(data)
    if fields:
        run(f"UPDATE project SET {','.join(f'{k}=?' for k in fields)} WHERE id=?", *fields.values(), pid)
    return {"ok": True}


@app.delete("/api/projects/{pid}", dependencies=auth)
def delete_project(pid: int):
    run("DELETE FROM project WHERE id=?", pid)
    return {"ok": True}


@app.post("/api/projects/{pid}/competitors", dependencies=auth)
def add_competitor(pid: int, domain: str = Body(embed=True)):
    if get_project(pid)["demo"]:
        raise UserError("The sample project cannot be changed.")
    return {"id": add_site(pid, domain)}


@app.delete("/api/projects/{pid}/competitors/{sid}", dependencies=auth)
def remove_competitor(pid: int, sid: int):
    run("DELETE FROM site WHERE id=? AND project_id=? AND own=0", sid, pid)
    return {"ok": True}


# ---------- reports

def click_totals(pid):
    """Newest 28 days of Search Console data against the 28 before."""
    r = one("""WITH l AS (SELECT max(day) d FROM gsc_day WHERE project_id=?1)
      SELECT l.d AS day, sum(iif(day>date(l.d,'-28 day'),clicks,0)) clicks, sum(iif(day<=date(l.d,'-28 day'),clicks,0)) prev_clicks,
        sum(iif(day>date(l.d,'-28 day'),impressions,0)) impressions, sum(iif(day<=date(l.d,'-28 day'),impressions,0)) prev_impressions,
        count(*) n FROM gsc_day JOIN l WHERE project_id=?1 AND day>date(l.d,'-56 day')""", pid)
    if not r or not r["day"]:
        return None
    if r["n"] <= 28:
        r["prev_clicks"] = r["prev_impressions"] = None
    return r


def keyword_rows(pid, days):
    """Tracked keywords: average position now (last 7 days of data) and at the start of the chosen range."""
    last = one("SELECT max(day) d FROM gsc_day WHERE project_id=?", pid)["d"]
    kws = rows("""SELECT k.id, k.phrase, k.bing_monthly, g.clicks, g.impressions FROM keyword k
                  LEFT JOIN gsc_row g ON g.project_id=k.project_id AND g.dim='query' AND g.key=k.phrase
                  WHERE k.project_id=? ORDER BY g.impressions DESC NULLS LAST, k.phrase""", pid)
    hist = {}
    if last:
        for r in rows("""SELECT keyword_id, day, position, impressions FROM keyword_day JOIN keyword k ON k.id=keyword_id
                         WHERE k.project_id=? AND day>date(?,?) AND impressions>0 ORDER BY day""", pid, last, f"-{days + 7} day"):
            hist.setdefault(r["keyword_id"], []).append(r)
    now_edge = one("SELECT date(?,'-7 day') d", last)["d"] if last else ""
    old_edge = one("SELECT date(?,?) d", last, f"-{days} day")["d"] if last else ""

    def mean(rs):
        weight = sum(r["impressions"] for r in rs)
        return round(sum(r["position"] * r["impressions"] for r in rs) / weight, 1) if weight else None
    for k in kws:
        h = hist.get(k["id"], [])
        k["position"] = mean([r for r in h if r["day"] > now_edge])
        k["before"] = mean([r for r in h if r["day"] <= old_edge])
        k["trend"] = [{"day": r["day"], "position": round(r["position"], 1)} for r in h if r["day"] > old_edge]
    return kws


def site_card(s):
    g = links.compare(s["domain"])
    v = one("SELECT * FROM vital WHERE site_id=? AND strategy='mobile' ORDER BY day DESC LIMIT 1", s["id"])
    return s | {"audit": latest_audit(s["id"]), "vital": v,
                "links": g and {k: g[k] for k in ("score", "rank", "ref_domains", "matched", "release")}}


@app.get("/api/projects/{pid}", dependencies=auth)
def project(pid: int):
    p = get_project(pid)
    p["sites"] = get_sites(pid)
    p["connected"] = {k: bool(setting(k)) for k in ("gsc_json", "psi_key", "bing_key")}
    p["jobs"] = rows("""SELECT j.*, s.domain FROM job j LEFT JOIN site s ON s.id=j.site_id
        WHERE (j.project_id=? OR j.project_id IS NULL) AND (j.status IN ('queued','running') OR j.id IN (
          SELECT max(id) FROM job WHERE project_id=? OR project_id IS NULL GROUP BY kind, site_id)) ORDER BY j.id DESC""", pid, pid)
    return p


@app.get("/api/projects/{pid}/overview", dependencies=auth)
def overview(pid: int, days: int = 90):
    get_project(pid)
    kws = [k for k in keyword_rows(pid, 28) if k["position"]]
    moved = [k for k in kws if k["before"]]
    drop = lambda k: {x: k[x] for x in ("id", "phrase", "position", "before")}
    return {
        "totals": click_totals(pid), "sites": [site_card(s) for s in get_sites(pid)],
        "daily": rows("SELECT * FROM gsc_day WHERE project_id=? AND day>=? ORDER BY day", pid, days_ago(days + 2)),
        "buckets": [sum(lo < k["position"] <= hi for k in kws) for lo, hi in ((0, 3.5), (3.5, 10.5), (10.5, 20.5), (20.5, 1e9))],
        "tracked": one("SELECT count(*) n FROM keyword WHERE project_id=?", pid)["n"],
        "up": [drop(k) for k in sorted(moved, key=lambda k: k["position"] - k["before"])[:5] if k["position"] <= k["before"] - 0.5],
        "down": [drop(k) for k in sorted(moved, key=lambda k: k["before"] - k["position"])[:5] if k["position"] >= k["before"] + 0.5],
        "alerts": rows("SELECT * FROM alert WHERE project_id=? ORDER BY id DESC LIMIT 12", pid)}


@app.post("/api/projects/{pid}/alerts/read", dependencies=auth)
def read_alerts(pid: int):
    run("UPDATE alert SET read=1 WHERE project_id=?", pid)
    return {"ok": True}


@app.get("/api/projects/{pid}/keywords", dependencies=auth)
def keywords(pid: int, days: int = 90):
    get_project(pid)
    return {"rows": keyword_rows(pid, days)}


@app.post("/api/projects/{pid}/keywords", dependencies=auth)
def add_keywords(pid: int, phrases: list[str] = Body(embed=True)):
    if get_project(pid)["demo"]:
        raise UserError("The sample project cannot be changed.")
    clean = [w for w in dict.fromkeys(" ".join(str(x).lower().split())[:120] for x in phrases) if w]
    have = {r["phrase"] for r in rows("SELECT phrase FROM keyword WHERE project_id=?", pid)}
    new = [w for w in clean if w not in have]
    if len(have) + len(new) > MAX_KEYWORDS:
        raise UserError(f"A project can track up to {MAX_KEYWORDS:,} keywords.")
    with db.connect() as c:
        c.executemany("INSERT INTO keyword(project_id,phrase,created) VALUES(?,?,?)", [(pid, w, db.now()) for w in new])
    if new:
        for key, kind in (("gsc_json", "gsc"), ("bing_key", "bing")):
            if setting(key):
                jobs.enqueue(kind, pid)
    return {"added": len(new), "skipped": len(clean) - len(new)}


@app.post("/api/projects/{pid}/keywords/delete", dependencies=auth)
def delete_keywords(pid: int, ids: list[int] = Body(embed=True)):
    with db.connect() as c:
        c.executemany("DELETE FROM keyword WHERE id=? AND project_id=?", [(i, pid) for i in ids])
    return {"ok": True}


@app.get("/api/projects/{pid}/queries", dependencies=auth)
def queries(pid: int, dim: str = "query"):
    get_project(pid)
    tracked = {r["phrase"] for r in rows("SELECT phrase FROM keyword WHERE project_id=?", pid)}
    found = rows("SELECT * FROM gsc_row WHERE project_id=? AND dim=? ORDER BY clicks DESC, impressions DESC LIMIT 1000", pid, dim)
    return {"rows": [r | {"tracked": r["key"] in tracked} for r in found],
            # Close to page one with real demand: the quickest wins.
            "opportunities": rows("""SELECT * FROM gsc_row WHERE project_id=? AND dim='query' AND position BETWEEN 4 AND 20
                                     AND impressions>=20 ORDER BY impressions/position DESC LIMIT 50""", pid)}


@app.get("/api/projects/{pid}/ideas", dependencies=auth)
def keyword_ideas(pid: int, q: str):
    p = get_project(pid)
    if not q.strip():
        raise UserError("Type a word or phrase to start from.")
    found = demo.ideas(q) if p["demo"] else sources.ideas(q, p["country"], p["language"])
    known = {r["key"]: r for r in rows("SELECT key, impressions, position FROM gsc_row WHERE project_id=? AND dim='query'", pid)}
    tracked = {r["phrase"] for r in rows("SELECT phrase FROM keyword WHERE project_id=?", pid)}
    return {"rows": [i | {"tracked": i["phrase"] in tracked, "impressions": known.get(i["phrase"], {}).get("impressions"),
                          "position": known.get(i["phrase"], {}).get("position")} for i in found]}


@app.get("/api/projects/{pid}/topics", dependencies=auth)
def topic_gap(pid: int):
    get_project(pid)
    pages = {}
    for s in get_sites(pid):
        a = latest_audit(s["id"])
        pages[s["domain"]] = [] if not a else [(r["url"], f"{r['title']}\n{r['headings']}") for r in rows(
            "SELECT url, title, headings FROM page WHERE audit_id=? AND status BETWEEN 200 AND 299", a["id"])]
    own = get_sites(pid)[0]["domain"]
    mine = [t for _, t in pages.pop(own)]
    return {"ready": bool(mine) and any(pages.values()), "crawled": {d: len(v) for d, v in pages.items()},
            "own_pages": len(mine), "rows": topics.gap(mine, pages) if mine else []}


@app.get("/api/projects/{pid}/links", dependencies=auth)
def backlinks(pid: int, site: int | None = None):
    get_project(pid)
    sites = get_sites(pid)
    chosen = next((s for s in sites if s["id"] == site), sites[0])
    result = links.compare(chosen["domain"])
    summary = []
    for s in sites:
        g = links.compare(s["domain"])
        summary.append(s | {"links": g and {k: g[k] for k in ("score", "rank", "ref_domains", "matched", "release", "scanned")}})
    out = {"sites": summary, "chosen": chosen["id"], "result": result, "sources": [], "gap": [], "history": []}
    if result:
        out["sources"] = rows("SELECT source, rank, score FROM ref_domain WHERE release=? AND domain=? ORDER BY rank IS NULL, rank LIMIT 500",
                              result["release"], chosen["domain"])
        out["history"] = rows("""SELECT g.release, g.domain, g.ref_domains, g.score, r.scanned FROM graph_domain g JOIN graph_release r USING(release)
                                 WHERE g.domain IN (SELECT domain FROM site WHERE project_id=?) AND g.matched IS NOT NULL ORDER BY r.seq""", pid)
    # Sites that link to competitors but not to you, most shared first.
    own = links.compare(sites[0]["domain"])
    if own and len(sites) > 1:
        rivals = [s["domain"] for s in sites[1:]]
        marks = ",".join("?" * len(rivals))
        out["gap"] = rows(f"""SELECT source, min(rank) rank, max(score) score, group_concat(domain) sites, count(*) n FROM ref_domain
            WHERE release=? AND domain IN ({marks}) AND source NOT IN (SELECT source FROM ref_domain WHERE release=? AND domain=?)
              AND source NOT IN (SELECT coalesce(matched, domain) FROM graph_domain WHERE release=? AND domain IN (SELECT domain FROM site WHERE project_id=?))
            GROUP BY source ORDER BY n DESC, rank IS NULL, rank LIMIT 300""",
                          own["release"], *rivals, own["release"], sites[0]["domain"], own["release"], pid)
        out["gap_complete"] = own["listed"] == own["ref_domains"]
    return out


@app.get("/api/projects/{pid}/audit", dependencies=auth)
def audit(pid: int, site: int | None = None):
    get_project(pid)
    sites = get_sites(pid)
    chosen = next((s for s in sites if s["id"] == site), sites[0])
    a = latest_audit(chosen["id"])
    out = {"sites": sites, "chosen": chosen["id"], "audit": a, "issues": [], "pages": [],
           "history": rows("SELECT at, score, pages, errors, warnings FROM audit WHERE site_id=? ORDER BY id DESC LIMIT 60", chosen["id"])[::-1]}
    if a:
        prev = one("SELECT id FROM audit WHERE site_id=? AND id<? ORDER BY id DESC LIMIT 1", chosen["id"], a["id"])
        before = {r["code"]: r["n"] for r in rows("SELECT code, count(*) n FROM issue WHERE audit_id=? GROUP BY code", prev["id"])} if prev else None
        for r in rows("SELECT code, count(*) n FROM issue WHERE audit_id=? GROUP BY code", a["id"]):
            sev, title, fix = crawler.CHECKS[r["code"]]
            out["issues"].append({**r, "severity": sev, "title": title, "fix": fix,
                                  "before": before.get(r["code"], 0) if before is not None else None})
        rank = {"error": 0, "warning": 1, "notice": 2}
        out["issues"].sort(key=lambda i: (rank[i["severity"]], -i["n"]))
        out["pages"] = rows("SELECT url,status,title,words,ms,depth,inlinks,issues FROM page WHERE audit_id=? ORDER BY issues DESC, inlinks DESC LIMIT 500", a["id"])
    return out


@app.get("/api/audits/{aid}/issues/{code}", dependencies=auth)
def issue_urls(aid: int, code: str):
    return rows("SELECT url, detail FROM issue WHERE audit_id=? AND code=? ORDER BY url LIMIT 500", aid, code)


@app.get("/api/projects/{pid}/speed", dependencies=auth)
def speed(pid: int, strategy: str = "mobile"):
    get_project(pid)
    sites = get_sites(pid)
    return {"sites": [s | {"vital": one("SELECT * FROM vital WHERE site_id=? AND strategy=? ORDER BY day DESC LIMIT 1", s["id"], strategy),
                           "history": rows("SELECT day, performance FROM vital WHERE site_id=? AND strategy=? ORDER BY day", s["id"], strategy)}
                      for s in sites]}


@app.post("/api/projects/{pid}/run", dependencies=auth)
def run_now(pid: int, kind: str = Body(), site: int | None = Body(None)):
    if get_project(pid)["demo"]:
        raise UserError("This is sample data. Add your own site to run checks.")
    if kind == "links":
        return {"id": jobs.enqueue("links")}
    if kind in ("gsc", "bing"):
        need = {"gsc": "gsc_json", "bing": "bing_key"}[kind]
        if not setting(need):
            raise UserError("Connect this source in Settings first.")
        return {"id": jobs.enqueue(kind, pid)}
    if kind in ("audit", "vitals"):
        for s in get_sites(pid):
            if site in (None, s["id"]):
                jobs.enqueue(kind, pid, s["id"])
        return {"ok": True}
    raise UserError("Unknown check.")


# ---------- exports

def as_csv(name, header, data):
    # A leading = + - @ would run as a formula in a spreadsheet, and crawled text is not trusted.
    safe = lambda v: "'" + v if isinstance(v, str) and v[:1] in "=+-@\t\r" and v else ("" if v is None else v)
    out = io.StringIO()
    w = csv.writer(out)
    w.writerow(header)
    w.writerows([safe(v) for v in r] for r in data)
    return Response("\ufeff" + out.getvalue(), media_type="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"'})


@app.get("/api/projects/{pid}/export/{what}", dependencies=auth)
def export(pid: int, what: str, site: int | None = None):
    own = get_sites(get_project(pid)["id"])[0]["domain"]
    if what == "keywords":
        return as_csv(f"{own}-keywords", ["Keyword", "Average position", "Position 90 days ago", "Clicks (28 days)", "Impressions (28 days)", "Bing impressions (4 weeks)"],
                      [(k["phrase"], k["position"], k["before"], k["clicks"], k["impressions"], k["bing_monthly"]) for k in keyword_rows(pid, 90)])
    if what == "queries":
        return as_csv(f"{own}-queries", ["Query", "Clicks", "Impressions", "Average position"],
                      [(r["key"], r["clicks"], r["impressions"], round(r["position"], 1)) for r in queries(pid)["rows"]])
    if what == "issues":
        a = audit(pid, site)
        found = rows("SELECT * FROM issue WHERE audit_id=? ORDER BY code, url", a["audit"]["id"]) if a["audit"] else []
        name = next(s["domain"] for s in a["sites"] if s["id"] == a["chosen"])
        return as_csv(f"{name}-issues", ["Severity", "Issue", "Page", "Detail"],
                      [(crawler.CHECKS[i["code"]][0], crawler.CHECKS[i["code"]][1], i["url"], i["detail"]) for i in found])
    if what == "link-gap":
        return as_csv(f"{own}-link-gap", ["Website", "Authority", "Links to"],
                      [(g["source"], g["score"], g["sites"]) for g in backlinks(pid)["gap"]])
    raise HTTPException(404)


# ---------- settings

@app.get("/api/settings", dependencies=auth)
def get_settings():
    email = ""
    try:
        email = json.loads(setting("gsc_json") or "{}").get("client_email", "")
    except ValueError:
        pass
    return {"saved": {k: bool(setting(k)) for k in db.SECRETS}, "gsc_email": email,
            "drop_threshold": setting("drop_threshold"), "link_scan": setting("link_scan"),
            "scans": rows("SELECT * FROM graph_release WHERE release NOT LIKE 'sample-%' ORDER BY seq DESC LIMIT 5"),
            "link_job": one("SELECT * FROM job WHERE kind='links' ORDER BY id DESC LIMIT 1")}


@app.put("/api/settings", dependencies=auth)
def put_settings(data: dict = Body()):
    for k, v in data.items():
        if k not in db.SECRETS | set(db.DEFAULTS):
            continue
        v = str(v).strip()
        if k == "gsc_json" and v:
            try:
                key = json.loads(v)
                ok = key.get("type") == "service_account" and key.get("client_email") and key.get("private_key")
            except (ValueError, AttributeError):
                ok = False
            if not ok:
                raise UserError("That is not a service account key. Paste the whole JSON file Google gave you.")
        if k == "webhook_url" and v and not v.startswith(("https://", "http://")):
            raise UserError("The webhook must be a full web address.")
        if k == "drop_threshold" and not (v.isdigit() and 1 <= int(v) <= 50):
            raise UserError("The alert threshold must be between 1 and 50 positions.")
        if k == "link_scan" and v not in ("off", "monthly"):
            raise UserError("Unknown scan schedule.")
        db.set_setting(k, v)
    return get_settings()


@app.get("/api/settings/gsc-properties", dependencies=auth)
def properties():
    return sources.gsc_properties()


@app.get("/api/settings/link-scan-size", dependencies=auth)
def scan_size():
    release, s = links.newest()
    return {"release": release, "bytes": 2 * s["vertices"] + s["edges"] + s["ranks"]}  # the names pass reads vertices again


app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/{path:path}")
def index(path: str):
    if path.startswith("api/"):
        raise HTTPException(404)
    return FileResponse(STATIC / "index.html")
