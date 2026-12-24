# AniReview

Prototype of the undergraduate thesis *Transformasi Ulasan Penonton Anime Menjadi Rangkuman dalam Berbagai Aspek Pro dan Kontra*
(Aaron Winston Gho & Surya Dharma Putra). It turns anime reviews into **pros and cons** for three aspects: storyline, characters, and graphics.

App: https://anireview-summarizer.streamlit.app

## Pages

- **Browse Anime**: search or browse 174 anime and read the pros and cons of each aspect, with the review sentences behind every summary.
- **Try Your Own Review**: write an English review of at least 50 words. The trained models find its opinions and summarize them. Reviews are not stored.

## Architecture

| Layer | Technology | Content |
|---|---|---|
| Frontend | Streamlit, `frontend/app.py` and `ui.py` | Both pages |
| Backend | FastAPI, `backend/main.py` | `GET /health`, `GET /anime?q=`, `GET /anime/{id}`, `POST /analyze`; started by the frontend in a thread |
| Live pipeline | `backend/pipeline.py` | RoBERTa ABSA, BERTSum sentence selection with MiniLM deduplication, the same fine-tuned BART as notebook `06` |
| Precomputed summaries | `data/anime.json` | Output of the evaluated pipeline (notebook `06_Summarization_FineTuning`, test composite 0.4171), written by `scripts/build_data.py` |
| Models | branch `models` | 8-bit models in parts, downloaded once and checked with SHA-256 |

The models are loaded one stage at a time so that the app fits in the memory of a free host. Two steps exist only in the live pipeline:
a sentence only goes to the aspects it is mainly about (a sentence with several labels is split into clauses first), and the minimum summary length is lowered for short input.

## Run locally

```bash
pip install -r requirements.txt
./start.sh
```

Open http://localhost:7860. The models are downloaded on the first submitted review (about 780 MB).

## Test

```bash
pip install playwright httpx && playwright install chromium
python tests/test_prototype.py                          # backend
python tests/test_prototype.py http://localhost:7860    # backend and user interface
```

## Rebuild the models

`scripts/export_models.py` compresses the PyTorch checkpoints and compares them with the originals.
`scripts/pack_models.py` splits the result for the `models` branch.
