from collections import Counter
from dataclasses import dataclass, field
import math
from pathlib import Path
import re

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
from wordcloud import WordCloud

from analyzer.formatting import fmt_id_dec as _fmt_id_dec, fmt_id_int as _fmt_id_int
from analyzer.nlp import (
    FULL_CSV_COLUMNS,
    LABELED_COLUMNS,
    MODEL_BENCHMARK_METADATA,
    SENTIMENT_LABELS,
    PreprocessingOutput,
)

CHART_DPI = 300

SENTIMENT_COLORS: dict[str, str] = {
    "Positif": "#059669",
    "Netral": "#64748B",
    "Negatif": "#DC2626",
}

POSITIVE_WC_PALETTE: tuple[str, ...] = (
    "#064E3B",
    "#065F46",
    "#047857",
    "#059669",
    "#15803D",
)

NEGATIVE_WC_PALETTE: tuple[str, ...] = (
    "#7F1D1D",
    "#991B1B",
    "#B91C1C",
    "#DC2626",
    "#C2410C",
)

PLATFORM_DISPLAY_NAMES: dict[str, str] = {
    "YOUTUBE": "YouTube",
    "PLAYSTORE": "Google Play Store",
}

_FALLBACK_WORD_RE = re.compile(r"[a-zA-Z0-9]+")
_CLAUSE_SPLIT_RE = re.compile(r"[.!?;:\n,\(\)\[\]\"/|]+")
_PHRASE_TOKEN_RE = re.compile(r"[a-z0-9]+")

# Boundary words rejected at phrase edges (negations/intensifiers like 'tidak', 'belum', 'semoga', 'terima' stay allowed at start).
_PHRASE_START_STOPWORDS = frozenset(
    {
        "yang", "yg", "dan", "di", "ke", "dari", "ini", "itu", "nya", "untuk", "utk",
        "dengan", "dgn", "pada", "pd", "atau", "juga", "jg", "sih", "nih", "dong",
        "deh", "kok", "lah", "kah", "ya", "yah", "iya", "kalau", "kalo", "tapi", "tp",
        "karena", "krn", "adalah", "ada", "jadi", "buat", "oleh", "sebagai", "seperti",
        "dalam", "dlm", "bahwa", "agar", "biar", "supaya", "jika", "bila",
        "saat", "ketika", "padahal", "namun", "tetapi", "sedangkan", "serta", "pun",
        "saja", "aja", "doang", "cuma", "cuman", "nah", "kan", "tuh", "tu", "ni",
        "gitu", "gini", "begitu", "begini", "wkwk", "wkwkwk", "haha", "hahaha",
    }
)
_PHRASE_END_STOPWORDS = _PHRASE_START_STOPWORDS | frozenset(
    {
        "tidak", "tdk", "gak", "ga", "gk", "nggak", "ngga", "bukan", "bkn",
        "belum", "blm", "jangan", "kurang", "sangat", "semoga", "mau", "bisa",
        "harus", "akan", "sudah", "udah", "masih", "sedang", "pernah", "punya",
        "sama", "lebih", "paling", "terlalu", "banget", "bgt", "sekali",
        "pakai", "pake", "bikin", "ambil", "dapat", "dapet", "lihat", "liat",
        "bilang", "bahas",
    }
)
_PHRASE_PURE_FILLERS = _PHRASE_END_STOPWORDS | frozenset(
    {
        "orang", "banyak", "semua", "aku", "gue", "gw", "gua", "kamu", "lu", "lo",
        "kita", "kami", "mereka", "saya", "anda", "dia", "beliau", "min", "mimin",
        "bang", "mas", "mbak", "kak", "pak", "bu", "bos", "guys", "gaes", "bro",
    }
)
_CSV_TEXT_COLUMNS = frozenset(
    {
        "comment_id",
        "author",
        "published_at",
        "text",
        "text_raw",
        "status_prapemrosesan",
        "text_normalized",
        "tokens_clean",
        "sentiment",
    }
)
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def _sanitize_csv_cell(value: object) -> object:
    """Neutralize Excel CSV formula injection on text cells starting with =, +, -, @, tab, or CR."""
    if not isinstance(value, str) or not value:
        return value
    stripped = value.lstrip(" ")
    if value[0] in _FORMULA_PREFIXES or (stripped and stripped[0] in _FORMULA_PREFIXES):
        return f"'{value}"
    return value


