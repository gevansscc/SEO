"""Background work: a small job queue in SQLite, the schedule, and alerts."""
import json
import logging
import threading
import time
from datetime import datetime, timedelta

import httpx

from . import crawler, links, sources
from .db import UserError, backup, connect, now, one, rows, run, set_setting, setting

log = logging.getLogger("jobs")
EVERY = {"daily": 1, "weekly": 7, "monthly": 30}
KEEP_AUDITS = 12
wake = threading.Event()
_claim = threading.Lock()


def enqueue(kind, project_id=None, site_id=None):
    """Add a job unless the same one is already waiting or running."""
    with _claim, connect() as c:
        same = c.execute("""SELECT id FROM job WHERE kind=? AND project_id IS ? AND site_id IS ?
                            AND status IN ('queued','running')""", (kind, project_id, site_id)).fetchone()
        if same:
            return same["id"]
        new = c.execute("INSERT INTO job(project_id,site_id,kind,status,created) VALUES(?,?,?,'queued',?)",
                        (project_id, site_id, kind, now())).lastrowid
    wake.set()
    return new


def claim(kinds):
    marks = ",".join("?" * len(kinds))
    with _claim, connect() as c:
        job = c.execute(f"SELECT * FROM job WHERE status='queued' AND kind IN ({marks}) ORDER BY id LIMIT 1", kinds).fetchone()
        if job:
            c.execute("UPDATE job SET status='running' WHERE id=?", (job["id"],))
        return dict(job) if job else None


def alert(project_id, tone, message):
    run("INSERT INTO alert(project_id,at,tone,message) VALUES(?,?,?,?)", project_id, now(), tone, message)
    hook = setting("webhook_url")
    if hook:
        name = one("SELECT name FROM project WHERE id=?", project_id)["name"]
        text = f"{name}: {message}"
        try:  # Slack reads "text", Discord reads "content"
            httpx.post(hook, json={"text": text, "content": text}, timeout=15).raise_for_status()
        except (httpx.HTTPError, httpx.InvalidURL) as e:
            log.warning("Alert webhook failed: %s", type(e).__name__)


# ---------- handlers: each returns a short note

def do_audit(job, progress):
    site = one("SELECT s.*, p.crawl_limit FROM site s JOIN project p ON p.id=s.project_id WHERE s.id=?", job["site_id"])
    limit = site["crawl_limit"] if site["own"] else min(site["crawl_limit"], 50)
    pages, issues, score, stats = crawler.audit(site["domain"], limit, lambda done, of: progress(f"{done} pages crawled (limit {of})"))
    before = one("SELECT * FROM audit WHERE site_id=? ORDER BY id DESC LIMIT 1", site["id"])
    tally = {"error": 0, "warning": 0, "notice": 0}
    per_page = {}
    for code, url, _ in issues:
        tally[crawler.CHECKS[code][0]] += 1
        per_page[url] = per_page.get(url, 0) + 1
    inlinks = {}
    for p in pages.values():
        for u in p.links:
            inlinks[u] = inlinks.get(u, 0) + (u != p.url)
    with connect() as c:
        aid = c.execute("INSERT INTO audit(site_id,at,pages,score,errors,warnings,notices,stats) VALUES(?,?,?,?,?,?,?,?)",
                        (site["id"], now(), len(pages), score, tally["error"], tally["warning"], tally["notice"], json.dumps(stats))).lastrowid
        c.executemany("INSERT INTO page VALUES(?,?,?,?,?,?,?,?,?,?)", [
            (aid, p.url, p.status, p.title, "\n".join(p.headings), p.words, p.ms, p.depth, inlinks.get(p.url, 0), per_page.get(p.url, 0))
            for p in pages.values()])
        c.executemany("INSERT INTO issue VALUES(?,?,?,?)", [(aid, *i) for i in issues])
        # Scores stay for the trend. Page-level detail goes after a dozen audits.
        old = "(SELECT id FROM audit WHERE site_id=? ORDER BY id DESC LIMIT -1 OFFSET ?)"
        c.execute(f"DELETE FROM page WHERE audit_id IN {old}", (site["id"], KEEP_AUDITS))
        c.execute(f"DELETE FROM issue WHERE audit_id IN {old}", (site["id"], KEEP_AUDITS))
    if site["own"] and before:
        if score <= before["score"] - 5:
            alert(site["project_id"], "bad", f"Site health fell from {before['score']} to {score}.")
        elif score >= before["score"] + 5:
            alert(site["project_id"], "good", f"Site health rose from {before['score']} to {score}.")
        known = {r["code"] for r in rows("SELECT DISTINCT code FROM issue WHERE audit_id=?", before["id"])}
        fresh = [crawler.CHECKS[c][1].lower() for c in dict.fromkeys(i[0] for i in issues)
                 if c not in known and crawler.CHECKS[c][0] == "error"]
        if fresh:
            alert(site["project_id"], "bad", "New errors in the site audit: " + ", ".join(fresh) + ".")
    return f"{len(pages)} pages, health {score}"


