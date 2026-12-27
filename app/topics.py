"""Topic gap: phrases competitors use in titles and headings that your site does not."""
import re
from collections import defaultdict

STOP = set("""a an and are as at be been but by can do does for from had has have how i if in into is it its just more most my no not
of on or our out so than that the their them then there these they this to up us was we were what when where which who why will with
you your all any new get about best top vs per via also contact home read learn view click here page menu privacy policy terms
cookie cookies copyright blog news login sign cart search follow share""".split())


def phrases(text):
    found = set()
    for part in re.split(r"[|–—:;,.!?()\[\]\n\"“”/•·]| - ", text.lower()):
        words = re.findall(r"[^\W_][\w'’-]*", part)
        for size in (2, 3):
            for i in range(len(words) - size + 1):
                gram = words[i:i + size]
                if gram[0] in STOP or gram[-1] in STOP or any(w.isdigit() for w in gram) or min(map(len, gram)) < 2:
                    continue
                found.add(" ".join(gram))
    return found


def gap(own_pages, rival_pages, limit=100):
    """own_pages: [text]. rival_pages: {domain: [(url, text)]}."""
    mine = " " + " ".join(re.sub(r"[^\w'’-]+", " ", t.lower()) for t in own_pages) + " "
    use = defaultdict(lambda: defaultdict(list))
    for domain, pages in rival_pages.items():
        brand = re.sub(r"\W", "", domain.split(".")[0])
        seen = defaultdict(list)
        for url, text in pages:
            for p in phrases(text):
                seen[p].append(url)
        for p, urls in seen.items():
            repeated = len(pages) >= 6 and len(urls) > len(pages) / 2  # navigation and boilerplate
            if not repeated and brand not in p.replace(" ", "") and f" {p} " not in mine:
                use[p][domain] = urls
    rows = [{"phrase": p, "sites": sorted(d), "pages": sum(map(len, d.values())), "example": next(iter(d.values()))[0]}
            for p, d in use.items() if len(d) > 1 or sum(map(len, d.values())) > 1]
    rows.sort(key=lambda r: (-len(r["sites"]), -r["pages"], -len(r["phrase"])))
    kept = []
    for r in rows:  # "running shoes" adds nothing beside an equally common "trail running shoes"
        if not any(f" {r['phrase']} " in f" {k['phrase']} " and k["pages"] >= r["pages"] for k in kept):
            kept = [k for k in kept if not (f" {k['phrase']} " in f" {r['phrase']} " and r["pages"] >= k["pages"])]
            kept.append(r)
        if len(kept) >= limit:
            break
    return kept
