from pathlib import Path

import pandas as pd
import pytest

from analyzer.nlp import (
    CLEAN_COLUMNS,
    FULL_CSV_COLUMNS,
    LABELED_COLUMNS,
    MODEL_BENCHMARK_METADATA,
    RAW_COLUMNS,
    PreprocessingOutput,
)


def _make_happy_inputs():
    raw_df = pd.DataFrame(
        [
            {
                "comment_id": "c1",
                "author": "Budi",
                "text": "Pelayanan aplikasi bagus banget, sangat membantu!",
                "like_count": 12,
                "published_at": "2026-03-01T10:00:00Z",
                "rating": 5,
            },
            {
                "comment_id": "c2",
                "author": "Siti",
                "text": "Fitur biasa saja tapi cukup stabil.",
                "like_count": 2,
                "published_at": "2026-03-01T11:00:00Z",
                "rating": 3,
            },
            {
                "comment_id": "c3",
                "author": "Andi",
                "text": "Aplikasi sering error dan lambat sekali.",
                "like_count": 5,
                "published_at": "2026-03-01T12:00:00Z",
                "rating": 1,
            },
            {
                "comment_id": "c4",
                "author": "Duplikat",
                "text": "Pelayanan aplikasi bagus banget, sangat membantu!",
                "like_count": 0,
                "published_at": "2026-03-01T13:00:00Z",
                "rating": 5,
            },
            {
                "comment_id": "c5",
                "author": "Spam",
                "text": "https://spam.example.com",
                "like_count": 0,
                "published_at": "2026-03-01T14:00:00Z",
                "rating": None,
            },
        ],
        columns=RAW_COLUMNS,
    )
    clean_df = pd.DataFrame(
        [
            {
                "comment_id": "c1",
                "text_raw": "Pelayanan aplikasi bagus banget, sangat membantu!",
                "text_normalized": "pelayanan aplikasi bagus banget, sangat membantu!",
                "tokens_clean": "layan aplikasi bagus bantu",
            },
            {
                "comment_id": "c2",
                "text_raw": "Fitur biasa saja tapi cukup stabil.",
                "text_normalized": "fitur biasa saja tapi cukup stabil.",
                "tokens_clean": "fitur biasa cukup stabil",
            },
            {
                "comment_id": "c3",
                "text_raw": "Aplikasi sering error dan lambat sekali.",
                "text_normalized": "aplikasi sering error dan lambat sekali.",
                "tokens_clean": "aplikasi sering error lambat",
            },
        ],
        columns=CLEAN_COLUMNS,
    )
    labeled_df = clean_df.copy()
    labeled_df["sentiment"] = ["Positif", "Netral", "Negatif"]
    labeled_df["confidence_score"] = [0.95, 0.775, 0.9]

    prep = PreprocessingOutput(
        raw_df=raw_df,
        clean_df=clean_df,
        raw_count=5,
        duplicate_removed_count=1,
        empty_removed_count=1,
        clean_count=3,
        wordcloud_tokens=[
            "layan",
            "aplikasi",
            "bagus",
            "bantu",
            "fitur",
            "biasa",
            "cukup",
            "stabil",
            "aplikasi",
            "sering",
            "error",
            "lambat",
        ],
    )
    summary = {
        "counts": {"Positif": 1, "Netral": 1, "Negatif": 1},
        "percentages": {"Positif": 33.33, "Netral": 33.33, "Negatif": 33.33},
        "high_confidence_ratio": 66.67,
        "benchmark": dict(MODEL_BENCHMARK_METADATA),
        "top_keywords": [("aplikasi", 2), ("layan", 1), ("bagus", 1)],
    }
    return prep, labeled_df, summary, 0.875


