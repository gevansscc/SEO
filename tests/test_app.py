import json
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import crawler, db, jobs, main, sources, topics
from app.db import UserError, one, rows, run


@pytest.fixture
def client(data):
    main.failures.clear()
    with TestClient(main.app) as c:
        yield c


@pytest.fixture
def user(client):
    assert client.post("/api/login", json={"password": "test-password"}).status_code == 200
    return client


def test_everything_needs_sign_in(client):
    for route in main.app.routes:
        path = getattr(route, "path", "")
        if path.startswith("/api") and path not in ("/api/login", "/api/logout"):
            url = path.replace("{pid}", "1").replace("{sid}", "1").replace("{aid}", "1").replace("{code}", "x").replace("{what}", "keywords")
            for method in route.methods:
                assert client.request(method, url, json={}).status_code == 401, (method, path)
    client.cookies.set("session", "9999999999.forged")
    assert client.get("/api/projects").status_code == 401


def test_login_slows_guessing(client):
    codes = [client.post("/api/login", json={"password": "no"}).status_code for _ in range(9)]
    assert codes == [401] * 8 + [429]


def test_project_lifecycle(user):
    r = user.post("/api/projects", json={"domain": "https://www.Mine.com/x", "competitors": ["rival.com", "RIVAL.com", ""], "country": "GB"})
    pid = r.json()["id"]
    p = user.get(f"/api/projects/{pid}").json()
    assert [s["domain"] for s in p["sites"]] == ["mine.com", "rival.com"] and p["country"] == "GB"
    assert {(j["kind"], j["status"]) for j in p["jobs"]} == {("audit", "queued")} and len(p["jobs"]) == 2
    assert user.post(f"/api/projects/{pid}/competitors", json={"domain": "not a domain"}).status_code == 400
    for i in range(4):
        assert user.post(f"/api/projects/{pid}/competitors", json={"domain": f"r{i}.com"}).status_code == 200
    assert user.post(f"/api/projects/{pid}/competitors", json={"domain": "r9.com"}).status_code == 400
    own = p["sites"][0]["id"]
    user.delete(f"/api/projects/{pid}/competitors/{own}")  # your own site must survive
    assert user.get(f"/api/projects/{pid}").json()["sites"][0]["domain"] == "mine.com"
    assert user.patch(f"/api/projects/{pid}", json={"crawl_limit": 1}).status_code == 400
    assert user.post(f"/api/projects/{pid}/keywords", json={"phrases": ["Blue  Shoes", "blue shoes", ""]}).json() == {"added": 1, "skipped": 0}
    for page in ("overview", "keywords", "queries", "topics", "links", "audit", "speed"):
        assert user.get(f"/api/projects/{pid}/{page}").status_code == 200, page
    user.delete(f"/api/projects/{pid}")
    assert not rows("SELECT * FROM job") and not rows("SELECT * FROM keyword")


def test_failed_create_leaves_nothing(user):
    assert user.post("/api/projects", json={"domain": "ok.com", "competitors": ["bad"]}).status_code == 400
    assert user.get("/api/projects").json() == []


def test_sample_project_fills_every_page(user):
    pid = user.post("/api/demo").json()["id"]
    assert user.post("/api/demo").json()["id"] == pid
    assert user.get(f"/api/projects/{pid}/keywords").json()["rows"][0]["position"]
    assert user.get(f"/api/projects/{pid}/topics").json()["rows"]
    b = user.get(f"/api/projects/{pid}/links").json()
    assert b["gap"] and b["result"]["gained"] is not None
    assert user.post(f"/api/projects/{pid}/run", json={"kind": "audit"}).status_code == 400
    jobs.schedule()
    assert not rows("SELECT * FROM job")


def test_secrets_never_come_back(user):
    user.put("/api/settings", json={"psi_key": "very-secret"})
    r = user.get("/api/settings")
    assert r.json()["saved"]["psi_key"] is True and "very-secret" not in r.text
    assert user.put("/api/settings", json={"gsc_json": "{}"}).status_code == 400


def test_csv_blocks_formulas():
    assert b"'=cmd()" in main.as_csv("x", ["a"], [("=cmd()",)]).body


def test_audit_job_saves_and_alerts(user, monkeypatch):
    pid = user.post("/api/projects", json={"domain": "mine.com"}).json()["id"]
    page = crawler.Page("https://mine.com/", 0, status=200, html=True, title="T")
    stats = crawler.summarize({page.url: page}, True, False)
    results = iter([({page.url: page}, [("thin", page.url, "")], 90, stats), ({page.url: page}, [("title_missing", page.url, "")], 70, stats)])
    monkeypatch.setattr(crawler, "audit", lambda *a: next(results))
    for _ in range(2):
        jobs.enqueue("audit", pid, 1)
        jobs.execute(jobs.claim(["audit"]))
    assert [r["status"] for r in rows("SELECT status FROM job")] == ["done", "done"]
    text = " ".join(r["message"] for r in rows("SELECT message FROM alert"))
    assert "fell from 90 to 70" in text and "missing title tag" in text


def test_unexpected_failure_is_contained(user, monkeypatch):
    user.post("/api/projects", json={"domain": "mine.com"})
    monkeypatch.setattr(crawler, "audit", lambda *a: 1 / 0)
    jobs.execute(jobs.claim(["audit"]))
    assert one("SELECT status FROM job")["status"] == "failed"


