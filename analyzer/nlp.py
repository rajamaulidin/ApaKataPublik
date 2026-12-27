from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache
import html
import inspect
import json
from pathlib import Path
import re
import threading
import unicodedata

import numpy as np
import pandas as pd
from django.conf import settings
from Sastrawi.Stemmer.StemmerFactory import StemmerFactory
from Sastrawi.StopWordRemover.StopWordRemoverFactory import StopWordRemoverFactory

DATA_DIR = Path(__file__).resolve().parent / "data"
SLANG_PATH = DATA_DIR / "slang_id.json"
STOPWORDS_PATH = DATA_DIR / "stopwords_id.txt"

RAW_COLUMNS = ["comment_id", "author", "text", "like_count", "published_at", "rating"]
CLEAN_COLUMNS = ["comment_id", "text_raw", "text_normalized", "tokens_clean"]
LABELED_COLUMNS = [*CLEAN_COLUMNS, "sentiment", "confidence_score"]
FULL_CSV_COLUMNS = [
    "comment_id",
    "author",
    "published_at",
    "like_count",
    "rating",
    "text_raw",
    "status_prapemrosesan",
    "text_normalized",
    "tokens_clean",
    "sentiment",
    "confidence_score",
]
SENTIMENT_LABELS = ("Positif", "Netral", "Negatif")

DEFAULT_ID2LABEL: dict[int, str] = {
    0: "positive",
    1: "neutral",
    2: "negative",
}

_LABEL_MAP: dict[str, str] = {
    "positive": "Positif",
    "positif": "Positif",
    "pos": "Positif",
    "label_0": "Positif",
    "neutral": "Netral",
    "netral": "Netral",
    "neu": "Netral",
    "label_1": "Netral",
    "negative": "Negatif",
    "negatif": "Negatif",
    "neg": "Negatif",
    "label_2": "Negatif",
}

MODEL_BENCHMARK_METADATA: dict = {
    "model_name": "w11wo/indonesian-roberta-base-sentiment-classifier",
    "display_name": "Indonesian RoBERTa Base Sentiment (IndoNLU SmSA)",
    "dataset": "IndoNLU SmSA",
    "accuracy": 93.20,
    "f1_macro": 91.02,
    "eval_accuracy": 94.36,
    "eval_f1_macro": 92.42,
    "notes": (
        "Skor benchmark berasal dari evaluasi resmi model pada dataset acuan IndoNLU SmSA. "
        "Karena komentar baru tidak memiliki label ground truth, keandalan prediksi pada data baru "
        "diukur melalui rata-rata confidence score dan proporsi prediksi berkeyakinan tinggi (>= 0.80)."
    ),
}

_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML_TAG_RE = re.compile(r"</?[a-zA-Z][^>]*>")
_URL_RE = re.compile(r"(?:https?://|www\.)\S+", re.IGNORECASE)
_MENTION_RE = re.compile(r"@[A-Za-z0-9_]+(?:[.-][A-Za-z0-9_]+)*")
_WHITESPACE_RE = re.compile(r"\s+")
_REPEATED_CHAR_RE = re.compile(r"([^\d\s])\1{2,}")
_WORD_BOUNDARY_RE = re.compile(r"\b([a-z0-9]+)\b")
_ALPHA_TOKEN_RE = re.compile(r"[a-z]+")
_GLUED_PUNCT_RE = re.compile(r"(?<=[A-Za-z])([.,!?])(?=[A-Za-z])")
_ZERO_WIDTH_CHARS = frozenset({"\u200b", "\u200c", "\u200d", "\ufeff", "\ufe0e", "\ufe0f", "\u20e3"})


@dataclass
class PreprocessingOutput:
    raw_df: pd.DataFrame
    clean_df: pd.DataFrame
    raw_count: int
    duplicate_removed_count: int
    empty_removed_count: int
    clean_count: int
    wordcloud_tokens: list[str]
    row_statuses: list[str] = field(default_factory=list)


@lru_cache(maxsize=1)
def _load_slang_map() -> dict[str, str]:
    with SLANG_PATH.open("r", encoding="utf-8") as fh:
        raw = json.load(fh)
    return {str(k).lower(): str(v).lower() for k, v in raw.items()}


@lru_cache(maxsize=1)
def _load_stopwords() -> frozenset[str]:
    base_stopwords = set(StopWordRemoverFactory().get_stop_words())
    with STOPWORDS_PATH.open("r", encoding="utf-8") as fh:
        for line in fh:
            word = line.strip().lower()
            if word and not word.startswith("#"):
                base_stopwords.add(word)
    return frozenset(base_stopwords)