def test_generate_job_assets_happy_path(tmp_path):
    from analyzer.assets import GeneratedAssets, generate_job_assets

    prep, labeled_df, summary, avg_confidence = _make_happy_inputs()
    job_uuid = "11111111-2222-3333-4444-555555555555"

    assets = generate_job_assets(
        job_uuid=job_uuid,
        platform="YOUTUBE",
        source_title="Review Aplikasi Layanan Publik",
        prep=prep,
        labeled_df=labeled_df,
        summary=summary,
        avg_confidence=avg_confidence,
        storage_root=tmp_path,
    )

    assert isinstance(assets, GeneratedAssets)

    expected_rel_paths = [
        assets.full_csv_path,
        assets.labeled_csv_path,
        assets.chart_dist_png_path,
        assets.wordcloud_pos_png_path,
        assets.wordcloud_neg_png_path,
    ]
    for rel_path in expected_rel_paths:
        assert rel_path is not None
        assert not Path(rel_path).is_absolute()
        assert rel_path.startswith(f"{job_uuid}/")
        assert (tmp_path / rel_path).is_file()

    assert assets.full_csv_path == f"{job_uuid}/hasil_analisis.csv"
    assert assets.raw_csv_path == ""
    assert assets.clean_csv_path is None
    assert assets.wordcloud_png_path is None

    # Check UTF-8-BOM and exact unified Stage 1 -> Stage 3 columns
    full_path = tmp_path / assets.full_csv_path
    raw_bytes = full_path.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")
    df = pd.read_csv(full_path, encoding="utf-8-sig")
    assert list(df.columns) == FULL_CSV_COLUMNS
    assert len(df) == 5
    assert list(df["status_prapemrosesan"]) == [
        "Lolos Analisis",
        "Lolos Analisis",
        "Lolos Analisis",
        "Duplikat",
        "Kosong/Noise",
    ]
    assert list(df["sentiment"].fillna(""))[:3] == ["Positif", "Netral", "Negatif"]

    # Check PNG headers and file sizes (> 1 KB) for distribution + Pos/Neg wordclouds
    for png_rel in (
        assets.chart_dist_png_path,
        assets.wordcloud_pos_png_path,
        assets.wordcloud_neg_png_path,
    ):
        png_bytes = (tmp_path / png_rel).read_bytes()
        assert png_bytes.startswith(b"\x89PNG\r\n\x1a\n")
        assert len(png_bytes) > 1024

    assert assets.top_keywords == [("aplikasi", 2), ("layan", 1), ("bagus", 1)]
    assert dict(assets.top_keywords_positive)["bagus"] == 1
    assert dict(assets.top_keywords_negative)["error"] == 1

    summary_text = assets.bab4_summary
    assert isinstance(summary_text, str) and len(summary_text) > 100
    assert "YouTube" in summary_text
    assert "Review Aplikasi Layanan Publik" in summary_text
    assert "5" in summary_text
    assert "3" in summary_text
    assert "33,33%" in summary_text
    assert "0,8750" in summary_text
    assert "Positif, Netral, dan Negatif" in summary_text
    assert "IndoNLU SmSA" in summary_text
    assert "Contoh komentar" in summary_text
    assert len(assets.representative_comments) == 3
    assert "Pelayanan aplikasi bagus banget, sangat membantu!" in summary_text
    assert "aplikasi" in summary_text


