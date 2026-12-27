"""SQLite storage: schema, connections, settings and small shared helpers."""
import json
import os
import re
import sqlite3
import threading
from contextlib import contextmanager
from datetime import date, datetime, timedelta
from pathlib import Path

DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))

SCHEMA = """
CREATE TABLE IF NOT EXISTS setting(key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS project(
  id INTEGER PRIMARY KEY, name TEXT NOT NULL, country TEXT NOT NULL DEFAULT 'US',
  language TEXT NOT NULL DEFAULT 'en', audit_every TEXT NOT NULL DEFAULT 'weekly',
  crawl_limit INTEGER NOT NULL DEFAULT 200, gsc_property TEXT NOT NULL DEFAULT '',
  demo INTEGER NOT NULL DEFAULT 0, created TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS site(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project ON DELETE CASCADE,
  domain TEXT NOT NULL, own INTEGER NOT NULL DEFAULT 0, slot INTEGER NOT NULL,
  UNIQUE(project_id, domain));
CREATE TABLE IF NOT EXISTS keyword(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project ON DELETE CASCADE,
  phrase TEXT NOT NULL, bing_monthly INTEGER, created TEXT NOT NULL, UNIQUE(project_id, phrase));
CREATE TABLE IF NOT EXISTS keyword_day(
  keyword_id INTEGER NOT NULL REFERENCES keyword ON DELETE CASCADE, day TEXT NOT NULL,
  clicks REAL NOT NULL, impressions REAL NOT NULL, position REAL NOT NULL,
  PRIMARY KEY(keyword_id, day)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS gsc_day(
  project_id INTEGER NOT NULL REFERENCES project ON DELETE CASCADE, day TEXT NOT NULL,
  clicks REAL NOT NULL, impressions REAL NOT NULL, position REAL NOT NULL, PRIMARY KEY(project_id, day));
-- Last 28 days against the 28 before. dim is 'query' or 'page'.
CREATE TABLE IF NOT EXISTS gsc_row(
  project_id INTEGER NOT NULL REFERENCES project ON DELETE CASCADE, dim TEXT NOT NULL, key TEXT NOT NULL,
  clicks REAL NOT NULL, impressions REAL NOT NULL, position REAL NOT NULL,
  prev_clicks REAL, prev_position REAL, PRIMARY KEY(project_id, dim, key));
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES site ON DELETE CASCADE,
  at TEXT NOT NULL, pages INTEGER NOT NULL, score INTEGER NOT NULL, errors INTEGER NOT NULL,
  warnings INTEGER NOT NULL, notices INTEGER NOT NULL, stats TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS audit_site ON audit(site_id, id);
CREATE TABLE IF NOT EXISTS page(
  audit_id INTEGER NOT NULL REFERENCES audit ON DELETE CASCADE, url TEXT NOT NULL, status INTEGER NOT NULL,
  title TEXT NOT NULL, headings TEXT NOT NULL, words INTEGER NOT NULL, ms INTEGER NOT NULL,
  depth INTEGER NOT NULL, inlinks INTEGER NOT NULL, issues INTEGER NOT NULL, PRIMARY KEY(audit_id, url));
CREATE TABLE IF NOT EXISTS issue(
  audit_id INTEGER NOT NULL REFERENCES audit ON DELETE CASCADE, code TEXT NOT NULL,
  url TEXT NOT NULL, detail TEXT NOT NULL DEFAULT '');
CREATE INDEX IF NOT EXISTS issue_audit ON issue(audit_id, code);
CREATE TABLE IF NOT EXISTS vital(
  site_id INTEGER NOT NULL REFERENCES site ON DELETE CASCADE, day TEXT NOT NULL, strategy TEXT NOT NULL,
  performance INTEGER, seo INTEGER, accessibility INTEGER, best_practices INTEGER,
  lcp REAL, inp REAL, cls REAL, source TEXT NOT NULL, PRIMARY KEY(site_id, day, strategy));
-- Common Crawl web graph results, keyed by domain so projects share them.
CREATE TABLE IF NOT EXISTS graph_domain(
  release TEXT NOT NULL, domain TEXT NOT NULL, matched TEXT, rank INTEGER, score INTEGER,
  ref_domains INTEGER NOT NULL, listed INTEGER NOT NULL, PRIMARY KEY(release, domain));
CREATE TABLE IF NOT EXISTS ref_domain(
  release TEXT NOT NULL, domain TEXT NOT NULL, source TEXT NOT NULL, rank INTEGER, score INTEGER,
  PRIMARY KEY(release, domain, source)) WITHOUT ROWID;
CREATE TABLE IF NOT EXISTS graph_release(release TEXT PRIMARY KEY, seq INTEGER NOT NULL, scanned TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS alert(
  id INTEGER PRIMARY KEY, project_id INTEGER NOT NULL REFERENCES project ON DELETE CASCADE,
  at TEXT NOT NULL, tone TEXT NOT NULL, message TEXT NOT NULL, read INTEGER NOT NULL DEFAULT 0);
-- project_id is NULL only for the link scan, which covers every project at once.
CREATE TABLE IF NOT EXISTS job(
  id INTEGER PRIMARY KEY, project_id INTEGER REFERENCES project ON DELETE CASCADE,
  site_id INTEGER REFERENCES site ON DELETE CASCADE, kind TEXT NOT NULL, status TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '', created TEXT NOT NULL, finished TEXT);
CREATE TABLE IF NOT EXISTS cache(key TEXT PRIMARY KEY, at TEXT NOT NULL, value TEXT NOT NULL);
"""