@dataclass
class GeneratedAssets:
    full_csv_path: str
    raw_csv_path: str
    clean_csv_path: str | None
    labeled_csv_path: str | None
    chart_dist_png_path: str | None
    wordcloud_png_path: str | None
    wordcloud_pos_png_path: str | None
    wordcloud_neg_png_path: str | None
    bab4_summary: str
    top_keywords: list[tuple[str, int]]
    top_keywords_positive: list[tuple[str, int]] = field(default_factory=list)
    top_keywords_negative: list[tuple[str, int]] = field(default_factory=list)
    top_phrases_positive: list[tuple[str, int]] = field(default_factory=list)
    top_phrases_negative: list[tuple[str, int]] = field(default_factory=list)
    representative_comments: list[dict] = field(default_factory=list)


def _rel_posix(path: Path, storage_root: Path) -> str:
    return path.relative_to(storage_root).as_posix()


def _build_author_pseudonym_map(*frames: pd.DataFrame | None) -> dict[str, str]:
    """Map distinct non-empty author identifiers consistently to User_001, User_002, ... per job."""
    mapping: dict[str, str] = {}
    counter = 1
    for frame in frames:
        if frame is None or frame.empty or "author" not in frame.columns:
            continue
        for raw_val in frame["author"]:
            if pd.isna(raw_val):
                continue
            key = str(raw_val).strip()
            if not key:
                continue
            if key not in mapping:
                mapping[key] = f"User_{counter:03d}"
                counter += 1
    return mapping


def _anonymize_author_value(value: object, author_map: dict[str, str]) -> str:
    if value is None or (isinstance(value, float) and pd.isna(value)):
        return "Anonim"
    key = str(value).strip()
    if not key:
        return "Anonim"
    return author_map.get(key, "Anonim")


def _safe_str(value: object) -> str:
    if value is None:
        return ""
    try:
        if pd.isna(value):
            return ""
    except (TypeError, ValueError):
        return str(value)
    return str(value)


def _build_unified_pipeline_df(
    prep: PreprocessingOutput,
    labeled_df: pd.DataFrame | None,
    author_map: dict[str, str],
) -> pd.DataFrame:
    """Assemble 1 unified Stage 1 -> Stage 2 -> Stage 3 DataFrame preserving all extracted rows."""
    processed_lookup: dict[str, dict] = {}
    source_stage_df = labeled_df if (labeled_df is not None and not labeled_df.empty) else prep.clean_df
    if source_stage_df is not None and not source_stage_df.empty:
        for _, row in source_stage_df.iterrows():
            cid = _safe_str(row.get("comment_id"))
            if cid and cid not in processed_lookup:
                processed_lookup[cid] = {
                    "text_normalized": _safe_str(row.get("text_normalized")),
                    "tokens_clean": _safe_str(row.get("tokens_clean")),
                    "sentiment": _safe_str(row.get("sentiment")) if "sentiment" in source_stage_df.columns else "",
                    "confidence_score": (
                        row.get("confidence_score")
                        if ("confidence_score" in source_stage_df.columns and pd.notna(row.get("confidence_score")))
                        else ""
                    ),
                }

    has_explicit_statuses = len(prep.row_statuses) == len(prep.raw_df)
    seen_texts_fallback: set[str] = set()
    unified_rows: list[dict] = []

    for idx, (_, raw_row) in enumerate(prep.raw_df.iterrows()):
        cid = _safe_str(raw_row.get("comment_id"))
        raw_text = _safe_str(raw_row.get("text"))
        matched = processed_lookup.get(cid)

        if has_explicit_statuses:
            status = prep.row_statuses[idx]
        elif matched is not None:
            status = "Lolos Analisis"
        else:
            norm_key = " ".join(raw_text.lower().split())
            if norm_key and norm_key in seen_texts_fallback:
                status = "Duplikat"
            else:
                status = "Kosong/Noise"

        norm_key_track = " ".join(raw_text.lower().split())
        if norm_key_track:
            seen_texts_fallback.add(norm_key_track)

        unified_rows.append(
            {
                "comment_id": cid,
                "author": _anonymize_author_value(raw_row.get("author"), author_map),
                "published_at": _safe_str(raw_row.get("published_at")),
                "like_count": raw_row.get("like_count"),
                "rating": raw_row.get("rating"),
                "text_raw": raw_text,
                "status_prapemrosesan": status,
                "text_normalized": matched["text_normalized"] if matched else "",
                "tokens_clean": matched["tokens_clean"] if matched else "",
                "sentiment": matched["sentiment"] if matched else "",
                "confidence_score": matched["confidence_score"] if matched else "",
            }
        )

    return pd.DataFrame(unified_rows, columns=FULL_CSV_COLUMNS)


