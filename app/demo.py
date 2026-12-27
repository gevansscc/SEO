"""A made-up project on reserved .example domains, so every screen can be explored before connecting anything."""
import json
import math
import random
from datetime import date, timedelta

from . import crawler
from .db import connect, now, one, today

RELEASES = ("sample-spring", "sample-summer", "sample-autumn")
SITES = [("northwind-coffee.example", 34), ("beanharbor.example", 47), ("roastlane.example", 41), ("dailygrind.example", 29)]
WORDS = ["cold brew ratio", "single origin coffee", "coffee subscription", "best beans for espresso", "pour over guide", "decaf coffee beans",
         "how to store coffee beans", "burr grinder settings", "ethiopian coffee", "french press ratio", "coffee gift box", "low acid coffee",
         "medium roast coffee", "coffee beans near me", "moka pot recipe", "organic coffee beans", "aeropress recipe", "flat white vs latte",
         "whole bean coffee", "swiss water decaf", "espresso grind size", "light roast coffee", "office coffee delivery", "colombian coffee"]
TOPICS = {"beanharbor.example": ["Water Temperature Chart", "Wholesale Coffee Supplier", "Coffee Brewing Classes", "Milk Frothing Tips", "Travel Coffee Kit"],
          "roastlane.example": ["Water Temperature Chart", "Wholesale Coffee Supplier", "Home Roasting Basics", "Milk Frothing Tips"],
          "dailygrind.example": ["Water Temperature Chart", "Coffee Brewing Classes", "Latte Art Course"]}


