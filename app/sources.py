"""Free Google and Bing data: Search Console, PageSpeed, autocomplete and Bing Webmaster Tools."""
import json
import re
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone
from urllib.parse import quote

import httpx

from .db import UserError, cached, connect, put_cache, rows, run, setting, today

GSC = "https://searchconsole.googleapis.com/webmasters/v3/sites"


def fail(name, r):
    try:
        message = r.json()["error"]["message"]
    except (ValueError, KeyError, TypeError):
        message = r.text[:200]
    return UserError(f"{name} said: {message} (HTTP {r.status_code})")


# ---------- Search Console

def gsc_session():
    from google.auth.exceptions import GoogleAuthError
    from google.auth.transport.requests import AuthorizedSession
    from google.oauth2 import service_account
    raw = setting("gsc_json")
    if not raw:
        raise UserError("Connect Google Search Console in Settings first.")
    try:
        creds = service_account.Credentials.from_service_account_info(
            json.loads(raw), scopes=["https://www.googleapis.com/auth/webmasters.readonly"])
    except (ValueError, GoogleAuthError) as e:
        raise UserError("The saved Search Console key is not a valid service account file.") from e
    return AuthorizedSession(creds)


def gsc_call(session, method, url, **kw):
    import requests
    from google.auth.exceptions import GoogleAuthError
    try:
        r = session.request(method, url, timeout=60, **kw)
    except (GoogleAuthError, requests.RequestException) as e:
        raise UserError(f"Could not reach Search Console: {e}") from e
    if r.status_code != 200:
        raise fail("Search Console", r)
    return r.json()


def gsc_properties():
    return sorted(s["siteUrl"] for s in gsc_call(gsc_session(), "GET", GSC).get("siteEntry", [])
                  if s.get("permissionLevel") != "siteUnverifiedUser")


def phrase_history(session, prop, phrases, start, end):
    """Daily clicks, impressions and average position for each phrase."""
    url = f"{GSC}/{quote(prop, safe='')}/searchAnalytics/query"

    def fetch(phrase):
        body = {"startDate": start, "endDate": end, "dimensions": ["date"], "rowLimit": 1000,
                "dimensionFilterGroups": [{"filters": [
                    {"dimension": "query", "operator": "equals", "expression": phrase}]}]}
        return phrase, gsc_call(session, "POST", url, json=body).get("rows", [])
    with ThreadPoolExecutor(4) as pool:
        return dict(pool.map(fetch, phrases))


