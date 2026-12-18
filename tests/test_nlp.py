import numpy as np
import pandas as pd
import pytest

from analyzer.nlp import (
    MODEL_BENCHMARK_METADATA,
    PreprocessingOutput,
    SentimentModelRunner,
    analyze_sentiment,
    preprocess_comments,
)


def _make_raw_record(comment_id: str, text: str, rating: int | None = None) -> dict:
    return {
        "comment_id": comment_id,
        "author": f"User {comment_id}",
        "text": text,
        "like_count": 3,
        "published_at": "2026-02-01T10:00:00Z",
        "rating": rating,
    }


def test_preprocess_cleans_normalizes_slang_deduplicates_and_tracks_counts():
    raw_records = [
        _make_raw_record("c1", "<b>Pelayanan</b> yg mantapppp bgt sih nih dong https://spam.com @user123\n\t"),
        _make_raw_record("c2", "gk bagus &amp; mengecewakan bgt @admin"),
        _make_raw_record("c3", "Pelayanan yg mantapppp bgt sih nih dong"),  # duplicate of c1 after cleaning
        _make_raw_record("c4", "PELAYANAN YG MANTAPPPP BGT SIH NIH DONG www.promo.id"),  # case-insensitive dup of c1
        _make_raw_record("c5", "https://only-url.com"),  # empty after cleaning
        _make_raw_record("c6", "   @mention_only &nbsp; \x00 "),  # empty after cleaning
        _make_raw_record("c7", "Pelayanan sangat memuaskan sekali nih dong"),
    ]

    result = preprocess_comments(raw_records)

    assert isinstance(result, PreprocessingOutput)
    assert result.raw_count == 7
    assert result.empty_removed_count == 2
    assert result.duplicate_removed_count == 2
    assert result.clean_count == 3
    assert result.raw_count == (
        result.clean_count + result.duplicate_removed_count + result.empty_removed_count
    )

    assert list(result.raw_df.columns) == [
        "comment_id",
        "author",
        "text",
        "like_count",
        "published_at",
        "rating",
    ]
    assert len(result.raw_df) == 7

    assert list(result.clean_df.columns) == [
        "comment_id",
        "text_raw",
        "text_normalized",
        "tokens_clean",
    ]
    assert len(result.clean_df) == 3

    row_c1 = result.clean_df.loc[result.clean_df["comment_id"] == "c1"].iloc[0]
    assert "https://" not in row_c1["text_normalized"]
    assert "@user123" not in row_c1["text_normalized"]
    assert "<b>" not in row_c1["text_normalized"]
    assert row_c1["text_normalized"] == "pelayanan yang mantap banget sih nih dong"

    # Negation must remain intact (no stemming/stopword removal) in text_normalized
    row_c2 = result.clean_df.loc[result.clean_df["comment_id"] == "c2"].iloc[0]
    assert "tidak bagus" in row_c2["text_normalized"]
    assert "mengecewakan banget" in row_c2["text_normalized"]

    # tokens_clean and wordcloud_tokens must apply Sastrawi stemming + custom social stopwords
    row_c7 = result.clean_df.loc[result.clean_df["comment_id"] == "c7"].iloc[0]
    c7_tokens = row_c7["tokens_clean"].split()
    assert "layan" in c7_tokens
    assert "muas" in c7_tokens
    for sw in ("sih", "nih", "dong", "yang"):
        assert sw not in result.wordcloud_tokens

    assert "layan" in result.wordcloud_tokens
    assert "muas" in result.wordcloud_tokens
    assert "kecewa" in result.wordcloud_tokens


def test_preprocess_all_noise_returns_zero_clean():
    raw_records = [
        _make_raw_record("n1", "https://spam.com/promo"),
        _make_raw_record("n2", "@user123"),
        _make_raw_record("n3", "   \n\t  "),
    ]

    result = preprocess_comments(raw_records)

    assert result.raw_count == 3
    assert result.empty_removed_count == 3
    assert result.duplicate_removed_count == 0
    assert result.clean_count == 0
    assert result.wordcloud_tokens == []
    assert result.clean_df.empty
    assert list(result.clean_df.columns) == [
        "comment_id",
        "text_raw",
        "text_normalized",
        "tokens_clean",
    ]
    assert len(result.raw_df) == 3


