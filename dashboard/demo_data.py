"""Static realistic Indonesian demo dataset for the public /demo/ preview page (no login required)."""

from __future__ import annotations

from analyzer.nlp import MODEL_BENCHMARK_METADATA, SENTIMENT_LABELS
from analyzer.thesis import build_thesis_drafts

DEMO_SOURCE_TITLE = "Contoh Studi Kasus: Ulasan Aplikasi Mobile Banking Nasional (Mode Demo)"
DEMO_PLATFORM = "PLAYSTORE"
DEMO_PLATFORM_LABEL = "Google Play Store"
DEMO_SORT_ORDER = "NEWEST"

DEMO_RAW_COUNT = 1250
DEMO_DUP_REMOVED = 24
DEMO_EMPTY_REMOVED = 42
DEMO_CLEAN_COUNT = 1184

DEMO_COUNTS = {
    "Positif": 712,
    "Netral": 225,
    "Negatif": 247,
}

DEMO_PERCENTAGES = {
    "Positif": 60.14,
    "Netral": 19.00,
    "Negatif": 20.86,
}

DEMO_AVG_CONFIDENCE = 0.9084
DEMO_HIGH_CONF_RATIO = 87.42

DEMO_TOP_KEYWORDS_POSITIVE: list[tuple[str, int]] = [
    ("mudah", 241),
    ("cepat", 215),
    ("transaksi", 204),
    ("transfer", 168),
    ("qris", 154),
    ("bantu", 136),
    ("lancar", 118),
    ("praktis", 97),
    ("aman", 89),
    ("stabil", 76),
    ("bersih", 68),
    ("nyaman", 61),
]

DEMO_TOP_KEYWORDS_NEGATIVE: list[tuple[str, int]] = [
    ("login", 96),
    ("kendala", 84),
    ("error", 79),
    ("lambat", 72),
    ("otp", 65),
    ("update", 63),
    ("gagal", 58),
    ("loading", 51),
    ("saldo", 47),
    ("jaringan", 42),
    ("ribet", 37),
    ("keluar", 31),
]

DEMO_TOP_PHRASES_POSITIVE: list[tuple[str, int]] = [
    ("sangat membantu transaksi harian", 64),
    ("bayar qris cepat", 58),
    ("transfer antarbank lancar", 49),
    ("tampilan bersih dan mudah", 41),
    ("verifikasi biometrik praktis", 33),
    ("tidak pernah gagal transaksi", 27),
]

DEMO_TOP_PHRASES_NEGATIVE: list[tuple[str, int]] = [
    ("login sidik jari lama", 44),
    ("otp terlambat masuk", 39),
    ("habis update sering error", 35),
    ("loading aplikasi lambat", 29),
    ("gagal transaksi jam sibuk", 24),
    ("kendala jaringan terus", 19),
]

DEMO_TOP_KEYWORDS: list[tuple[str, int]] = [
    ("mudah", 241),
    ("cepat", 215),
    ("transaksi", 204),
    ("transfer", 168),
    ("qris", 154),
    ("bantu", 136),
    ("lancar", 118),
    ("login", 96),
    ("kendala", 84),
    ("error", 79),
]

DEMO_REPRESENTATIVE_COMMENTS: list[dict] = [
    {
        "sentiment": "Positif",
        "tone": "positive",
        "text": (
            "Sangat membantu untuk transaksi harian dan bayar QRIS di warung. "
            "Tampilan barunya juga bersih, cepat dibuka, dan mutasi rekening langsung muncul."
        ),
        "confidence_score": 0.9742,
        "confidence_pct": "97,42%",
    },
    {
        "sentiment": "Positif",
        "tone": "positive",
        "text": (
            "Setelah pembaruan terakhir proses transfer antarbank jauh lebih lancar "
            "dan verifikasi biometrik terasa praktis saat terburu-buru."
        ),
        "confidence_score": 0.9618,
        "confidence_pct": "96,18%",
    },
    {
        "sentiment": "Positif",
        "tone": "positive",
        "text": (
            "Fitur catatan pengeluaran bulanan sangat berguna buat mahasiswa mengatur uang saku. "
            "Sejauh ini stabil dan tidak pernah gagal transaksi."
        ),
        "confidence_score": 0.9524,
        "confidence_pct": "95,24%",
    },
]