def test_generate_job_assets_zero_clean_comments(tmp_path):
    from analyzer.assets import generate_job_assets

    raw_df = pd.DataFrame(
        [
            {
                "comment_id": "n1",
                "author": "Spammer",
                "text": "https://spam.example.com",
                "like_count": 0,
                "published_at": "2026-03-01T10:00:00Z",
                "rating": None,
            },
            {
                "comment_id": "n2",
                "author": "Spammer2",
                "text": "   @mention_only ",
                "like_count": 0,
                "published_at": "2026-03-01T10:05:00Z",
                "rating": None,
            },
        ],
        columns=RAW_COLUMNS,
    )
    prep = PreprocessingOutput(
        raw_df=raw_df,
        clean_df=pd.DataFrame(columns=CLEAN_COLUMNS),
        raw_count=2,
        duplicate_removed_count=0,
        empty_removed_count=2,
        clean_count=0,
        wordcloud_tokens=[],
    )
    job_uuid = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee"

    assets = generate_job_assets(
        job_uuid=job_uuid,
        platform="PLAYSTORE",
        source_title="Aplikasi Contoh",
        prep=prep,
        labeled_df=None,
        summary=None,
        avg_confidence=None,
        storage_root=tmp_path,
    )

    assert assets.full_csv_path == f"{job_uuid}/hasil_analisis.csv"
    assert (tmp_path / assets.full_csv_path).is_file()
    assert (tmp_path / assets.full_csv_path).read_bytes().startswith(b"\xef\xbb\xbf")
    full_loaded = pd.read_csv(tmp_path / assets.full_csv_path, encoding="utf-8-sig")
    assert list(full_loaded.columns) == FULL_CSV_COLUMNS
    assert len(full_loaded) == 2
    assert list(full_loaded["status_prapemrosesan"]) == ["Kosong/Noise", "Kosong/Noise"]

    assert assets.raw_csv_path == ""
    assert assets.clean_csv_path is None
    assert assets.labeled_csv_path == assets.full_csv_path
    assert assets.chart_dist_png_path is None
    assert assets.wordcloud_png_path is None
    assert assets.wordcloud_pos_png_path is None
    assert assets.wordcloud_neg_png_path is None
    assert assets.top_keywords == []
    assert assets.top_keywords_positive == []
    assert assets.top_keywords_negative == []

    job_dir = tmp_path / job_uuid
    assert not (job_dir / "raw.csv").exists()
    assert not (job_dir / "clean.csv").exists()
    assert not (job_dir / "chart_distribution.png").exists()
    assert not (job_dir / "wordcloud_positive.png").exists()
    assert not (job_dir / "wordcloud_negative.png").exists()

    assert "Google Play Store" in assets.bab4_summary
    assert "Aplikasi Contoh" in assets.bab4_summary
    assert "2" in assets.bab4_summary
    assert "duplikat" in assets.bab4_summary.lower() or "noise" in assets.bab4_summary.lower()


def test_generate_job_assets_empty_wordcloud_tokens_falls_back_gracefully(tmp_path):
    from analyzer.assets import generate_job_assets

    raw_df = pd.DataFrame(
        [
            {
                "comment_id": "s1",
                "author": "User1",
                "text": "Yang ini saja deh",
                "like_count": 1,
                "published_at": "2026-03-01T10:00:00Z",
                "rating": 4,
            },
            {
                "comment_id": "s2",
                "author": "User2",
                "text": "Sudah ada lagi ya",
                "like_count": 0,
                "published_at": "2026-03-01T10:01:00Z",
                "rating": 4,
            },
        ],
        columns=RAW_COLUMNS,
    )
    clean_df = pd.DataFrame(
        [
            {
                "comment_id": "s1",
                "text_raw": "Yang ini saja deh",
                "text_normalized": "yang ini saja deh",
                "tokens_clean": "",
            },
            {
                "comment_id": "s2",
                "text_raw": "Sudah ada lagi ya",
                "text_normalized": "sudah ada lagi ya",
                "tokens_clean": "",
            },
        ],
        columns=CLEAN_COLUMNS,
    )
    labeled_df = clean_df.copy()
    labeled_df["sentiment"] = ["Netral", "Positif"]
    labeled_df["confidence_score"] = [0.75, 0.85]

    prep = PreprocessingOutput(
        raw_df=raw_df,
        clean_df=clean_df,
        raw_count=2,
        duplicate_removed_count=0,
        empty_removed_count=0,
        clean_count=2,
        wordcloud_tokens=[],
    )
    summary = {
        "counts": {"Positif": 1, "Netral": 1, "Negatif": 0},
        "percentages": {"Positif": 50.0, "Netral": 50.0, "Negatif": 0.0},
        "high_confidence_ratio": 50.0,
        "benchmark": dict(MODEL_BENCHMARK_METADATA),
        "top_keywords": [],
    }
    job_uuid = "99999999-8888-7777-6666-555555555555"

    assets = generate_job_assets(
        job_uuid=job_uuid,
        platform="PLAYSTORE",
        source_title="Aplikasi Uji",
        prep=prep,
        labeled_df=labeled_df,
        summary=summary,
        avg_confidence=0.80,
        storage_root=tmp_path,
    )

    assert assets.wordcloud_pos_png_path == f"{job_uuid}/wordcloud_positive.png"
    wc_bytes = (tmp_path / assets.wordcloud_pos_png_path).read_bytes()
    assert wc_bytes.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(wc_bytes) > 1024
    assert assets.wordcloud_neg_png_path is None
    assert assets.chart_dist_png_path == f"{job_uuid}/chart_distribution.png"
    assert (tmp_path / assets.chart_dist_png_path).read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert len(assets.top_keywords) > 0
    assert len(assets.top_keywords_positive) > 0
    assert assets.top_keywords_negative == []