def test_preprocess_empty_records_returns_empty_schemas():
    result = preprocess_comments([])

    assert result.raw_count == 0
    assert result.empty_removed_count == 0
    assert result.duplicate_removed_count == 0
    assert result.clean_count == 0
    assert result.wordcloud_tokens == []
    assert result.raw_df.empty
    assert result.clean_df.empty
    assert list(result.raw_df.columns) == [
        "comment_id",
        "author",
        "text",
        "like_count",
        "published_at",
        "rating",
    ]
    assert list(result.clean_df.columns) == [
        "comment_id",
        "text_raw",
        "text_normalized",
        "tokens_clean",
    ]


def test_analyze_sentiment_maps_labels_and_computes_summary():
    clean_df = pd.DataFrame(
        [
            {
                "comment_id": "c1",
                "text_raw": "Mantap bgt",
                "text_normalized": "mantap banget",
                "tokens_clean": "mantap",
            },
            {
                "comment_id": "c2",
                "text_raw": "Biasa aja",
                "text_normalized": "biasa saja",
                "tokens_clean": "biasa",
            },
            {
                "comment_id": "c3",
                "text_raw": "Gk bagus",
                "text_normalized": "tidak bagus",
                "tokens_clean": "bagus",
            },
            {
                "comment_id": "c4",
                "text_raw": "Sangat bagus!",
                "text_normalized": "sangat bagus!",
                "tokens_clean": "bagus",
            },
        ]
    )

    captured_inputs: list[str] = []

    class FakeRunner:
        def predict_batch(self, texts: list[str]) -> list[tuple[str, float]]:
            captured_inputs.extend(texts)
            return [
                ("Positif", 0.95123),
                ("Netral", 0.72004),
                ("Negatif", 0.88496),
                ("Positif", 0.80001),
            ]

    labeled_df, summary, avg_conf = analyze_sentiment(clean_df, runner=FakeRunner())

    # Runner receives un-stemmed text_normalized with negations intact
    assert captured_inputs == [
        "mantap banget",
        "biasa saja",
        "tidak bagus",
        "sangat bagus!",
    ]

    assert list(labeled_df.columns) == [
        "comment_id",
        "text_raw",
        "text_normalized",
        "tokens_clean",
        "sentiment",
        "confidence_score",
    ]
    assert labeled_df["sentiment"].tolist() == ["Positif", "Netral", "Negatif", "Positif"]
    assert labeled_df["confidence_score"].tolist() == [0.9512, 0.72, 0.885, 0.8]

    assert summary["counts"] == {"Positif": 2, "Netral": 1, "Negatif": 1}
    assert summary["percentages"] == {"Positif": 50.0, "Netral": 25.0, "Negatif": 25.0}
    assert summary["high_confidence_ratio"] == 75.0
    assert avg_conf == pytest.approx((0.9512 + 0.72 + 0.885 + 0.8) / 4, abs=1e-4)

    assert summary["benchmark"]["model_name"] == "w11wo/indonesian-roberta-base-sentiment-classifier"
    assert summary["benchmark"]["dataset"] == "IndoNLU SmSA"
    assert summary["benchmark"]["accuracy"] == 93.20
    assert summary["benchmark"]["f1_macro"] == 91.02
    assert summary["benchmark"]["eval_accuracy"] == 94.36
    assert summary["benchmark"]["eval_f1_macro"] == 92.42
    assert MODEL_BENCHMARK_METADATA["accuracy"] == 93.20
    assert MODEL_BENCHMARK_METADATA["f1_macro"] == 91.02
    assert isinstance(summary["top_keywords"], list)
    assert summary["top_keywords"][0] == ("bagus", 2)