@lru_cache(maxsize=1)
def _get_stemmer():
    stemmer = StemmerFactory().create_stemmer()
    inner = getattr(stemmer, "delegatedStemmer", stemmer)
    dictionary = getattr(inner, "dictionary", None)
    if dictionary is not None and isinstance(getattr(dictionary, "words", None), list):
        dictionary.words = set(dictionary.words)
    return stemmer


_STEM_PROTECTED = frozenset(
    {
        "pemerintah",
        "pemerintahan",
        "pejabat",
        "kebijakan",
        "perusahaan",
        "masyarakat",
        "kementerian",
        "keuangan",
        "perekonomian",
        "kepercayaan",
        "pendidikan",
        "kesehatan",
        "kesejahteraan",
    }
)


@lru_cache(maxsize=50000)
def _stem_word(word: str) -> str:
    if word in _STEM_PROTECTED:
        return word
    return _get_stemmer().stem(word)


def _coerce_str(value: object) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    try:
        is_missing = pd.isna(value)
        if isinstance(is_missing, (bool, np.bool_)) and bool(is_missing):
            return ""
    except (TypeError, ValueError):
        # Non-scalar/container objects raise on pd.isna(); fall through to str(value).
        return str(value)
    return str(value)


def _clean_raw_text(text: object) -> str:
    raw = _coerce_str(text)
    if not raw:
        return ""

    cleaned = html.unescape(raw)
    cleaned = _HTML_COMMENT_RE.sub(" ", cleaned)
    cleaned = _HTML_TAG_RE.sub(" ", cleaned)
    cleaned = _URL_RE.sub(" ", cleaned)
    cleaned = _MENTION_RE.sub(" ", cleaned)
    cleaned = "".join(
        " "
        if (unicodedata.category(ch) in ("Cc", "Cf", "So") or ch in _ZERO_WIDTH_CHARS)
        else ch
        for ch in cleaned
    )
    cleaned = _GLUED_PUNCT_RE.sub(r"\1 ", cleaned)
    return _WHITESPACE_RE.sub(" ", cleaned).strip()


def _normalize_text(cleaned: str, slang_map: dict[str, str]) -> str:
    lowered = cleaned.lower()
    collapsed = _REPEATED_CHAR_RE.sub(r"\1", lowered)
    normalized = _WORD_BOUNDARY_RE.sub(
        lambda m: slang_map.get(m.group(1), m.group(1)),
        collapsed,
    )
    return _WHITESPACE_RE.sub(" ", normalized).strip()


def _extract_clean_tokens(text_normalized: str, stopwords: frozenset[str]) -> list[str]:
    tokens = _ALPHA_TOKEN_RE.findall(text_normalized)
    result: list[str] = []
    for token in tokens:
        if token in stopwords or len(token) < 2:
            continue
        stemmed = _stem_word(token)
        if stemmed and stemmed not in stopwords and len(stemmed) >= 2:
            result.append(stemmed)
    return result


def preprocess_comments(raw_records: list[dict]) -> PreprocessingOutput:
    """Clean, deduplicate, and dual-path preprocess Indonesian comments."""
    raw_df = pd.DataFrame(raw_records, columns=RAW_COLUMNS)
    raw_count = len(raw_records)

    slang_map = _load_slang_map()
    stopwords = _load_stopwords()

    seen_texts: set[str] = set()
    clean_rows: list[dict] = []
    wordcloud_tokens: list[str] = []
    row_statuses: list[str] = []
    empty_removed_count = 0
    duplicate_removed_count = 0

    for record in raw_records:
        raw_text = _coerce_str(record.get("text"))
        cleaned = _clean_raw_text(raw_text)
        if not cleaned:
            empty_removed_count += 1
            row_statuses.append("Kosong/Noise")
            continue

        dedup_key = cleaned.lower()
        if dedup_key in seen_texts:
            duplicate_removed_count += 1
            row_statuses.append("Duplikat")
            continue
        seen_texts.add(dedup_key)

        text_normalized = _normalize_text(cleaned, slang_map)
        tokens = _extract_clean_tokens(text_normalized, stopwords)
        wordcloud_tokens.extend(tokens)
        row_statuses.append("Lolos Analisis")

        clean_rows.append(
            {
                "comment_id": _coerce_str(record.get("comment_id")),
                "text_raw": raw_text,
                "text_normalized": text_normalized,
                "tokens_clean": " ".join(tokens),
            }
        )

    clean_df = pd.DataFrame(clean_rows, columns=CLEAN_COLUMNS)
    return PreprocessingOutput(
        raw_df=raw_df,
        clean_df=clean_df,
        raw_count=raw_count,
        duplicate_removed_count=duplicate_removed_count,
        empty_removed_count=empty_removed_count,
        clean_count=len(clean_rows),
        wordcloud_tokens=wordcloud_tokens,
        row_statuses=row_statuses,
    )