SECRETS = {"psi_key", "gsc_json", "bing_key", "webhook_url"}
DEFAULTS = {"drop_threshold": "5", "link_scan": "off"}
_lock = threading.RLock()


class UserError(Exception):
    """A problem whose message is meant to be read by the person using the dashboard."""


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def today() -> str:
    return date.today().isoformat()


def days_ago(n: int) -> str:
    return (date.today() - timedelta(days=n)).isoformat()


@contextmanager
def connect():
    """One transaction. Commits on success, rolls back on any exception."""
    con = sqlite3.connect(DATA_DIR / "seo.db", timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    try:
        with con:
            yield con
    finally:
        con.close()


def rows(sql, *args) -> list[dict]:
    with connect() as c:
        return [dict(r) for r in c.execute(sql, args)]


def one(sql, *args) -> dict | None:
    found = rows(sql, *args)
    return found[0] if found else None


def run(sql, *args) -> int:
    with connect() as c:
        return c.execute(sql, args).lastrowid


def init():
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with connect() as c:
        c.execute("PRAGMA journal_mode=WAL")
        c.executescript(SCHEMA)
    os.chmod(DATA_DIR / "seo.db", 0o600)  # holds API keys


def setting(key: str) -> str:
    row = one("SELECT value FROM setting WHERE key=?", key)
    return row["value"] if row else DEFAULTS.get(key, "")


def set_setting(key: str, value: str):
    run("INSERT INTO setting VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", key, value)


def cached(key: str, max_days: int):
    row = one("SELECT at, value FROM cache WHERE key=? AND at>=?", key, days_ago(max_days))
    return (json.loads(row["value"]), row["at"]) if row else None


def put_cache(key: str, value):
    run("INSERT OR REPLACE INTO cache VALUES(?,?,?)", key, now(), json.dumps(value))


def backup():
    """Consistent nightly copy, keeping the newest seven."""
    folder = DATA_DIR / "backups"
    folder.mkdir(exist_ok=True)
    target = folder / f"seo-{today()}.db"
    if target.exists():
        return
    con = sqlite3.connect(DATA_DIR / "seo.db")
    try:
        con.execute("VACUUM INTO ?", (str(target),))
    finally:
        con.close()
    os.chmod(target, 0o600)
    for old in sorted(folder.glob("seo-*.db"))[:-7]:
        old.unlink()


_LABEL = re.compile(r"^(?!-)[a-z0-9-]{1,63}(?<!-)$")


def clean_domain(text: str) -> str:
    """'https://www.Example.com/x' -> 'example.com'. Raises UserError if it is not a domain."""
    host = re.sub(r"^[a-z]+://", "", text.strip().lower()).split("/")[0].split("?")[0].split("@")[-1].split(":")[0]
    host = host.strip(".").removeprefix("www.")
    try:
        host = host.encode("idna").decode()
    except UnicodeError:
        host = ""
    labels = host.split(".")
    if len(labels) < 2 or labels[-1].isdigit() or not all(_LABEL.match(x) for x in labels):
        raise UserError(f"“{text.strip()[:80]}” is not a valid domain. Use something like example.com.")
    return host


def belongs(host: str, domain: str) -> bool:
    host = host.lower().removeprefix("www.")
    return host == domain or host.endswith("." + domain)