def test_analyze_sentiment_handles_empty_clean_df():
    empty_df = pd.DataFrame(
        columns=["comment_id", "text_raw", "text_normalized", "tokens_clean"]
    )

    class FailIfCalledRunner:
        def predict_batch(self, texts):
            raise AssertionError("Runner should not be called on empty clean_df")

    labeled_df, summary, avg_conf = analyze_sentiment(empty_df, runner=FailIfCalledRunner())

    assert labeled_df.empty
    assert list(labeled_df.columns) == [
        "comment_id",
        "text_raw",
        "text_normalized",
        "tokens_clean",
        "sentiment",
        "confidence_score",
    ]
    assert summary["counts"] == {"Positif": 0, "Netral": 0, "Negatif": 0}
    assert summary["percentages"] == {"Positif": 0.0, "Netral": 0.0, "Negatif": 0.0}
    assert summary["high_confidence_ratio"] == 0.0
    assert summary["top_keywords"] == []
    assert avg_conf == 0.0


def test_sentiment_model_runner_onnx_softmax_and_label_mapping():
    class FakeTokenizer:
        def __init__(self):
            self.calls = []

        def __call__(self, texts, padding=True, truncation=True, max_length=256, return_tensors="np"):
            self.calls.append(
                {
                    "texts": list(texts),
                    "padding": padding,
                    "truncation": truncation,
                    "max_length": max_length,
                    "return_tensors": return_tensors,
                }
            )
            batch_len = len(texts)
            return {
                "input_ids": np.ones((batch_len, 4), dtype=np.int64),
                "attention_mask": np.ones((batch_len, 4), dtype=np.int64),
            }

    class FakeSession:
        def __init__(self):
            self.batches_seen = []
            # Class order: 0 -> positive, 1 -> neutral, 2 -> negative
            self.logit_batches = [
                np.array([[3.0, 1.0, 0.0], [0.0, 2.0, 1.0]], dtype=np.float32),
                np.array([[0.0, 0.0, 4.0], [2.0, 2.0, -1.0]], dtype=np.float32),
                np.array([[5.0, -1.0, -2.0]], dtype=np.float32),
            ]

        def run(self, output_names, feed_dict):
            assert output_names is None
            assert "input_ids" in feed_dict
            assert "attention_mask" in feed_dict
            idx = len(self.batches_seen)
            self.batches_seen.append(feed_dict["input_ids"].shape[0])
            return [self.logit_batches[idx]]

    tokenizer = FakeTokenizer()
    session = FakeSession()
    runner = SentimentModelRunner(session=session, tokenizer=tokenizer, batch_size=2, max_length=256)

    inputs = ["teks 1", "teks 2", "teks 3", "teks 4", "teks 5"]
    preds = runner.predict_batch(inputs)

    assert session.batches_seen == [2, 2, 1]
    assert len(tokenizer.calls) == 3
    assert tokenizer.calls[0]["truncation"] is True
    assert tokenizer.calls[0]["max_length"] == 256
    assert tokenizer.calls[0]["return_tensors"] == "np"

    # Softmax math check on batch 0 row 0: [3.0, 1.0, 0.0]
    row0_logits = np.array([3.0, 1.0, 0.0])
    expected_conf0 = float(np.exp(3.0) / np.sum(np.exp(row0_logits)))

    row1_logits = np.array([0.0, 2.0, 1.0])
    expected_conf1 = float(np.exp(2.0) / np.sum(np.exp(row1_logits)))

    row2_logits = np.array([0.0, 0.0, 4.0])
    expected_conf2 = float(np.exp(4.0) / np.sum(np.exp(row2_logits)))

    assert len(preds) == 5
    assert preds[0][0] == "Positif"
    assert preds[0][1] == pytest.approx(expected_conf0, abs=1e-5)
    assert preds[1][0] == "Netral"
    assert preds[1][1] == pytest.approx(expected_conf1, abs=1e-5)
    assert preds[2][0] == "Negatif"
    assert preds[2][1] == pytest.approx(expected_conf2, abs=1e-5)
    assert preds[4][0] == "Positif"
    assert runner.predict_batch([]) == []


