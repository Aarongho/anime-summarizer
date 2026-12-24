"""Live pipeline for one user-written review: RoBERTa ABSA -> sentence buckets -> BERTSum -> dedup -> fine-tuned BART.

Same steps and settings as the thesis experiments (02_Preprocessing, summarization_prep.py, summ_lib.py), but the
checkpoints are compressed to 8 bits (ONNX Runtime + CTranslate2, see scripts/export_models.py) so that they fit on a
free CPU host. There is no fallback model: when the trained checkpoints are missing, `available()` is False and the
API answers 503 instead of returning output from untrained weights.
"""
import ctypes
import gc
import hashlib
import html
import json
import os
import re
import threading
import time
import unicodedata
import urllib.request
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
MODEL_DIR = Path(os.environ.get("MODEL_DIR", ROOT / "models"))
# The exported models are on the "models" branch of the repository (scripts/pack_models.py); downloaded once when missing.
MODEL_URL = os.environ.get("MODEL_URL", "https://raw.githubusercontent.com/Aarongho/anime-summarizer/models").rstrip("/")
REQUIRED = ["absa.onnx", "absa_tokenizer.json", "bertsum.onnx", "bertsum_tokenizer.json",
            "minilm.onnx", "minilm_tokenizer.json", "bart/model.bin", "bart_tokenizer.json"]

LABELS = ["pro_storyline", "kontra_storyline", "pro_character", "kontra_character", "pro_graphics", "kontra_graphics"]
ASPECTS = ["storyline", "character", "graphics"]
THRESHOLD = 0.4                                         # best ABSA threshold on validation data
FOCUS = 0.8                                             # chosen on validation reviews, see buckets()
MAX_LEN, HEAD = 512, 128                                # head+tail truncation: 128 first + 382 last tokens
SENT_MAX_LEN = 128
TOP_K, SIM = 5, 0.80                                    # best hybrid fine-tuned configuration
MAX_NEW, MIN_NEW, BEAMS, LENGTH_PENALTY = 70, 20, 4, 2.0
MAX_BATCH = 2                                           # summaries decoded at once; more needs more memory
MIN_WORDS, MAX_WORDS, MIN_P_EN = 50, 3000, 0.9          # same minimum length and English check as the dataset


class ReviewError(ValueError):
    """The review cannot be analysed; the message is shown to the user as is."""


# ---------------------------------------------------------------------- text cleaning (02_Preprocessing, part 3)
HTML_TAGS = r"(?:i|b|u|s|em|strong|br|p|span|div|a|sup|sub|strike|del|ins|small|big|center|font|img|ul|ol|li|h[1-6]|blockquote|hr)"
HTML_TAG_RE = re.compile(rf"</?{HTML_TAGS}(?:\s+[a-z-]+\s*=\s*(?:\"[^\"]*\"|'[^']*'|[^\s>]+))*\s*/?>", re.I)
SPECIAL_RE = re.compile(r"</?s>|<pad>|<unk>|<mask>|\[(?:CLS|SEP|PAD|UNK|MASK)\]", re.I)
URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.I)
EMOJI_RE = re.compile("[\U0001F1E6-\U0001F1FF\U0001F300-\U0001FAFF\U00002600-\U000027BF\u2b50\u2b55\u231a\u231b"
                      "\u23e9-\u23f3\u23f8-\u23fa\ufe0e\ufe0f]+")
