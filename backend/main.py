"""FastAPI backend (Tabel 3.21): RESTful endpoints that return pro/con summaries per aspect.

Two sources of summaries:
  GET  /anime, /anime/{id}  precomputed for every anime in the study (subbab 4.10.7, scripts/build_data.py)
  POST /analyze             live: runs ABSA + hybrid summarization on one review written by the user (backend/pipeline.py)

Run:  uvicorn backend.main:app --port 8000
"""
import json
import threading
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field

from backend import pipeline

DATA = Path(__file__).resolve().parents[1] / "data" / "anime.json"
ANIME = json.loads(DATA.read_text(encoding="utf-8"))
BY_ID = {a["anime_id"]: a for a in ANIME}
ASPECTS = ["storyline", "character", "graphics"]

app = FastAPI(title="Anime Review Summarizer API", version="2.0")


def drop_old_scripts():
    """Streamlit can keep running an old app.py after a deployment, next to the new style.css. This file is imported again
    whenever the backend changes, so it is the place to make Streamlit read app.py again. Does nothing outside Streamlit."""
    try:
        from streamlit.runtime import exists, get_instance
        if exists():
            get_instance()._script_cache.clear()
    except Exception as e:                              # internal Streamlit name: never let this stop the backend
        print(f"could not clear the script cache: {type(e).__name__}: {e}", flush=True)


drop_old_scripts()


def prefetch():
    """Download the models in the background, so that the first review does not have to wait for it."""
    try:
        pipeline.fetch_models()
    except (OSError, RuntimeError) as e:                # tried again by the first review
        print(f"model prefetch failed: {type(e).__name__}: {e}", flush=True)


threading.Thread(target=prefetch, daemon=True).start()


class Review(BaseModel):
    text: str = Field(max_length=40_000)


def card(a):
    """Short record for a poster card on the home page."""
    return {k: a.get(k) for k in ["anime_id", "title", "title_english", "image", "year", "type", "score", "genres", "n_reviews"]}


def matches(a, q):
    q = q.lower().strip()
    return q in a["title"].lower() or q in (a.get("title_english") or "").lower() or q == str(a["anime_id"])


@app.get("/health")
def health():
    return {"status": "ok", "n_anime": len(ANIME), "live_models": pipeline.available(), "version": getattr(app.state, "version", None)}


@app.get("/anime")
def search(q: str = Query("", description="anime title or ID; empty = all anime")):
    hits = [a for a in ANIME if not q or matches(a, q)]
    return {"query": q, "count": len(hits), "results": [card(a) for a in hits]}


@app.get("/anime/{anime_id}")
def detail(anime_id: int):
    a = BY_ID.get(anime_id)
    if a is None:
        raise HTTPException(404, f"anime_id {anime_id} is not in the study data")
    dist = {asp: {s: a["aspects"][asp][s]["n_sent"] for s in ["pro", "kontra"]} for asp in ASPECTS}
    return {**a, "distribution": dist}


@app.post("/analyze")
def analyze(review: Review):
    try:
        return pipeline.analyze(review.text)
    except pipeline.ReviewError as e:
        raise HTTPException(422, str(e))
    except (OSError, RuntimeError) as e:                # models missing, download failed, or damaged
        print(f"analyze failed: {type(e).__name__}: {e}", flush=True)
        raise HTTPException(503, "The models could not be loaded right now. Please try again in a few minutes.")