def _write_utf8_bom_csv(df: pd.DataFrame, columns: list[str], dest: Path) -> None:
    normalized_df = df.reindex(columns=columns).copy()
    for col in normalized_df.columns:
        if col in _CSV_TEXT_COLUMNS:
            normalized_df[col] = normalized_df[col].map(_sanitize_csv_cell)
    normalized_df.to_csv(dest, index=False, encoding="utf-8-sig")


def _extract_word_frequencies(prep: PreprocessingOutput) -> Counter[str]:
    tokens = [str(tok).strip().lower() for tok in prep.wordcloud_tokens if str(tok).strip()]
    if tokens:
        return Counter(tokens)

    if prep.clean_df.empty or "text_normalized" not in prep.clean_df.columns:
        return Counter()

    fallback_tokens: list[str] = []
    for raw_text in prep.clean_df["text_normalized"].dropna():
        fallback_tokens.extend(_FALLBACK_WORD_RE.findall(str(raw_text).lower()))
    return Counter(fallback_tokens)


def _extract_sentiment_word_frequencies(
    labeled_df: pd.DataFrame | None,
    sentiment_label: str,
) -> Counter[str]:
    """Extract clean keyword frequencies for a single sentiment class (Positif or Negatif)."""
    if labeled_df is None or labeled_df.empty or "sentiment" not in labeled_df.columns:
        return Counter()

    subset = labeled_df[labeled_df["sentiment"] == sentiment_label]
    if subset.empty:
        return Counter()

    tokens: list[str] = []
    if "tokens_clean" in subset.columns:
        for raw_tokens in subset["tokens_clean"].dropna():
            tokens.extend(tok.strip().lower() for tok in str(raw_tokens).split() if tok.strip())

    if tokens:
        return Counter(tokens)

    if "text_normalized" in subset.columns:
        fallback_tokens: list[str] = []
        for raw_text in subset["text_normalized"].dropna():
            fallback_tokens.extend(_FALLBACK_WORD_RE.findall(str(raw_text).lower()))
        return Counter(fallback_tokens)

    return Counter()


def _rank_contrastive_keywords(
    target_freqs: Counter[str],
    other_freqs: Counter[str],
    limit: int = 15,
) -> tuple[list[tuple[str, int]], Counter[str]]:
    """Rank keywords distinctive to target sentiment vs opposite sentiment, keeping exact raw counts."""
    if not target_freqs:
        return [], Counter()

    if not other_freqs:
        return target_freqs.most_common(limit), Counter(target_freqs)

    total_target = sum(target_freqs.values())
    total_other = sum(other_freqs.values())
    vocab_size = max(1, len(set(target_freqs.keys()) | set(other_freqs.keys())))

    positive_lift: list[tuple[float, int, str]] = []
    neutral_or_shared: list[tuple[float, int, str]] = []
    wc_weights: Counter[str] = Counter()

    for word, count_t in target_freqs.items():
        count_o = other_freqs.get(word, 0)
        p_t = (count_t + 1.0) / (total_target + vocab_size)
        p_o = (count_o + 1.0) / (total_other + vocab_size)
        log_lift = math.log(p_t / p_o)
        score = log_lift * math.log1p(count_t)
        if log_lift > 0.05:
            positive_lift.append((score, count_t, word))
            wc_weights[word] = max(1, int(round(count_t * (1.0 + min(log_lift, 3.0)))))
        else:
            neutral_or_shared.append((score, count_t, word))

    positive_lift.sort(key=lambda item: (item[0], item[1]), reverse=True)
    neutral_or_shared.sort(key=lambda item: (item[1], item[0]), reverse=True)

    selected: list[tuple[str, int]] = [(w, c) for _, c, w in positive_lift[:limit]]
    if len(selected) < limit:
        remaining = limit - len(selected)
        selected.extend((w, c) for _, c, w in neutral_or_shared[:remaining])

    if not wc_weights:
        wc_weights = Counter(target_freqs)
    elif len(wc_weights) < 10:
        for _, c, w in neutral_or_shared[:20]:
            wc_weights[w] = max(1, c)

    return selected, wc_weights


def _extract_clause_ngrams(text: str, min_n: int = 2, max_n: int = 5) -> set[str]:
    """Extract clean 2-to-5 word Indonesian phrases per comment without crossing punctuation."""
    phrases: set[str] = set()
    for clause in _CLAUSE_SPLIT_RE.split(text.lower()):
        tokens = _PHRASE_TOKEN_RE.findall(clause)
        n_toks = len(tokens)
        if n_toks < min_n:
            continue
        for size in range(min_n, min(max_n, n_toks) + 1):
            for start in range(0, n_toks - size + 1):
                window = tokens[start : start + size]
                if window[0] in _PHRASE_START_STOPWORDS or window[-1] in _PHRASE_END_STOPWORDS:
                    continue
                if any(len(tok) < 2 for tok in window):
                    continue
                if any(window[i] == window[i + 1] for i in range(size - 1)):
                    continue
                if all(tok in _PHRASE_PURE_FILLERS for tok in window):
                    continue
                phrases.add(" ".join(window))
    return phrases