DECOR_RE = re.compile(r"[\u2800-\u28ff\u2500-\u257f\u2580-\u259f\u25a0-\u25ff\u2022]+")
ZW_RE = re.compile(r"[\u200b-\u200f\u2060\ufeff\u00ad]|[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
ELONG_RE = re.compile(r"([a-z])\1{2,}")
PUNCT_RE = re.compile(r"([!?.,])\1{3,}")
ASCII_MAP = str.maketrans({"\u2018": "'", "\u2019": "'", "\u201a": "'", "\u201b": "'", "\u2032": "'", "\u201c": '"',
                           "\u201d": '"', "\u201e": '"', "\u201f": '"', "\u2033": '"', "\u2013": "-", "\u2014": "-",
                           "\u2015": "-", "\u2212": "-", "\u00a0": " "})


def normalize_text(t):
    for _ in range(3):
        u = html.unescape(t)
        if u == t:
            break
        t = u
    t = unicodedata.normalize("NFKC", t).translate(ASCII_MAP)
    for rx, sub in [(HTML_TAG_RE, " "), (SPECIAL_RE, " "), (URL_RE, " "), (ZW_RE, ""), (EMOJI_RE, " "), (DECOR_RE, " "),
                    (ELONG_RE, r"\1\1"), (PUNCT_RE, r"\1\1\1")]:
        t = rx.sub(sub, t)
    lines = (re.sub(r"[^\S\n]+", " ", ln).strip() for ln in t.split("\n"))
    return "\n".join(ln for ln in lines if ln)


_detect_lock = threading.Lock()


def english_probability(text):
    from langdetect import DetectorFactory, detect_langs
    from langdetect.lang_detect_exception import LangDetectException
    DetectorFactory.seed = 0
    letters = [c for c in text if c.isalpha()]
    if letters and sum(c.isupper() for c in letters) / len(letters) > 0.6:
        text = text.lower()
    try:
        with _detect_lock:                              # langdetect loads its profiles on first use and is not thread-safe
            return next((x.prob for x in detect_langs(text) if x.lang == "en"), 0.0)
    except LangDetectException:
        return 0.0


def validate(raw):
    """Clean text, or ReviewError with a message that says how to fix the input."""
    text = normalize_text(raw)
    n = len(text.split())
    if n < MIN_WORDS:
        raise ReviewError(f"Your review has {n} words. Please write at least {MIN_WORDS} words so there is enough to analyse.")
    if n > MAX_WORDS:
        raise ReviewError(f"Your review has {n:,} words. Please shorten it to {MAX_WORDS:,} words or fewer.")
    if english_probability(text) < MIN_P_EN:
        raise ReviewError("This review does not look like English. The models only understand English, "
                          "so please rewrite the whole review in English.")
    return text


# ---------------------------------------------------------------------- sentences (02_Preprocessing 8, summarization_prep 0)
RATING_RE = re.compile(r"(\b\d{1,2}(\.\d)?\s?/\s?10\b|^\W*(story|plot|art|animation|sound|music|characters?|enjoyment|overall|"
                       r"graphics|visuals?)\s*[:\-]\s*\(?\d)", re.I)
BOILER_RE = re.compile(r"(thank(s| you) for reading|my first review|hope (you|this) (enjoy|help)|spoiler[- ]?(free|warning|alert)|"
                       r"(minor|major|no|light) spoilers?\b|tl;?dr|this is (just )?my (honest )?opinion|feel free to|let me know)", re.I)
MARKER = re.compile(r"^\s*(?:[-\u2013\u2014\u2022*+>#~=|_@/\\]+\s*|\(?\d{1,2}[.)]\s+)")
CONT = re.compile(r"^(?:[)\]},;:]|[?!.](?!\.))")
END = re.compile(r"[.!?\u2026][\"'\u201d\u2019)\]]*$")
_punkt = None


def punkt():
    global _punkt
    if _punkt is None:
        import nltk
        from nltk.tokenize.punkt import PunktTokenizer
        try:
            _punkt = PunktTokenizer("english")
        except LookupError:
            nltk.download("punkt_tab", quiet=True)
            _punkt = PunktTokenizer("english")
        _punkt._params.abbrev_types.update({"ep", "eps", "vs", "vol", "ch", "approx", "etc", "e.g", "i.e", "dr", "mr", "mrs", "ms", "st"})
    return _punkt


def split_sentences(text):
    """Sentences that may be used for a summary, in reading order."""
    raw = [s.strip() for p in text.split("\n") if p.strip() for s in punkt().tokenize(p) if re.search(r"[A-Za-z]", s)]
    rows = []                                           # [sentence, is_rating_or_boilerplate]
    for s in raw:
        skip = bool((RATING_RE.search(s) and len(s.split()) <= 12) or BOILER_RE.search(s))
        s = MARKER.sub("", s, count=1).strip() or s
        if (rows and (CONT.match(s) or (s[:1].islower() and not END.search(rows[-1][0])))
                and len(rows[-1][0].split()) + len(s.split()) <= 80):
            rows[-1][0] += ("" if CONT.match(s) else " ") + s
            rows[-1][1] |= skip
        else:
            rows.append([s, skip])
    return [s for s, skip in rows if not skip and 3 <= len(s.split()) <= 100]


CLAUSE = re.compile(r"(?:\s*[,;:.]+\s*|\s+-+\s+|\s+)\b(?:but|however|yet|although|even though|though|whereas|while|unfortunately)\b,?\s+|\s*;\s+|"
                    r"\s*,\s*(?:and|as well as|plus)\s+|\s+and\s+(?=(?:the|its|it's|their|his|her|every|all|some|both|each|this|that|i|it|"
                    r"they|there|most|even)\b)|(?<=\w)\s*:\s+", re.I)


def split_clauses(sentence):
    """Clauses of a sentence that covers several aspects or sentiments; [] when it has no two clauses of 3+ words."""
    parts, start = [], 0
    for m in CLAUSE.finditer(sentence):                 # a cut that would leave fewer than 3 words on a side is skipped
        if len(sentence[start:m.start()].split()) >= 3 and len(sentence[m.end():].split()) >= 3:
            parts.append(sentence[start:m.start()].strip(" ,;"))
            start = m.end()
    return parts + [sentence[start:].strip(" ,;")] if parts else []


ASPECT_WORDS = {a: re.compile(rf"\b(?:{w})\b", re.I) for a, w in {
    "storyline": r"stor(?:y|ies|yline|ylines|ytelling)|plots?|narrat\w+|pac(?:e|ed|ing)|endings?|arcs?|script|twists?|premise|"
                 r"world-?building|climax|finale|build-?up|themes?",
    "character": r"characters?|protagonists?|antagonists?|cast|mc|villains?|heroines?|hero|leads?|personalit\w+|relationships?|chemistry",
    "graphics": r"animat\w+|art|artwork|artstyle|visual\w*|graphics?|cgi|3d|drawn|drawings?|colou?rs?|backgrounds?|scenery|lighting|frames?",
}.items()}


def off_topic(text, aspect):
    """True when the text only names other aspects, e.g. a sentence about the animation in the storyline bucket."""
    named = {a for a, rx in ASPECT_WORDS.items() if rx.search(text)}
    return bool(named) and aspect not in named


def select(scores, vec, k=TOP_K, thr=SIM):
    """Top-K by BERTSum score; skip a sentence whose cosine with a chosen one is >= thr; reading order."""
    chosen = []
    for i in np.argsort(-scores, kind="stable"):
        if len(chosen) == k or not np.isfinite(scores[i]):
            break
        if all(float(vec[i] @ vec[j]) < thr for j in chosen):
            chosen.append(int(i))
    return sorted(chosen)


# ---------------------------------------------------------------------- models
def _missing():
    return [f for f in REQUIRED if not (MODEL_DIR / f).exists()]


def available():
    return not _missing() or bool(MODEL_URL)


_fetch_lock = threading.Lock()


def fetch_models():
    """One download at a time: the one at startup and the one of the first review must not write the same file."""
    with _fetch_lock:
        _fetch_models()


def _fetch_models():
    """Download the missing files in parts and check every part against the SHA-256 in the manifest."""
    if not _missing():
        return
    if not MODEL_URL:
        raise FileNotFoundError(f"trained models not found in {MODEL_DIR}: {_missing()}")
    root = MODEL_DIR.resolve()
    with urllib.request.urlopen(f"{MODEL_URL}/manifest.json", timeout=60) as r:
        manifest = json.load(r)
    for name, parts in manifest.items():
        out = (root / name).resolve()
        if not out.is_relative_to(root):
            raise RuntimeError(f"unexpected path in the model manifest: {name}")
        if out.exists():
            continue
        out.parent.mkdir(parents=True, exist_ok=True)
        tmp = out.with_name(out.name + ".part")
        with open(tmp, "wb") as f:
            for part in parts:
                with urllib.request.urlopen(f"{MODEL_URL}/{part['file']}", timeout=120) as r:
                    data = r.read()
                if hashlib.sha256(data).hexdigest() != part["sha256"]:
                    raise RuntimeError(f"model part {part['file']} is damaged")
                f.write(data)
        tmp.replace(out)                                # a file only gets its final name when it is complete
    if _missing():
        raise FileNotFoundError(f"model download is incomplete: {_missing()}")


class Pipeline:
    """The models are loaded one stage at a time and released after the stage, so that they fit in about 1 GB of memory."""

    def __init__(self):
        from tokenizers import Tokenizer
        fetch_models()
        self.threads = os.cpu_count() or 1

        def tok(f):
            t = Tokenizer.from_file(str(MODEL_DIR / f)); t.no_truncation(); t.no_padding(); return t
        self.absa_tok, self.ext_tok = tok("absa_tokenizer.json"), tok("bertsum_tokenizer.json")
        self.emb_tok, self.bart_tok = tok("minilm_tokenizer.json"), tok("bart_tokenizer.json")
        self.models = {}

    def session(self, name):
        if name not in self.models:
            import onnxruntime as ort
            opt = ort.SessionOptions()
            opt.intra_op_num_threads = self.threads
            opt.enable_cpu_mem_arena = False
            self.models[name] = ort.InferenceSession(str(MODEL_DIR / f"{name}.onnx"), opt, providers=["CPUExecutionProvider"])
        return self.models[name]

    def release(self):
        self.models.clear()
        gc.collect()
        try:                                            # Linux keeps freed memory in the process unless asked
            ctypes.CDLL("libc.so.6").malloc_trim(0)
        except OSError:
            pass

    # ABSA ---------------------------------------------------------------
    def _absa(self, id_lists):
        """Probabilities of the six labels for lists of token ids without special tokens."""
        bos, eos, pad = (self.absa_tok.token_to_id(x) for x in ["<s>", "</s>", "<pad>"])
        out = []
        for i in range(0, len(id_lists), 16):
            seqs = [[bos, *x, eos] for x in id_lists[i:i + 16]]
            width = max(map(len, seqs))
            ids = np.full((len(seqs), width), pad, dtype=np.int64); att = np.zeros_like(ids)
            for r, s in enumerate(seqs):
                ids[r, :len(s)] = s; att[r, :len(s)] = 1
            out.append(self.session("absa").run(None, {"input_ids": ids, "attention_mask": att})[0])
        return 1 / (1 + np.exp(-np.concatenate(out)))

    def review_probs(self, text):
        ids = self.absa_tok.encode(re.sub(r"\s+", " ", text).strip(), add_special_tokens=False).ids
        budget = MAX_LEN - 2
        if len(ids) > budget:
            ids = ids[:HEAD] + ids[-(budget - HEAD):]
        return self._absa([ids])[0]

    def sentence_probs(self, sents):
        return self._absa([e.ids[:SENT_MAX_LEN - 2] for e in self.absa_tok.encode_batch(sents, add_special_tokens=False)])

    # BERTSum ------------------------------------------------------------
    def importance(self, sents):
        cls_id, sep_id = self.ext_tok.token_to_id("[CLS]"), self.ext_tok.token_to_id("[SEP]")
        ids, seg, cls = [], [], []
        for j, s in enumerate(sents):
            piece = [cls_id, *self.ext_tok.encode(s, add_special_tokens=False).ids[:SENT_MAX_LEN], sep_id]
            if len(ids) + len(piece) > MAX_LEN:
                break
            cls.append(len(ids)); ids += piece; seg += [j % 2] * len(piece)
        logit = self.session("bertsum").run(None, {"ids": np.array([ids]), "seg": np.array([seg]), "cls": np.array([cls])})[0][0]
        scores = np.full(len(sents), -np.inf); scores[:len(cls)] = 1 / (1 + np.exp(-logit))
        return scores

    def embed(self, sents):
        out = []
        for s in sents:
            ids = np.array([self.emb_tok.encode(s).ids[:SENT_MAX_LEN]], dtype=np.int64)
            h = self.session("minilm").run(None, {"input_ids": ids, "attention_mask": np.ones_like(ids)})[0][0].mean(0)
            out.append(h / np.linalg.norm(h))
        return np.array(out)

    # BART ---------------------------------------------------------------
    def rewrite(self, sources):
        """One summary per source. The minimum length is 20 tokens as in the experiments, but at most half of the source,
        because forcing 20 tokens out of one short sentence makes the model invent details."""
        import ctranslate2
        toks = []
        for s in sources:
            t = self.bart_tok.encode(s).tokens
            toks.append(t if len(t) <= 1024 else t[:1023] + ["</s>"])
        if "bart" not in self.models:
            self.models["bart"] = ctranslate2.Translator(str(MODEL_DIR / "bart"), device="cpu", compute_type="int8", intra_threads=self.threads)
        least = [min(MIN_NEW, len(t) // 2) for t in toks]; out = [None] * len(toks)
        for m in sorted(set(least)):
            idx = [i for i, x in enumerate(least) if x == m]
            res = self.models["bart"].translate_batch(
                [toks[i] for i in idx], target_prefix=[["<s>"]] * len(idx), beam_size=BEAMS, max_decoding_length=MAX_NEW,
                min_decoding_length=m, length_penalty=LENGTH_PENALTY, no_repeat_ngram_size=3, max_batch_size=MAX_BATCH)
            for i, h in zip(idx, res):
                out[i] = self.bart_tok.decode([self.bart_tok.token_to_id(x) for x in h.hypotheses[0]], skip_special_tokens=True).strip()
        return out

    def buckets(self, sents):
        """Sentences per label. RoBERTa was trained on whole reviews, so on one sentence it also gives a middling probability
        to aspects that the sentence does not discuss. Three rules keep a bucket on its own aspect:
        1. a label needs at least FOCUS times the probability of the strongest label, besides the ABSA threshold;
        2. a sentence with several labels is split into clauses, and each label only gets its own clauses;
        3. text that only names other aspects is left out."""
        out = {l: [] for l in LABELS}
        if not sents:
            return out

        def active(p):
            return [j for j in range(len(LABELS)) if p[j] >= THRESHOLD and p[j] >= FOCUS * max(p)]
        labels = [active(p) for p in self.sentence_probs(sents)]
        clauses = {i: split_clauses(s) for i, s in enumerate(sents) if len(labels[i]) > 1}
        flat = [c for cs in clauses.values() for c in cs]
        probs = iter(self.sentence_probs(flat)) if flat else iter(())
        clauses = {i: [(c, next(probs)) for c in cs] for i, cs in clauses.items()}
        for i, s in enumerate(sents):
            for j in labels[i]:                         # j ^ 1 is the opposite side of the same aspect
                own = [c for c, q in clauses.get(i, []) if j in active(q) and q[j] > q[j ^ 1]]
                out[LABELS[j]] += [t for t in own or [s] if not off_topic(t, LABELS[j].split("_")[1])]
        return out

    # --------------------------------------------------------------------
    def analyze(self, raw):
        t0 = time.perf_counter()
        text = validate(raw)
        sents = split_sentences(text)
        probs = self.review_probs(text)
        by_label = self.buckets(sents)
        self.release()
        aspects = {a: {} for a in ASPECTS}; jobs = []
        for j, label in enumerate(LABELS):
            side, asp = label.split("_")
            r = {"summary": None, "status": "not mentioned", "n_sent": 0, "sources": [], "probability": round(float(probs[j]), 4)}
            aspects[asp][side] = r
            if probs[j] < THRESHOLD:
                continue
            bucket = by_label[label]
            r["n_sent"] = len(bucket)
            if not bucket:                              # found in the review as a whole, but in no single sentence
                r["status"] = "no sentence"
                continue
            chosen = [bucket[i] for i in select(self.importance(bucket), self.embed(bucket))]
            r["status"], r["sources"] = "ok", chosen
            jobs.append((r, " ".join(chosen)))
        self.release()
        if jobs:
            for (r, _), summary in zip(jobs, self.rewrite([src for _, src in jobs])):
                r["summary"] = summary
            self.release()
        return {"aspects": aspects, "n_words": len(text.split()), "n_sentences": len(sents),
                "seconds": round(time.perf_counter() - t0, 2)}


_pipe, _lock = None, threading.Lock()


def analyze(raw):
    """Thread-safe entry point; the models are loaded on the first valid request and reviews are never stored."""
    global _pipe
    validate(raw)                                       # reject bad input before waiting for the models
    with _lock:
        if _pipe is None:
            _pipe = Pipeline()
        return _pipe.analyze(raw)