def _normalize_sentiment_label(raw_label: str) -> str:
    key = str(raw_label).strip().lower()
    if key in _LABEL_MAP:
        return _LABEL_MAP[key]
    raise ValueError(f"Unsupported sentiment label from model: {raw_label!r}")


def _softmax(logits: np.ndarray) -> np.ndarray:
    shifted = logits - np.max(logits, axis=-1, keepdims=True)
    exp_logits = np.exp(shifted)
    return exp_logits / np.sum(exp_logits, axis=-1, keepdims=True)


class SentimentModelRunner:
    """Lazy-loaded ONNX Runtime runner for Indonesian RoBERTa 3-class sentiment."""

    def __init__(
        self,
        model_dir: str | Path | None = None,
        batch_size: int = 16,
        max_length: int = 128,
        session=None,
        tokenizer=None,
        id2label: dict[int | str, str] | None = None,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size must be >= 1")
        if max_length <= 0:
            raise ValueError("max_length must be >= 1")

        self.model_dir = Path(model_dir) if model_dir is not None else None
        self.batch_size = batch_size
        self.max_length = max_length
        self.session = session
        self.tokenizer = tokenizer
        self.id2label = (
            {int(k): str(v) for k, v in id2label.items()}
            if id2label is not None
            else None
        )
        self._resolved_id2label: dict[int, str] | None = None
        self._load_lock = threading.Lock()

    def _resolve_id2label(self, model_dir: Path | None) -> dict[int, str]:
        if self.id2label is not None:
            return dict(self.id2label)
        if model_dir is not None:
            config_path = model_dir / "config.json"
            if config_path.exists():
                with config_path.open("r", encoding="utf-8") as fh:
                    config = json.load(fh)
                raw_id2label = config.get("id2label")
                if isinstance(raw_id2label, dict) and raw_id2label:
                    return {int(k): str(v) for k, v in raw_id2label.items()}
        return dict(DEFAULT_ID2LABEL)

    def _ensure_loaded(self) -> None:
        with self._load_lock:
            needs_disk_load = self.session is None or self.tokenizer is None
            effective_dir = self.model_dir
            if needs_disk_load and effective_dir is None:
                effective_dir = Path(settings.SENTIMENT_MODEL_DIR)

            if self.session is None:
                model_path = effective_dir / "model.onnx"
                if not model_path.exists():
                    raise FileNotFoundError(
                        f"ONNX sentiment model not found at {model_path}. "
                        "Run scripts/export_onnx_model.py first."
                    )
                import onnxruntime as ort

                sess_options = None
                if hasattr(ort, "SessionOptions") and hasattr(ort, "GraphOptimizationLevel"):
                    sess_options = ort.SessionOptions()
                    sess_options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
                    sess_options.inter_op_num_threads = 1
                    sess_options.intra_op_num_threads = 1

                if sess_options is not None and "sess_options" in inspect.signature(ort.InferenceSession).parameters:
                    self.session = ort.InferenceSession(
                        str(model_path),
                        sess_options=sess_options,
                        providers=["CPUExecutionProvider"],
                    )
                else:
                    self.session = ort.InferenceSession(
                        str(model_path),
                        providers=["CPUExecutionProvider"],
                    )

            if self.tokenizer is None:
                from transformers import AutoTokenizer

                self.tokenizer = AutoTokenizer.from_pretrained(
                    str(effective_dir),
                    local_files_only=True,
                )

            if self._resolved_id2label is None:
                self._resolved_id2label = self._resolve_id2label(effective_dir)

    def _build_feed_dict(self, encoded) -> dict[str, np.ndarray]:
        encoded_items = dict(encoded.items())
        input_names = None
        if hasattr(self.session, "get_inputs"):
            try:
                input_names = {inp.name for inp in self.session.get_inputs()}
            except Exception:
                input_names = None

        if input_names:
            feed_dict = {
                name: np.asarray(encoded_items[name], dtype=np.int64)
                for name in input_names
                if name in encoded_items
            }
            if "token_type_ids" in input_names and "token_type_ids" not in feed_dict:
                feed_dict["token_type_ids"] = np.zeros_like(feed_dict["input_ids"])
            return feed_dict

        return {
            key: np.asarray(val, dtype=np.int64)
            for key, val in encoded_items.items()
        }

    def predict_batch(
        self,
        texts: list[str],
        progress_cb: Callable[[int, int], None] | None = None,
    ) -> list[tuple[str, float]]:
        if not texts:
            return []

        self._ensure_loaded()
        total = len(texts)
        # Stable sort by length minimizes padding waste on CPU ONNX batches without changing output order.
        sorted_indices = sorted(range(total), key=lambda idx: len(texts[idx]))
        ordered_results: list[tuple[str, float] | None] = [None] * total
        processed = 0

        for start in range(0, total, self.batch_size):
            batch_indices = sorted_indices[start : start + self.batch_size]
            batch = [texts[idx] for idx in batch_indices]
            encoded = self.tokenizer(
                batch,
                padding=True,
                truncation=True,
                max_length=self.max_length,
                return_tensors="np",
            )
            feed_dict = self._build_feed_dict(encoded)
            outputs = self.session.run(None, feed_dict)
            raw_logits = outputs[0] if isinstance(outputs, (list, tuple)) else outputs
            logits = np.asarray(raw_logits, dtype=np.float64)
            probs = _softmax(logits)
            pred_ids = np.argmax(probs, axis=-1)

            for row_idx, pred_id in enumerate(pred_ids):
                raw_label = self._resolved_id2label[int(pred_id)]
                label = _normalize_sentiment_label(raw_label)
                confidence = float(probs[row_idx, int(pred_id)])
                ordered_results[batch_indices[row_idx]] = (label, confidence)

            processed += len(batch_indices)
            if progress_cb is not None:
                progress_cb(processed, total)

        return [item for item in ordered_results if item is not None]


def _compute_top_keywords(df: pd.DataFrame, limit: int = 15) -> list[tuple[str, int]]:
    if "tokens_clean" not in df.columns or df.empty:
        return []
    counter: Counter[str] = Counter()
    for cell in df["tokens_clean"]:
        text = _coerce_str(cell)
        if not text:
            continue
        for token in text.split():
            if token:
                counter[token] += 1
    return counter.most_common(limit)


@lru_cache(maxsize=2)
def _get_default_sentiment_runner(model_dir_str: str) -> SentimentModelRunner:
    """Return a cached SentimentModelRunner bound to the resolved model directory."""
    return SentimentModelRunner(model_dir=model_dir_str)


def analyze_sentiment(
    clean_df: pd.DataFrame,
    runner: SentimentModelRunner | None = None,
    progress_cb: Callable[[int, int], None] | None = None,
) -> tuple[pd.DataFrame, dict, float]:
    """Run batch sentiment inference on un-stemmed normalized texts and compute summary metrics."""
    labeled_df = clean_df.copy()
    if labeled_df.empty:
        empty_df = pd.DataFrame(columns=LABELED_COLUMNS)
        empty_summary = {
            "counts": {label: 0 for label in SENTIMENT_LABELS},
            "percentages": {label: 0.0 for label in SENTIMENT_LABELS},
            "high_confidence_ratio": 0.0,
            "benchmark": dict(MODEL_BENCHMARK_METADATA),
            "top_keywords": [],
        }
        return empty_df, empty_summary, 0.0

    active_runner = runner or _get_default_sentiment_runner(
        str(Path(settings.SENTIMENT_MODEL_DIR).resolve())
    )
    texts = labeled_df["text_normalized"].fillna("").astype(str).tolist()
    if progress_cb is not None and "progress_cb" in inspect.signature(active_runner.predict_batch).parameters:
        predictions = active_runner.predict_batch(texts, progress_cb=progress_cb)
    else:
        predictions = active_runner.predict_batch(texts)

    if len(predictions) != len(labeled_df):
        raise RuntimeError(
            f"Sentiment runner returned {len(predictions)} predictions for {len(labeled_df)} rows."
        )

    sentiments = [label for label, _ in predictions]
    confidences = [round(float(conf), 4) for _, conf in predictions]

    labeled_df["sentiment"] = sentiments
    labeled_df["confidence_score"] = confidences

    total = len(labeled_df)
    counts = {label: sentiments.count(label) for label in SENTIMENT_LABELS}
    percentages = {
        label: round((counts[label] / total) * 100, 2)
        for label in SENTIMENT_LABELS
    }
    avg_confidence = round(sum(confidences) / total, 4)
    high_conf_count = sum(1 for conf in confidences if conf >= 0.80)
    high_confidence_ratio = round((high_conf_count / total) * 100, 2)

    sentiment_summary = {
        "counts": counts,
        "percentages": percentages,
        "high_confidence_ratio": high_confidence_ratio,
        "benchmark": dict(MODEL_BENCHMARK_METADATA),
        "top_keywords": _compute_top_keywords(labeled_df),
    }
    return labeled_df, sentiment_summary, avg_confidence
