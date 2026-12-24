"""Prototype tests (subbab 4.11.4): functional testing and latency.

    python tests/test_prototype.py [APP_URL]

Without APP_URL only the backend is tested. With APP_URL (local or deployed) the user interface is tested in a browser too.
"""
import ast
import json
import re
import statistics
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from fastapi.testclient import TestClient                # noqa: E402
from backend.main import ANIME, app                      # noqa: E402

ASPECTS, SIDES = ["storyline", "character", "graphics"], ["pro", "kontra"]
EXAMPLE = next(ast.literal_eval(n.value) for n in ast.parse((ROOT / "frontend" / "ui.py").read_text()).body
               if isinstance(n, ast.Assign) and n.targets[0].id == "EXAMPLE")
MUSIC = ("I mostly want to talk about the music. The opening song is catchy and I listened to it every day for a month. The ending "
         "theme is slower but still lovely, and the soundtrack album is worth buying. The voice actors also did a wonderful job, and "
         "the singer of the opening has released several other albums that I can recommend to everyone who enjoys rock music.")
SPANISH = ("Esta serie me gusto mucho porque la historia es interesante y los personajes son muy divertidos. La animacion es hermosa "
           "y cada episodio tiene algo especial que me hizo sonreir. Recomiendo esta serie a todas las personas que quieren ver algo "
           "diferente, con una historia bien contada y un final que me dejo muy contento despues de tantas semanas de espera.")
TEST_REVIEWS = ROOT.parent / "thesis" / "data" / "processed" / "test.jsonl"    # not in the repository
client, results = TestClient(app), []


def check(code, name, cond, detail=""):
    results.append({"code": code, "test": name, "passed": bool(cond), "detail": str(detail)})
    print("PASS" if cond else "FAIL", code, name, f"[{detail}]" if detail != "" else "", flush=True)


def analyze(text):
    t = time.perf_counter(); r = client.post("/analyze", json={"text": text}); return r, time.perf_counter() - t


# ---------------------------------------------------------------- Browse Anime (backend)
r = client.get("/health"); check("F1", "/health", r.json()["status"] == "ok" and r.json()["n_anime"] == 174, r.json())
r = client.get("/anime"); check("F2", "all anime without a query", r.json()["count"] == len(ANIME), r.json()["count"])
r = client.get("/anime", params={"q": "horimiya"}); r2 = client.get("/anime", params={"q": "42897"})
check("F3", "search by title and by ID", r.json()["count"] == 2 and [x["anime_id"] for x in r2.json()["results"]] == [42897])
r = client.get("/anime", params={"q": "zzqqxx"}); r2 = client.get("/anime/999999")
check("F4", "unknown title gives 0 results, unknown ID gives 404", r.json()["count"] == 0 and r2.status_code == 404)
j = client.get("/anime/42897").json()
check("F5", "detail has 3 aspects x 2 sides", all(j["aspects"][a][s].keys() >= {"summary", "status", "n_sent", "sources"} for a in ASPECTS for s in SIDES))
b = [a["aspects"][x][s] for a in ANIME for x in ASPECTS for s in SIDES]; ok = [x for x in b if x["status"] == "ok"]
check("F6", "summary exactly when a bucket has 3+ sentences", all((x["status"] == "ok") == (x["n_sent"] >= 3) for x in b) and all((x["summary"] or "").strip() for x in ok),
      f"{len(ok)} summaries, {len(b) - len(ok)} not enough data")

# ---------------------------------------------------------------- Try Your Own Review (backend, live models)
short, _ = analyze("Great show with a good story."); foreign, _ = analyze(SPANISH)
check("F7", "too short or not English is rejected with a message", short.status_code == foreign.status_code == 422 and "English" in foreign.json()["detail"], short.json()["detail"])
first, t_first = analyze(EXAMPLE); live = first.json()
found = [f"{s}_{a}" for a in ASPECTS for s in SIDES if live["aspects"][a][s]["summary"]] if first.status_code == 200 else first.text
about = {"storyline": r"\b(story|plot|pacing|ending)", "character": r"\b(character|lead|cast)", "graphics": r"\b(background|animation|lighting|art\b)"}
own = first.status_code == 200 and all(re.search(about[x], live["aspects"][x][s]["summary"], re.I) and not any(
    re.search(rx, live["aspects"][x][s]["summary"], re.I) for y, rx in about.items() if y != x) for s, x in (l.split("_") for l in found))