DEMO_CSV_PREVIEW_ROWS: list[dict] = [
    {
        "comment_id": "gp_demo_001",
        "author": "User_001",
        "text_raw": "Sangat membantu utk transaksi harian & bayar QRIS, tampilannya bersih bgt!",
        "status_prapemrosesan": "Lolos Analisis",
        "text_normalized": "sangat membantu untuk transaksi harian dan bayar qris tampilannya bersih banget",
        "tokens_clean": "bantu transaksi hari bayar qris tampil bersih",
        "sentiment": "Positif",
        "tone": "positive",
        "confidence_score": "0,9742",
    },
    {
        "comment_id": "gp_demo_002",
        "author": "User_002",
        "text_raw": "Habis update kemarin kok login pake sidik jari sering loading lama ya min?",
        "status_prapemrosesan": "Lolos Analisis",
        "text_normalized": "habis update kemarin kok login pakai sidik jari sering loading lama ya admin",
        "tokens_clean": "update login sidik jari loading lama",
        "sentiment": "Negatif",
        "tone": "negative",
        "confidence_score": "0,9415",
    },
    {
        "comment_id": "gp_demo_003",
        "author": "User_003",
        "text_raw": "Min mau tanya batas maksimal transfer harian untuk kartu debit silver berapa ya?",
        "status_prapemrosesan": "Lolos Analisis",
        "text_normalized": "admin mau tanya batas maksimal transfer harian untuk kartu debit silver berapa ya",
        "tokens_clean": "tanya batas maksimal transfer hari kartu debit",
        "sentiment": "Netral",
        "tone": "neutral",
        "confidence_score": "0,8930",
    },
    {
        "comment_id": "gp_demo_004",
        "author": "User_004",
        "text_raw": "Tolong perbaiki kendala OTP yang kadang terlambat masuk saat jam sibuk.",
        "status_prapemrosesan": "Lolos Analisis",
        "text_normalized": "tolong perbaiki kendala otp yang kadang terlambat masuk saat jam sibuk",
        "tokens_clean": "baik kendala otp lambat masuk jam sibuk",
        "sentiment": "Negatif",
        "tone": "negative",
        "confidence_score": "0,9287",
    },
    {
        "comment_id": "gp_demo_005",
        "author": "User_005",
        "text_raw": "😂😂😂",
        "status_prapemrosesan": "Kosong/Noise",
        "text_normalized": "-",
        "tokens_clean": "-",
        "sentiment": "-",
        "tone": "neutral",
        "confidence_score": "-",
    },
]

DEMO_SUMMARY_TEXT = (
    'Ringkasan analisis sentimen Google Play Store untuk '
    f'"{DEMO_SOURCE_TITLE}": dari 1.250 komentar mentah, diperoleh 1.184 komentar bersih '
    'setelah membuang 24 duplikat dan 42 komentar kosong/noise. Hasil analisis menunjukkan '
    'mayoritas komentar bersentimen Positif, dengan rincian Positif 712 (60,14%), Netral 225 '
    '(19,00%), dan Negatif 247 (20,86%). Kata kunci dominan pada komentar Positif: "mudah" (241), '
    '"cepat" (215), "transaksi" (204), "transfer" (168), "qris" (154). Kata kunci dominan pada '
    'komentar Negatif: "login" (96), "kendala" (84), "error" (79), "lambat" (72), "otp" (65). '
    f'Rata-rata confidence score model ({MODEL_BENCHMARK_METADATA["model_name"]}, acuan '
    f'{MODEL_BENCHMARK_METADATA["dataset"]} 93,20% Accuracy / 91,02% F1-Macro) sebesar 0,9084 '
    '(90,84%) dengan proporsi keyakinan tinggi (>= 0,80) sebesar 87,42%.\n\n'
    'Contoh komentar positif:\n'
    '- "Sangat membantu untuk transaksi harian dan bayar QRIS di warung. Tampilan barunya juga bersih, cepat dibuka, dan mutasi rekening langsung muncul."\n'
    '- "Setelah pembaruan terakhir proses transfer antarbank jauh lebih lancar dan verifikasi biometrik terasa praktis saat terburu-buru."\n'
    '- "Fitur catatan pengeluaran bulanan sangat berguna buat mahasiswa mengatur uang saku. Sejauh ini stabil dan tidak pernah gagal transaksi."'
)


