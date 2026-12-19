from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
import re

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
from wordcloud import WordCloud

from analyzer.formatting import fmt_id_dec as _fmt_id_dec, fmt_id_int as _fmt_id_int
from analyzer.nlp import (
    CLEAN_COLUMNS,
    LABELED_COLUMNS,
    MODEL_BENCHMARK_METADATA,
    RAW_COLUMNS,
    SENTIMENT_LABELS,
    PreprocessingOutput,
)

CHART_DPI = 300

SENTIMENT_COLORS: dict[str, str] = {
    "Positif": "#059669",
    "Netral": "#64748B",
    "Negatif": "#DC2626",
}

PLATFORM_DISPLAY_NAMES: dict[str, str] = {
    "YOUTUBE": "YouTube",
    "PLAYSTORE": "Google Play Store",
}

_FALLBACK_WORD_RE = re.compile(r"[a-zA-Z0-9]+")
_CSV_TEXT_COLUMNS = frozenset(
    {"comment_id", "author", "text", "text_raw", "text_normalized", "tokens_clean"}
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
    raw_csv_path: str
    clean_csv_path: str | None
    labeled_csv_path: str | None
    chart_dist_png_path: str | None
    wordcloud_png_path: str | None
    bab4_summary: str
    top_keywords: list[tuple[str, int]]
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


def _write_utf8_bom_csv(
    df: pd.DataFrame,
    columns: list[str],
    dest: Path,
    author_map: dict[str, str] | None = None,
) -> None:
    normalized_df = df.reindex(columns=columns).copy()
    if author_map is not None and "author" in normalized_df.columns:
        normalized_df["author"] = normalized_df["author"].map(
            lambda val: _anonymize_author_value(val, author_map)
        )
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


def _render_wordcloud(word_freqs: Counter[str], dest: Path) -> bool:
    if not word_freqs:
        return False

    wc = WordCloud(
        width=1600,
        height=900,
        background_color="white",
        max_words=150,
        colormap="Dark2",
        random_state=42,
    ).generate_from_frequencies(dict(word_freqs))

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
            f"yang dapat dianalisis. Data mentah tetap tersedia pada berkas raw.csv."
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

    if top_keywords:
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
    """Export UTF-8-BOM CSVs, 300 DPI PNG chart/wordcloud, and summary with example comments."""
    root = Path(storage_root)
    job_dir = root / str(job_uuid)
    job_dir.mkdir(parents=True, exist_ok=True)

    author_map = _build_author_pseudonym_map(prep.raw_df, prep.clean_df, labeled_df)

    raw_csv_file = job_dir / "raw.csv"
    _write_utf8_bom_csv(prep.raw_df, RAW_COLUMNS, raw_csv_file, author_map=author_map)
    raw_csv_rel = _rel_posix(raw_csv_file, root)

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
            representative_comments=[],
        )
        return GeneratedAssets(
            raw_csv_path=raw_csv_rel,
            clean_csv_path=None,
            labeled_csv_path=None,
            chart_dist_png_path=None,
            wordcloud_png_path=None,
            bab4_summary=bab4_summary,
            top_keywords=[],
            representative_comments=[],
        )

    clean_csv_file = job_dir / "clean.csv"
    _write_utf8_bom_csv(prep.clean_df, CLEAN_COLUMNS, clean_csv_file, author_map=author_map)
    clean_csv_rel = _rel_posix(clean_csv_file, root)

    effective_labeled_df = labeled_df if labeled_df is not None else pd.DataFrame(columns=LABELED_COLUMNS)
    labeled_csv_file = job_dir / "labeled.csv"
    _write_utf8_bom_csv(effective_labeled_df, LABELED_COLUMNS, labeled_csv_file, author_map=author_map)
    labeled_csv_rel = _rel_posix(labeled_csv_file, root)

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

    wordcloud_file = job_dir / "wordcloud.png"
    wordcloud_written = _render_wordcloud(word_freqs, wordcloud_file)
    wordcloud_rel = _rel_posix(wordcloud_file, root) if wordcloud_written else None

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
        representative_comments=representative_comments,
    )

    return GeneratedAssets(
        raw_csv_path=raw_csv_rel,
        clean_csv_path=clean_csv_rel,
        labeled_csv_path=labeled_csv_rel,
        chart_dist_png_path=chart_rel,
        wordcloud_png_path=wordcloud_rel,
        bab4_summary=bab4_summary,
        top_keywords=top_keywords,
        representative_comments=representative_comments,
    )
