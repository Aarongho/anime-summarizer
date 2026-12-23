"""Streamlit frontend (Tabel 3.21), in English.

View Reviews   : search + poster grid, then one page per anime with pro/con summaries for each aspect.
Write a Review : the user writes an English review; the backend runs ABSA + hybrid summarization on it live.

All data comes from the FastAPI backend over HTTP (3.10.3). Streamlit Community Cloud runs a single process, so when
API_URL is not set the backend (backend/main.py) is started in a background thread on 127.0.0.1:8000.

Run:  streamlit run frontend/app.py
"""
import base64
import hashlib
import html
import os
import socket
import sys
import threading
import time
from pathlib import Path

import requests
import streamlit as st
import streamlit.components.v1 as components

ROOT = Path(__file__).resolve().parents[1]
BACKEND_PORT = int(os.environ.get("BACKEND_PORT", 8000))
ASPECTS = {"storyline": "Storyline", "character": "Characters", "graphics": "Graphics"}
SIDES = {"pro": ("Pros", "+"), "kontra": ("Cons", "−")}
SORTS = {"Most reviews": (lambda a: a["n_reviews"], True), "Highest score": (lambda a: a.get("score") or 0, True),
         "Newest": (lambda a: a.get("year") or 0, True), "Title (A–Z)": (lambda a: a["title"].lower(), False)}
PAGE_SIZE = 30
MIN_WORDS = 50
EXAMPLE = ("I went into this show expecting a simple school romance and came out really impressed. The story takes its time, and "
           "every episode adds something that matters later, so the ending feels earned. The two leads are easily the best part: "
           "they talk like real people, they make mistakes, and they grow because of each other. Sadly the side characters get "
           "almost no attention and most of them are forgettable. The backgrounds are gorgeous and the lighting in the night "
           "scenes is beautiful, but the animation becomes stiff in the second half and some faces look strange in wide shots.")

st.set_page_config(page_title="AniReview", page_icon=str(Path(__file__).parent / "assets" / "favicon.png"), layout="wide", initial_sidebar_state="collapsed")
st.markdown(f"<style>{(Path(__file__).parent / 'style.css').read_text(encoding='utf-8')}</style>", unsafe_allow_html=True)


def _health(url):
    try:
        r = requests.get(f"{url}/health", timeout=1)
        return r.json() if r.ok else None
    except (requests.RequestException, ValueError):
        return None


def _backend_version():
    """Changes when the backend code or its data changes."""
    files = [*sorted((ROOT / "backend").glob("*.py")), ROOT / "data" / "anime.json"]
    return hashlib.sha256(b"".join(f.read_bytes() for f in files)).hexdigest()[:12]


@st.cache_resource(show_spinner="Starting AniReview…")
def backend_url(version):
    """Backend address; starts the backend in a daemon thread when none is running.

    Streamlit Cloud pulls new code without restarting the process, so a backend that was started from older code is still
    alive after an update. It is recognized by its version, stopped, and replaced by one on the next free port."""
    if os.environ.get("API_URL"):
        return os.environ["API_URL"].rstrip("/")
    for port in range(BACKEND_PORT, BACKEND_PORT + 20):
        url = f"http://127.0.0.1:{port}"
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)):       # nothing listens here
                break
        h = _health(url)
        if h and h.get("version", "old") in (version, None):    # None: started by hand with uvicorn
            return url
    else:
        raise RuntimeError("no free port for the FastAPI backend")
    import uvicorn
    if str(ROOT) not in sys.path:
        sys.path.insert(0, str(ROOT))
    old = sys.modules.get("backend.main")
    if old and getattr(old.app.state, "server", None):
        old.app.state.server.should_exit = True
    for name in [m for m in sys.modules if m == "backend" or m.startswith("backend.")]:
        del sys.modules[name]
    from backend.main import app as fastapi_app
    fastapi_app.state.version = version
    server = fastapi_app.state.server = uvicorn.Server(uvicorn.Config(fastapi_app, host="127.0.0.1", port=port, log_level="warning"))
    threading.Thread(target=server.run, daemon=True, name="fastapi-backend").start()
    for _ in range(100):
        if (_health(url) or {}).get("version") == version:
            return url
        time.sleep(0.1)
    raise RuntimeError("the FastAPI backend did not start")


API_URL = backend_url(_backend_version())


@st.cache_data(ttl=600, show_spinner=False)
def api(path, **params):
    r = requests.get(f"{API_URL}{path}", params=params, timeout=30)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def esc(x):
    return html.escape(str(x)) if x is not None else ""


def md(x):
    st.markdown(x, unsafe_allow_html=True)