def test_sentiment_model_runner_missing_model_dir_raises_clean_error(tmp_path):
    runner = SentimentModelRunner(model_dir=tmp_path / "nonexistent-model-cache")
    with pytest.raises(FileNotFoundError):
        runner.predict_batch(["halo"])


def test_sentiment_model_runner_lazy_loads_from_disk_and_reads_config_id2label(
    tmp_path, monkeypatch
):
    import json
    import types
    import onnxruntime
    import transformers

    (tmp_path / "model.onnx").write_bytes(b"fake-onnx")
    (tmp_path / "config.json").write_text(
        json.dumps({"id2label": {"0": "negative", "1": "neutral", "2": "positive"}}),
        encoding="utf-8",
    )

    session_calls = []
    tokenizer_calls = []

    class FakeInput:
        def __init__(self, name):
            self.name = name

    class FakeOrtSession:
        def get_inputs(self):
            return [FakeInput("input_ids"), FakeInput("attention_mask")]

        def run(self, output_names, feed_dict):
            assert set(feed_dict.keys()) == {"input_ids", "attention_mask"}
            return [np.array([[3.5, 0.2, 0.1]], dtype=np.float32)]

    def fake_inference_session(path, providers=None):
        session_calls.append((path, providers))
        return FakeOrtSession()

    class FakeTokenizer:
        def __call__(self, texts, padding=True, truncation=True, max_length=256, return_tensors="np"):
            return {
                "input_ids": np.ones((len(texts), 3), dtype=np.int64),
                "attention_mask": np.ones((len(texts), 3), dtype=np.int64),
                "extra_unused": np.zeros((len(texts), 3), dtype=np.int64),
            }

    def fake_from_pretrained(path, local_files_only=False):
        tokenizer_calls.append((path, local_files_only))
        return FakeTokenizer()

    monkeypatch.setattr(onnxruntime, "InferenceSession", fake_inference_session)
    monkeypatch.setattr(
        transformers,
        "AutoTokenizer",
        types.SimpleNamespace(from_pretrained=fake_from_pretrained),
    )

    runner = SentimentModelRunner(model_dir=tmp_path)
    # Must remain lazy until predict_batch is called
    assert session_calls == []
    assert tokenizer_calls == []

    preds = runner.predict_batch(["kurang memuaskan"])
    assert len(session_calls) == 1
    assert session_calls[0][0] == str(tmp_path / "model.onnx")
    assert session_calls[0][1] == ["CPUExecutionProvider"]
    assert tokenizer_calls == [(str(tmp_path), True)]
    assert preds[0][0] == "Negatif"
    assert preds[0][1] > 0.9


def test_slang_and_stopwords_dictionaries_cover_expected_indonesian_terms():
    from analyzer.nlp import SLANG_PATH, STOPWORDS_PATH, _load_slang_map, _load_stopwords

    assert SLANG_PATH.exists()
    assert STOPWORDS_PATH.exists()

    slang_map = _load_slang_map()
    assert len(slang_map) >= 100
    expected_slang = {
        "yg": "yang",
        "bgt": "banget",
        "gk": "tidak",
        "ga": "tidak",
        "gak": "tidak",
        "nggak": "tidak",
        "tdk": "tidak",
        "tp": "tapi",
        "bkn": "bukan",
        "udh": "sudah",
        "udah": "sudah",
        "blm": "belum",
        "sm": "sama",
        "dgn": "dengan",
        "krn": "karena",
        "bs": "bisa",
        "aja": "saja",
        "sy": "saya",
        "gw": "saya",
        "gue": "saya",
        "lu": "kamu",
        "lo": "kamu",
        "mantul": "mantap",
        "ok": "baik",
        "oke": "baik",
    }
    for slang, standard in expected_slang.items():
        assert slang_map.get(slang) == standard

    stopwords = _load_stopwords()
    for term in ("sih", "nih", "dong", "yg", "gak"):
        assert term in stopwords


