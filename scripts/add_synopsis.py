"""Menambahkan sinopsis dari halaman anime MyAnimeList ke data/mal_cache.json dan data/anime.json.

Aman dihentikan dan dijalankan lagi: anime yang sudah punya sinopsis dilewati. Lama: sekitar 5 menit untuk 174 anime.
Tidak butuh library tambahan. Jalankan dari folder repo:  python3 scripts/add_synopsis.py
"""
import html
import json
import re
import time
import urllib.request
from pathlib import Path

DATA = Path(__file__).resolve().parents[1] / "data"
CACHE, ANIME = DATA / "mal_cache.json", DATA / "anime.json"
UA = {"User-Agent": "Mozilla/5.0 (thesis prototype data build)"}


def parse(page):
    """Sinopsis sebagai teks biasa; "" bila MAL tidak punya."""
    m = re.search(r'<p itemprop="description"[^>]*>(.*?)</p>', page, re.S)
    if not m:
        if "<h2" not in page:
            raise ValueError("halaman anime tidak dikenali")
        return ""
    text = html.unescape(re.sub(r"<[^>]+>", "", re.sub(r"<br\s*/?>", "\n", m.group(1))))
    text = text.replace("[Written by MAL Rewrite]", "").replace("\r", "")
    return "" if "No synopsis information has been added" in text else re.sub(r"\n\s*\n+", "\n\n", text).strip()


def fetch(anime_id):
    for wait in (5, 10, 0):
        try:
            req = urllib.request.Request(f"https://myanimelist.net/anime/{anime_id}", headers=UA)
            with urllib.request.urlopen(req, timeout=20) as r:
                return parse(r.read().decode("utf-8", "replace"))
        except (OSError, ValueError) as e:                # OSError: koneksi, timeout, dan HTTP 403/429/503
            error = e
        time.sleep(wait)
    raise RuntimeError(f"{type(error).__name__}: {error}")


def main():
    cache = json.loads(CACHE.read_text(encoding="utf-8"))
    anime = json.loads(ANIME.read_text(encoding="utf-8"))
    todo, failed, in_row = [a for a in anime if "synopsis" not in cache.get(str(a["anime_id"]), {})], 0, 0
    try:
        for n, a in enumerate(todo, 1):
            try:
                cache.setdefault(str(a["anime_id"]), {})["synopsis"] = fetch(a["anime_id"])
                in_row = 0
                print(f"{n}/{len(todo)}  {a['title']}", flush=True)
            except RuntimeError as e:
                failed, in_row = failed + 1, in_row + 1
                print(f"{n}/{len(todo)}  GAGAL {a['title']}: {e}", flush=True)
                if in_row == 3:
                    print("Berhenti: 3 kali gagal berturut-turut.")
                    break
            time.sleep(1)                                 # sopan ke server MAL
    except KeyboardInterrupt:
        print("\nDihentikan, yang sudah diambil tetap disimpan.")
    for a in anime:
        a["synopsis"] = cache.get(str(a["anime_id"]), {}).get("synopsis") or None
    CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
    ANIME.write_text(json.dumps(anime, ensure_ascii=False), encoding="utf-8")
    print(f"{sum(bool(a['synopsis']) for a in anime)}/{len(anime)} anime punya sinopsis, {failed} gagal"
          + (". Jalankan lagi untuk melanjutkan." if any("synopsis" not in m for m in cache.values()) else ""))


if __name__ == "__main__":
    main()
