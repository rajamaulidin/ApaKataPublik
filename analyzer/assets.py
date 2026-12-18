from collections import Counter
from dataclasses import dataclass
from pathlib import Path
import re

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import pandas as pd
from wordcloud import WordCloud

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


def _fmt_id_int(value: int) -> str:
    return f"{int(value):,}".replace(",", ".")


def _fmt_id_dec(value: float, places: int = 2) -> str:
    return f"{float(value):.{places}f}".replace(".", ",")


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


def _rel_posix(path: Path, storage_root: Path) -> str:
    return path.relative_to(storage_root).as_posix()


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


def _build_bab4_summary(
    platform: str,
    source_title: str,
    prep: PreprocessingOutput,
    counts: dict[str, int] | None,
    percentages: dict[str, float] | None,
    high_confidence_ratio: float | None,
    avg_confidence: float | None,
    top_keywords: list[tuple[str, int]],
) -> str:
    platform_label = _format_platform(platform)
    title_label = " ".join(str(source_title or "").split()) or "Sumber Data Terpilih"

    if prep.clean_count == 0:
        return (
            f"Berdasarkan hasil ekstraksi komentar pada platform {platform_label} dengan judul "
            f'"{title_label}", diperoleh sebanyak {_fmt_id_int(prep.raw_count)} komentar mentah. '
            f"Setelah melalui tahap pembersihan dan prapemrosesan teks, seluruh komentar "
            f"tereliminasi karena terdiri atas {_fmt_id_int(prep.duplicate_removed_count)} komentar duplikat "
            f"dan {_fmt_id_int(prep.empty_removed_count)} komentar kosong atau noise (seperti tautan, mention, "
            f"atau karakter non-informatif), sehingga jumlah data bersih yang tersisa adalah 0 komentar. "
            f"Oleh karena itu, proses pelabelan sentimen, pembuatan grafik distribusi, serta Word Cloud "
            f"tidak dapat dijalankan, dan data mentah tetap terdokumentasi pada berkas raw.csv."
        )

    resolved_counts = counts or {label: 0 for label in SENTIMENT_LABELS}
    resolved_pct = percentages or {label: 0.0 for label in SENTIMENT_LABELS}
    max_count = max(resolved_counts.values())
    top_labels = [lbl for lbl in SENTIMENT_LABELS if resolved_counts[lbl] == max_count]
    if len(top_labels) == 1:
        dominance_clause = f"sentimen {top_labels[0]} merupakan kategori yang paling dominan"
    elif len(top_labels) == 2:
        joined = f"{top_labels[0]} dan {top_labels[1]}"
        dominance_clause = f"terdapat proporsi seimbang pada kategori dominan ({joined})"
    else:
        joined = f"{', '.join(top_labels[:-1])}, dan {top_labels[-1]}"
        dominance_clause = f"terdapat proporsi seimbang pada kategori dominan ({joined})"

    if top_keywords:
        kw_preview = ", ".join(f'"{word}" ({_fmt_id_int(freq)})' for word, freq in top_keywords[:5])
        keyword_sentence = f"Kata kunci yang paling dominan muncul dalam korpus bersih meliputi {kw_preview}."
    else:
        keyword_sentence = (
            "Tidak ditemukan kata kunci representatif setelah penyaringan stopwords dan simbol."
        )

    conf_val = float(avg_confidence) if avg_confidence is not None else 0.0
    benchmark_dataset = MODEL_BENCHMARK_METADATA["dataset"]
    benchmark_acc = float(MODEL_BENCHMARK_METADATA["accuracy"])
    benchmark_f1 = float(MODEL_BENCHMARK_METADATA["f1_macro"])
    model_name = MODEL_BENCHMARK_METADATA["model_name"]

    high_conf_note = ""
    if high_confidence_ratio is not None:
        high_conf_note = (
            f" dengan proporsi prediksi berkeyakinan tinggi (>= 0,80) sebesar "
            f"{_fmt_id_dec(high_confidence_ratio)}%"
        )

    return (
        f"Berdasarkan proses ekstraksi data pada platform {platform_label} untuk sumber "
        f'"{title_label}", berhasil dikumpulkan sebanyak {_fmt_id_int(prep.raw_count)} komentar mentah. '
        f"Pada tahap prapemrosesan data, dilakukan penghapusan terhadap {_fmt_id_int(prep.duplicate_removed_count)} "
        f"komentar duplikat dan {_fmt_id_int(prep.empty_removed_count)} komentar kosong/noise, sehingga diperoleh "
        f"{_fmt_id_int(prep.clean_count)} komentar bersih yang siap dianalisis. "
        f"Hasil klasifikasi sentimen menunjukkan bahwa {dominance_clause}, dengan rincian "
        f"sentimen Positif sebanyak {_fmt_id_int(resolved_counts['Positif'])} "
        f"komentar ({_fmt_id_dec(resolved_pct['Positif'])}%), sentimen Netral sebanyak {_fmt_id_int(resolved_counts['Netral'])} "
        f"komentar ({_fmt_id_dec(resolved_pct['Netral'])}%), dan sentimen Negatif sebanyak "
        f"{_fmt_id_int(resolved_counts['Negatif'])} komentar ({_fmt_id_dec(resolved_pct['Negatif'])}%). "
        f"{keyword_sentence} "
        f"Pelabelan dilakukan menggunakan model {model_name} dengan rata-rata confidence score "
        f"sebesar {_fmt_id_dec(conf_val, 4)} ({_fmt_id_dec(conf_val * 100)}%){high_conf_note}. "
        f"Sebagai acuan metodologis, model ini memiliki skor benchmark resmi pada dataset "
        f"{benchmark_dataset} sebesar {_fmt_id_dec(benchmark_acc)}% (Accuracy) dan {_fmt_id_dec(benchmark_f1)}% "
        f"(F1-Macro), sedangkan keandalan pada data komentar baru ini dievaluasi melalui distribusi "
        f"confidence score karena tidak tersedia label ground truth."
    )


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
    """Export UTF-8-BOM CSVs, 300 DPI PNG chart/wordcloud, and Bab 4 summary."""
    root = Path(storage_root)
    job_dir = root / str(job_uuid)
    job_dir.mkdir(parents=True, exist_ok=True)

    raw_csv_file = job_dir / "raw.csv"
    _write_utf8_bom_csv(prep.raw_df, RAW_COLUMNS, raw_csv_file)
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
        )
        return GeneratedAssets(
            raw_csv_path=raw_csv_rel,
            clean_csv_path=None,
            labeled_csv_path=None,
            chart_dist_png_path=None,
            wordcloud_png_path=None,
            bab4_summary=bab4_summary,
            top_keywords=[],
        )

    clean_csv_file = job_dir / "clean.csv"
    _write_utf8_bom_csv(prep.clean_df, CLEAN_COLUMNS, clean_csv_file)
    clean_csv_rel = _rel_posix(clean_csv_file, root)

    effective_labeled_df = labeled_df if labeled_df is not None else pd.DataFrame(columns=LABELED_COLUMNS)
    labeled_csv_file = job_dir / "labeled.csv"
    _write_utf8_bom_csv(effective_labeled_df, LABELED_COLUMNS, labeled_csv_file)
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

    bab4_summary = _build_bab4_summary(
        platform=platform,
        source_title=source_title,
        prep=prep,
        counts=counts,
        percentages=percentages,
        high_confidence_ratio=high_conf_ratio,
        avg_confidence=effective_avg_conf,
        top_keywords=top_keywords,
    )

    return GeneratedAssets(
        raw_csv_path=raw_csv_rel,
        clean_csv_path=clean_csv_rel,
        labeled_csv_path=labeled_csv_rel,
        chart_dist_png_path=chart_rel,
        wordcloud_png_path=wordcloud_rel,
        bab4_summary=bab4_summary,
        top_keywords=top_keywords,
    )