check("F8", "review gives ABSA labels and summaries, each about its own aspect", own and len(found) >= 3, f"{found}, first request {t_first:.1f}s")
same = analyze(EXAMPLE)[0].json()
check("F9", "same review gives the same result", first.status_code == 200 and same["aspects"] == live["aspects"])
r, _ = analyze(MUSIC)
check("F10", "review without a target aspect is handled", r.status_code == 200, {f"{s}_{a}": r.json()["aspects"][a][s]["probability"] for a in ASPECTS for s in SIDES} if r.status_code == 200 else r.text)

# ---------------------------------------------------------------- latency
groups = {"2-9": (2, 9), "10-19": (10, 19), "20-36": (20, 36)}; latency = {"view_backend_ms": {}}
for g, (lo, hi) in groups.items():
    ts = []
    for _ in range(5):
        for i in [a["anime_id"] for a in ANIME if lo <= a["n_reviews"] <= hi]:
            t = time.perf_counter(); client.get(f"/anime/{i}"); ts.append((time.perf_counter() - t) * 1000)
    latency["view_backend_ms"][g] = round(statistics.mean(ts), 2)

if len(sys.argv) > 1:                                    # user interface, local or deployed
    from playwright.sync_api import sync_playwright
    base = sys.argv[1].rstrip("/")
    with sync_playwright() as p:
        br = p.chromium.launch(); pg = br.new_page(viewport={"width": 1360, "height": 900}); T = 180_000
        pg.goto(base + "/"); pg.wait_for_timeout(3000)
        f = (pg.frame_locator("iframe[title='streamlitApp']") if pg.locator("iframe[title='streamlitApp']").count() else pg).locator(".stApp")   # not the copy of page.js
        f.locator(".poster").first.wait_for(timeout=T)
        first_page = f.locator(".poster").count()
        while f.get_by_role("button", name=re.compile("Load more")).count():
            n0 = f.locator(".poster").count()
            f.get_by_role("button", name=re.compile("Load more")).click()
            f.locator(".poster").nth(n0).wait_for(timeout=T)
        check("U1", "home page shows 30 anime, Load more reaches all", first_page == 30 and f.locator(".poster").count() == 174,
              f"{first_page} -> {f.locator('.poster').count()}")
        latency["view_page_s"], same = {}, 0
        for g, (lo, hi) in groups.items():
            ts = []
            for a in [a for a in ANIME if lo <= a["n_reviews"] <= hi][:5]:
                t = time.perf_counter(); pg.goto(f"{base}/?anime={a['anime_id']}"); f.locator(".cards .box").nth(5).wait_for(timeout=T)
                ts.append(time.perf_counter() - t)
                want = [a["aspects"][x][s]["summary"] for x in ASPECTS for s in SIDES if a["aspects"][x][s]["summary"]]
                same += all(" ".join(w.split()) in " ".join(f.locator(".cards").inner_text().split()) for w in want)
            latency["view_page_s"][g] = round(statistics.mean(ts), 2)
        check("U2", "summaries on the page equal the backend", same == 15, f"{same}/15 anime")
        size = f.locator(".cards .box").evaluate_all("b => [...new Set(b.map(e => e.offsetWidth + 'x' + e.offsetHeight))]")
        check("U3", "all six pro/con boxes have the same size", len(size) == 1, size)
        pg.goto(base + "/"); f.locator(".poster").first.wait_for(timeout=T)
        f.get_by_role("button", name=re.compile("Load more")).click(); f.locator(".poster").nth(30).wait_for(timeout=T)
        pg.evaluate("window.sameSession = 1")
        f.locator(".poster").nth(40).click(force=True); f.locator(".cards .box").nth(5).wait_for(timeout=T)
        f.get_by_role("button", name="Back to all anime").click(); f.locator(".poster").nth(30).wait_for(timeout=T)
        check("U7", "opening an anime and going back keeps the list, without a reload", pg.evaluate("window.sameSession") == 1)
        search = f.get_by_label("Search anime"); search.fill("horimiya"); search.press("Enter")
        f.get_by_text("Clear search").wait_for(timeout=T)
        f.locator(".poster").first.click(force=True); f.locator(".cards .box").nth(5).wait_for(timeout=T)
        pg.go_back(); f.locator(".poster").first.wait_for(timeout=T)
        check("U8", "browser Back after a search returns to the results, without a reload",
              search.input_value() == "horimiya" and f.locator(".cards .box").count() == 0 and pg.evaluate("window.sameSession") == 1)
        pg.goto(base + "/?genre=Romance&year=2021&sort=score"); f.locator(".poster").first.wait_for(timeout=T)
        titles = f.locator(".poster .title").all_inner_texts(); n = f.locator(".count").inner_text()
        f.locator(".poster").first.click(force=True); f.locator(".cards .box").nth(5).wait_for(timeout=T)
        pg.reload(); f.get_by_role("button", name="Back to all anime").click(timeout=T); f.locator(".poster").first.wait_for(timeout=T)
        check("U10", "filters in the address survive a refresh", 0 < len(titles) < 30 and not n.startswith("174")
              and f.locator(".poster .title").all_inner_texts() == titles, n)
        shown = []
        for aid in (54856, 50265):                      # shortest and longest synopsis
            pg.goto(base + f"/?anime={aid}"); f.locator(".syn").wait_for(timeout=T); pg.wait_for_timeout(1500)
            shown.append(f.locator(".syn .toggle").is_visible())
        check("U11", "Read more only appears when the synopsis does not fit", shown == [False, True], shown)
        pg.goto(base + "/"); f.locator(".poster").first.wait_for(timeout=T)
        f.get_by_label("Search anime").press_sequentially("miya"); f.get_by_text("Clear search").wait_for(timeout=T)
        check("U12", "results follow the typing, matching any part of the title",
              "Horimiya" in f.locator(".poster .title").all_inner_texts())
        pg.goto(base + "/"); f.locator(".poster").nth(29).wait_for(timeout=T); pg.wait_for_timeout(1500)
        place = "document.querySelector('.stApp [data-testid=stMain]').scrollTop"
        pg.evaluate(place + " = 600"); f.locator(".poster").nth(14).click(); f.locator(".hero").wait_for(timeout=T)
        pg.wait_for_function("!document.getElementById('ani-cover')"); f.locator(".st-key-link-back button").click()
        f.locator(".poster").nth(29).wait_for(timeout=T); pg.wait_for_function("!document.getElementById('ani-cover')")
        check("U14", "going back returns to the same place in the list", abs(pg.evaluate(place) - 600) < 5, pg.evaluate(place))
        pg.goto(base + "/?page=write"); f.get_by_label("Your review").fill("The story is great. " * 1100)
        f.get_by_role("button", name="Summarize").click(); f.get_by_text("Please shorten it").wait_for(timeout=T)
        check("U13", "a review that is too long gets a message", f.get_by_text("22,000 characters").count() == 1)
        pg.goto(base + "/?anime=%C2%B2"); f.locator(".poster").first.wait_for(timeout=T)
        check("U9", "an invalid anime address shows the home page", f.locator("[data-testid=stException]").count() == 0)
        f.get_by_role("button", name="Try Your Own Review").click(); f.get_by_label("Your review").wait_for(timeout=T)
        check("U4", "navbar opens Try Your Own Review with an English warning", f.get_by_text("English only.").count() == 1)
        f.get_by_label("Your review").fill("Too short."); f.get_by_role("button", name="Summarize").click()
        f.get_by_text("Please add at least 48 more").wait_for(timeout=T); check("U5", "short review shows how many words are missing", True)
        f.get_by_role("button", name="Use an example").click(); pg.wait_for_timeout(2500)

        def submit():
            """Seconds from the click until the new result is shown (the spinner appears and disappears)."""
            t = time.perf_counter(); f.get_by_role("button", name="Summarize").click(); spin = f.get_by_text("Reading your review")
            spin.wait_for(timeout=T); spin.wait_for(state="hidden", timeout=600_000)
            f.get_by_text(re.compile("Done. We found|found no clear opinion")).wait_for(timeout=T)
            return round(time.perf_counter() - t, 1)
        first = submit(); n = f.locator(".cards .box p.txt:not(.na)").count()
        check("U6", "submitted review shows a summary per aspect", n >= 3, f"{n} summaries, first request {first}s")
        latency["write_page_s"] = {"first request, models are downloaded": first}
        if TEST_REVIEWS.exists():                        # real test-set reviews, three per length group
            rows = [json.loads(x)["text"] for x in open(TEST_REVIEWS, encoding="utf-8")]
            for g, (lo, hi) in {"50-199 words": (50, 199), "200-499 words": (200, 499), "500-1000 words": (500, 1000)}.items():
                ts = []
                for text in [x for x in rows if lo <= len(x.split()) <= hi and "\n" not in x][:3]:
                    f.get_by_label("Your review").fill(text); pg.wait_for_timeout(500); ts.append(submit())
                latency["write_page_s"][g] = {"mean": round(statistics.mean(ts), 1), "all": ts}
        br.close()

print("latency", latency)
Path(__file__).with_name("hasil_pengujian.json").write_text(json.dumps({"functional": results, "latency": latency}, indent=2, ensure_ascii=False))
print(f"{sum(r['passed'] for r in results)}/{len(results)} passed")
sys.exit(not all(r["passed"] for r in results))
