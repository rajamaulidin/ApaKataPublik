# Dokumen Desain — ApaKataPublik (MVP)

**Tanggal:** 2026-12-16  
**Lokasi Proyek:** `C:\KULIAH\ProgramIseng\ApaKataPublik`  
**Status:** Menunggu Review Teknis & Persetujuan Pemilik Proyek

---

## 1. Tujuan & Latar Belakang (Intent & Why)

**ApaKataPublik** adalah aplikasi web SaaS berbahasa Indonesia untuk mengekstrak dan menganalisis sentimen komentar publik secara otomatis dari media sosial/platform ulasan.

- **Target Pengguna Utama:** Mahasiswa Indonesia (baik jurusan IT maupun non-IT seperti Ilmu Komunikasi, Manajemen, Ekonomi, Psikologi, dan Sosiologi) yang membutuhkan data komentar bersih, terlabel sentimen, metrik evaluasi, dan visualisasi siap pakai untuk keperluan penelitian (skripsi, tugas akhir, jurnal). Pengguna umum (peneliti pasar, pembuat konten, analis) juga dapat memakai layanan yang sama.
- **Masalah yang Diselesaikan:**
  1. Komentar mentah di internet penuh typo, bahasa gaul/slang, emoji, variasi bahasa, spam, dan duplikat sehingga tidak siap langsung diolah.
  2. Mahasiswa—terutama non-IT—kesulitan menyiapkan alur teknis di Google Colab (API/crawling, preprocessing teks Bahasa Indonesia, pelabelan, evaluasi, hingga pembuatan grafik dan word cloud).
- **Model Bisnis (Target ROI > 50%):**
  - **1x Percobaan Gratis** setelah login (maks 500 komentar) agar pengguna memahami alur dan kualitas hasil sebelum membayar.
  - **Rp 5.000 / percobaan** (sistem saldo kredit, maks 3.000 komentar/job).
  - **Rp 20.000 / minggu** (langganan 7 hari, maks 5.000 komentar/job, maks 5 job/hari).
  - **Rp 60.000 / bulan** (langganan 30 hari, maks 5.000 komentar/job, maks 5 job/hari).
  - Pembayaran backend menggunakan **DOKU Checkout** dengan metode **khusus QRIS (*QRIS only*)**. Di tampilan pengguna, halaman dan menu diberi label **"Langganan"** tanpa menyebut nama penyedia DOKU (cukup menjelaskan pembayaran via QRIS).

---

## 2. Goals, Non-Goals, & Anti-Goals