def _extract_sentiment_phrases(
    labeled_df: pd.DataFrame | None,
    target_label: str,
    other_label: str,
    min_n: int = 2,
    max_n: int = 5,
    limit: int = 10,
) -> list[tuple[str, int]]:
    """Extract top recurring 2-to-5 word un-stemmed phrases distinctive to a sentiment class."""
    if labeled_df is None or labeled_df.empty:
        return []
    if "sentiment" not in labeled_df.columns or "text_normalized" not in labeled_df.columns:
        return []

    target_df = labeled_df[labeled_df["sentiment"] == target_label]
    if target_df.empty:
        return []

    target_counts: Counter[str] = Counter()
    for raw_text in target_df["text_normalized"].dropna():
        text = str(raw_text).strip()
        if not text:
            continue
        for phrase in _extract_clause_ngrams(text, min_n=min_n, max_n=max_n):
            target_counts[phrase] += 1

    if not target_counts:
        return []

    other_df = labeled_df[labeled_df["sentiment"] == other_label]
    other_counts: Counter[str] = Counter()
    if not other_df.empty:
        for raw_text in other_df["text_normalized"].dropna():
            text = str(raw_text).strip()
            if not text:
                continue
            for phrase in _extract_clause_ngrams(text, min_n=min_n, max_n=max_n):
                other_counts[phrase] += 1

    min_freq = 2 if len(target_df) >= 5 else 1
    candidates = [(phrase, cnt) for phrase, cnt in target_counts.items() if cnt >= min_freq]
    if not candidates and min_freq > 1:
        candidates = list(target_counts.items())

    total_t = max(1, len(target_df))
    total_o = max(1, len(other_df))

    def _phrase_score(item: tuple[str, int]) -> tuple[float, int, int]:
        phrase, cnt = item
        if other_df.empty:
            return (float(cnt), len(phrase.split()), cnt)
        o_cnt = other_counts.get(phrase, 0)
        rate_t = (cnt + 0.5) / (total_t + 1.0)
        rate_o = (o_cnt + 0.5) / (total_o + 1.0)
        lift = math.log(rate_t / rate_o)
        return (math.log1p(cnt) * (1.0 + max(-0.5, min(lift, 2.5))), cnt, len(phrase.split()))

    candidates.sort(key=_phrase_score, reverse=True)

    pruned: list[tuple[str, int]] = []
    top_pool = candidates[: max(60, limit * 6)]
    for phrase, cnt in top_pool:
        padded = f" {phrase} "
        subsumed = False
        for other_phrase, other_cnt in top_pool:
            if other_phrase == phrase or len(other_phrase) <= len(phrase):
                continue
            if padded in f" {other_phrase} " and other_cnt >= 0.7 * cnt:
                subsumed = True
                break
        if not subsumed:
            pruned.append((phrase, cnt))
        if len(pruned) >= limit:
            break

    return pruned


def _resolve_top_keywords(
    summary: dict | None,
    word_freqs: Counter[str],
    limit: int = 15,
) -> list[tuple[str, int]]:
    raw_keywords = (summary or {}).get("top_keywords")
    if raw_keywords:
        return [(str(word), int(freq)) for word, freq in raw_keywords[:limit]]
    return word_freqs.most_common(limit)


def _resolve_sentiment_stats(
    labeled_df: pd.DataFrame | None,
    summary: dict | None,
) -> tuple[dict[str, int], dict[str, float], float | None]:
    summary_dict = summary or {}
    raw_counts = summary_dict.get("counts")
    raw_percentages = summary_dict.get("percentages")
    high_conf_ratio = summary_dict.get("high_confidence_ratio")

    if isinstance(raw_counts, dict) and isinstance(raw_percentages, dict):
        counts = {label: int(raw_counts.get(label, 0)) for label in SENTIMENT_LABELS}
        percentages = {label: float(raw_percentages.get(label, 0.0)) for label in SENTIMENT_LABELS}
        return (
            counts,
            percentages,
            float(high_conf_ratio) if high_conf_ratio is not None else None,
        )

    counts = {label: 0 for label in SENTIMENT_LABELS}
    if labeled_df is not None and not labeled_df.empty and "sentiment" in labeled_df.columns:
        series_counts = labeled_df["sentiment"].value_counts().to_dict()
        for label in SENTIMENT_LABELS:
            counts[label] = int(series_counts.get(label, 0))

    total = sum(counts.values())
    percentages = {
        label: round((counts[label] / total) * 100, 2) if total > 0 else 0.0
        for label in SENTIMENT_LABELS
    }
    return counts, percentages, (float(high_conf_ratio) if high_conf_ratio is not None else None)