def keyword_moves(project_id):
    """Average position over the newest 7 days of data against the 7 days before."""
    return rows("""
      WITH last AS (SELECT max(day) AS d FROM gsc_day WHERE project_id=?1)
      SELECT k.id, k.phrase,
        sum(CASE WHEN x.day > date(last.d,'-7 day') THEN x.position*x.impressions END) /
          sum(CASE WHEN x.day > date(last.d,'-7 day') THEN x.impressions END) AS now,
        sum(CASE WHEN x.day <= date(last.d,'-7 day') THEN x.position*x.impressions END) /
          sum(CASE WHEN x.day <= date(last.d,'-7 day') THEN x.impressions END) AS before
      FROM keyword k JOIN last JOIN keyword_day x ON x.keyword_id=k.id
      WHERE k.project_id=?1 AND x.day > date(last.d,'-14 day') AND x.impressions > 0 GROUP BY k.id""", project_id)


def do_gsc(job, progress):
    project = one("SELECT * FROM project WHERE id=?", job["project_id"])
    note = sources.sync_gsc(project, progress)
    limit = float(setting("drop_threshold") or 5)
    moves = [m for m in keyword_moves(project["id"]) if m["now"] and m["before"]]
    show = lambda ms: ", ".join(f"{m['phrase']} ({m['before']:.0f} → {m['now']:.0f})" for m in ms[:5]) + (
        f" and {len(ms) - 5} more" if len(ms) > 5 else "")
    # The comparison window moves daily, so only speak up once a week per direction.
    recent = lambda tone: one("SELECT 1 FROM alert WHERE project_id=? AND tone=? AND message LIKE 'Rankings%' AND at>?",
                              project["id"], tone, (datetime.now() - timedelta(days=7)).isoformat())
    down = sorted((m for m in moves if m["now"] - m["before"] >= limit), key=lambda m: m["before"])
    up = sorted((m for m in moves if m["before"] - m["now"] >= limit), key=lambda m: m["now"])
    if down and not recent("bad"):
        alert(project["id"], "bad", f"Rankings fell this week: {show(down)}.")
    if up and not recent("good"):
        alert(project["id"], "good", f"Rankings rose this week: {show(up)}.")
    return note


def do_bing(job, progress):
    return sources.sync_bing(one("SELECT * FROM project WHERE id=?", job["project_id"]), progress)


def do_vitals(job, progress):
    progress("Google is testing the homepage")
    return sources.pagespeed(one("SELECT * FROM site WHERE id=?", job["site_id"]))


def tracked_domains():
    return [r["domain"] for r in rows("SELECT DISTINCT domain FROM site JOIN project p ON p.id=project_id WHERE p.demo=0")]