def test_preprocess_preserves_standard_terima_kasih_without_beri_leak():
    standard_result = preprocess_comments([_make_raw_record("tk1", "Terima kasih banyak")])
    row_tk1 = standard_result.clean_df.iloc[0]
    assert row_tk1["text_normalized"] == "terima kasih banyak"
    assert "beri" not in row_tk1["tokens_clean"].split()
    assert "beri" not in standard_result.wordcloud_tokens

    slang_result = preprocess_comments([_make_raw_record("tk2", "Tolong kasi info tambahan")])
    row_tk2 = slang_result.clean_df.iloc[0]
    assert row_tk2["text_normalized"] == "tolong beri info tambahan"


def test_preprocess_treats_nan_and_pd_na_text_as_empty_and_sanitizes_comment_id():
    from analyzer.nlp import _clean_raw_text

    assert _clean_raw_text(float("nan")) == ""
    assert _clean_raw_text(pd.NA) == ""

    raw_records = [
        {"comment_id": "id1", "author": "A", "text": float("nan"), "like_count": 0, "published_at": "", "rating": None},
        {"comment_id": "id2", "author": "B", "text": pd.NA, "like_count": 0, "published_at": "", "rating": None},
        {"comment_id": float("nan"), "author": "C", "text": "Komentar valid", "like_count": 0, "published_at": "", "rating": None},
        {"comment_id": pd.NA, "author": "D", "text": "Komentar kedua", "like_count": 0, "published_at": "", "rating": None},
    ]

    result = preprocess_comments(raw_records)

    assert result.raw_count == 4
    assert result.empty_removed_count == 2
    assert result.duplicate_removed_count == 0
    assert result.clean_count == 2
    assert result.clean_df["comment_id"].tolist() == ["", ""]
    assert result.clean_df["text_normalized"].tolist() == ["komentar valid", "komentar kedua"]


def test_analyze_sentiment_caches_default_runner_by_resolved_model_dir(tmp_path, monkeypatch):
    import json
    import types
    import onnxruntime
    import transformers
    from django.test import override_settings

    from analyzer import nlp

    dir_a = tmp_path / "model_a"
    dir_b = tmp_path / "model_b"
    for d in (dir_a, dir_b):
        d.mkdir(parents=True, exist_ok=True)
        (d / "model.onnx").write_bytes(b"fake-onnx")
        (d / "config.json").write_text(
            json.dumps({"id2label": {"0": "positive", "1": "neutral", "2": "negative"}}),
            encoding="utf-8",
        )

    session_loads = []
    tokenizer_loads = []

    class FakeInput:
        def __init__(self, name):
            self.name = name

    class FakeOrtSession:
        def get_inputs(self):
            return [FakeInput("input_ids"), FakeInput("attention_mask")]

        def run(self, output_names, feed_dict):
            batch_len = feed_dict["input_ids"].shape[0]
            logits = np.tile(np.array([[4.0, 0.5, 0.1]], dtype=np.float32), (batch_len, 1))
            return [logits]

    def fake_inference_session(path, providers=None):
        session_loads.append(path)
        return FakeOrtSession()

    class FakeTokenizer:
        def __call__(self, texts, padding=True, truncation=True, max_length=256, return_tensors="np"):
            return {
                "input_ids": np.ones((len(texts), 3), dtype=np.int64),
                "attention_mask": np.ones((len(texts), 3), dtype=np.int64),
            }

    def fake_from_pretrained(path, local_files_only=False):
        tokenizer_loads.append(path)
        return FakeTokenizer()

    monkeypatch.setattr(onnxruntime, "InferenceSession", fake_inference_session)
    monkeypatch.setattr(
        transformers,
        "AutoTokenizer",
        types.SimpleNamespace(from_pretrained=fake_from_pretrained),
    )

    clean_df = pd.DataFrame(
        [
            {
                "comment_id": "c1",
                "text_raw": "Bagus",
                "text_normalized": "bagus",
                "tokens_clean": "bagus",
            }
        ]
    )

    nlp._get_default_sentiment_runner.cache_clear()
    try:
        with override_settings(SENTIMENT_MODEL_DIR=dir_a):
            analyze_sentiment(clean_df)
            analyze_sentiment(clean_df)
        with override_settings(SENTIMENT_MODEL_DIR=dir_a / "." / ""):
            analyze_sentiment(clean_df)

        assert len(session_loads) == 1
        assert len(tokenizer_loads) == 1

        with override_settings(SENTIMENT_MODEL_DIR=dir_b):
            analyze_sentiment(clean_df)

        assert len(session_loads) == 2
        assert len(tokenizer_loads) == 2
    finally:
        nlp._get_default_sentiment_runner.cache_clear()


