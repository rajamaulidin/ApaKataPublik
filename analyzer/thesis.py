"""Automatic Indonesian thesis draft generator (Bab III & Bab IV) grounded in real academic citations."""

from __future__ import annotations

from analyzer.formatting import fmt_id_dec as _fmt_dec, fmt_id_int as _fmt_int
from analyzer.nlp import MODEL_BENCHMARK_METADATA, SENTIMENT_LABELS

PLATFORM_ACADEMIC_DETAILS: dict[str, dict[str, str]] = {
    "YOUTUBE": {
        "name": "YouTube",
        "data_unit": "komentar utama (top-level comments) pengguna pada video YouTube",
        "collection_method": (
            "antarmuka pemrograman aplikasi resmi YouTube Data API v3 "
            "(endpoint commentThreads) untuk menarik komentar publik secara terstruktur"
        ),
    },
    "PLAYSTORE": {
        "name": "Google Play Store",
        "data_unit": "ulasan (reviews) pengguna berbahasa Indonesia pada aplikasi Google Play Store",
        "collection_method": (
            "ekstraksi otomatis ulasan publik Google Play Store (wilayah Indonesia, bahasa id) "
            "berdasarkan urutan pengambilan yang ditentukan"
        ),
    },
}

ACADEMIC_REFERENCES_APA7: tuple[str, ...] = (
    (
        "Adriani, M., Asian, J., Nazief, B., Williams, H. E., & Tahaghoghi, S. M. M. (2007). "
        "Stemming Indonesian: A confix-stripping approach. ACM Transactions on Asian Language "
        "Information Processing (TALIP), 6(4), 1-33. https://doi.org/10.1145/1316457.1316459"
    ),
    (
        "Feldman, R., & Sanger, J. (2007). The text mining handbook: Advanced approaches in "
        "analyzing unstructured data. Cambridge University Press."
    ),
    (
        "Liu, B. (2012). Sentiment analysis and opinion mining. Morgan & Claypool Publishers. "
        "https://doi.org/10.2200/S00416ED1V01Y201204HLT016"
    ),
    (
        "Liu, Y., Ott, M., Goyal, N., Du, J., Joshi, M., Chen, D., Levy, O., Lewis, M., "
        "Zettlemoyer, L., & Stoyanov, V. (2019). RoBERTa: A robustly optimized BERT pretraining "
        "approach. arXiv preprint arXiv:1907.11692. https://arxiv.org/abs/1907.11692"
    ),
    (
        "Wilie, B., Vincentio, K., Winata, G. I., Cahyawijaya, S., Li, X., Lim, Z. Y., Soleman, S., "
        "Mahendra, R., Fung, P., Bahar, S., & Purwarianti, A. (2020). IndoNLU: Benchmark and resources "
        "for evaluating Indonesian natural language understanding. Proceedings of the 1st Conference of "
        "the Asia-Pacific Chapter of the Association for Computational Linguistics and the 10th "
        "International Joint Conference on Natural Language Processing (AACL-IJCNLP), 843-857. "
        "https://doi.org/10.18653/v1/2020.aacl-main.85"
    ),
    (
        "Wongso, W. (2020). Indonesian-roberta-base-sentiment-classifier [Computer software]. "
        "Hugging Face. https://huggingface.co/w11wo/indonesian-roberta-base-sentiment-classifier"
    ),
)


def _resolve_platform_meta(platform: str) -> dict[str, str]:
    key = str(platform or "").strip().upper()
    return PLATFORM_ACADEMIC_DETAILS.get(
        key,
        {
            "name": str(platform or "Platform Sumber"),
            "data_unit": "komentar publik pengguna",
            "collection_method": "ekstraksi otomatis komentar publik dari tautan sumber",
        },
    )


def _format_references_block() -> str:
    lines = ["DAFTAR PUSTAKA (Format APA Edisi ke-7)"]
    for ref in ACADEMIC_REFERENCES_APA7:
        lines.append(f"- {ref}")
    return "\n".join(lines)