def _truncate_title(source_title: str, max_len: int = 64) -> str:
    clean_title = " ".join(str(source_title or "").split())
    if len(clean_title) <= max_len:
        return clean_title
    return f"{clean_title[: max_len - 3].rstrip()}..."


def _render_distribution_chart(
    counts: dict[str, int],
    percentages: dict[str, float],
    source_title: str,
    dest: Path,
) -> None:
    labels = list(SENTIMENT_LABELS)
    values = [counts[label] for label in labels]
    colors = [SENTIMENT_COLORS[label] for label in labels]

    fig, ax = plt.subplots(figsize=(8.5, 5.2), facecolor="white")
    try:
        ax.set_facecolor("white")
        bars = ax.bar(labels, values, color=colors, width=0.52, zorder=3)

        max_val = max(values) if values else 0
        y_ceiling = max(1, int(max_val * 1.24) + 1)
        ax.set_ylim(0, y_ceiling)

        ax.yaxis.grid(True, linestyle="--", alpha=0.5, color="#CBD5E1", zorder=0)
        ax.set_axisbelow(True)
        ax.spines["top"].set_visible(False)
        ax.spines["right"].set_visible(False)
        ax.spines["left"].set_color("#94A3B8")
        ax.spines["bottom"].set_color("#94A3B8")

        ax.set_xlabel("Kategori Sentimen", fontsize=11, fontweight="bold", color="#1E293B", labelpad=10)
        ax.set_ylabel("Jumlah Komentar", fontsize=11, fontweight="bold", color="#1E293B", labelpad=10)

        subtitle = _truncate_title(source_title)
        title = "Distribusi Sentimen Komentar"
        if subtitle:
            title = f"{title}\n{subtitle}"
        ax.set_title(title, fontsize=13, fontweight="bold", color="#0F172A", pad=14)

        offset = max(0.02 * y_ceiling, 0.05)
        for bar, label in zip(bars, labels):
            height = bar.get_height()
            pct = percentages.get(label, 0.0)
            ax.text(
                bar.get_x() + bar.get_width() / 2,
                height + offset,
                f"{_fmt_id_int(int(height))} ({_fmt_id_dec(pct)}%)",
                ha="center",
                va="bottom",
                fontsize=10,
                fontweight="bold",
                color="#0F172A",
            )

        fig.tight_layout()
        fig.savefig(dest, dpi=CHART_DPI, bbox_inches="tight", facecolor="white")
    finally:
        plt.close(fig)


def _palette_color_func(palette: tuple[str, ...]):
    def _color(word, font_size, position, orientation, random_state=None, **kwargs):
        idx = abs(hash(word)) % len(palette)
        return palette[idx]

    return _color


def _render_wordcloud(
    word_freqs: Counter[str],
    dest: Path,
    palette: tuple[str, ...] | None = None,
) -> bool:
    if not word_freqs:
        return False

    wc_kwargs = {
        "width": 1600,
        "height": 900,
        "background_color": "white",
        "max_words": 150,
        "random_state": 42,
    }
    if palette:
        wc_kwargs["color_func"] = _palette_color_func(palette)
    else:
        wc_kwargs["colormap"] = "Dark2"

    wc = WordCloud(**wc_kwargs).generate_from_frequencies(dict(word_freqs))

    fig, ax = plt.subplots(figsize=(10, 5.625), facecolor="white")
    try:
        ax.imshow(wc, interpolation="bilinear")
        ax.axis("off")
        fig.tight_layout(pad=0.2)
        fig.savefig(dest, dpi=CHART_DPI, bbox_inches="tight", pad_inches=0.1, facecolor="white")
    finally:
        plt.close(fig)

    return True


def _format_platform(platform: str) -> str:
    key = str(platform or "").strip().upper()
    return PLATFORM_DISPLAY_NAMES.get(key, str(platform or "platform sumber"))


def _truncate_comment(text: str, max_len: int = 220) -> str:
    compact = " ".join(str(text or "").split())
    if len(compact) <= max_len:
        return compact
    return compact[: max_len - 3].rstrip() + "..."