class FakeSession:
    """Answers like Search Console: 'falling' drops from 4 to 14 in the newest week."""
    def __init__(self):
        self.calls = []

    def request(self, method, url, timeout, json):
        assert url.endswith("/sites/sc-domain%3Amine.com/searchAnalytics/query")
        self.calls.append(json)
        end, start = date.fromisoformat(json["endDate"]), date.fromisoformat(json["startDate"])
        if json["dimensions"] == ["date"]:
            days = [end - timedelta(days=i) for i in range(min(60, (end - start).days + 1))]
            data = [{"keys": [d.isoformat()], "clicks": 2, "impressions": 10, "position": 14.0 if (end - d).days < 7 else 4.0} for d in days]
        else:
            data = [{"keys": ["falling"], "clicks": 5, "impressions": 100, "position": 9.0}]
        return type("R", (), {"status_code": 200, "json": lambda s: {"rows": data}})()


def test_search_console_history_and_alert(user, monkeypatch):
    pid = user.post("/api/projects", json={"domain": "mine.com"}).json()["id"]
    user.post(f"/api/projects/{pid}/keywords", json={"phrases": ["falling"]})
    session = FakeSession()
    monkeypatch.setattr(sources, "gsc_session", lambda: session)
    run("DELETE FROM job")
    jobs.enqueue("gsc", pid)
    jobs.execute(jobs.claim(["gsc"]))
    assert one("SELECT status, note FROM job")["status"] == "done", one("SELECT note FROM job")
    k = user.get(f"/api/projects/{pid}/keywords?days=28").json()["rows"][0]
    assert (k["position"], k["before"], k["impressions"]) == (14.0, 4.0, 100)
    assert "falling (4 → 14)" in one("SELECT message FROM alert")["message"]
    t = main.click_totals(pid)
    assert t["clicks"] == 56 and t["prev_clicks"] == 56
    first = len(session.calls)
    sources.sync_gsc(one("SELECT * FROM project"))
    assert session.calls[-1]["startDate"] > session.calls[first - 1]["startDate"]  # later runs only fetch recent days


def test_vitals_prefer_visitors_and_fall_back_to_lab():
    lab = {"lighthouseResult": {"categories": {"performance": {"score": 0.915}}, "audits": {"largest-contentful-paint": {"numericValue": 2400}, "cumulative-layout-shift": {"numericValue": 0.05}}}}
    v = sources.read_vitals(lab)
    assert (v["performance"], v["lcp"], v["inp"], v["cls"], v["source"]) == (92, 2.4, None, 0.05, "lab")
    v = sources.read_vitals(lab | {"loadingExperience": {"metrics": {"LARGEST_CONTENTFUL_PAINT_MS": {"percentile": 1800}, "INTERACTION_TO_NEXT_PAINT": {"percentile": 150}, "CUMULATIVE_LAYOUT_SHIFT_SCORE": {"percentile": 12}}}})
    assert (v["lcp"], v["inp"], v["cls"], v["source"]) == (1.8, 150, 0.12, "visitors")


def test_bing_sums_latest_four_weeks():
    ms = lambda n: f"/Date({(1760000000 - n * 604800) * 1000}-0700)/"
    assert sources.read_bing([{"Date": ms(i), "Impressions": 10} for i in range(9)]) == 40
    assert sources.read_bing([]) is None


def test_ideas_are_grouped_and_cached(monkeypatch):
    asked = []
    monkeypatch.setattr(sources, "suggest", lambda p, c, l: asked.append(p) or [p.strip() + " tips", "shoes sale"])
    out = sources.ideas(" Shoes ", "US", "en")
    assert {"phrase": "shoes sale", "group": "Direct"} in out and len({r["phrase"] for r in out}) == len(out)
    n = len(asked)
    assert sources.ideas("shoes", "US", "en") == out and len(asked) == n


def test_topic_gap():
    rival = [(f"https://r.com/{i}", f"Trail Running Shoes {w} | Rival Store") for i, w in enumerate(["women", "men"])]
    out = topics.gap(["Road shoes guide"], {"rival.com": rival, "other.com": [("https://o.com/", "Trail running shoes")]})
    assert out[0]["phrase"] == "trail running shoes" and out[0]["sites"] == ["other.com", "rival.com"]
    assert not any(r["phrase"] == "running shoes" for r in out)
    assert topics.gap(["trail running shoes women men"], {"rival.com": rival}) == []


@pytest.mark.parametrize("text,want", [("https://www.Shop.co.uk/a?b", "shop.co.uk"), ("münchen.de", "xn--mnchen-3ya.de"), ("user@evil.com:80", "evil.com")])
def test_clean_domain(text, want):
    assert db.clean_domain(text) == want


@pytest.mark.parametrize("text", ["", "localhost", "192.168.1.1", "a b.com", "-x.com", "x..com"])
def test_bad_domains(text):
    with pytest.raises(UserError):
        db.clean_domain(text)


def test_schedule_waits_between_runs(user):
    pid = user.post("/api/projects", json={"domain": "mine.com"}).json()["id"]
    run("UPDATE job SET status='done'")
    jobs.schedule()
    assert len(rows("SELECT * FROM job")) == 1
    run("UPDATE job SET created='2020-01-01T00:00:00'")
    jobs.schedule()
    assert len(rows("SELECT * FROM job WHERE kind='audit'")) == 2 and pid


def test_backup(data):
    db.backup()
    assert list((data / "backups").glob("seo-*.db"))
    assert json.dumps(rows("SELECT * FROM project")) == "[]"
