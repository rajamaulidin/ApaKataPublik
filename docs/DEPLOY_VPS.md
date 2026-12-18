# Panduan Deploy ApaKataPublik ke VPS (Docker + HTTPS Caddy Otomatis)

Panduan ini membawa **ApaKataPublik** dari GitHub langsung online di domain **HTTPS** menggunakan Docker Compose + **Caddy** (sertifikat SSL Let's Encrypt diterbitkan & diperpanjang otomatis).

---

## 0. Spesifikasi Minimum VPS & Domain

- **OS:** Ubuntu 24.04 LTS (64-bit)
- **RAM:** Minimal **4 GB** (2 vCPU) — nyaman untuk model ONNX IndoBERT + PostgreSQL + Redis + Gunicorn
- **Storage:** Minimal **40 GB SSD** (image + model ONNX ~3 GB, sisa lega untuk CSV/PNG 30 hari & database)
- **Domain:** 1 domain aktif (mis. `apakatapublik.id` atau `apakatapublik.com`)

---

## Langkah 1 — Arahkan DNS Domain ke IP VPS

Di panel DNS tempat kamu membeli domain (Cloudflare / Niagahoster / DomaiNesia / Namecheap / dll), tambahkan record berikut:

| Tipe | Nama / Host | Target / Value | Proxy (jika pakai Cloudflare) |
|---|---|---|---|
| `A` | `@` | `<IP_PUBLIC_VPS>` | **DNS Only (awan abu-abu)** dulu saat pertama kali agar Caddy dapat menerbitkan SSL Let's Encrypt |
| `A` | `www` | `<IP_PUBLIC_VPS>` | **DNS Only (awan abu-abu)** |

Tunggu 5–15 menit sampai propagasi DNS selesai (bisa dicek dengan `ping domainkamu.id`).

---

## Langkah 2 — Setup Awal VPS (SSH, Firewall, & Docker)

Masuk ke VPS via SSH:

```bash
ssh root@<IP_PUBLIC_VPS>
```

1. **Update sistem & pasang Firewall (hanya buka SSH 22, HTTP 80, HTTPS 443):**

```bash
apt update && apt upgrade -y
ufw allow OpenSSH
ufw allow 80/tcp
ufw allow 443/tcp
ufw allow 443/udp
ufw --force enable
ufw status
```

2. **Install Docker & Docker Compose Plugin:**

```bash
curl -fsSL https://get.docker.com | sh
docker --version
docker compose version
```

3. *(Opsional tapi disarankan untuk VPS 4 GB RAM)* **Tambahkan Swap 2 GB** agar proses build awal tidak kehabisan memori:

```bash
fallocate -l 2G /swapfile
chmod 600 /swapfile
mkswap /swapfile
swapon /swapfile
echo '/swapfile none swap sw 0 0' >> /etc/fstab
```

---

## Langkah 3 — Clone Repository & Siapkan `.env` Produksi

```bash
mkdir -p /opt/apakatapublik
cd /opt/apakatapublik
git clone https://github.com/rajamaulidin/ApaKataPublik.git .
cp .env.example .env
```

Generate `DJANGO_SECRET_KEY` acak 64 karakter yang kuat:

```bash
openssl rand -hex 32
```

Generate password PostgreSQL acak yang kuat:

```bash
openssl rand -hex 20
```

Buka `.env` dengan `nano .env` dan isi nilai produksi (ganti `domainkamu.id` & semua nilai rahasia):

```env
# Domain & Django Core
APP_DOMAIN=domainkamu.id
DJANGO_SECRET_KEY=<hasil-openssl-rand-hex-32>
DJANGO_DEBUG=False
ALLOWED_HOSTS=domainkamu.id,www.domainkamu.id
CSRF_TRUSTED_ORIGINS=https://domainkamu.id,https://www.domainkamu.id
SECURE_SSL_REDIRECT=True
SECURE_HSTS_SECONDS=31536000

# PostgreSQL & Redis (samakan password di POSTGRES_PASSWORD dan DATABASE_URL)
POSTGRES_DB=apakata_publik
POSTGRES_USER=apakata
POSTGRES_PASSWORD=<hasil-openssl-rand-hex-20>
DATABASE_URL=postgres://apakata:<hasil-openssl-rand-hex-20>@db:5432/apakata_publik
REDIS_URL=redis://redis:6379/0
CELERY_TASK_ALWAYS_EAGER=False

# YouTube Data API v3
YOUTUBE_API_KEY=<YOUTUBE_API_KEY_KAMU>

# Google OAuth (django-allauth)
GOOGLE_CLIENT_ID=<GOOGLE_CLIENT_ID_KAMU>
GOOGLE_CLIENT_SECRET=<GOOGLE_CLIENT_SECRET_KAMU>

# DOKU Checkout API v1 (Production — QRIS Only)
DOKU_CLIENT_ID=<CLIENT_ID_PRODUCTION_BRN_...>
DOKU_SECRET_KEY=<SECRET_KEY_PRODUCTION_SK_...>
DOKU_BASE_URL=https://api.doku.com
DOKU_PAYMENT_METHOD_TYPES=
LOCAL_PAYMENT_SIMULATION=False

# Storage & ML Model Cache
PRIVATE_STORAGE_ROOT=/app/private_storage
SENTIMENT_MODEL_DIR=/app/model_cache
```

Kunci izin file `.env` agar hanya pemilik server yang bisa membacanya:

```bash
chmod 600 .env
```

---

## Langkah 4 — Build & Jalankan Stack Produksi (HTTPS Otomatis)

```bash
cd /opt/apakatapublik
docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
```

> **Catatan:** Build pertama kali akan mengekspor model IndoBERT ke ONNX (butuh beberapa menit di VPS tergantung kecepatan jaringan). Build berikutnya sangat cepat karena layer model sudah di-cache Docker.

Cek status semua container dan log Caddy (SSL Let's Encrypt):

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml ps
docker compose -f docker-compose.yml -f docker-compose.prod.yml logs --tail=30 caddy web
```

Uji akses dari browser ke **`https://domainkamu.id`** — Landing Page harus langsung tampil dengan gembok HTTPS valid!

---

## Langkah 5 — Hubungkan Google OAuth & DOKU Production

### A. Google Cloud Console (Login Google)
1. Buka **Google Cloud Console → Google Auth Platform → Clients** (pilih OAuth Web Client kamu).
2. Tambahkan di **Authorized JavaScript origins**:
   - `https://domainkamu.id`
3. Tambahkan di **Authorized redirect URIs**:
   - `https://domainkamu.id/accounts/google/login/callback/`
4. Di menu **Audience**, ubah status aplikasi dari *Testing* ke **Publish app (In production)** agar semua mahasiswa dengan akun Gmail apa pun bisa login.
5. Setelah login pertama kali memakai Gmail milikmu, jadikan akunmu **Super Admin** (kredit unlimited + akses `/admin/statistik/`):

```bash
docker compose -f docker-compose.yml -f docker-compose.prod.yml exec web python manage.py shell -c "
from accounts.models import User
u = User.objects.get(email='rajamaulidin063@gmail.com')
u.is_staff = True
u.is_superuser = True
u.save(update_fields=['is_staff', 'is_superuser'])
print('Super Admin aktif:', u.email)
"
```

### B. DOKU Dashboard Production (Pembayaran QRIS Asli)
1. Pastikan verifikasi bisnis/merchant di **DOKU Production** (`dashboard.doku.com`) sudah disetujui dan layanan **QRIS** aktif.
2. Di **Settings → Accept Payments → Checkout Appearance → tab Pengaturan Kredensial QRIS**, pastikan kredensial QRIS (Client ID, Shared Key, Client Secret, MPAN, NMID dari tim DOKU) sudah tersimpan.
3. Di **Settings → Notification → HTTP Notifications**, pasang **Notification URL**:
   - `https://domainkamu.id/billing/webhooks/doku/`
4. Pastikan di `.env` VPS sudah memakai `DOKU_BASE_URL=https://api.doku.com` beserta `DOKU_CLIENT_ID` & `DOKU_SECRET_KEY` **Production** (bukan Sandbox).
5. Lakukan 1 kali tes transaksi nyata paket **Rp 5.000** dengan scan QRIS e-wallet pribadi untuk memastikan saldo kredit langsung bertambah otomatis.

---

## Langkah 6 — Perintah Operasional Harian

- **Update kode terbaru dari GitHub (tanpa menghapus database / file user):**
  ```bash
  cd /opt/apakatapublik
  git pull origin main
  docker compose -f docker-compose.yml -f docker-compose.prod.yml up -d --build
  ```
- **Cek log real-time:**
  ```bash
  docker compose -f docker-compose.yml -f docker-compose.prod.yml logs -f web worker
  ```
- **Backup Database PostgreSQL (disarankan rutin mingguan):**
  ```bash
  docker compose -f docker-compose.yml -f docker-compose.prod.yml exec -T db \
    pg_dump -U apakata apakata_publik > backup_$(date +%Y%m%d).sql
  ```
- **Pantau Statistik Konversi & Omzet:** buka `https://domainkamu.id/admin/statistik/` (khusus akun Admin/Super Admin).