# ------------------------------------------------------------------ shared parts
LOGO = "data:image/svg+xml;base64," + base64.b64encode((Path(__file__).parent / "assets" / "logo.svg").read_bytes()).decode()


def icon(name):
    return f'<span class="ic ic-{name}" aria-hidden="true"></span>'


def go(**params):
    """Change page inside the running session (no browser reload), starting at the top."""
    if not params and st.session_state.get("q"):         # the list keeps its search
        params = {"q": st.session_state.q}
    st.query_params.from_dict(params)                    # one history entry, so Back works in one press
    st.session_state.to_top = st.session_state.get("to_top", 0) + 1


def clickable(key, body, label, **params):
    """HTML with a transparent button stretched over it, so that any design can navigate with go()."""
    with st.container(key=f"click-{key}"):
        md(body)
        st.button(label, key=f"go-{key}", on_click=go, kwargs=params)


def run_js(code, n):
    """n makes every call a new element, so the script runs again."""
    components.html(f"<script>/* {n} */ {code}</script>", height=0)


# Streamlit does not rerun when the browser goes back or forward. A hidden button is pressed instead of reloading the page,
# so filters and the draft are kept. The script is added to the page itself: a listener made in the iframe dies with it.
ON_BACK = """const d = window.parent.document;
if (!d.getElementById('ani-back')) {
  const s = d.createElement('script'); s.id = 'ani-back';
  s.textContent = "addEventListener('popstate', () => setTimeout(() => document.querySelector('.st-key-sync button')?.click(), 50))";
  d.head.appendChild(s);
}"""


def navbar(page):
    with st.container(key="navbar"):
        brand, view, write = st.columns([5, 1.25, 1.25], vertical_alignment="center")
        with brand:
            clickable("brand", f'<div class="brand"><img src="{LOGO}" alt="">ANIREVIEW</div>', "AniReview home")
        view.button("View Reviews", key="nav_view", type="primary" if page == "view" else "secondary",
                    use_container_width=True, on_click=go)
        write.button("Write a Review", key="nav_write", type="primary" if page == "write" else "secondary",
                     use_container_width=True, on_click=go, kwargs={"page": "write"})


def share(aspect):
    """Percentage of opinion sentences that are positive; None without opinions."""
    p, k = aspect["pro"]["n_sent"], aspect["kontra"]["n_sent"]
    return round(100 * p / (p + k)) if p + k else None


def meter(pct, label=""):
    return f'<div class="bar none"></div>' if pct is None else f'<div class="bar" role="img" aria-label="{label}"><i style="width:{pct}%"></i></div>'


def sources(s):
    """Collapsible list of the review sentences behind one summary."""
    if not s["sources"]:
        return ""
    items = "".join(f"<li>{esc(x)}</li>" for x in s["sources"])
    return f'<details class="sources"><summary>Source sentences ({len(s["sources"])})</summary><ul>{items}</ul></details>'


def glance(aspects):
    """One line per aspect: share of opinion sentences that are positive."""
    items = []
    for key, name in ASPECTS.items():
        pct = share(aspects[key])
        value = "No opinions" if pct is None else f"<b>{pct}%</b> positive"
        items.append(f'<div class="item"><div class="top"><span class="name">{icon(key)}{name}</span><span>{value}</span></div>{meter(pct)}</div>')
    md(f'<div class="glance"><div class="head">At a glance · share of positive opinion sentences</div><div class="items">{"".join(items)}</div></div>')


def aspect_cards(aspects, empty_text, count_text):
    """Three equal cards. Rows are shared between the cards (CSS subgrid), so every box in a row has the same height."""
    cards = []
    for key, name in ASPECTS.items():
        asp, boxes = aspects[key], []
        for side, (label, sign) in SIDES.items():
            s = asp[side]
            body = f'<p class="txt">{esc(s["summary"])}</p>' if s["summary"] else f'<p class="txt na">{esc(empty_text(s))}</p>'
            boxes.append(f'<div class="box {side}"><div class="lbl"><span class="sign">{icon(side)}</span>{label}</div>{body}'
                         f'<div class="n">{esc(count_text(s))}</div>{sources(s)}</div>')
        pct = share(asp)
        labels = "<span>No opinions found</span>" if pct is None else f"<span>{pct}% positive sentences</span><span>{100 - pct}% negative</span>"
        bar = f'{meter(pct, f"{pct}% of opinion sentences are positive")}<div class="barlbl">{labels}</div>'
        cards.append(f'<section class="card"><h3>{icon(key)}{name}</h3>{"".join(boxes)}<div class="ratio">{bar}</div></section>')
    md(f'<div class="cards">{"".join(cards)}</div>')


# ------------------------------------------------------------------ View Reviews
def clear_search():
    st.session_state.q = ""
    go()