def _select_representative_comments(
    labeled_df: pd.DataFrame | None,
    dominant_labels: list[str],
    limit: int = 3,
) -> list[dict]:
    """Select highest-confidence real comment examples representing the dominant sentiment(s)."""
    if labeled_df is None or labeled_df.empty or not dominant_labels:
        return []
    if "sentiment" not in labeled_df.columns or "text_raw" not in labeled_df.columns:
        return []

    per_label_quota = limit if len(dominant_labels) == 1 else max(1, (limit + 1) // len(dominant_labels))
    max_total = limit if len(dominant_labels) == 1 else min(4, per_label_quota * len(dominant_labels))
    selected: list[dict] = []
    seen_texts: set[str] = set()

    for label in dominant_labels:
        subset = labeled_df[labeled_df["sentiment"] == label]
        if subset.empty:
            continue

        candidates: list[tuple[int, float, str]] = []
        for _, row in subset.iterrows():
            raw = _truncate_comment(row.get("text_raw", ""))
            if not raw:
                continue
            conf_raw = row.get("confidence_score")
            conf = float(conf_raw) if pd.notna(conf_raw) else 0.0
            # Prefer informative comments (>= 15 chars) ahead of one-word replies.
            informative_rank = 1 if len(raw) >= 15 else 0
            candidates.append((informative_rank, conf, raw))

        candidates.sort(key=lambda item: (item[0], item[1]), reverse=True)
        taken_for_label = 0
        for _, conf, raw in candidates:
            dedup_key = raw.lower()
            if dedup_key in seen_texts:
                continue
            seen_texts.add(dedup_key)
            selected.append(
                {
                    "sentiment": label,
                    "text": raw,
                    "confidence_score": round(conf, 4),
                }
            )
            taken_for_label += 1
            if taken_for_label >= per_label_quota or len(selected) >= max_total:
                break
        if len(selected) >= max_total:
            break

    return selected


def _build_bab4_summary(
    platform: str,
    source_title: str,
    prep: PreprocessingOutput,
    counts: dict[str, int] | None,
    percentages: dict[str, float] | None,
    high_confidence_ratio: float | None,
    avg_confidence: float | None,
    top_keywords: list[tuple[str, int]],
    top_keywords_positive: list[tuple[str, int]] | None = None,
    top_keywords_negative: list[tuple[str, int]] | None = None,
    top_phrases_positive: list[tuple[str, int]] | None = None,
    top_phrases_negative: list[tuple[str, int]] | None = None,
    representative_comments: list[dict] | None = None,
) -> str:
    platform_label = _format_platform(platform)
    title_label = " ".join(str(source_title or "").split()) or "Sumber Data Terpilih"

    if prep.clean_count == 0:
        return (
            f"Dari platform {platform_label} untuk \"{title_label}\", ditarik sebanyak "
            f"{_fmt_id_int(prep.raw_count)} komentar mentah. Setelah pembersihan teks, seluruh komentar "
            f"tereliminasi ({_fmt_id_int(prep.duplicate_removed_count)} duplikat dan "
            f"{_fmt_id_int(prep.empty_removed_count)} kosong/noise), sehingga tidak ada komentar bersih "
            f"yang dapat dianalisis. Seluruh catatan tahap awal tetap tersedia pada berkas hasil_analisis.csv."
        )

    resolved_counts = counts or {label: 0 for label in SENTIMENT_LABELS}
    resolved_pct = percentages or {label: 0.0 for label in SENTIMENT_LABELS}
    max_count = max(resolved_counts.values())
    top_labels = [lbl for lbl in SENTIMENT_LABELS if resolved_counts[lbl] == max_count]
    if len(top_labels) == 1:
        dominance_clause = f"mayoritas komentar bersentimen {top_labels[0]}"
        example_heading = f"Contoh komentar {top_labels[0].lower()}:"
    elif len(top_labels) == 2:
        joined = f"{top_labels[0]} dan {top_labels[1]}"
        dominance_clause = f"proporsi sentimen dominan seimbang antara {joined}"
        example_heading = f"Contoh komentar ({joined}):"
    else:
        joined = f"{', '.join(top_labels[:-1])}, dan {top_labels[-1]}"
        dominance_clause = f"proporsi sentimen seimbang antara {joined}"
        example_heading = f"Contoh komentar ({joined}):"

    kw_parts: list[str] = []
    if top_keywords_positive:
        pos_preview = ", ".join(f'"{w}" ({_fmt_id_int(f)})' for w, f in top_keywords_positive[:5])
        kw_parts.append(f"Kata kunci dominan pada komentar Positif: {pos_preview}.")
    if top_keywords_negative:
        neg_preview = ", ".join(f'"{w}" ({_fmt_id_int(f)})' for w, f in top_keywords_negative[:5])
        kw_parts.append(f"Kata kunci dominan pada komentar Negatif: {neg_preview}.")
    if top_phrases_positive:
        pos_ph = ", ".join(f'"{p}" ({_fmt_id_int(f)}x)' for p, f in top_phrases_positive[:3])
        kw_parts.append(f"Frasa Positif yang sering muncul: {pos_ph}.")
    if top_phrases_negative:
        neg_ph = ", ".join(f'"{p}" ({_fmt_id_int(f)}x)' for p, f in top_phrases_negative[:3])
        kw_parts.append(f"Frasa Negatif yang sering muncul: {neg_ph}.")
    if kw_parts:
        keyword_sentence = " ".join(kw_parts)
    elif top_keywords:
        kw_preview = ", ".join(f'"{word}" ({_fmt_id_int(freq)})' for word, freq in top_keywords[:5])
        keyword_sentence = f"Kata kunci yang paling sering muncul: {kw_preview}."
    else:
        keyword_sentence = "Tidak ditemukan kata kunci representatif setelah penyaringan stopwords."

    conf_val = float(avg_confidence) if avg_confidence is not None else 0.0
    benchmark_dataset = MODEL_BENCHMARK_METADATA["dataset"]
    benchmark_acc = float(MODEL_BENCHMARK_METADATA["accuracy"])
    benchmark_f1 = float(MODEL_BENCHMARK_METADATA["f1_macro"])
    model_name = MODEL_BENCHMARK_METADATA["model_name"]

    high_conf_note = ""
    if high_confidence_ratio is not None:
        high_conf_note = (
            f" dengan proporsi keyakinan tinggi (>= 0,80) sebesar {_fmt_id_dec(high_confidence_ratio)}%"
        )

    base_summary = (
        f"Ringkasan analisis sentimen {platform_label} untuk \"{title_label}\": dari "
        f"{_fmt_id_int(prep.raw_count)} komentar mentah, diperoleh {_fmt_id_int(prep.clean_count)} "
        f"komentar bersih setelah membuang {_fmt_id_int(prep.duplicate_removed_count)} duplikat dan "
        f"{_fmt_id_int(prep.empty_removed_count)} komentar kosong/noise. "
        f"Hasil analisis menunjukkan {dominance_clause}, dengan rincian Positif "
        f"{_fmt_id_int(resolved_counts['Positif'])} ({_fmt_id_dec(resolved_pct['Positif'])}%), "
        f"Netral {_fmt_id_int(resolved_counts['Netral'])} ({_fmt_id_dec(resolved_pct['Netral'])}%), "
        f"dan Negatif {_fmt_id_int(resolved_counts['Negatif'])} ({_fmt_id_dec(resolved_pct['Negatif'])}%). "
        f"{keyword_sentence} "
        f"Rata-rata confidence score model ({model_name}, acuan {benchmark_dataset} "
        f"{_fmt_id_dec(benchmark_acc)}% Accuracy / {_fmt_id_dec(benchmark_f1)}% F1-Macro) sebesar "
        f"{_fmt_id_dec(conf_val, 4)} ({_fmt_id_dec(conf_val * 100)}%){high_conf_note}."
    )

    examples = representative_comments or []
    if not examples:
        return base_summary

    example_lines = []
    for item in examples:
        quote_text = str(item.get("text", "")).strip()
        if not quote_text:
            continue
        if len(top_labels) > 1 and item.get("sentiment"):
            example_lines.append(f'- [{item["sentiment"]}] "{quote_text}"')
        else:
            example_lines.append(f'- "{quote_text}"')

    if not example_lines:
        return base_summary
    return f"{base_summary}\n\n{example_heading}\n" + "\n".join(example_lines)


def generate_job_assets(
    job_uuid: str,
    platform: str,
    source_title: str,
    prep: PreprocessingOutput,
    labeled_df: pd.DataFrame | None,
    summary: dict | None,
    avg_confidence: float | None,
    storage_root: Path,
) -> GeneratedAssets:
    """Export 1 unified end-to-end UTF-8-BOM CSV, 300 DPI chart, and Pos/Neg Word Clouds."""
    root = Path(storage_root)
    job_dir = root / str(job_uuid)
    job_dir.mkdir(parents=True, exist_ok=True)

    author_map = _build_author_pseudonym_map(prep.raw_df, prep.clean_df, labeled_df)

    effective_labeled_df = (
        labeled_df if (labeled_df is not None and not labeled_df.empty) else pd.DataFrame(columns=LABELED_COLUMNS)
    )
    unified_df = _build_unified_pipeline_df(prep, effective_labeled_df if prep.clean_count > 0 else None, author_map)
    full_csv_file = job_dir / "hasil_analisis.csv"
    _write_utf8_bom_csv(unified_df, FULL_CSV_COLUMNS, full_csv_file)
    full_csv_rel = _rel_posix(full_csv_file, root)

    if prep.clean_count == 0:
        bab4_summary = _build_bab4_summary(
            platform=platform,
            source_title=source_title,
            prep=prep,
            counts=None,
            percentages=None,
            high_confidence_ratio=None,
            avg_confidence=None,
            top_keywords=[],
            top_keywords_positive=[],
            top_keywords_negative=[],
            representative_comments=[],
        )
        return GeneratedAssets(
            full_csv_path=full_csv_rel,
            raw_csv_path="",
            clean_csv_path=None,
            labeled_csv_path=full_csv_rel,
            chart_dist_png_path=None,
            wordcloud_png_path=None,
            wordcloud_pos_png_path=None,
            wordcloud_neg_png_path=None,
            bab4_summary=bab4_summary,
            top_keywords=[],
            top_keywords_positive=[],
            top_keywords_negative=[],
            representative_comments=[],
        )

    counts, percentages, high_conf_ratio = _resolve_sentiment_stats(effective_labeled_df, summary)

    chart_file = job_dir / "chart_distribution.png"
    _render_distribution_chart(
        counts=counts,
        percentages=percentages,
        source_title=source_title,
        dest=chart_file,
    )
    chart_rel = _rel_posix(chart_file, root)

    word_freqs = _extract_word_frequencies(prep)
    top_keywords = _resolve_top_keywords(summary, word_freqs)

    pos_freqs = _extract_sentiment_word_frequencies(effective_labeled_df, "Positif")
    neg_freqs = _extract_sentiment_word_frequencies(effective_labeled_df, "Negatif")
    top_keywords_positive, pos_wc_freqs = _rank_contrastive_keywords(pos_freqs, neg_freqs, limit=15)
    top_keywords_negative, neg_wc_freqs = _rank_contrastive_keywords(neg_freqs, pos_freqs, limit=15)
    top_phrases_positive = _extract_sentiment_phrases(effective_labeled_df, "Positif", "Negatif", limit=10)
    top_phrases_negative = _extract_sentiment_phrases(effective_labeled_df, "Negatif", "Positif", limit=10)

    wc_pos_file = job_dir / "wordcloud_positive.png"
    wc_pos_written = _render_wordcloud(pos_wc_freqs, wc_pos_file, palette=POSITIVE_WC_PALETTE)
    wc_pos_rel = _rel_posix(wc_pos_file, root) if wc_pos_written else None

    wc_neg_file = job_dir / "wordcloud_negative.png"
    wc_neg_written = _render_wordcloud(neg_wc_freqs, wc_neg_file, palette=NEGATIVE_WC_PALETTE)
    wc_neg_rel = _rel_posix(wc_neg_file, root) if wc_neg_written else None

    effective_avg_conf = avg_confidence
    if effective_avg_conf is None and "confidence_score" in effective_labeled_df.columns and not effective_labeled_df.empty:
        effective_avg_conf = float(effective_labeled_df["confidence_score"].mean())

    max_count = max(counts.values()) if counts else 0
    dominant_labels = [lbl for lbl in SENTIMENT_LABELS if counts.get(lbl, 0) == max_count and max_count > 0]
    representative_comments = _select_representative_comments(effective_labeled_df, dominant_labels)

    bab4_summary = _build_bab4_summary(
        platform=platform,
        source_title=source_title,
        prep=prep,
        counts=counts,
        percentages=percentages,
        high_confidence_ratio=high_conf_ratio,
        avg_confidence=effective_avg_conf,
        top_keywords=top_keywords,
        top_keywords_positive=top_keywords_positive,
        top_keywords_negative=top_keywords_negative,
        top_phrases_positive=top_phrases_positive,
        top_phrases_negative=top_phrases_negative,
        representative_comments=representative_comments,
    )

    return GeneratedAssets(
        full_csv_path=full_csv_rel,
        raw_csv_path="",
        clean_csv_path=None,
        labeled_csv_path=full_csv_rel,
        chart_dist_png_path=chart_rel,
        wordcloud_png_path=None,
        wordcloud_pos_png_path=wc_pos_rel,
        wordcloud_neg_png_path=wc_neg_rel,
        bab4_summary=bab4_summary,
        top_keywords=top_keywords,
        top_keywords_positive=top_keywords_positive,
        top_keywords_negative=top_keywords_negative,
        top_phrases_positive=top_phrases_positive,
        top_phrases_negative=top_phrases_negative,
        representative_comments=representative_comments,
    )