def test_preprocess_strips_emojis_and_separates_glued_punctuation():
    raw_records = [
        _make_raw_record("e1", "Tuhan memberkati.🙏🔥❤️ gibran.semangat"),
        _make_raw_record("e2", "🙏🙏🙏🔥🔥"),
    ]

    result = preprocess_comments(raw_records)

    assert result.raw_count == 2
    assert result.empty_removed_count == 1
    assert result.clean_count == 1
    row = result.clean_df.iloc[0]
    assert "🙏" not in row["text_normalized"]
    assert "🔥" not in row["text_normalized"]
    assert "gibran. semangat" in row["text_normalized"]
    tokens = row["tokens_clean"].split()
    assert "gibran" in tokens
    assert "semangat" in tokens
    assert all("🙏" not in tok and "🔥" not in tok for tok in result.wordcloud_tokens)


def test_sentiment_model_runner_length_sorted_batching_preserves_order_and_reports_progress():
    class LengthAwareTokenizer:
        def __init__(self):
            self.seen_batches = []

        def __call__(self, texts, padding=True, truncation=True, max_length=256, return_tensors="np"):
            self.seen_batches.append(list(texts))
            ids = np.array([[len(t), 1] for t in texts], dtype=np.int64)
            mask = np.ones_like(ids, dtype=np.int64)
            return {"input_ids": ids, "attention_mask": mask}

    class LengthEchoSession:
        def run(self, output_names, feed_dict):
            lengths = feed_dict["input_ids"][:, 0]
            logits = []
            for length in lengths:
                if length <= 5:
                    logits.append([4.0, 0.0, 0.0])  # Positif
                elif length <= 15:
                    logits.append([0.0, 4.0, 0.0])  # Netral
                else:
                    logits.append([0.0, 0.0, 4.0])  # Negatif
            return [np.array(logits, dtype=np.float32)]

    tokenizer = LengthAwareTokenizer()
    runner = SentimentModelRunner(session=LengthEchoSession(), tokenizer=tokenizer, batch_size=2)

    texts = [
        "komentar ini sangat panjang sekali untuk diuji",  # Negatif (len > 15)
        "oke",                                              # Positif (len <= 5)
        "biasa saja",                                       # Netral (len <= 15)
        "bagus",                                            # Positif (len <= 5)
    ]
    progress_events = []
    preds = runner.predict_batch(texts, progress_cb=lambda done, total: progress_events.append((done, total)))

    # Shortest texts batched together before longer texts
    assert tokenizer.seen_batches[0] == ["oke", "bagus"]
    assert tokenizer.seen_batches[1] == ["biasa saja", "komentar ini sangat panjang sekali untuk diuji"]
    # Predictions scattered back to original input order
    assert [label for label, _ in preds] == ["Negatif", "Positif", "Netral", "Positif"]
    assert progress_events == [(2, 4), (4, 4)]


def test_stemmer_uses_o1_set_dictionary_and_runner_defaults():
    from analyzer.nlp import _get_stemmer

    stemmer = _get_stemmer()
    inner = getattr(stemmer, "delegatedStemmer", stemmer)
    assert isinstance(inner.dictionary.words, set)
    assert stemmer.stem("memperjuangkan") == "juang"

    runner = SentimentModelRunner()
    assert runner.batch_size == 16
    assert runner.max_length == 128