def build_thesis_drafts(
    *,
    platform: str,
    source_title: str,
    source_url: str,
    sort_order: str,
    raw_count: int,
    duplicate_removed_count: int,
    empty_removed_count: int,
    clean_count: int,
    counts: dict[str, int] | None,
    percentages: dict[str, float] | None,
    avg_confidence: float | None,
    high_confidence_ratio: float | None,
    top_keywords: list[dict] | list[tuple[str, int]] | None,
    representative_comments: list[dict] | None,
    benchmark: dict | None = None,
    top_keywords_positive: list[dict] | list[tuple[str, int]] | None = None,
    top_keywords_negative: list[dict] | list[tuple[str, int]] | None = None,
    top_phrases_positive: list[dict] | list[tuple[str, int]] | None = None,
    top_phrases_negative: list[dict] | list[tuple[str, int]] | None = None,
) -> dict[str, str]:
    """Generate ready-to-paste Indonesian thesis drafts for Bab III (Metodologi) and Bab IV (Hasil & Pembahasan)."""
    platform_meta = _resolve_platform_meta(platform)
    platform_name = platform_meta["name"]
    title_label = " ".join(str(source_title or "").split()) or "Sumber Data Penelitian"
    sort_label = "Terbaru" if str(sort_order or "").strip().upper() == "NEWEST" else "Paling Relevan"

    bm = benchmark if isinstance(benchmark, dict) else {}
    model_name = str(bm.get("model_name") or MODEL_BENCHMARK_METADATA["model_name"])
    bm_dataset = str(bm.get("dataset") or MODEL_BENCHMARK_METADATA["dataset"])
    bm_acc = float(bm.get("accuracy", MODEL_BENCHMARK_METADATA["accuracy"]))
    bm_f1 = float(bm.get("f1_macro", MODEL_BENCHMARK_METADATA["f1_macro"]))

    raw_n = int(raw_count or 0)
    dup_n = int(duplicate_removed_count or 0)
    empty_n = int(empty_removed_count or 0)
    clean_n = int(clean_count or 0)
    retention_pct = (clean_n / raw_n * 100.0) if raw_n > 0 else 0.0
    removed_total = dup_n + empty_n
    removed_pct = (removed_total / raw_n * 100.0) if raw_n > 0 else 0.0

    references_text = _format_references_block()

    url_clause = f" ({source_url})" if source_url else ""
    bab3 = (
        f"BAB III\n"
        f"METODOLOGI PENELITIAN\n\n"
        f"3.1 Pendekatan dan Alur Penelitian\n"
        f"Penelitian ini menerapkan pendekatan deskriptif kuantitatif berbasis penambangan teks "
        f"(text mining) dan analisis sentimen untuk mengidentifikasi kecenderungan opini publik "
        f"terhadap \"{title_label}\" pada platform {platform_name}. Mengacu pada kerangka analisis "
        f"teks oleh Feldman dan Sanger (2007) serta definisi analisis sentimen oleh Liu (2012), "
        f"alur penelitian dibagi menjadi empat tahapan sistematis, yaitu: (1) pengumpulan data "
        f"komentar publik, (2) prapemrosesan teks Bahasa Indonesia, (3) klasifikasi polaritas "
        f"sentimen menggunakan model pra-latih berbasis Transformer, dan (4) analisis deskriptif "
        f"serta visualisasi hasil.\n\n"
        f"3.2 Teknik Pengumpulan Data\n"
        f"Objek data dalam penelitian ini berupa {platform_meta['data_unit']} yang bersumber dari "
        f"\"{title_label}\"{url_clause}. Pengumpulan data dilakukan melalui {platform_meta['collection_method']} "
        f"dengan kriteria pengurutan \"{sort_label}\". Dari proses ekstraksi tersebut terkumpul "
        f"sebanyak {_fmt_int(raw_n)} komentar mentah (tersimpan terpadu pada berkas hasil_analisis.csv "
        f"dengan kolom penulis teranonimisasi menjadi pseudonim User_001 dst. sesuai etika privasi "
        f"dan UU PDP untuk keperluan audit data penelitian).\n\n"
        f"3.3 Tahapan Prapemrosesan Teks (Text Preprocessing)\n"
        f"Komentar media sosial bersifat tidak terstruktur dan banyak mengandung singkatan, emoji, "
        f"tautan, maupun duplikasi. Oleh karena itu, seluruh data mentah melalui tahapan "
        f"prapemrosesan teks sebagai berikut:\n"
        f"1. Pembersihan Teks (Cleansing) dan Case Folding: menyeragamkan huruf menjadi huruf kecil "
        f"serta menghapus tautan (URL), karakter HTML, mention, emoji, tanda baca berlebih, dan "
        f"spasi ganda.\n"
        f"2. Penghapusan Duplikat dan Noise: mengeliminasi komentar ganda serta komentar kosong atau "
        f"terlalu pendek yang tidak memuat informasi opini.\n"
        f"3. Normalisasi Kata Tidak Baku (Slang Normalization): memetakan bahasa gaul dan singkatan "
        f"Bahasa Indonesia ke padanan kata baku agar lebih mudah dipahami model.\n"
        f"4. Penyaringan Stopwords dan Stemming untuk Ekstraksi Kata Kunci: pada tahap pembuatan "
        f"frekuensi kata dan Word Cloud, kata hubung umum (stopwords) dibuang dan kata berimbuhan "
        f"dikembalikan ke kata dasar menggunakan pustaka PySastrawi yang mengimplementasikan "
        f"algoritma Confix-Stripping Nazief dan Adriani (Adriani et al., 2007). Khusus untuk "
        f"masukan model klasifikasi Transformer, teks tidak di-stemming agar struktur negasi "
        f"(seperti \"tidak bagus\" atau \"kurang membantu\") tetap utuh secara semantik.\n\n"
        f"3.4 Klasifikasi Sentimen Menggunakan Indonesian RoBERTa\n"
        f"Klasifikasi polaritas opini mengacu pada tiga kategori sentimen (Positif, Netral, dan "
        f"Negatif) berdasarkan Liu (2012), menggunakan model pra-latih {model_name} (Wongso, 2020). Model ini "
        f"berbasis arsitektur RoBERTa (Liu et al., 2019) yang telah melalui proses fine-tuning pada "
        f"korpus sentimen Bahasa Indonesia SmSA dalam rangkaian benchmark IndoNLU (Wilie et al., 2020). "
        f"Setiap komentar bersih diprediksi secara otomatis menghasilkan label sentimen beserta nilai "
        f"probabilitas keyakinan (confidence score) pada rentang 0 hingga 1.\n\n"
        f"3.5 Acuan Evaluasi dan Keandalan Hasil\n"
        f"Kinerja dasar model merujuk pada hasil evaluasi resmi pada dataset berlabel {bm_dataset}, "
        f"yaitu Accuracy sebesar {_fmt_dec(bm_acc)}% dan F1-Macro sebesar {_fmt_dec(bm_f1)}% "
        f"(Wilie et al., 2020; Wongso, 2020). Karena komentar baru yang ditarik belum memiliki "
        f"anotasi manual (ground truth), tingkat keandalan pelabelan pada dataset penelitian ini "
        f"dipantau melalui rata-rata confidence score dan proporsi prediksi berkeyakinan tinggi "
        f"(>= 0,80), disertai pemeriksaan kualitatif terhadap contoh komentar representatif serta "
        f"penyediaan 1 berkas terpadu hasil_analisis.csv (tahap mentah, prapemrosesan, tokenisasi, "
        f"hingga pelabelan sentimen) untuk validasi manual peneliti.\n\n"
        f"{references_text}"
    )

    if clean_n == 0:
        bab4 = (
            f"BAB IV\n"
            f"HASIL DAN PEMBAHASAN\n\n"
            f"4.1 Hasil Pengumpulan dan Prapemrosesan Data\n"
            f"Berdasarkan ekstraksi pada platform {platform_name} untuk \"{title_label}\", "
            f"diperoleh sebanyak {_fmt_int(raw_n)} komentar mentah. Namun setelah tahap prapemrosesan, "
            f"seluruh komentar tereliminasi ({_fmt_int(dup_n)} duplikat dan {_fmt_int(empty_n)} "
            f"komentar kosong/noise), sehingga diperoleh 0 komentar bersih. Oleh karena itu, "
            f"tahap klasifikasi sentimen tidak dapat dilanjutkan dan peneliti disarankan memilih "
            f"sumber data dengan volume komentar tekstual yang memadai.\n\n"
            f"{references_text}"
        )
        return {"bab3": bab3, "bab4": bab4, "references": references_text}

    resolved_counts = {lbl: int((counts or {}).get(lbl, 0)) for lbl in SENTIMENT_LABELS}
    resolved_pct = {lbl: float((percentages or {}).get(lbl, 0.0)) for lbl in SENTIMENT_LABELS}

    max_count = max(resolved_counts.values())
    top_labels = [lbl for lbl in SENTIMENT_LABELS if resolved_counts[lbl] == max_count]
    if len(top_labels) == 1:
        dom_label = top_labels[0]
        dom_pct = resolved_pct[dom_label]
        dominance_narration = (
            f"sentimen {dom_label} merupakan kategori yang paling dominan dengan jumlah "
            f"{_fmt_int(resolved_counts[dom_label])} komentar ({_fmt_dec(dom_pct)}%)"
        )
        interpretation_note = {
            "Positif": (
                "Dominasi sentimen positif mengindikasikan bahwa sebagian besar respons publik "
                "memberikan apresiasi, kepuasan, atau dukungan terhadap topik/layanan yang dibahas."
            ),
            "Negatif": (
                "Dominasi sentimen negatif mengindikasikan tingginya keluhan, kritik, atau "
                "ketidakpuasan publik yang menjadi sorotan utama pada objek penelitian."
            ),
            "Netral": (
                "Dominasi sentimen netral menunjukkan bahwa percakapan publik cenderung bersifat "
                "informatif, bertanya, atau menyampaikan pernyataan objektif tanpa muatan emosi kuat."
            ),
        }[dom_label]
    else:
        joined = " dan ".join(top_labels) if len(top_labels) == 2 else ", ".join(top_labels)
        dominance_narration = f"proporsi sentimen dominan terbagi seimbang pada kategori {joined}"
        interpretation_note = (
            "Keseimbangan polaritas tersebut menunjukkan adanya keragaman sudut pandang publik "
            "yang cukup berimbang terhadap objek penelitian."
        )

    def _norm_kw_list(items) -> list[tuple[str, int]]:
        out: list[tuple[str, int]] = []
        for item in (items or [])[:10]:
            if isinstance(item, dict):
                label = item.get("word") if "word" in item else item.get("phrase")
                if label:
                    out.append((str(label), int(item.get("count", 0))))
            elif isinstance(item, (list, tuple)) and len(item) >= 2:
                out.append((str(item[0]), int(item[1])))
        return out

    normalized_kw = _norm_kw_list(top_keywords)
    normalized_pos_kw = _norm_kw_list(top_keywords_positive)
    normalized_neg_kw = _norm_kw_list(top_keywords_negative)
    normalized_pos_ph = _norm_kw_list(top_phrases_positive)
    normalized_neg_ph = _norm_kw_list(top_phrases_negative)

    phrase_sentence = ""
    if normalized_pos_ph or normalized_neg_ph:
        ph_parts: list[str] = []
        if normalized_pos_ph:
            ph_parts.append(
                "frasa pendek Positif meliputi "
                + ", ".join(f'"{p}" ({_fmt_int(c)} kali)' for p, c in normalized_pos_ph[:4])
            )
        if normalized_neg_ph:
            ph_parts.append(
                "frasa pendek Negatif meliputi "
                + ", ".join(f'"{p}" ({_fmt_int(c)} kali)' for p, c in normalized_neg_ph[:4])
            )
        phrase_sentence = " Pada tingkat frasa (2-5 kata tanpa stemming), " + "; sedangkan ".join(ph_parts) + "."

    if normalized_pos_kw or normalized_neg_kw:
        pos_clause = (
            "Pada kelompok komentar Positif, kata kunci dominan meliputi "
            + ", ".join(f'"{w}" ({_fmt_int(c)} kali)' for w, c in normalized_pos_kw[:6])
            + "."
            if normalized_pos_kw
            else "Pada kelompok komentar Positif tidak ditemukan kata kunci dominan yang signifikan."
        )
        neg_clause = (
            "Sementara pada kelompok komentar Negatif, kata kunci dominan meliputi "
            + ", ".join(f'"{w}" ({_fmt_int(c)} kali)' for w, c in normalized_neg_kw[:6])
            + "."
            if normalized_neg_kw
            else "Sementara pada kelompok komentar Negatif tidak ditemukan kata kunci dominan yang signifikan."
        )
        kw_paragraph = (
            f"Berdasarkan frekuensi kemunculan kata pada korpus bersih setelah penghapusan stopwords "
            f"dan stemming Sastrawi (Adriani et al., 2007), pola kata kunci khas dipetakan terpisah menurut "
            f"polaritas sentimen. {pos_clause} {neg_clause}{phrase_sentence} Visualisasi lengkap masing-masing kelompok "
            f"disajikan pada Gambar 4.2 (Word Cloud Positif) dan Gambar 4.3 (Word Cloud Negatif)."
        )
    elif normalized_kw:
        kw_inline = ", ".join(f'"{w}" ({_fmt_int(c)} kali)' for w, c in normalized_kw[:7])
        kw_paragraph = (
            f"Berdasarkan frekuensi kemunculan kata pada korpus bersih setelah penghapusan stopwords "
            f"dan stemming Sastrawi (Adriani et al., 2007), kata kunci yang paling dominan meliputi: "
            f"{kw_inline}. Pola kata kunci ini mencerminkan tema atau aspek utama yang paling sering "
            f"diperbincangkan oleh warganet (lihat Gambar 4.2 Word Cloud Positif dan Gambar 4.3 Word Cloud Negatif)."
        )
    else:
        kw_paragraph = (
            "Tidak ditemukan kata kunci dominan yang signifikan setelah penyaringan stopwords."
        )

    example_lines: list[str] = []
    for idx, sample in enumerate((representative_comments or [])[:3], start=1):
        if not isinstance(sample, dict):
            continue
        q_text = str(sample.get("text") or "").strip()
        if not q_text:
            continue
        s_lbl = str(sample.get("sentiment") or "").strip()
        conf_str = sample.get("confidence_pct")
        if not conf_str and sample.get("confidence_score") is not None:
            conf_str = f"{_fmt_dec(float(sample['confidence_score']) * 100)}%"
        meta_suffix = f" [Sentimen: {s_lbl}" + (f", Confidence: {conf_str}]" if conf_str else "]")
        example_lines.append(f'{idx}. "{q_text}"{meta_suffix}')

    examples_block = ""
    if example_lines:
        examples_block = (
            "\n\nSebagai ilustrasi kualitatif, berikut contoh komentar aktual dari korpus yang "
            "mewakili sentimen dominan dengan tingkat keyakinan model tertinggi:\n"
            + "\n".join(example_lines)
        )

    conf_val = float(avg_confidence) if avg_confidence is not None else 0.0
    conf_pct = conf_val * 100.0
    high_conf_clause = (
        f" Selain itu, sebesar {_fmt_dec(high_confidence_ratio)}% komentar memperoleh skor "
        f"keyakinan tinggi (>= 0,80), yang menandakan konsistensi prediksi model yang baik pada "
        f"mayoritas teks."
        if high_confidence_ratio is not None
        else ""
    )

    bab4 = (
        f"BAB IV\n"
        f"HASIL DAN PEMBAHASAN\n\n"
        f"4.1 Hasil Pengumpulan dan Prapemrosesan Data\n"
        f"Proses pengumpulan data dari platform {platform_name} pada sumber \"{title_label}\" "
        f"(urutan: {sort_label}) berhasil menghimpun sebanyak {_fmt_int(raw_n)} komentar mentah. "
        f"Setelah dilakukan prapemrosesan teks untuk menghilangkan data tidak relevan, sebanyak "
        f"{_fmt_int(removed_total)} komentar ({_fmt_dec(removed_pct)}%) dieliminasi, terdiri atas "
        f"{_fmt_int(dup_n)} komentar duplikat dan {_fmt_int(empty_n)} komentar kosong atau noise, "
        f"sehingga diperoleh {_fmt_int(clean_n)} komentar bersih ({_fmt_dec(retention_pct)}% dari "
        f"data mentah) yang siap diklasifikasikan.\n\n"
        f"Ringkasan Statistik Prapemrosesan Data (Tabel 4.1):\n"
        f"- Komentar Mentah Ditarik (Tahap 1): {_fmt_int(raw_n)} komentar (100,00%)\n"
        f"- Komentar Duplikat Dibuang: {_fmt_int(dup_n)} komentar\n"
        f"- Komentar Kosong / Noise Dibuang: {_fmt_int(empty_n)} komentar\n"
        f"- Data Bersih Dianalisis (Tahap 2-3): {_fmt_int(clean_n)} komentar ({_fmt_dec(retention_pct)}%)\n\n"
        f"4.2 Hasil Klasifikasi Distribusi Sentimen\n"
        f"Seluruh {_fmt_int(clean_n)} komentar bersih diklasifikasikan ke dalam tiga kelas "
        f"polaritas opini menurut Liu (2012) menggunakan model {model_name} (Wongso, 2020). "
        f"Hasil klasifikasi menunjukkan bahwa {dominance_narration}. Rincian sebaran sentimen "
        f"disajikan sebagai berikut (Tabel 4.2 & sisipkan Gambar 4.1 Grafik Distribusi Sentimen PNG):\n"
        f"- Sentimen Positif: {_fmt_int(resolved_counts['Positif'])} komentar ({_fmt_dec(resolved_pct['Positif'])}%)\n"
        f"- Sentimen Netral: {_fmt_int(resolved_counts['Netral'])} komentar ({_fmt_dec(resolved_pct['Netral'])}%)\n"
        f"- Sentimen Negatif: {_fmt_int(resolved_counts['Negatif'])} komentar ({_fmt_dec(resolved_pct['Negatif'])}%)\n"
        f"- Total Data Dianalisis: {_fmt_int(clean_n)} komentar (100,00%)\n\n"
        f"{interpretation_note}\n\n"
        f"4.3 Analisis Kata Kunci Dominan dan Pembahasan Temuan\n"
        f"{kw_paragraph}"
        f"{examples_block}\n\n"
        f"4.4 Evaluasi Keandalan Prediksi dan Keterbatasan Penelitian\n"
        f"Secara metodologis, model {model_name} memiliki kinerja acuan sebesar {_fmt_dec(bm_acc)}% "
        f"Accuracy dan {_fmt_dec(bm_f1)}% F1-Macro pada korpus standar {bm_dataset} (Wilie et al., 2020). "
        f"Pada dataset penelitian ini, rata-rata confidence score prediksi model mencapai "
        f"{_fmt_dec(conf_val, 4)} ({_fmt_dec(conf_pct)}%).{high_conf_clause}\n\n"
        f"Meskipun demikian, terdapat beberapa keterbatasan penelitian yang perlu dicatat secara "
        f"objektif: (1) komentar media sosial kerap mengandung kalimat sarkasme, ironi, bahasa "
        f"gaul kontekstual, maupun komentar berbasis emoji saja (emoji-only) sehingga berpotensi "
        f"menimbulkan kesalahan klasifikasi (misclassification) sebagaimana dibahas oleh Liu (2012); "
        f"dan (2) pelabelan dilakukan secara otomatis tanpa anotasi manual penuh oleh pakar bahasa. "
        f"Untuk penelitian lanjutan, "
        f"peneliti dapat mengambil sampel acak dari berkas hasil_analisis.csv guna melakukan uji kesepakatan "
        f"anotator (inter-annotator agreement) atau fine-tuning tambahan pada domain spesifik.\n\n"
        f"{references_text}"
    )

    return {"bab3": bab3, "bab4": bab4, "references": references_text}