def create():
    old = one("SELECT id FROM project WHERE demo=1")
    if old:
        return old["id"]
    rnd = random.Random(7)
    day = lambda n: (date.today() - timedelta(days=n)).isoformat()
    with connect() as c:
        pid = c.execute("INSERT INTO project(name,demo,created) VALUES('Northwind Coffee (sample)',1,?)", (now(),)).lastrowid
        for n in range(200, 1, -1):
            weekly = 1 - 0.22 * ((date.today() - timedelta(days=n)).weekday() >= 5)
            clicks = (95 + 0.55 * (200 - n) + 12 * math.sin(n / 11)) * weekly * rnd.uniform(0.92, 1.08)
            c.execute("INSERT INTO gsc_day VALUES(?,?,?,?,?)", (pid, day(n), round(clicks), round(clicks * rnd.uniform(27, 31)), 17 - (200 - n) * 0.02))
        for i, w in enumerate(WORDS):
            kid = c.execute("INSERT INTO keyword(project_id,phrase,bing_monthly,created) VALUES(?,?,?,?)",
                            (pid, w, rnd.randrange(40, 900, 10), now())).lastrowid
            start, end = rnd.uniform(4, 34), rnd.uniform(1.2, 26)
            views = rnd.randint(8, 90)
            for n in range(120, 1, -1):
                pos = max(1, end + (start - end) * (1 / (1 + math.exp((60 - n) / 14))) + rnd.gauss(0, 0.5))
                c.execute("INSERT INTO keyword_day VALUES(?,?,?,?,?)", (kid, day(n), round(views / pos ** 1.1), views, round(pos, 1)))
            clicks = round(28 * views / max(1, end) ** 1.1)
            c.execute("INSERT INTO gsc_row VALUES(?,?,?,?,?,?,?,?)", (pid, "query", w, clicks, views * 28, round(end, 1), round(clicks * rnd.uniform(.6, 1.2)), round(start, 1)))
        for n, slug in enumerate(["", "guides/cold-brew", "shop/subscription", "guides/pour-over", "shop/ethiopia", "guides/storage"]):
            clicks = round(900 / (n + 1))
            c.execute("INSERT INTO gsc_row VALUES(?,?,?,?,?,?,?,?)", (pid, "page", f"https://{SITES[0][0]}/{slug}", clicks, clicks * 24, 6 + n * 1.7, round(clicks * .85), 7 + n * 1.7))

        for seq, release in enumerate(RELEASES, 1):
            c.execute("INSERT OR IGNORE INTO graph_release VALUES(?,?,?)", (release, -10 + seq, day(200 - seq * 60)))
        pool = [f"{a}{b}.example" for a in ("kitchen", "brew", "barista", "foodie", "local", "morning", "travel", "green") for b in ("journal", "weekly", "guide", "notes", "review", "daily")]
        for slot, (domain, score) in enumerate(SITES, 1):
            sid = c.execute("INSERT INTO site(project_id,domain,own,slot) VALUES(?,?,?,?)", (pid, domain, slot == 1, slot)).lastrowid
            base = 71 + slot * 3
            for a in range(8):
                errors, warnings = max(2, 16 - a - slot), 34 - 2 * a
                aid = c.execute("INSERT INTO audit(site_id,at,pages,score,errors,warnings,notices,stats) VALUES(?,?,?,?,?,?,?,?)", (
                    sid, day(7 * (7 - a)) + "T04:10:00", 48, min(99, base + a + rnd.randint(-1, 2)), errors, warnings, 21, json.dumps({
                        "partial": False, "sitemap": True, "html": 46, "words": 420 + 130 * slot, "ms": 310 + 90 * slot,
                        "schema": ["Product", "Organization", "Article"][:4 - slot] or ["Organization"], "schema_share": 80 - 12 * slot, "description_share": 96 - 7 * slot}))).lastrowid
                if a < 6:
                    continue
                heads = [w.title() for w in WORDS] if slot == 1 else [t for t in TOPICS[domain] for _ in (0, 1)] + [w.title() for w in WORDS[:12]]
                urls = [f"https://{domain}/" + ("" if i == 0 else f"page/{h.lower().replace(' ', '-')}-{i}") for i, h in enumerate(heads)]
                for i, (u, h) in enumerate(zip(urls, heads)):
                    c.execute("INSERT INTO page VALUES(?,?,?,?,?,?,?,?,?,?)", (aid, u, 404 if i == 9 else 200, h, h, rnd.randint(120, 1400), rnd.randint(140, 2600), min(i, 1 + i % 4), rnd.randint(1, 40), rnd.randint(0, 4)))
                plan = [("http_4xx", 1), ("broken_link", 3), ("title_duplicate", errors - 4), ("description_missing", 9), ("thin", 6), ("alt_missing", warnings - 15), ("schema_missing", 12), ("title_long", 9)]
                for code, n in plan:
                    for u in urls[1:max(0, n) + 1]:
                        c.execute("INSERT INTO issue VALUES(?,?,?,?)", (aid, code, u, "HTTP 404" if code == "http_4xx" else ""))
            for n in range(11, -1, -1):
                for strategy, lift in (("mobile", 0), ("desktop", 24)):
                    c.execute("INSERT INTO vital VALUES(?,?,?,?,?,?,?,?,?,?,?)", (sid, day(n * 7), strategy, min(100, 52 + 6 * (slot % 3) + 11 - n + lift + rnd.randint(-2, 2)),
                              92 - slot, 88 + slot, 90, round(3.6 - lift / 20 - 0.3 * (slot % 3), 1), 160 + 40 * slot, round(0.03 * slot, 2), "visitors"))
            mine = sorted(rnd.sample(range(len(pool)), 14 + 6 * (slot % 3)))
            for r, release in enumerate(RELEASES):
                full = mine[1:] if r == 2 else mine[:-4]
                count = len(full) if r else len(mine) - 6
                c.execute("INSERT OR IGNORE INTO graph_domain VALUES(?,?,?,?,?,?,?)", (release, domain, domain, 90000 * slot, score - 2 + r, count, len(full)))
                if r:
                    c.executemany("INSERT OR IGNORE INTO ref_domain VALUES(?,?,?,?,?)", [(release, domain, pool[i], 20000 * (i + 2), 58 - i) for i in full])
        for tone, text in (("bad", "Rankings fell this week: decaf coffee beans (9 → 15)."), ("good", "Site health rose from 74 to 80."),
                           ("good", "Backlinks: 4 new and 1 lost linking sites in the latest scan.")):
            c.execute("INSERT INTO alert(project_id,at,tone,message) VALUES(?,?,?,?)", (pid, today() + "T04:12:00", tone, text))
    return pid


def ideas(q):
    q = " ".join(q.lower().split())[:80]
    return [{"phrase": f"{q} {w}", "group": "Direct"} for w in ("recipe", "near me", "for beginners")] + [
        {"phrase": f"how to make {q}", "group": "Questions"}, {"phrase": f"{q} vs espresso", "group": "Comparisons"}]


assert all(c in crawler.CHECKS for c in ("http_4xx", "broken_link", "title_duplicate", "thin"))