def sync_gsc(project, progress=lambda text: None):
    session = gsc_session()
    own = rows("SELECT domain FROM site WHERE project_id=? AND own=1", project["id"])[0]["domain"]
    prop = project["gsc_property"] or f"sc-domain:{own}"
    url = f"{GSC}/{quote(prop, safe='')}/searchAnalytics/query"
    end = date.today() - timedelta(days=2)  # Google finalises data about two days late
    span = lambda first, last: {"startDate": (end - timedelta(days=first)).isoformat(),
                                "endDate": (end - timedelta(days=last)).isoformat()}

    progress("Reading daily totals")
    daily = gsc_call(session, "POST", url, json={**span(480, 0), "dimensions": ["date"], "rowLimit": 1000})
    tables = {}
    for dim in ("query", "page"):
        progress(f"Reading top {'queries' if dim == 'query' else 'pages'}")
        parts = [gsc_call(session, "POST", url, json={**span(*s), "dimensions": [dim], "rowLimit": 5000}).get("rows", [])
                 for s in ((27, 0), (55, 28))]
        tables[dim] = (parts[0], {r["keys"][0]: r for r in parts[1]})
    with connect() as c:
        c.executemany("INSERT OR REPLACE INTO gsc_day VALUES(?,?,?,?,?)",
                      [(project["id"], r["keys"][0], r["clicks"], r["impressions"], r["position"]) for r in daily.get("rows", [])])
        c.execute("DELETE FROM gsc_row WHERE project_id=?", (project["id"],))
        for dim, (current, previous) in tables.items():
            c.executemany("INSERT INTO gsc_row VALUES(?,?,?,?,?,?,?,?)", [
                (project["id"], dim, r["keys"][0], r["clicks"], r["impressions"], r["position"],
                 (previous.get(r["keys"][0]) or {}).get("clicks"), (previous.get(r["keys"][0]) or {}).get("position"))
                for r in current])

    keywords = rows("""SELECT k.id, k.phrase, max(d.day) AS last FROM keyword k LEFT JOIN keyword_day d ON d.keyword_id=k.id
                       WHERE k.project_id=? GROUP BY k.id""", project["id"])
    for fresh in (True, False):  # new keywords get their full history, the rest only recent days
        group = [k for k in keywords if (k["last"] is None) == fresh]
        for i in range(0, len(group), 40):
            chunk = group[i:i + 40]
            progress(f"Reading keyword history: {i} of {len(group)}")
            found = phrase_history(session, prop, [k["phrase"] for k in chunk],
                                   span(480 if fresh else 21, 0)["startDate"], end.isoformat())
            with connect() as c:
                for k in chunk:
                    c.executemany("INSERT OR REPLACE INTO keyword_day VALUES(?,?,?,?,?)", [
                        (k["id"], r["keys"][0], r["clicks"], r["impressions"], r["position"]) for r in found[k["phrase"]]])
    return f"{len(tables['query'][0])} queries, {len(tables['page'][0])} pages, {len(keywords)} tracked keywords"


# ---------- PageSpeed

def pagespeed(site):
    done = []
    for strategy in ("mobile", "desktop"):
        params = [("url", f"https://{site['domain']}/"), ("strategy", strategy)] + [
            ("category", c) for c in ("performance", "seo", "accessibility", "best-practices")]
        if setting("psi_key"):
            params.append(("key", setting("psi_key")))
        try:
            r = httpx.get("https://www.googleapis.com/pagespeedonline/v5/runPagespeed", params=params, timeout=120)
        except httpx.HTTPError as e:
            raise UserError(f"PageSpeed did not answer: {type(e).__name__}") from e
        if r.status_code == 429 and not setting("psi_key"):
            raise UserError("Google's shared PageSpeed quota is used up. Add your own free key in Settings.")
        if r.status_code != 200:
            raise fail("PageSpeed", r)
        v = read_vitals(r.json())
        run("INSERT OR REPLACE INTO vital VALUES(?,?,?,?,?,?,?,?,?,?,?)", site["id"], today(), strategy, v["performance"],
            v["seo"], v["accessibility"], v["best-practices"], v["lcp"], v["inp"], v["cls"], v["source"])
        done.append(f"{strategy} {v['performance']}")
    return ", ".join(done)


def read_vitals(data):
    """Prefer real-visitor data. Fall back to the lab run, which cannot measure INP."""
    house = data.get("lighthouseResult", {})
    out = {}
    for c in ("performance", "seo", "accessibility", "best-practices"):
        score = house.get("categories", {}).get(c, {}).get("score")
        out[c] = None if score is None else round(score * 100)
    field = data.get("loadingExperience", {}).get("metrics") or {}
    pick = lambda name: (field.get(name) or {}).get("percentile")
    if pick("LARGEST_CONTENTFUL_PAINT_MS") is not None:
        shift = pick("CUMULATIVE_LAYOUT_SHIFT_SCORE")
        return out | {"lcp": pick("LARGEST_CONTENTFUL_PAINT_MS") / 1000, "inp": pick("INTERACTION_TO_NEXT_PAINT"),
                      "cls": None if shift is None else shift / 100, "source": "visitors"}
    lab = lambda name: house.get("audits", {}).get(name, {}).get("numericValue")
    lcp = lab("largest-contentful-paint")
    return out | {"lcp": None if lcp is None else lcp / 1000, "inp": None, "cls": lab("cumulative-layout-shift"), "source": "lab"}