def do_links(job, progress):
    domains = tracked_domains()
    if not domains:
        raise UserError("Add a site first.")
    progress("Finding the newest release")
    release = links.newest()[0]
    known = links.recent()
    if release in known[1:]:
        release = known[0]
    matched, _ = links.scan(domains, release, progress)
    for s in rows("SELECT s.domain, s.project_id FROM site s JOIN project p ON p.id=s.project_id WHERE s.own=1 AND p.demo=0"):
        result = links.compare(s["domain"])
        if known and known[0] != release and result and result["gained"] is not None and (result["gained"] or result["lost"]):
            alert(s["project_id"], "good" if len(result["gained"]) >= len(result["lost"]) else "bad",
                  f"Backlinks: {len(result['gained'])} new and {len(result['lost'])} lost linking sites in the latest scan.")
    return f"{release}: {matched} of {len(domains)} sites found"


HANDLERS = {"audit": do_audit, "gsc": do_gsc, "bing": do_bing, "vitals": do_vitals, "links": do_links}


def execute(job):
    progress = lambda text: run("UPDATE job SET note=? WHERE id=?", text, job["id"])
    try:
        status, note = "done", HANDLERS[job["kind"]](job, progress)
    except UserError as e:
        status, note = "failed", str(e)
    except Exception:
        log.exception("Job %s failed", job)
        status, note = "failed", "Something unexpected went wrong. The details are in the container log."
    run("UPDATE job SET status=?, note=?, finished=? WHERE id=?", status, note, now(), job["id"])


def worker(kinds):
    while True:
        try:
            job = claim(kinds)
            if job:
                execute(job)
                continue
        except Exception:
            log.exception("Worker problem")
        wake.wait(5)
        wake.clear()


# ---------- schedule

def due(kind, project_id, site_id, days):
    """True when the last attempt is old enough. Failures wait a full day before another try."""
    last = one("""SELECT status, created FROM job WHERE kind=? AND project_id IS ? AND site_id IS ?
                  ORDER BY id DESC LIMIT 1""", kind, project_id, site_id)
    if not last:
        return True
    if last["status"] in ("queued", "running"):
        return False
    gap = days if last["status"] == "done" else 1
    return datetime.fromisoformat(last["created"]) <= datetime.now() - timedelta(days=gap) + timedelta(hours=2)


def schedule():
    for p in rows("SELECT * FROM project WHERE demo=0"):
        if setting("gsc_json") and due("gsc", p["id"], None, 1):
            enqueue("gsc", p["id"])
        if setting("bing_key") and due("bing", p["id"], None, 7):
            enqueue("bing", p["id"])
        if p["audit_every"] in EVERY:
            for s in rows("SELECT * FROM site WHERE project_id=?", p["id"]):
                for kind, on in (("audit", True), ("vitals", bool(setting("psi_key")))):
                    if on and due(kind, p["id"], s["id"], EVERY[p["audit_every"]]):
                        enqueue(kind, p["id"], s["id"])
    if setting("link_scan") == "monthly" and tracked_domains() and due("links", None, None, 30):
        enqueue("links")


def clock(hour):
    """Once a day, at or after the chosen hour. Catches up if the machine was off."""
    while True:
        try:
            moment = datetime.now()
            if moment.hour >= hour and setting("last_schedule") != moment.date().isoformat():
                set_setting("last_schedule", moment.date().isoformat())
                schedule()
                backup()
                run("DELETE FROM job WHERE finished < ?", (moment - timedelta(days=90)).isoformat())
        except Exception:
            log.exception("Scheduler problem")
        time.sleep(60)


def start(hour):
    run("UPDATE job SET status='failed', note='Stopped by a restart', finished=? WHERE status='running'", now())
    # The link scan can take hours, so it has a worker to itself.
    for kinds in (["audit"], ["gsc", "bing", "vitals", "audit"], ["links"]):
        threading.Thread(target=worker, args=(kinds,), daemon=True).start()
    threading.Thread(target=clock, args=(hour,), daemon=True).start()