def sync():
    """After Back or Forward the address decides which page and which search is shown."""
    if not {"anime", "page"} & set(st.query_params):
        st.session_state.q = st.query_params.get("q", "")


def home():
    md('<div class="intro"><h1>What do viewers love and hate?</h1>'
       '<p>Thousands of MyAnimeList reviews, summarized into pros and cons for storyline, characters, and graphics.</p></div>')
    st.session_state.setdefault("q", st.query_params.get("q", ""))
    c1, c2, c3, c4 = st.columns([3, 1.6, 1.1, 1.4], vertical_alignment="bottom")
    q = c1.text_input("Search anime", key="q", on_change=go, placeholder="Type a title or MyAnimeList ID, e.g. Horimiya").strip()
    everything = api("/anime", q="")["results"]
    genres = c2.multiselect("Genre", sorted({g for a in everything for g in a.get("genres") or []}), placeholder="All genres", key="genres")
    year = c3.selectbox("Year", ["All years", *sorted({a["year"] for a in everything if a.get("year")}, reverse=True)], key="year")
    sort = c4.selectbox("Sort by", list(SORTS), key="sort")
    items = api("/anime", q=q)["results"]
    items = [a for a in items if set(genres) <= set(a.get("genres") or []) and year in ("All years", a.get("year"))]
    key, rev = SORTS[sort]
    items = sorted(sorted(items, key=lambda a: a["title"].lower()), key=key, reverse=rev)
    view = (q, tuple(genres), year, sort)
    if st.session_state.get("view_key") != view:           # new search or filter: back to the first page
        st.session_state.view_key, st.session_state.shown = view, PAGE_SIZE
    if q:
        a, b = st.columns([5, 1.4], vertical_alignment="center")
        a.markdown(f'<div class="count"><b>{len(items)}</b> result{"s" * (len(items) != 1)} for “{esc(q)}”</div>', unsafe_allow_html=True)
        b.button("Clear search", key="link-clear", on_click=clear_search)
    else:
        md(f'<div class="count"><b>{len(items)}</b> anime · select one to read its summary</div>')
    if not items:
        md('<div class="empty"><b>No anime found.</b><br>Check the spelling, try a shorter title, or remove a filter.</div>')
        return
    shown = st.session_state.shown
    with st.container(key="grid"):
        for a in items[:shown]:
            sub = " · ".join(str(x) for x in [a.get("year"), a.get("type"), f'{a["n_reviews"]} reviews'] if x)
            score = f'<div class="score">{icon("star")} {a["score"]:.2f}</div>' if a.get("score") else ""
            img = f'<img src="{esc(a["image"])}" loading="lazy" alt="">' if a.get("image") else ""
            clickable(a["anime_id"], f'<div class="poster"><div class="frame">{img}{score}</div><div class="title">{esc(a["title"])}</div>'
                                     f'<div class="sub">{esc(sub)}</div></div>', a["title"], anime=a["anime_id"])
    if len(items) > shown:
        _, mid, _ = st.columns([2, 1.4, 2])
        mid.button(f"Load more ({len(items) - shown} left)", key="load_more", use_container_width=True,
                   on_click=lambda: st.session_state.update(shown=shown + PAGE_SIZE))


def detail(aid):
    st.button("Back to all anime", key="link-back", on_click=go)
    a = api(f"/anime/{aid}")
    if a is None:
        md('<div class="empty"><b>This anime is not in our data.</b><br>Go back and choose one from the list.</div>')
        return
    facts = [f'{a["score"]:.2f} on MyAnimeList' if a.get("score") else None, a.get("year"), a.get("type"),
             f'{a["episodes"]} episodes' if a.get("episodes") else None, *(a.get("genres") or [])]
    chips = "".join(f'<span class="chip">{esc(x)}</span>' for x in facts[1:] if x)
    if facts[0]:
        chips = f'<span class="chip">{icon("star")} {esc(facts[0])}</span>' + chips
    en = f'<div class="en">{esc(a["title_english"])}</div>' if a.get("title_english") and a["title_english"] != a["title"] else ""
    img = esc(a.get("image") or "")
    mal = f'<a class="mal" href="{esc(a["url"])}" target="_blank" rel="noopener">Open on MyAnimeList {icon("external")}</a>' if a.get("url") else ""
    md(f'<div class="hero"><img src="{img}" alt=""><div><h1>{esc(a["title"])}</h1>{en}<div class="chips">{chips}</div>'
       f'<p>Summarized from <b>{a["n_reviews"]} reviews</b>.</p>{mal}</div></div>')
    glance(a["aspects"])
    aspect_cards(a["aspects"], lambda s: "Not enough data: fewer than 3 opinion sentences.",
                 lambda s: f'From {s["n_sent"]} sentence{"s" * (s["n_sent"] != 1)}')
    md('<p class="note">Summaries are generated automatically by RoBERTa, BERTSum, and a fine-tuned BART model, so they may contain mistakes.</p>')


