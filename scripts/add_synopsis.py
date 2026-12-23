"""Menambahkan sinopsis MyAnimeList ke data/mal_cache.json dan data/anime.json lewat Jikan (API publik untuk data MAL).

Aman dihentikan dan dijalankan lagi: anime yang sudah punya sinopsis dilewati. Lama: sekitar 4 menit untuk 174 anime.
Jalankan dari folder repo:  python scripts/add_synopsis.py
"""
import json
import time
from pathlib import Path

import requests

DATA = Path(__file__).resolve().parents[1] / "data"
CACHE, ANIME = DATA / "mal_cache.json", DATA / "anime.json"


def fetch(anime_id):
    """Sinopsis; "" bila MAL tidak punya; None bila gagal diambil."""
    for attempt in range(5):
        try:
            r = requests.get(f"https://api.jikan.moe/v4/anime/{anime_id}", timeout=30)
            if r.status_code == 404:
                return ""
            if r.ok:
                return (r.json()["data"].get("synopsis") or "").replace("[Written by MAL Rewrite]", "").strip()
        except (requests.RequestException, ValueError, KeyError):
            pass
        time.sleep(3 * (attempt + 1))                     # batas Jikan: 60 permintaan per menit
    return None


def main():
    cache = json.loads(CACHE.read_text(encoding="utf-8"))
    anime = json.loads(ANIME.read_text(encoding="utf-8"))
    todo, failed = [k for k, m in cache.items() if "synopsis" not in m], []
    for n, k in enumerate(todo, 1):
        text = fetch(k)
        if text is None:
            failed.append(k)
        else:
            cache[k]["synopsis"] = text
            CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1), encoding="utf-8")
        print(f"\r{n}/{len(todo)}", end="", flush=True)
        time.sleep(1.1)
    for a in anime:
        a["synopsis"] = cache.get(str(a["anime_id"]), {}).get("synopsis") or None
    ANIME.write_text(json.dumps(anime, ensure_ascii=False), encoding="utf-8")
    print(f"\n{sum(bool(a['synopsis']) for a in anime)}/{len(anime)} anime punya sinopsis, {len(failed)} gagal")
    if failed:
        print("Jalankan lagi untuk mengambil yang gagal:", ", ".join(failed))


if __name__ == "__main__":
    main()