### Goals
1. **Satu Alur Utama yang Sederhana:** Hanya ada satu aksi utama setelah validasi link, yaitu **"Extract Comment & Analysis"** (opsi "Extract Comment" saja dihapus).
2. **MVP 2 Platform Stabil & Margin Tinggi:** Mendukung **YouTube** (komentar utama/*top-level* saja) dan **Google Play Store** (ulasan default Bahasa Indonesia `id`), dengan pilihan urutan komentar **Terbaru** *(default)* atau **Paling Relevan** di kedua platform *(keputusan arsitek agar sampel riset konsisten)*.
3. **Autentikasi Anti-Tuyul:** Wajib login **eksklusif via Google OAuth** untuk seluruh pengguna akhir (pendaftaran email+password dinonaktifkan; login password hanya untuk Admin Panel Django). 1 akun Google = 1x gratis.
4. **Perlindungan Kuota yang Adil:** Link tidak valid, video/aplikasi tidak ditemukan, atau komentar 0/dinonaktifkan **tidak memotong kuota**. Kegagalan teknis server di tengah proses **otomatis mengembalikan (*auto-refund*)** kredit/kuota pengguna.
5. **Pemrosesan Latar Belakang (*Background Job*):** Proses crawling dan NLP berjalan asinkron melalui queue worker, lalu otomatis tersimpan di halaman **Riwayat** pengguna (retensi file unduhan 30 hari).
6. **Output Siap Riset (IT & Non-IT):**
   - **3 File CSV:** Data Mentah, Data Bersih, dan Data Berlabel Sentimen.
   - **Statistik Preprocessing:** Jumlah komentar ditarik, jumlah duplikat dibuang, jumlah kosong/noise dibuang, dan total data bersih.
   - **Metrik Evaluasi Jujur:** Benchmark model (`Accuracy`, `Precision`, `Recall`, `F1-Score`) di dataset acuan Bahasa Indonesia + rata-rata & distribusi *confidence score* pada data baru.
   - **Visualisasi & Aset Skripsi:** Grafik distribusi sentimen, Word Cloud, tombol **Download PNG resolusi tinggi**, dan kotak **Ringkasan Hasil** siap salin untuk Bab 4 laporan/skripsi.

### Non-Goals (Di Luar Ruang Lingkup MVP)
- Ekstraksi komentar **TikTok** dan **X (Twitter)** (ditunda ke fase pasca-MVP karena biaya API/scraper pihak ketiga berisiko membuat ROI < 50% pada harga Rp 5.000).
- Pengambilan balasan komentar (*replies*) di YouTube.
- Workspace interaktif untuk melatih ulang/tuning hyperparameter model oleh user (ala Google Colab) atau fitur upload CSV kustom.
- Aplikasi mobile native (Android/iOS).

### Anti-Goals (Kegagalan Produk Meski Sistem Berjalan)
- Memotong kuota/kredit user ketika link invalid, komentar dinonaktifkan, atau terjadi error sistem.
- Mengarang atau memalsukan metrik Accuracy/Precision/Recall/F1-Score tanpa ground truth atau tanpa penjelasan metodologi yang jujur.
- Membocorkan file CSV/riwayat user ke pengguna lain (akses lintas akun).
- Menumpuk kompleksitas multi-bahasa pemrograman yang memperlambat rilis atau memakan biaya server berlebih.

---

## 3. Batasan & Estimasi Ekonomi (Constraints)

- **Lingkungan Lokal vs Produksi:** Mesin pengembangan lokal menggunakan Windows dengan Python 3.14.2 dan Docker 29.5.2. Karena beberapa paket NLP/ONNX belum tentu tersedia untuk Python 3.14, seluruh aplikasi (web, worker, PostgreSQL, Redis) wajib dijalankan dalam **Docker Compose** berbasis **Python 3.12-slim**.
- **Kuota & Biaya Sumber Data:**
  - **YouTube Data API v3:** Kuota gratis 10.000 unit/hari. Karena hanya menarik komentar utama (`commentThreads.list`, maks 100 komentar/unit), 1 hari dapat melayani hingga ~1.000.000 komentar tanpa biaya API tambahan.
  - **Google Play Store:** Menggunakan library scraper Python (`google-play-scraper`) tanpa biaya API per request, dengan pembatasan jeda request yang wajar agar tidak terkena rate-limit.
- **Estimasi Infrastruktur Produksi:** Satu VPS 2–4 vCPU / 4 GB RAM cukup menjalankan Django, Celery Worker (IndoBERT ONNX CPU), PostgreSQL, dan Redis secara bersamaan (kisaran biaya server ratusan ribu rupiah/bulan, jauh di bawah pendapatan saat pengguna aktif bertumbuh, sehingga ROI > 50% terjaga).
- **Retensi Storage:** File CSV dan PNG hasil analisis dihapus otomatis setelah **30 hari** oleh jadwal pembersihan berkala, sedangkan metadata ringkasan riwayat tetap tersimpan di database.

---

## 4. Pendekatan Arsitektur yang Dipertimbangkan

Sebelum memilih arsitektur final, tiga pendekatan telah dievaluasi (opsi menggunakan Rust juga dievaluasi dan ditolak karena bottleneck sistem berada pada I/O API eksternal dan inferensi NLP Python, bukan kecepatan HTTP server):

1. **Pendekatan 1 (Dipilih): Django + Celery/Redis + Tailwind CSS + HTMX + PostgreSQL**
   - Satu bahasa (Python) dari lapisan web, autentikasi, webhook DOKU, admin panel, antrean background Celery, crawling YouTube/Play Store, preprocessing Sastrawi, hingga inferensi IndoBERT ONNX dan pembuatan grafik PNG.
   - *Trade-off:* UI dibangun dengan Django Templates + Tailwind + HTMX/Alpine.js/Chart.js (tidak se-SPA React, tetapi jauh lebih cepat dibangun, hemat RAM, dan mudah dirawat solo).
2. **Pendekatan 2: Laravel (Web/Auth/Billing) + Python FastAPI Worker**
   - *Trade-off:* Memerlukan dua codebase, dua runtime container, serta jembatan sinkronisasi status/webhook antara PHP dan Python.
3. **Pendekatan 3: Next.js + Supabase + Python FastAPI Worker**
   - *Trade-off:* UX frontend paling fleksibel, tetapi menambah jumlah layanan dan kompleksitas autentikasi/sinkronisasi antar layanan untuk tahap MVP.

---

## 5. Rancangan Sistem & Detail Teknis (The How)

### 5.1 Struktur Aplikasi Django
Proyek berada di `C:\KULIAH\ProgramIseng\ApaKataPublik` dengan pemisahan app berikut:
- `accounts`: Autentikasi Google OAuth (`django-allauth`), profil pengguna, status `free_trial_used`, saldo kredit, dan status langganan.
- `billing`: Katalog paket (`CREDIT_1` Rp 5.000, `WEEKLY` Rp 20.000, `MONTHLY` Rp 60.000), integrasi **DOKU Checkout**, webhook verifikasi signature HMAC-SHA256, dan `CreditLedger` (catatan mutasi kredit).
- `analyzer`: Validasi URL & cek ketersediaan komentar, task Celery untuk crawling YouTube & Google Play Store, preprocessing Sastrawi + normalisasi slang, inferensi IndoBERT ONNX, pembuatan 3 file CSV + gambar PNG resolusi tinggi.
- `dashboard`: Halaman landing/login, form input link & pilihan parameter Play Store, pemantauan progres job real-time via HTMX polling, halaman Riwayat, dan halaman Detail Hasil Analisis.

### 5.2 Alur Utama Pengguna & Mesin Status Job
1. **Login Wajib:** Pengunjung wajib masuk **eksklusif melalui Google OAuth** sebelum dapat menggunakan fitur ekstraksi (form daftar email/password biasa dinonaktifkan).
2. **Validasi Pra-Job (Tidak Memotong Kuota):**
   - User menempelkan URL YouTube (`youtube.com/watch?v=`, `youtu.be/`, `youtube.com/shorts/`) atau Google Play Store (`play.google.com/store/apps/details?id=...`), serta memilih urutan komentar (**Terbaru** [default] atau **Paling Relevan**; untuk Play Store bahasa & negara default Indonesia `lang='id'`, `country='id'`). *(Pilihan urutan seragam untuk kedua platform adalah keputusan arsitek.)*
   - Backend memvalidasi domain secara ketat (allowlist domain resmi untuk mencegah SSRF), mengekstrak `source_id`, lalu melakukan pengecekan ringan:
     - **YouTube:** Panggil `videos.list` (cek video ada & ambil judul) + `commentThreads.list(maxResults=1)` (cek apakah komentar aktif dan tersedia > 0).
     - **Play Store:** Panggil `app()` (cek aplikasi ada & ambil judul) + `reviews(..., count=1)` (cek apakah ada ulasan berbahasa Indonesia).
   - Jika link invalid, video/app tidak ditemukan, atau komentar kosong/dinonaktifkan → tampilkan pesan error yang jelas. Kuota tidak berubah.
3. **Reservasi Kuota Atomik (PostgreSQL `select_for_update`):**
   - Penentuan sumber kuota saat user klik **"Extract Comment & Analysis"**:
     1. **Langganan Aktif** (`subscription_expires_at > now`): otomatis digunakan terlebih dahulu. Cek jumlah job berstatus selain `FAILED` atau `REJECTED` pada hari ini (zona waktu `Asia/Jakarta`) `< 5`. Jika sudah 5, tolak dengan info batas harian tercapai. Batas tarik: **5.000 komentar**.
     2. **Jika tidak berlangganan dan user memiliki KEDUANYA (`free_trial_used == False` DAN `credit_balance >= 1`):** UI menampilkan pilihan eksplisit agar user dapat memilih memakai **1x Gratis (maks 500 komentar)** atau **1 Kredit (maks 3.000 komentar)**. Backend memvalidasi dan mengunci pilihan tersebut secara atomik.
     3. **Jika hanya punya salah satu:** otomatis gunakan `free_trial_used = True` (maks **500 komentar**) atau kurangi `credit_balance` sebanyak `1` dan catat di `CreditLedger` (maks **3.000 komentar**).
     4. **Tidak Punya Kuota:** Arahkan user ke halaman/modal pilih paket pembayaran DOKU.
4. **Eksekusi Background (`Celery + Redis`):**
   - Status berjalan berurutan: `QUEUED` → `CRAWLING` → `PREPROCESSING` → `LABELING` → `GENERATING_ASSETS` → `COMPLETED`.
   - Frontend melakukan HTMX polling setiap 3 detik pada endpoint status job untuk menampilkan progress bar dan tahapan aktif (user juga bisa meninggalkan halaman dan membuka kembali lewat menu **Riwayat**).
5. **Penanganan Kegagalan & Auto-Refund:**
   - Jika job gagal karena error sistem, timeout jaringan, atau gangguan API di tengah jalan (setelah retry terbatas), status menjadi `FAILED`.
   - Sistem otomatis mengembalikan kuota sesuai `quota_source` awal (`credit_balance + 1` dengan entri refund di `CreditLedger`, atau `free_trial_used = False`, atau pembebasan hitungan kuota harian langganan).

### 5.3 Pipeline Crawling, Preprocessing, & NLP (Sesuai Alur Riset)
1. **Crawling Data Mentah (`raw_csv`):**
   - **YouTube:** Ambil komentar utama (*top-level*, tanpa balasan) menggunakan `commentThreads.list` (`textFormat='plainText'`, `order='time'|'relevance'`, `maxResults=100` per halaman) hingga habis atau mencapai `max_comments`.
   - **Play Store:** Ambil ulasan dengan `google-play-scraper` (`lang='id'`, `country='id'`, `sort=NEWEST|MOST_RELEVANT`) hingga habis atau mencapai `max_comments`.
   - Kolom `raw_csv`: `comment_id`, `author`, `text`, `like_count`, `published_at`, `rating` (diisi khusus Play Store, kosong untuk YouTube).
2. **Preprocessing (`clean_csv`):**
   - *Data Cleaning:* Hapus URL, mention (`@username`), tag HTML/karakter kontrol, dan spasi berlebih.
   - *Deduplikasi & Filtering:* Buang komentar yang kosong setelah cleaning dan buang komentar duplikat persis (case-insensitive pada teks yang sudah dirapikan). Catat metrik statistik: `raw_count`, `duplicate_removed_count`, `empty_removed_count`, `clean_count`.
   - *Case Folding & Normalisasi Teks:* Ubah ke huruf kecil, ringkas karakter berulang (mis. `mantapppp` → `mantap`), dan normalisasi kata slang/singkatan Bahasa Indonesia menggunakan kamus normalisasi lokal.
   - *Tokenisasi & Stemming (untuk Word Cloud & kata kunci):* Tokenisasi, hapus stopwords Bahasa Indonesia (Sastrawi + stopwords komentar sosmed seperti *yg, gak, sih, nih, dong*), dan stemming Sastrawi untuk representasi kata dasar pada Word Cloud.
   - Kolom `clean_csv`: `comment_id`, `text_raw`, `text_normalized`, `tokens_clean`.
   - **Kasus Khusus `clean_count == 0`:** Jika komentar mentah berhasil ditarik (`raw_count > 0`) tetapi seluruhnya terfilter sebagai noise/duplikat/kosong (`clean_count == 0`), pipeline **melewati** tahap pelabelan IndoBERT serta pembuatan Word Cloud/grafik sentimen, lalu langsung menandai job sebagai **`COMPLETED`** (kuota tetap terpakai). Halaman hasil menampilkan tombol unduh `raw_csv`, statistik pembersihan, dan pesan penjelas bahwa tidak ada komentar valid yang tersisa untuk dianalisis.
3. **Pelabelan Sentimen (`labeled_csv`):**
   - Menggunakan model **Pre-trained IndoBERT Sentiment 3 Kelas** (`Positif`, `Netral`, `Negatif`) yang dijalankan dalam format **ONNX Runtime (CPU)** secara batch untuk efisiensi RAM dan kecepatan.
   - Input ke IndoBERT menggunakan teks hasil cleaning & normalisasi (tanpa stemming agar konteks kalimat dan negasi seperti `"tidak bagus"` tetap utuh).
   - Kolom `labeled_csv`: semua kolom penting `clean_csv` ditambah `sentiment` (`Positif` / `Netral` / `Negatif`) dan `confidence_score` (`0.0000`–`1.0000`).
4. **Evaluasi, Visualisasi, & Aset Skripsi:**
   - **Panel Metrik Evaluasi:** Menampilkan metrik benchmark resmi model (`Accuracy`, `Precision`, `Recall`, `F1-Score`) beserta keterangan dataset acuan, ditambah metrik kualitas pada data job ini (`avg_confidence`, proporsi prediksi ber-confidence tinggi ≥ 0.80, dan statistik pembersihan data). Disertai penjelasan ringkas berbahasa awam untuk mahasiswa non-IT.
   - **Visualisasi Interaktif + Download PNG Resolusi Tinggi:**
     - Grafik Distribusi Sentimen (Bar & Donut Chart di web via Chart.js + file PNG resolusi tinggi via `matplotlib` untuk diunduh).
     - Word Cloud resolusi tinggi (`wordcloud` + `matplotlib`) disimpan sebagai PNG untuk diunduh.
   - **Kotak Ringkasan Hasil Siap Salin:** Paragraf otomatis berbahasa Indonesia baku berisi sumber data, jumlah komentar mentah & bersih, komposisi persentase Positif/Netral/Negatif, kata yang paling sering muncul, dan rata-rata tingkat keyakinan model.

### 5.4 Integrasi Pembayaran DOKU Checkout
- **Pembuatan Transaksi:** Saat user memilih paket (`CREDIT_1`: Rp 5.000, `WEEKLY`: Rp 20.000, `MONTHLY`: Rp 60.000) di halaman **Langganan**, backend membuat `PaymentOrder` dengan `invoice_number` unik dan memanggil endpoint DOKU Checkout API (`/checkout/v1/payment`) dengan membatasi metode ke **QRIS saja** (`payment.payment_method_types = ["QRIS"]`) menggunakan header autentikasi HMAC-SHA256 (`Client-Id`, `Request-Id`, `Request-Timestamp`, `Signature`).
- **Halaman Pembayaran:** User diarahkan ke `payment_url` checkout untuk memindai QRIS. Di antarmuka pengguna (menu & halaman **Langganan**), copywriting hanya menampilkan skema langganan umum dan keterangan pembayaran **khusus via QRIS** tanpa menyebut nama DOKU.
- **Webhook DOKU (`POST /billing/webhooks/doku/`):**
  - Wajib memverifikasi signature HMAC-SHA256 dan nilai `amount` sebelum memproses.
  - Idempoten: jika `PaymentOrder` sudah berstatus `PAID`, kembalikan HTTP 200 tanpa mengkreditkan ulang.
  - Jika pembayaran valid & sukses: ubah status ke `PAID` dan dalam transaksi atomik tambahkan `credit_balance += 1` (untuk `CREDIT_1`) atau perpanjang `subscription_expires_at` (+7 hari / +30 hari dari `max(now, subscription_expires_at)`).
- **Mode Pengembangan Lokal:** Mendukung mode DOKU Sandbox melalui variabel lingkungan (`.env`) serta endpoint/command simulasi webhook khusus `DEBUG=True` untuk pengujian end-to-end tanpa biaya riil.

### 5.5 Skema Data Inti
- **`User`:** `id`, `email`, `google_id`, `free_trial_used` (bool), `credit_balance` (int), `subscription_plan` (nullable), `subscription_expires_at` (datetime nullable).
- **`PaymentOrder`:** `id`, `user`, `invoice_number` (unique), `package_code`, `amount_idr`, `status` (`PENDING`/`PAID`/`EXPIRED`/`FAILED`), `payment_url`, `paid_at`, `created_at`.
- **`CreditLedger`:** `id`, `user`, `delta`, `reason` (`PURCHASE`/`CONSUME`/`REFUND`), `order` (nullable), `job` (nullable), `created_at`.
- **`AnalysisJob`:** `id` (UUID), `user`, `platform` (`YOUTUBE`/`PLAYSTORE`), `source_url`, `source_id`, `source_title`, `sort_order` (`NEWEST`/`RELEVANT`), `quota_source` (`FREE`/`CREDIT`/`SUBSCRIPTION`), `max_comments`, `status`, `progress_percent`, `raw_count`, `duplicate_removed_count`, `empty_removed_count`, `clean_count`, `sentiment_summary` (JSON nullable), `avg_confidence` (float nullable), `raw_csv_path`, `clean_csv_path` (nullable), `labeled_csv_path` (nullable), `chart_dist_png_path` (nullable), `wordcloud_png_path` (nullable), `assets_expired_at`, `error_message`, `created_at`, `completed_at`.

### 5.6 Keamanan & Kontrol Akses
- **Anti-IDOR:** Seluruh detail job dan endpoint unduhan CSV/PNG menggunakan `UUID` dan wajib memverifikasi `job.user_id == request.user.id` melalui file-serving view (bukan folder media statis terbuka).
- **Anti-SSRF:** Validasi domain URL input secara ketat sebelum melakukan panggilan HTTP/API eksternal.
- **Rate Limiting:** Pembatasan rate request untuk endpoint validasi link agar kuota YouTube API dan scraper Play Store tidak disalahgunakan.

---

## 6. Hal yang Diserahkan ke Implementer (What's Left to the Builder)

- Pemilihan model pre-trained IndoBERT sentiment 3-kelas spesifik dari HuggingFace (misal `mdhugol/indonesia-bert-sentiment-classification` atau `w11wo/indonesian-roberta-base-sentiment-classifier`), skrip konversi/bundling ke ONNX saat build Docker image, dan pencatatan skor benchmark resmi model tersebut ke konfigurasi metadata aplikasi.
- Penyusunan kamus normalisasi slang Bahasa Indonesia awal dan daftar custom stopwords komentar media sosial.
- Arah UI/UX terpilih: **Konsep 2 ("Studio Humanis Non-IT")** — latar krem hangat (`#FFFBF2`), kartu putih border `#E7E0D3`, aksen terakota (`#C2410C`), panel pratinjau output di samping form input, menu navigasi **Langganan** (bukan *Harga*), dan penjelasan metrik yang ramah mahasiswa non-IT.
- Penyediaan halaman statis pendukung standar SaaS/DOKU (Syarat & Ketentuan, Kebijakan Privasi, dan Panduan Singkat Metodologi untuk Mahasiswa).
