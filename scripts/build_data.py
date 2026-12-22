"""Menyusun data/anime.json untuk prototipe dari keluaran pipeline (06_Summarization_FineTuning, konfigurasi hybrid terbaik di Bab 4).

Input (data/raw/, diunduh dari Drive thesis_colab/results/summarization_v2/ dan data/summarization_v2/):
  - prototype_anime_test_finetuning.csv : ringkasan hybrid BERTSum -> BART per (anime, label)
  - anime_buckets_test.jsonl            : kalimat sumber per bucket (urut dari probabilitas ABSA tertinggi)
Metadata tampilan (poster, judul Inggris, genre, skor MAL) diambil sekali dari halaman anime MyAnimeList
dan disimpan di data/mal_cache.json supaya build berikutnya tidak mengambil ulang.
Tahun tayang diambil dari data/raw/anime_years.json (meta.year di dataset_final.jsonl).

Jalankan dari folder prototype_app:  python scripts/build_data.py
"""
import html
import json
import re
import time
from pathlib import Path

import pandas as pd
import requests

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
CACHE = ROOT / "data" / "mal_cache.json"
UA = {"User-Agent": "Mozilla/5.0 (thesis prototype data build)"}
OUT = ROOT / "data" / "anime.json"
ASPECTS = ["storyline", "character", "graphics"]
MAX_SOURCE = 8          # kalimat sumber yang ditampilkan per bucket


def mal_meta(ids):
    """Poster, judul Inggris, skor, genre, tipe dan jumlah episode dari halaman anime MyAnimeList."""
    cache = json.loads(CACHE.read_text()) if CACHE.exists() else {}
    for i in ids:
        if str(i) in cache:
            continue
        url = f"https://myanimelist.net/anime/{i}"
        for attempt in range(4):
            r = requests.get(url, headers=UA, timeout=30)
            if r.status_code in (403, 429, 503):
                time.sleep(5 * (attempt + 1))
                continue
            r.raise_for_status()
            break
        h = r.text
        def find(pat):
            m = re.search(pat, h, re.S)
            return html.unescape(m.group(1).strip()) if m else None
        img = find(r'<meta property="og:image" content="([^"]+)"')
        score = find(r'itemprop="ratingValue"[^>]*>([\d.]+)<')
        eps = find(r'Episodes:</span>\s*([^<]+)<')
        cache[str(i)] = {
            "image": img.replace(".jpg", "l.jpg") if img and "/images/anime/" in img else img,
            "title_english": find(r'English:</span>\s*([^<]+)<'),
            "type": find(r'Type:</span>\s*(?:<a[^>]*>)?([^<]+)<'),
            "episodes": int(eps) if eps and eps.isdigit() else None,
            "score": float(score) if score else None,
            "genres": list(dict.fromkeys(re.findall(r'<span itemprop="genre"[^>]*>([^<]+)<', h)))[:4],
            "url": url,
        }
        CACHE.write_text(json.dumps(cache, ensure_ascii=False, indent=1))
        time.sleep(1.0)                                   # sopan ke server MAL
    return cache


def main():
    summ = pd.read_csv(RAW / "prototype_anime_test_finetuning.csv", sep=None, engine="python")
    bk = pd.read_json(RAW / "anime_buckets_test.jsonl", lines=True)
    df = summ.merge(bk[["anime_id", "label", "sentences"]], on=["anime_id", "label"], how="left")
    assert len(df) == len(summ) == 1044, len(df)
    meta = mal_meta(sorted(df.anime_id.unique()))
    years = json.loads((RAW / "anime_years.json").read_text())

    out = []
    for (aid, title), g in df.groupby(["anime_id", "anime_title"]):
        g = g.set_index("label")
        aspects = {}
        for a in ASPECTS:
            aspects[a] = {}
            for side in ["pro", "kontra"]:
                r = g.loc[f"{side}_{a}"]
                ok = r.status == "ok"
                aspects[a][side] = {
                    "summary": r.summary if ok else None,
                    "status": r.status,
                    "n_sent": int(r.n_sent),
                    "sources": list(r.sentences[:MAX_SOURCE]) if isinstance(r.sentences, list) else [],
                }
        m = meta.get(str(aid), {})
        out.append({
            "anime_id": int(aid),
            "title": title,
            "year": years.get(str(aid)),
            "n_reviews": int(g.n_reviews.max()),
            **m,
            "aspects": aspects,
        })
    out.sort(key=lambda x: x["title"].lower())
    OUT.write_text(json.dumps(out, ensure_ascii=False))
    n_ok = sum(s["status"] == "ok" for x in out for a in x["aspects"].values() for s in a.values())
    print(f"{len(out)} anime, {n_ok} bucket berhasil diringkas, poster {sum(bool(x.get('image')) for x in out)}/{len(out)} -> {OUT}")


if __name__ == "__main__":
    main()