def build_demo_context() -> dict:
    """Assemble full template context for the public /demo/ page."""
    top_keywords = [{"word": w, "count": c} for w, c in DEMO_TOP_KEYWORDS]
    top_keywords_positive = [{"word": w, "count": c} for w, c in DEMO_TOP_KEYWORDS_POSITIVE]
    top_keywords_negative = [{"word": w, "count": c} for w, c in DEMO_TOP_KEYWORDS_NEGATIVE]
    top_phrases_positive = [{"phrase": p, "count": c} for p, c in DEMO_TOP_PHRASES_POSITIVE]
    top_phrases_negative = [{"phrase": p, "count": c} for p, c in DEMO_TOP_PHRASES_NEGATIVE]

    thesis_drafts = build_thesis_drafts(
        platform=DEMO_PLATFORM,
        source_title=DEMO_SOURCE_TITLE,
        source_url="",
        sort_order=DEMO_SORT_ORDER,
        raw_count=DEMO_RAW_COUNT,
        duplicate_removed_count=DEMO_DUP_REMOVED,
        empty_removed_count=DEMO_EMPTY_REMOVED,
        clean_count=DEMO_CLEAN_COUNT,
        counts=DEMO_COUNTS,
        percentages=DEMO_PERCENTAGES,
        avg_confidence=DEMO_AVG_CONFIDENCE,
        high_confidence_ratio=DEMO_HIGH_CONF_RATIO,
        top_keywords=top_keywords,
        top_keywords_positive=top_keywords_positive,
        top_keywords_negative=top_keywords_negative,
        top_phrases_positive=top_phrases_positive,
        top_phrases_negative=top_phrases_negative,
        representative_comments=DEMO_REPRESENTATIVE_COMMENTS,
        benchmark=MODEL_BENCHMARK_METADATA,
    )

    return {
        "source_title": DEMO_SOURCE_TITLE,
        "platform_label": DEMO_PLATFORM_LABEL,
        "sort_order_label": "Terbaru",
        "raw_count_display": "1.250",
        "dup_removed_display": "24",
        "empty_removed_display": "42",
        "clean_count_display": "1.184",
        "sentiment_cards": [
            {
                "label": "Positif",
                "count": DEMO_COUNTS["Positif"],
                "count_display": "712",
                "pct_display": "60,14%",
                "tone": "positive",
            },
            {
                "label": "Netral",
                "count": DEMO_COUNTS["Netral"],
                "count_display": "225",
                "pct_display": "19,00%",
                "tone": "neutral",
            },
            {
                "label": "Negatif",
                "count": DEMO_COUNTS["Negatif"],
                "count_display": "247",
                "pct_display": "20,86%",
                "tone": "negative",
            },
        ],
        "chart_payload": {
            "labels": list(SENTIMENT_LABELS),
            "counts": [DEMO_COUNTS[label] for label in SENTIMENT_LABELS],
            "percentages": [DEMO_PERCENTAGES[label] for label in SENTIMENT_LABELS],
            "colors": ["#059669", "#64748B", "#DC2626"],
        },
        "benchmark_model": MODEL_BENCHMARK_METADATA["model_name"],
        "benchmark_dataset": MODEL_BENCHMARK_METADATA["dataset"],
        "benchmark_accuracy_display": "93,20%",
        "benchmark_f1_display": "91,02%",
        "avg_confidence_score_display": "0,9084",
        "avg_confidence_pct_display": "90,84%",
        "high_confidence_ratio_display": "87,42%",
        "top_keywords": top_keywords,
        "top_keywords_positive": top_keywords_positive,
        "top_keywords_negative": top_keywords_negative,
        "top_phrases_positive": top_phrases_positive,
        "top_phrases_negative": top_phrases_negative,
        "representative_comments": DEMO_REPRESENTATIVE_COMMENTS,
        "csv_preview_rows": DEMO_CSV_PREVIEW_ROWS,
        "bab4_summary": DEMO_SUMMARY_TEXT,
        "thesis_bab3": thesis_drafts["bab3"],
        "thesis_bab4": thesis_drafts["bab4"],
    }