def test_generate_job_assets_all_punctuation_skips_wordcloud_without_crashing(tmp_path):
    from analyzer.assets import generate_job_assets

    raw_df = pd.DataFrame(
        [
            {
                "comment_id": "p1",
                "author": "User1",
                "text": "!!! ???",
                "like_count": 0,
                "published_at": "2026-03-01T10:00:00Z",
                "rating": 3,
            }
        ],
        columns=RAW_COLUMNS,
    )
    clean_df = pd.DataFrame(
        [
            {
                "comment_id": "p1",
                "text_raw": "!!! ???",
                "text_normalized": "!!! ???",
                "tokens_clean": "",
            }
        ],
        columns=CLEAN_COLUMNS,
    )
    labeled_df = clean_df.copy()
    labeled_df["sentiment"] = ["Netral"]
    labeled_df["confidence_score"] = [0.60]

    prep = PreprocessingOutput(
        raw_df=raw_df,
        clean_df=clean_df,
        raw_count=1,
        duplicate_removed_count=0,
        empty_removed_count=0,
        clean_count=1,
        wordcloud_tokens=[],
    )
    summary = {
        "counts": {"Positif": 0, "Netral": 1, "Negatif": 0},
        "percentages": {"Positif": 0.0, "Netral": 100.0, "Negatif": 0.0},
        "high_confidence_ratio": 0.0,
        "benchmark": dict(MODEL_BENCHMARK_METADATA),
        "top_keywords": [],
    }
    job_uuid = "12345678-1234-1234-1234-123456789012"

    assets = generate_job_assets(
        job_uuid=job_uuid,
        platform="YOUTUBE",
        source_title="Video Simbol",
        prep=prep,
        labeled_df=labeled_df,
        summary=summary,
        avg_confidence=0.60,
        storage_root=tmp_path,
    )

    assert assets.wordcloud_png_path is None
    assert not (tmp_path / job_uuid / "wordcloud.png").exists()
    assert assets.chart_dist_png_path == f"{job_uuid}/chart_distribution.png"
    assert (tmp_path / assets.chart_dist_png_path).is_file()
    assert assets.top_keywords == []


def test_assets_module_uses_headless_agg_backend():
    import matplotlib
    import analyzer.assets  # noqa: F401

    assert matplotlib.get_backend().lower() == "agg"