# ---------- Autocomplete

def suggest(phrase, country, language):
    try:
        r = httpx.get("https://suggestqueries.google.com/complete/search", timeout=15, params={
            "client": "firefox", "q": phrase, "hl": language, "gl": country.lower(), "ie": "utf-8", "oe": "utf-8"})
        r.raise_for_status()
        return [s for s in r.json()[1] if isinstance(s, str)]
    except (httpx.HTTPError, ValueError, IndexError, KeyError) as e:
        raise UserError(f"Google autocomplete did not answer: {e}") from e


def ideas(phrase, country, language):
    """Autocomplete for the phrase, its questions, comparisons and every letter. Cached for 30 days."""
    phrase = " ".join(phrase.lower().split())[:80]
    key = f"ideas|{country}|{language}|{phrase}"
    hit = cached(key, 30)
    if hit:
        return hit[0]
    seeds = {"Direct": [phrase], "Questions": [], "Comparisons": [f"{phrase} vs", f"best {phrase}", f"{phrase} or"],
             "Prepositions": [f"{phrase} {w}" for w in ("for", "with", "near", "without")],
             "A to Z": [f"{phrase} {c}" for c in "abcdefghijklmnopqrstuvwxyz"]}
    if language == "en":
        seeds["Questions"] = [f"{w} {phrase}" for w in ("how", "what", "why", "when", "where", "which", "can", "is")]
    flat = [(group, s) for group, items in seeds.items() for s in items]
    first = suggest(phrase, country, language)  # fail early, before sending the rest
    with ThreadPoolExecutor(4) as pool:
        lists = list(pool.map(lambda gs: suggest(gs[1], country, language), flat[1:]))
    out, seen = [], {phrase}
    for (group, _), found in zip(flat, [first] + lists):
        for s in found:
            s = " ".join(s.lower().split())
            if s not in seen:
                seen.add(s)
                out.append({"phrase": s, "group": group})
    put_cache(key, out)
    return out


# ---------- Bing Webmaster Tools

def bing_monthly(phrase, country, language):
    """Bing impressions over the latest four weeks it reports, or None if it has no data."""
    try:
        r = httpx.get("https://ssl.bing.com/webmaster/api.svc/json/GetKeywordStats", timeout=30, params={
            "apikey": setting("bing_key"), "q": phrase, "country": country.lower(), "language": f"{language}-{country}"})
    except httpx.HTTPError as e:  # the message would include the key from the URL
        raise UserError(f"Bing did not answer: {type(e).__name__}") from None
    if r.status_code != 200:
        raise UserError(f"Bing refused the request (HTTP {r.status_code}). Check the API key in Settings.")
    try:
        data = r.json()
    except ValueError:
        raise UserError("Bing sent a reply that could not be read.") from None
    return read_bing(data.get("d") if isinstance(data, dict) else data)


def read_bing(stats):
    weeks = []
    for s in stats or []:
        raw = str(s.get("Date", ""))
        stamp = re.search(r"/Date\((-?\d+)", raw)
        try:
            day = datetime.fromtimestamp(int(stamp[1]) / 1000, timezone.utc).date() if stamp else date.fromisoformat(raw[:10])
            weeks.append((day, int(s.get("Impressions") or 0)))
        except (ValueError, OverflowError, OSError):
            continue
    if not weeks:
        return None
    newest = max(d for d, _ in weeks)
    return sum(n for d, n in weeks if (newest - d).days < 28)


def sync_bing(project, progress=lambda text: None):
    keywords = rows("SELECT id, phrase FROM keyword WHERE project_id=?", project["id"])
    for i, k in enumerate(keywords):
        progress(f"Bing volume: {i} of {len(keywords)}")
        run("UPDATE keyword SET bing_monthly=? WHERE id=?", bing_monthly(k["phrase"], project["country"], project["language"]), k["id"])
    return f"{len(keywords)} keywords"