# ------------------------------------------------------------------ Write a Review
def analyze(text):
    """(result, error message)"""
    try:
        r = requests.post(f"{API_URL}/analyze", json={"text": text}, timeout=600)
    except requests.RequestException:
        return None, "The server did not respond. Your review is still here, so please try again."
    if r.ok:
        return r.json(), None
    d = r.json().get("detail") if "json" in r.headers.get("content-type", "") else None
    return None, d if isinstance(d, str) else "This review could not be analysed. Please shorten it and try again."


def set_draft(text):
    st.session_state.editor = text
    for k in ("result", "error", "done"):
        st.session_state.pop(k, None)


def write():
    ss = st.session_state
    md('<div class="intro"><h1>Write a review</h1>'
       '<p>Tell us what you liked and disliked. We will find your pros and cons and summarize them for you.</p></div>')
    md(f'<div class="warn"><b>English only.</b> The models only understand English. Write at least {MIN_WORDS} words, '
       'and mention the story, the characters, or the graphics.</div>')
    text = st.text_area("Your review", key="editor", height=240, max_chars=20000,
                        placeholder="The story starts slowly, but… The main character is… The animation looks…")
    sent = st.button("Submit Review", type="primary", key="submit")
    a, b, _ = st.columns([1.3, 1, 5])
    a.button("Use an example", on_click=set_draft, args=(EXAMPLE,), use_container_width=True)
    b.button("Clear", on_click=set_draft, args=("",), use_container_width=True)
    if sent and not (text == ss.get("done") and ss.get("result")):   # the same text gives the same result: keep it
        ss.pop("result", None); ss.pop("error", None)
        n = len(text.split())
        if n < MIN_WORDS:
            ss.error = (f"Your review has {n} word{'s' * (n != 1)}. Please add at least {MIN_WORDS - n} more so there is enough to analyse."
                        if n else "Your review is empty. Write it in the box above, or try the example.")
        else:
            with st.spinner("Reading your review and writing the summary… This usually takes 10–30 seconds. "
                                 "The first review after a restart can take a few minutes."):
                ss.result, ss.error = analyze(text)
                ss.done = text
    if sent:
        ss.scroll = ss.get("scroll", 0) + 1
    if ss.get("error"):
        st.error(ss.error)
    if not ss.get("result"):
        return
    r = ss.result
    found = sum(s["status"] != "not mentioned" for x in r["aspects"].values() for s in x.values())
    md('<div class="result-anchor"></div>')
    md("<h2>Your summary</h2>")
    if not found:
        st.info("Done, but we found no clear opinion about the storyline, characters, or graphics. "
                "Add what you liked or disliked about them, then submit again.")
        return
    if sent:                                             # bring the result into view
        run_js("setTimeout(() => window.parent.document.querySelector('.result-anchor')?.scrollIntoView({behavior: 'smooth'}), 300)", ss.scroll)
    st.success(f"Done. We found {found} opinion{'s' * (found != 1)} in your {r['n_words']}-word review in {r['seconds']:.0f} seconds. "
               "You can edit the review above and submit it again.")
    aspect_cards(r["aspects"],
                 lambda s: "Mentioned, but no single sentence was clear enough to summarize." if s["status"] == "no sentence"
                 else "Not mentioned in your review.",
                 lambda s: f'From {s["n_sent"]} sentence{"s" * (s["n_sent"] != 1)}' if s["n_sent"] else "—")
    md('<p class="note">Your review is only used to create this summary. It is not saved. '
       'Summaries are generated automatically and may contain mistakes.</p>')


for k in ("q", "genres", "year", "sort", "editor"):       # Streamlit forgets widgets of a page that is not shown
    if k in st.session_state:
        st.session_state[k] = st.session_state[k]

try:
    aid, page = st.query_params.get("anime"), st.query_params.get("page")
    navbar("write" if page == "write" else "view")
    if page == "write":
        write()
    elif aid and aid.isdecimal():
        detail(int(aid))
    else:
        home()
    st.button("Sync page with address", key="sync", on_click=sync)      # hidden, pressed by ON_BACK
    run_js(ON_BACK, 0)
    if st.session_state.get("to_top"):
        run_js("window.parent.document.querySelector('[data-testid=stMain]')?.scrollTo(0, 0)", st.session_state.to_top)
except requests.RequestException:
    st.error("AniReview cannot reach its server. Please reload the page in a moment.")