def test_generate_job_assets_sanitizes_csv_formula_injection_and_formats_indonesian_numbers(tmp_path):
    from analyzer.assets import generate_job_assets

    raw_df = pd.DataFrame(
        [
            {
                "comment_id": "f1",
                "author": "=HYPERLINK(\"http://evil.test\",\"Klik\")",
                "text": "=CMD|' /C calc'!A0",
                "like_count": 1200,
                "published_at": "2026-03-01T10:00:00Z",
                "rating": 5,
            },
            {
                "comment_id": "f2",
                "author": "+admin",
                "text": "@SUM(A1:A10)",
                "like_count": -1,
                "published_at": "2026-03-01T11:00:00Z",
                "rating": 1,
            },
            {
                "comment_id": "f3",
                "author": "-minus",
                "text": "\t=1+1",
                "like_count": 0,
                "published_at": "2026-03-01T12:00:00Z",
                "rating": 3,
            },
        ],
        columns=RAW_COLUMNS,
    )
    clean_df = pd.DataFrame(
        [
            {
                "comment_id": "f1",
                "text_raw": "=CMD|' /C calc'!A0",
                "text_normalized": "=cmd",
                "tokens_clean": "+token",
            }
        ],
        columns=CLEAN_COLUMNS,
    )
    labeled_df = clean_df.copy()
    labeled_df["sentiment"] = ["Positif"]
    labeled_df["confidence_score"] = [0.9125]

    prep = PreprocessingOutput(
        raw_df=raw_df,
        clean_df=clean_df,
        raw_count=1250,
        duplicate_removed_count=200,
        empty_removed_count=50,
        clean_count=1000,
        wordcloud_tokens=["mantap"],
    )
    summary = {
        "counts": {"Positif": 700, "Netral": 200, "Negatif": 100},
        "percentages": {"Positif": 70.0, "Netral": 20.0, "Negatif": 10.0},
        "high_confidence_ratio": 85.5,
        "benchmark": dict(MODEL_BENCHMARK_METADATA),
        "top_keywords": [("mantap", 1500)],
    }

    assets = generate_job_assets(
        job_uuid="55555555-6666-7777-8888-999999999999",
        platform="YOUTUBE",
        source_title="Uji Formula CSV",
        prep=prep,
        labeled_df=labeled_df,
        summary=summary,
        avg_confidence=0.9125,
        storage_root=tmp_path,
    )

    loaded_full = pd.read_csv(tmp_path / assets.full_csv_path, encoding="utf-8-sig")
    # Author column is anonymized per job (neutralizing both PII and formula payloads)
    assert loaded_full.loc[0, "author"] == "User_001"
    assert loaded_full.loc[1, "author"] == "User_002"
    assert loaded_full.loc[2, "author"] == "User_003"
    assert loaded_full.loc[0, "text_raw"].startswith("'=")
    assert loaded_full.loc[1, "text_raw"] == "'@SUM(A1:A10)"
    assert loaded_full.loc[2, "text_raw"].startswith("'\t")
    # Numeric columns must remain untampered
    assert int(loaded_full.loc[0, "like_count"]) == 1200
    assert int(loaded_full.loc[1, "like_count"]) == -1
    assert loaded_full.loc[0, "text_normalized"] == "'=cmd"
    assert loaded_full.loc[0, "tokens_clean"] == "'+token"
    assert float(loaded_full.loc[0, "confidence_score"]) == pytest.approx(0.9125)

    # Indonesian thousand/decimal formatting in summary
    assert "1.250 komentar mentah" in assets.bab4_summary
    assert "1.000 komentar bersih" in assets.bab4_summary
    assert "0,9125 (91,25%)" in assets.bab4_summary
    assert "85,50%" in assets.bab4_summary


@pytest.mark.parametrize(
    ("dominant", "expected_heading", "expected_quote", "excluded_quote"),
    [
        (
            "Positif",
            "Contoh komentar positif:",
            "Aplikasinya cepat banget dan sangat membantu pekerjaan sehari-hari!",
            "Aplikasi ini sering error dan bikin frustrasi setiap login.",
        ),
        (
            "Negatif",
            "Contoh komentar negatif:",
            "Aplikasi ini sering error dan bikin frustrasi setiap login.",
            "Aplikasinya cepat banget dan sangat membantu pekerjaan sehari-hari!",
        ),
    ],
)
def test_summary_includes_representative_comments_matching_dominant_sentiment(
    tmp_path, dominant, expected_heading, expected_quote, excluded_quote
):
    from analyzer.assets import generate_job_assets

    pos_text = "Aplikasinya cepat banget dan sangat membantu pekerjaan sehari-hari!"
    neg_text = "Aplikasi ini sering error dan bikin frustrasi setiap login."
    neu_text = "Saya baru mengunduh aplikasinya pagi ini untuk dicoba."

    if dominant == "Positif":
        sentiments = ["Positif", "Positif", "Negatif", "Netral"]
        texts = [pos_text, "Layanan admin responsif dan hasil analisisnya rapi sekali.", neg_text, neu_text]
        counts = {"Positif": 2, "Netral": 1, "Negatif": 1}
        pcts = {"Positif": 50.0, "Netral": 25.0, "Negatif": 25.0}
    else:
        sentiments = ["Negatif", "Negatif", "Positif", "Netral"]
        texts = [neg_text, "Update terbaru malah membuat halaman riwayat tidak bisa dibuka.", pos_text, neu_text]
        counts = {"Positif": 1, "Netral": 1, "Negatif": 2}
        pcts = {"Positif": 25.0, "Netral": 25.0, "Negatif": 50.0}

    raw_rows = [
        {"comment_id": f"c{i}", "author": f"U{i}", "text": t, "like_count": 1, "published_at": "2026-03-01T10:00:00Z", "rating": 5}
        for i, t in enumerate(texts, start=1)
    ]
    clean_rows = [
        {"comment_id": f"c{i}", "text_raw": t, "text_normalized": t.lower(), "tokens_clean": "aplikasi"}
        for i, t in enumerate(texts, start=1)
    ]
    raw_df = pd.DataFrame(raw_rows, columns=RAW_COLUMNS)
    clean_df = pd.DataFrame(clean_rows, columns=CLEAN_COLUMNS)
    labeled_df = clean_df.copy()
    labeled_df["sentiment"] = sentiments
    labeled_df["confidence_score"] = [0.97, 0.91, 0.95, 0.88]

    prep = PreprocessingOutput(
        raw_df=raw_df,
        clean_df=clean_df,
        raw_count=4,
        duplicate_removed_count=0,
        empty_removed_count=0,
        clean_count=4,
        wordcloud_tokens=["aplikasi", "layan"],
    )
    summary = {
        "counts": counts,
        "percentages": pcts,
        "high_confidence_ratio": 100.0,
        "benchmark": dict(MODEL_BENCHMARK_METADATA),
        "top_keywords": [("aplikasi", 4)],
    }

    assets = generate_job_assets(
        job_uuid=f"dom-{dominant.lower()}",
        platform="PLAYSTORE",
        source_title="Aplikasi Uji",
        prep=prep,
        labeled_df=labeled_df,
        summary=summary,
        avg_confidence=0.9275,
        storage_root=tmp_path,
    )

    assert all(item["sentiment"] == dominant for item in assets.representative_comments)
    assert len(assets.representative_comments) == 2
    assert expected_heading in assets.bab4_summary
    assert expected_quote in assets.bab4_summary
    assert excluded_quote not in assets.bab4_summary


def test_contrastive_keywords_and_sentiment_phrases_separate_topic_noise(tmp_path):
    from analyzer.assets import generate_job_assets
    from analyzer.nlp import preprocess_comments

    pos_comments = [
        "Indonesia tetap optimis semoga ekonomi membaik cepat dan stabil! Thanks banget!",
        "Saham indonesia peluang bagus, semoga ekonomi membaik dan investor percaya.",
        "Banyak orang bahas indonesia dan saham, tapi saya percaya pasar modal membaik.",
        "Semoga ekonomi membaik terus, pemerintah makin transparan untuk pasar modal.",
        "Investor percaya pasar modal indonesia sangat bagus untuk jangka panjang.",
        "Semoga ekonomi membaik dan saham kembali hijau pekan depan. Terimakasih!",
    ]
    neg_comments = [
        "Saham indonesia anjlok parah, tidak percaya pemerintah dan si pejabat lagi.",
        "Banyak orang rugi besar, pasar saham indonesia anjlok parah sekali.",
        "Tidak percaya pemerintah mengurus ekonomi, pejabat dan masalah korupsi makin parah.",
        "Saham anjlok parah karena masalah korupsi dan tidak pakai dolar yang jelas.",
        "Kau lihat sendiri tidak pakai dolar, tidak percaya pemerintah dan saham anjlok parah.",
        "Masalah korupsi merusak kepercayaan, pejabat bikin saham indonesia anjlok parah.",
    ]
    raw_records = [
        {
            "comment_id": f"p{i}",
            "author": f"Pos{i}",
            "text": text,
            "like_count": 1,
            "published_at": "2026-12-27T10:00:00Z",
            "rating": None,
        }
        for i, text in enumerate(pos_comments, start=1)
    ] + [
        {
            "comment_id": f"n{i}",
            "author": f"Neg{i}",
            "text": text,
            "like_count": 1,
            "published_at": "2026-12-27T11:00:00Z",
            "rating": None,
        }
        for i, text in enumerate(neg_comments, start=1)
    ]
    prep = preprocess_comments(raw_records)
    # Filler words must be stripped and 'pemerintah' must not be over-stemmed to 'perintah'
    assert "orang" not in prep.wordcloud_tokens
    assert "banyak" not in prep.wordcloud_tokens
    assert "si" not in prep.wordcloud_tokens
    assert "kau" not in prep.wordcloud_tokens
    assert "thanks" not in prep.wordcloud_tokens
    assert "terimakasih" not in prep.wordcloud_tokens
    assert "pemerintah" in prep.wordcloud_tokens
    assert "perintah" not in prep.wordcloud_tokens
    assert "pejabat" in prep.wordcloud_tokens
    assert "jabat" not in prep.wordcloud_tokens

    labeled_df = prep.clean_df.copy()
    labeled_df["sentiment"] = ["Positif"] * len(pos_comments) + ["Negatif"] * len(neg_comments)
    labeled_df["confidence_score"] = [0.92] * len(labeled_df)

    assets = generate_job_assets(
        job_uuid="contrastive-phrase-test",
        platform="YOUTUBE",
        source_title="Uji Kontrastif & Frasa",
        prep=prep,
        labeled_df=labeled_df,
        summary={
            "counts": {"Positif": 6, "Netral": 0, "Negatif": 6},
            "percentages": {"Positif": 50.0, "Netral": 0.0, "Negatif": 50.0},
            "high_confidence_ratio": 100.0,
            "benchmark": dict(MODEL_BENCHMARK_METADATA),
            "top_keywords": [],
        },
        avg_confidence=0.92,
        storage_root=tmp_path,
    )

    pos_words = [w for w, _ in assets.top_keywords_positive[:5]]
    neg_words = [w for w, _ in assets.top_keywords_negative[:5]]
    assert "percaya" in pos_words or "baik" in pos_words
    assert "anjlok" in neg_words or "korupsi" in neg_words
    # Shared neutral topic word 'indonesia' should not sit at #1 in both lists
    assert not (pos_words[0] == "indonesia" and neg_words[0] == "indonesia")

    pos_phrases = [p for p, _ in assets.top_phrases_positive]
    neg_phrases = [p for p, _ in assets.top_phrases_negative]
    assert any("semoga ekonomi membaik" in p for p in pos_phrases)
    assert any("tidak percaya pemerintah" in p or "saham anjlok parah" in p for p in neg_phrases)
    assert "tidak pakai" not in neg_phrases
    for phrase in pos_phrases + neg_phrases:
        assert 2 <= len(phrase.split()) <= 5
