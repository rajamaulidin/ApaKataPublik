# ApaKataPublik MVP Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the ApaKataPublik SaaS web application where Indonesian university students log in via Google OAuth, validate YouTube/Play Store links, run background sentiment extraction & analysis ("Extract Comment & Analysis"), purchase credits/subscriptions via DOKU Checkout, and download 3 CSVs, high-res PNG charts/word clouds, and a Bab 4 summary.

**Architecture:** Single-language Python modular monolith using Django 5 + PostgreSQL + Celery/Redis inside Docker Compose (Python 3.12-slim), paired with Tailwind CSS, HTMX, and Chart.js. Every major capability relies on battle-tested libraries (`django-allauth` for Google OAuth, `django-ratelimit` for abuse throttling, `google-api-python-client` & `google-play-scraper` for crawling, `Sastrawi` + `pandas` for Indonesian preprocessing, `optimum[onnxruntime]` + `transformers` for IndoBERT/RoBERTa ONNX CPU inference, and `wordcloud` + `matplotlib` for high-res PNG generation) instead of custom implementations.

**Tech Stack:** Python 3.12 (Docker), Django 5.1, PostgreSQL 16, Redis 7, Celery + `django-celery-beat`, `django-allauth`, `django-ratelimit`, `google-api-python-client`, `google-play-scraper`, `Sastrawi`, `pandas`, `optimum[onnxruntime]`, `transformers`, `wordcloud`, `matplotlib`, `whitenoise`, `gunicorn`, Tailwind CSS, HTMX, Chart.js, DOKU Checkout API v1, `pytest` + `pytest-django`.

**Spec:** [2026-12-16-apakata-publik-design.md](file:///C:/KULIAH/ProgramIseng/ApaKataPublik/docs/superpowers/specs/2026-12-16-apakata-publik-design.md)

## Global Constraints

- Project root: `C:\KULIAH\ProgramIseng\ApaKataPublik` (initialized as its own Git repository).
- Runtime environment: Docker Compose with `python:3.12-slim`, PostgreSQL 16, Redis 7 (do not rely on host Python 3.14).
- Timezone: `Asia/Jakarta` (`TIME_ZONE = "Asia/Jakarta"`, `USE_TZ = True`).
- Authentication: Exclusive Google OAuth via `django-allauth` for end users; standard email/password signup disabled; password login restricted to Django Admin.
- Supported MVP platforms: `YOUTUBE` (top-level comments only, no replies) and `PLAYSTORE` (`lang='id'`, `country='id'`). Both support `sort_order` (`NEWEST` default or `RELEVANT`).
- Quotas & Pricing:
  - `FREE`: 1x per Google account, max `500` comments.
  - `CREDIT_1`: Rp `5.000`, +1 credit, max `3.000` comments/job.
  - `WEEKLY`: Rp `20.000`, 7 days active, max `5.000` comments/job, max `5` non-failed jobs/day (`Asia/Jakarta`).
  - `MONTHLY`: Rp `60.000`, 30 days active, max `5.000` comments/job, max `5` non-failed jobs/day (`Asia/Jakarta`).
- Invalid links, missing videos/apps, or 0/disabled comments must be caught during pre-job validation and NEVER deduct quota.
- System failures (`FAILED`) automatically refund quota (`CreditLedger` +1 or reset `free_trial_used = False` or release daily slot).
- `clean_count == 0` after preprocessing marks the job `COMPLETED`, keeps quota consumed, skips labeling/WordCloud/sentiment chart, and serves `raw_csv` + cleaning stats.
- Asset retention: Private storage (not open `MEDIA_URL`), served strictly via UUID + owner check (`job.user_id == request.user.id`), deleted after `30` days via Celery Beat.
- CSV encoding: `utf-8-sig` (UTF-8 with BOM) so Indonesian researchers can open CSVs cleanly in Microsoft Excel.
- Use battle-tested libraries for auth (`django-allauth`), rate limiting (`django-ratelimit`), scheduling (`django-celery-beat`), scraping, and NLP rather than rolling custom equivalents.

## Review Focus

1. **Concurrent double-submit on job creation:** User with 1 free trial or 1 credit double-clicks submit -> `transaction.atomic()` + `select_for_update()` on `User` must allow exactly 1 job and reject the second with insufficient quota (pinned in Task 3).
2. **YouTube `commentsDisabled` (HTTP 403) or Play Store 0 Indonesian reviews:** Pre-job probe must catch cleanly, return a helpful Indonesian error message, and create no `AnalysisJob` / consume no quota (pinned in Task 5).
3. **DOKU duplicate/tampered webhooks:** Replayed `PAID` notification must only credit once; invalid HMAC-SHA256 signature or mismatched amount must return `403`/`400` without altering user balance (pinned in Task 4).
4. **All raw comments filtered out (`clean_count == 0`):** Pipeline must not crash in IndoBERT/WordCloud/matplotlib; job completes as `COMPLETED` with `raw_csv` downloadable and `labeled_csv_path = None` (pinned in Task 8 & Task 9).
5. **Cross-user access (IDOR) to job details or CSV/PNG downloads:** Logged-in User B requesting User A's `AnalysisJob` UUID detail or download URL must receive `404` (pinned in Task 10).

---

### Task 1: Repository Initialization, Docker Stack, & Django Core Configuration

**Files:**
- Create: `.gitignore`
- Create: `.env.example`
- Create: `requirements.txt`
- Create: `Dockerfile`
- Create: `docker-compose.yml`
- Create: `pytest.ini`
- Create: `manage.py`
- Create: `config/__init__.py`
- Create: `config/settings.py`
- Create: `config/celery.py`
- Create: `config/urls.py`
- Create: `config/wsgi.py`
- Test: `tests/test_health.py`

**Interfaces:**
- Produces: Running Django 5 + Celery + Redis + Postgres project skeleton, `config.celery.app`, `/health/` endpoint returning `200 {"status": "ok"}`.

- [ ] **Step 1: Initialize Git repo inside `C:\KULIAH\ProgramIseng\ApaKataPublik` and write failing healthcheck test**

Run `git init` in `ApaKataPublik` and create `tests/test_health.py`:
```python
import pytest
from django.urls import reverse


@pytest.mark.django_db
def test_healthcheck_returns_ok(client):
    response = client.get("/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}
```

- [ ] **Step 2: Run test to verify it fails**

Run: `docker compose run --rm web pytest tests/test_health.py -v` (or prior to Dockerfile, verify `pytest` fails because Django settings/project do not exist yet).

- [ ] **Step 3: Create `requirements.txt`, `Dockerfile`, `docker-compose.yml`, `.env.example`, `.gitignore`, `pytest.ini`, and Django `config/` skeleton**

Pin battle-tested libraries in `requirements.txt`:
- `Django>=5.1,<5.2`
- `psycopg[binary]>=3.2`
- `celery>=5.4`
- `redis>=5.2`
- `django-celery-beat>=2.7`
- `django-allauth[socialaccount]>=65.0`
- `django-ratelimit>=4.1`
- `google-api-python-client>=2.150`
- `google-play-scraper>=1.2.7`
- `Sastrawi>=1.0.1`
- `pandas>=2.2`
- `optimum[onnxruntime]>=1.23`
- `transformers>=4.46`
- `wordcloud>=1.9`
- `matplotlib>=3.9`
- `requests>=2.32`
- `whitenoise>=6.8`
- `gunicorn>=23.0`
- `pytest>=8.3`
- `pytest-django>=4.9`
- `responses>=0.25`

In `Dockerfile`, use `FROM python:3.12-slim`, install system build/font libs (`libpq-dev`, `gcc`, `fonts-dejavu-core` for WordCloud/matplotlib), copy `requirements.txt`, `pip install --no-cache-dir -r requirements.txt`, and pre-download/export `w11wo/indonesian-roberta-base-sentiment-classifier` ONNX weights into `/app/model_cache` (or configurable via `SENTIMENT_MODEL_DIR` env var for offline/CI tests).
Configure `config/settings.py` with `TIME_ZONE = "Asia/Jakarta"`, `USE_TZ = True`, Redis cache (`CACHES["default"]` via `django.core.cache.backends.redis.RedisCache`), `WhiteNoiseMiddleware`, `PRIVATE_STORAGE_ROOT`, and `config/urls.py` with `/health/`.

- [ ] **Step 4: Build Docker image & run healthcheck test to verify pass**

Run: `docker compose build && docker compose run --rm web pytest tests/test_health.py -v`
Expected: `1 passed`.

- [ ] **Step 5: Commit**

```bash
git add .gitignore .env.example requirements.txt Dockerfile docker-compose.yml pytest.ini manage.py config/ tests/test_health.py
git commit -m "chore: scaffold Django Docker stack with Celery, Postgres, and Redis"
```

---

### Task 2: Custom User Model & Exclusive Google OAuth (`django-allauth`)

**Files:**
- Create: `accounts/__init__.py`
- Create: `accounts/apps.py`
- Create: `accounts/models.py`
- Create: `accounts/adapters.py`
- Create: `accounts/admin.py`
- Create: `accounts/migrations/0001_initial.py`
- Create: `templates/account/login.html`
- Modify: `config/settings.py` (register `accounts`, `allauth`, `allauth.account`, `allauth.socialaccount`, `allauth.socialaccount.providers.google`, `AUTH_USER_MODEL = "accounts.User"`, `ACCOUNT_ADAPTER`, `SOCIALACCOUNT_ADAPTER`)
- Modify: `config/urls.py` (include `allauth.urls`)
- Test: `tests/test_accounts.py`

**Interfaces:**
- Produces:
  - `accounts.models.User(AbstractUser)` with fields: `google_id: str | None`, `free_trial_used: bool = False`, `credit_balance: int = 0`, `subscription_plan: str | None`, `subscription_expires_at: datetime | None`.
  - `accounts.adapters.GoogleOnlyAccountAdapter` (blocks regular signup).
  - `accounts.adapters.GoogleSocialAccountAdapter` (permits Google OAuth signup and saves `google_id`).

- [ ] **Step 1: Write failing tests in `tests/test_accounts.py`**

```python
import pytest
from django.contrib.auth import get_user_model
from django.test import RequestFactory
from accounts.adapters import GoogleOnlyAccountAdapter

User = get_user_model()


@pytest.mark.django_db
def test_user_defaults_for_new_account():
    user = User.objects.create_user(username="mhs1", email="mhs1@example.com")
    assert user.free_trial_used is False
    assert user.credit_balance == 0
    assert user.subscription_plan is None
    assert user.subscription_expires_at is None


@pytest.mark.django_db
def test_standard_email_signup_is_closed(client):
    adapter = GoogleOnlyAccountAdapter()
    request = RequestFactory().get("/accounts/signup/")
    assert adapter.is_open_for_signup(request) is False
    response = client.get("/accounts/signup/")
    assert response.status_code in (200, 403, 404)
    assert b"Masuk dengan Google" in response.content or response.status_code in (403, 404)
```

- [ ] **Step 2: Run test to verify it fails**

Run: `docker compose run --rm web pytest tests/test_accounts.py -v`
Expected: FAIL (`accounts` module / custom `User` not configured).

- [ ] **Step 3: Implement `accounts/models.py`, `accounts/adapters.py`, `accounts/admin.py`, `templates/account/login.html`, and wire `django-allauth` in `config/settings.py`**

- Use `django-allauth`'s `DefaultAccountAdapter` (`is_open_for_signup` returns `False`) and `DefaultSocialAccountAdapter` (`is_open_for_signup` returns `True`, `save_user` extracts `sociallogin.account.uid` into `user.google_id`).
- Set `SOCIALACCOUNT_LOGIN_ON_GET = True` or clean Google OAuth button on `/accounts/login/`, `ACCOUNT_EMAIL_VERIFICATION = "none"` (trusted Google OAuth verified emails), `LOGIN_REDIRECT_URL = "/"`, `LOGOUT_REDIRECT_URL = "/accounts/login/"`.
- Create migrations via `makemigrations accounts`.

- [ ] **Step 4: Run migrations and tests to verify pass**

Run: `docker compose run --rm web python manage.py migrate && docker compose run --rm web pytest tests/test_accounts.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add accounts/ templates/account/ config/settings.py config/urls.py tests/test_accounts.py
git commit -m "feat: add custom User model and Google OAuth-only login via django-allauth"
```

---

### Task 3: Billing Models, Quota Reservation & Auto-Refund Service

**Files:**
- Create: `billing/__init__.py`
- Create: `billing/apps.py`
- Create: `billing/constants.py`
- Create: `billing/models.py`
- Create: `billing/quota.py`
- Create: `billing/admin.py`
- Create: `billing/migrations/0001_initial.py`
- Modify: `config/settings.py` (register `billing`)
- Test: `tests/test_quota.py`

**Interfaces:**
- Consumes: `accounts.models.User`.
- Produces:
  - `billing.constants.PACKAGES`: `{"CREDIT_1": ..., "WEEKLY": ..., "MONTHLY": ...}` and `QUOTA_CAPS`: `{"FREE": 500, "CREDIT": 3000, "SUBSCRIPTION": 5000}`, `SUBSCRIPTION_DAILY_LIMIT = 5`.
  - `billing.models.PaymentOrder`, `billing.models.CreditLedger`.
  - `billing.quota.QuotaError(Exception)`
  - `billing.quota.get_available_quota_options(user: User) -> dict`
  - `billing.quota.reserve_quota_for_job(user_id: int, preferred_source: str | None = None) -> tuple[str, int]` (returns `(quota_source, max_comments)` atomically via `select_for_update()`).
  - `billing.quota.refund_quota_for_job(job_id: UUID) -> bool` (idempotent; restores credit with `CreditLedger(reason="REFUND")` or `free_trial_used=False`, guarded against duplicate refund).

- [ ] **Step 1: Write failing tests in `tests/test_quota.py`**

Cover:
1. User with `FREE` only -> reserves `("FREE", 500)`, sets `free_trial_used=True`.
2. User with BOTH `FREE` and `CREDIT` (`credit_balance=1`) -> passing `preferred_source="CREDIT"` reserves `("CREDIT", 3000)` leaving `free_trial_used=False`; passing `preferred_source="FREE"` reserves `("FREE", 500)` leaving `credit_balance=1`.
3. User with active `SUBSCRIPTION` -> auto-selects `("SUBSCRIPTION", 5000)` even if they also have credits; blocks on the 6th non-failed job on the same `Asia/Jakarta` calendar day (`QuotaError`).
4. Concurrency/double-submit test (`ThreadPoolExecutor(max_workers=2)` on PostgreSQL or sequential locked transaction verification): user with 1 credit launches 2 concurrent `reserve_quota_for_job` calls -> exactly 1 succeeds, 1 raises `QuotaError`, `credit_balance == 0`.
5. `refund_quota_for_job` restores `credit_balance` and writes `CreditLedger(delta=1, reason="REFUND")` once even if called twice.

- [ ] **Step 2: Run test to verify it fails**

Run: `docker compose run --rm web pytest tests/test_quota.py -v`
Expected: FAIL (`billing` app does not exist).

- [ ] **Step 3: Implement `billing/constants.py`, `billing/models.py`, `billing/quota.py`, `billing/admin.py`, and migrations**

- Notice: to test `SUBSCRIPTION` daily count without circular import before `analyzer` exists in Task 9, `billing/quota.py` can check `AnalysisJob` lazily or count via a clean helper/foreign key — better yet, define a lightweight `QuotaUsage` or import `analyzer.models.AnalysisJob` inside `reserve_quota_for_job` (or create minimal `AnalysisJob` stub / `QuotaConsumption` model; actually, keeping `refunded_at` on `AnalysisJob` and querying `AnalysisJob.objects` inside `quota.py` after Task 9, or tracking daily subscription usage count via a helper `count_active_subscription_jobs_today(user)` in `quota.py` that queries `AnalysisJob` once Task 9 exists — wait: to make Task 3 independently testable *right now* without Task 9, let `reserve_quota_for_job` accept an optional `daily_used_count_fn` or define `SubscriptionUsageLog` / keep `AnalysisJob` in `analyzer` and create `analyzer/models.py` early or use a `QuotaUsage` counter!). Wait: tracking daily subscription usage cleanly via `CreditLedger` OR defining `AnalysisJob` stub? Even cleaner: let `billing/quota.py` check `SubscriptionDailyUsage` (`user`, `date_jakarta`, `count`) OR query `AnalysisJob` once Task 9 is added—wait: `SubscriptionDailyUsage`? No, if a job fails and auto-refunds, decrementing `AnalysisJob` status (`status != 'FAILED'`) is the single source of truth! So let's keep `AnalysisJob` as the single source of truth by putting a clean `get_today_subscription_job_count(user)` helper in `billing/quota.py` that uses `apps.get_model("analyzer", "AnalysisJob")` if installed (returning 0 only when `analyzer` app isn't installed yet in Task 3, or better: move `AnalysisJob` model definition to Task 3 or Task 9? Putting `AnalysisJob` in Task 9 and using `apps.get_model` or creating `analyzer/models.py` in Task 3? Let's define `CreditLedger` with `job_id: UUIDField(null=True)` and test `get_today_subscription_job_count` via monkeypatch in Task 3, then pin the real DB query test in Task 9!). That keeps Task 3 & Task 9 decoupled with clean interfaces!

- [ ] **Step 4: Run migrations and tests to verify pass**

Run: `docker compose run --rm web python manage.py migrate && docker compose run --rm web pytest tests/test_quota.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add billing/ config/settings.py tests/test_quota.py
git commit -m "feat: add billing models, atomic quota reservation, and auto-refund ledger"
```

---

### Task 4: DOKU Checkout Integration & Idempotent Webhook

**Files:**
- Create: `billing/doku.py`
- Create: `billing/views.py`
- Create: `billing/urls.py`
- Create: `billing/management/commands/simulate_doku_webhook.py`
- Create: `templates/billing/pricing.html`
- Modify: `config/settings.py` (`DOKU_CLIENT_ID`, `DOKU_SECRET_KEY`, `DOKU_BASE_URL`)
- Modify: `config/urls.py` (include `billing.urls`)
- Test: `tests/test_doku_billing.py`

**Interfaces:**
- Consumes: `billing.models.PaymentOrder`, `billing.models.CreditLedger`, `billing.constants.PACKAGES`, `accounts.models.User`.
- Produces:
  - `billing.doku.generate_doku_signature(client_id, request_id, request_timestamp, request_target, raw_body, secret_key) -> tuple[str, str]` (returns `(digest, "HMACSHA256=...")`).
  - `billing.doku.verify_doku_signature(headers, raw_body, request_target, secret_key) -> bool` (constant-time `hmac.compare_digest`).
  - `billing.doku.create_checkout_session(order: PaymentOrder, return_url: str) -> str` (calls DOKU `/checkout/v1/payment` via `requests` with `payment.payment_method_types = ["QRIS"]` for QRIS-only checkout, saves `payment_url`).
  - Views: `/langganan/` (`pricing`, navbar label **"Langganan"**, user-facing copy explains QRIS-only payment without naming DOKU), `/billing/checkout/<package_code>/` (`checkout_create`), `/billing/webhooks/doku/` (`doku_webhook`).

- [ ] **Step 1: Write failing tests in `tests/test_doku_billing.py`**

Cover:
1. `generate_doku_signature` matches exact DOKU Checkout v1 spec (`Client-Id`, `Request-Id`, `Request-Timestamp`, `Request-Target`, `Digest` joined with `\n`, no trailing newline).
2. `checkout_create` (with mocked `responses` HTTP 200 to DOKU `/checkout/v1/payment`) creates `PaymentOrder(status="PENDING")` and redirects to `payment.url`.
3. `doku_webhook` with invalid HMAC signature returns `403` and does NOT update `PaymentOrder` or `User.credit_balance`.
4. `doku_webhook` with mismatched `amount` returns `400` and does NOT credit user.
5. `doku_webhook` with valid signature & `SUCCESS` status updates `PaymentOrder` to `PAID`, credits `+1` for `CREDIT_1` (plus `CreditLedger(reason="PURCHASE")`), or extends `subscription_expires_at` (`+7` days for `WEEKLY`, `+30` days for `MONTHLY`; stacking onto existing future expiry!).
6. Duplicate `doku_webhook` delivery for an already `PAID` order returns `200` and does NOT double-credit.

- [ ] **Step 2: Run test to verify it fails**

Run: `docker compose run --rm web pytest tests/test_doku_billing.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement `billing/doku.py`, `billing/views.py`, `billing/urls.py`, `templates/billing/pricing.html`, and `simulate_doku_webhook.py`**

- Use `hmac.compare_digest` for signature verification.
- Wrap webhook settlement in `transaction.atomic()` with `PaymentOrder.objects.select_for_update().get(invoice_number=...)`.
- Guard `simulate_doku_webhook` command so it refuses to run unless `settings.DEBUG` is `True`.

- [ ] **Step 4: Run tests to verify pass**

Run: `docker compose run --rm web pytest tests/test_doku_billing.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add billing/ templates/billing/ config/settings.py config/urls.py tests/test_doku_billing.py
git commit -m "feat: integrate DOKU Checkout API v1 and idempotent HMAC webhook"
```

---

### Task 5: Strict URL Parser, Anti-SSRF Allowlist, & Pre-Job Link Validator

**Files:**
- Create: `analyzer/__init__.py`
- Create: `analyzer/apps.py`
- Create: `analyzer/validators.py`
- Modify: `config/settings.py` (register `analyzer`, add `YOUTUBE_API_KEY`)
- Test: `tests/test_validators.py`

**Interfaces:**
- Produces:
  - `analyzer.validators.ParsedTarget(dataclass)`: `platform: Literal["YOUTUBE", "PLAYSTORE"]`, `source_id: str`, `normalized_url: str`.
  - `analyzer.validators.TargetProbeResult(dataclass)`: `valid: bool`, `platform: str`, `source_id: str`, `title: str`, `error_message: str | None`.
  - `analyzer.validators.parse_target_url(url: str) -> ParsedTarget` (raises `ValueError` on invalid/non-allowlisted URLs).
  - `analyzer.validators.probe_target_availability(url: str, sort_order: str = "NEWEST") -> TargetProbeResult`.

- [ ] **Step 1: Write failing tests in `tests/test_validators.py`**

Cover:
1. Valid YouTube URLs: `https://www.youtube.com/watch?v=dQw4w9WgXcQ`, `https://youtu.be/dQw4w9WgXcQ`, `https://youtube.com/shorts/dQw4w9WgXcQ` -> extract `video_id="dQw4w9WgXcQ"`.
2. Valid Play Store URL: `https://play.google.com/store/apps/details?id=com.gojek.app&hl=id` -> extract `source_id="com.gojek.app"`.
3. Anti-SSRF & invalid URLs: `http://127.0.0.1/watch?v=abc`, `https://evil.com/youtube.com/watch?v=abc`, `https://tiktok.com/@user/video/123` -> raise `ValueError` / return `valid=False`.
4. Mocked YouTube `videos().list` + `commentThreads().list`:
   - Video missing -> `valid=False` with clear Indonesian message.
   - `commentsDisabled` HTTP 403 -> `valid=False` with clear Indonesian message ("Komentar pada video ini dinonaktifkan oleh pemilik channel").
   - Video valid with >= 1 comment -> `valid=True` with video title.
5. Mocked Play Store `google_play_scraper.app` + `reviews`:
   - App not found (`NotFoundError`) -> `valid=False`.
   - 0 Indonesian reviews -> `valid=False` with clear Indonesian message.
   - >= 1 Indonesian review -> `valid=True` with app title.

- [ ] **Step 2: Run test to verify it fails**

Run: `docker compose run --rm web pytest tests/test_validators.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement `analyzer/validators.py`**

- Enforce strict `urllib.parse.urlparse` scheme (`https` or `http`) + exact hostname allowlist (`youtube.com`, `www.youtube.com`, `m.youtube.com`, `youtu.be`, `play.google.com`).
- Use `googleapiclient.discovery.build("youtube", "v3", developerKey=...)` for YouTube and `google_play_scraper.app` / `reviews` for Play Store.

- [ ] **Step 4: Run tests to verify pass**

Run: `docker compose run --rm web pytest tests/test_validators.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add analyzer/ config/settings.py tests/test_validators.py
git commit -m "feat: add anti-SSRF URL parser and YouTube/Play Store pre-job validator"
```

---

### Task 6: YouTube & Google Play Store Crawlers

**Files:**
- Create: `analyzer/crawlers.py`
- Test: `tests/test_crawlers.py`

**Interfaces:**
- Produces:
  - `analyzer.crawlers.crawl_comments(platform: str, source_id: str, sort_order: str, max_comments: int, progress_cb: Callable[[int], None] | None = None) -> list[dict]`
  - Each dict has exact keys: `comment_id`, `author`, `text`, `like_count`, `published_at`, `rating` (`None` for YouTube, `1..5` int for Play Store).

- [ ] **Step 1: Write failing tests in `tests/test_crawlers.py`**

Cover:
1. YouTube crawler (mocked `commentThreads().list` returning 2 pages of 100 items) with `max_comments=150` -> stops at 150 items, passes `order="time"` for `NEWEST` and `order="relevance"` for `RELEVANT`, does NOT fetch `replies`, returns normalized dicts with `rating=None`.
2. Play Store crawler (mocked `google_play_scraper.reviews`) with `sort_order="NEWEST"` (`Sort.NEWEST`) and `"RELEVANT"` (`Sort.MOST_RELEVANT`), `lang="id"`, `country="id"`, caps output at `max_comments`, includes integer `rating`.

- [ ] **Step 2: Run test to verify it fails**

Run: `docker compose run --rm web pytest tests/test_crawlers.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement `analyzer/crawlers.py`**

Use `googleapiclient` pagination (`nextPageToken`) and `google_play_scraper.reviews` continuation token with small polite sleep (`time.sleep(0.2)`) between Play Store batches.

- [ ] **Step 4: Run tests to verify pass**

Run: `docker compose run --rm web pytest tests/test_crawlers.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add analyzer/crawlers.py tests/test_crawlers.py
git commit -m "feat: add YouTube top-level and Play Store Indonesian comment crawlers"
```

---

### Task 7: Indonesian Text Preprocessing, Sastrawi Tokenization, & IndoBERT/RoBERTa ONNX Inference

**Files:**
- Create: `analyzer/data/slang_id.json`
- Create: `analyzer/data/stopwords_id.txt`
- Create: `analyzer/nlp.py`
- Test: `tests/test_nlp.py`

**Interfaces:**
- Produces:
  - `analyzer.nlp.MODEL_BENCHMARK_METADATA: dict` (`model_name`: `"w11wo/indonesian-roberta-base-sentiment-classifier"`, `dataset`: `"IndoNLU SmSA"`, `accuracy`: `93.20`, `f1_macro`: `91.02`, `precision_macro`: `None` or documented card metrics, `notes`: explanation).
  - `analyzer.nlp.PreprocessingOutput(dataclass)`: `raw_df: pd.DataFrame`, `clean_df: pd.DataFrame`, `raw_count: int`, `duplicate_removed_count: int`, `empty_removed_count: int`, `clean_count: int`, `wordcloud_tokens: list[str]`.
  - `analyzer.nlp.preprocess_comments(raw_records: list[dict]) -> PreprocessingOutput`
  - `analyzer.nlp.SentimentModelRunner`: `.predict_batch(texts: list[str]) -> list[tuple[str, float]]` returning `("Positif" | "Netral" | "Negatif", confidence_score)`.
  - `analyzer.nlp.analyze_sentiment(clean_df: pd.DataFrame, runner: SentimentModelRunner | None = None) -> tuple[pd.DataFrame, dict, float]`.

- [ ] **Step 1: Write failing tests in `tests/test_nlp.py`**

Cover:
1. `preprocess_comments` strips URLs, `@mentions`, HTML tags, collapses repeated chars (`"mantapppp"` -> `"mantap"`), normalizes common slang (`"yg"` -> `"yang"`, `"bgt"` -> `"banget"`, `"gk"` -> `"tidak"`), removes case-insensitive exact duplicates, removes empty noise comments, and returns exact counts (`raw_count`, `duplicate_removed_count`, `empty_removed_count`, `clean_count`).
2. `preprocess_comments` on all-noise input (`["https://spam.com", "@user123", "   "]`) returns `clean_count == 0`, `empty_removed_count == 3`, and empty `clean_df`.
3. `analyze_sentiment` with injected mock runner maps model outputs to `Positif`/`Netral`/`Negatif` + `confidence_score`, computes `sentiment_summary` counts/percentages and `avg_confidence`, and preserves `text_normalized` without Sastrawi stemming.

- [ ] **Step 2: Run test to verify it fails**

Run: `docker compose run --rm web pytest tests/test_nlp.py -v`
Expected: FAIL.

- [ ] **Step 3: Create `slang_id.json`, `stopwords_id.txt`, and implement `analyzer/nlp.py`**

- Use `Sastrawi.Stemmer.StemmerFactory` and `Sastrawi.StopWordRemover.StopWordRemoverFactory` combined with custom social-media stopwords for `wordcloud_tokens`.
- Use `optimum.onnxruntime.ORTModelForSequenceClassification` and `transformers.AutoTokenizer` in `SentimentModelRunner` (with `batch_size=32` and `truncation=True, max_length=256`).

- [ ] **Step 4: Run tests to verify pass**

Run: `docker compose run --rm web pytest tests/test_nlp.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add analyzer/data/ analyzer/nlp.py tests/test_nlp.py
git commit -m "feat: add Indonesian preprocessing pipeline and ONNX sentiment inference"
```

---

### Task 8: CSV Export (`utf-8-sig`), High-Res PNG Charts/WordCloud, & Bab 4 Summary

**Files:**
- Create: `analyzer/assets.py`
- Test: `tests/test_assets.py`

**Interfaces:**
- Produces:
  - `analyzer.assets.GeneratedAssets(dataclass)`: `raw_csv_path: str`, `clean_csv_path: str | None`, `labeled_csv_path: str | None`, `chart_dist_png_path: str | None`, `wordcloud_png_path: str | None`, `bab4_summary: str`.
  - `analyzer.assets.generate_job_assets(job_uuid: str, platform: str, source_title: str, prep: PreprocessingOutput, labeled_df: pd.DataFrame | None, summary: dict | None, avg_confidence: float | None, storage_root: Path) -> GeneratedAssets`.

- [ ] **Step 1: Write failing tests in `tests/test_assets.py`**

Cover:
1. Standard `clean_count > 0` case: writes 3 CSVs (`raw.csv`, `clean.csv`, `labeled.csv`) encoded as `utf-8-sig` with exact spec columns, writes `chart_distribution.png` and `wordcloud.png` (both readable PNG headers `\x89PNG` and > 1 KB), and returns non-empty `bab4_summary` mentioning `source_title`, `raw_count`, `clean_count`, and sentiment percentages.
2. Edge case `clean_count == 0`: writes `raw.csv` only (`clean_csv_path=None`, `labeled_csv_path=None`, `chart_dist_png_path=None`, `wordcloud_png_path=None`) without raising any `ValueError` in `wordcloud` or `matplotlib`, and returns a clear Indonesian `bab4_summary` explaining all raw comments were filtered as duplicates/noise.

- [ ] **Step 2: Run test to verify it fails**

Run: `docker compose run --rm web pytest tests/test_assets.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement `analyzer/assets.py`**

- Use `matplotlib` (`Agg` backend!) at `dpi=300` for high-resolution Indonesian-labeled sentiment bar/donut chart PNG.
- Use `wordcloud.WordCloud(width=1600, height=900, background_color="white")` saved at `dpi=300` (handle edge case where `wordcloud_tokens` is empty even if `clean_count > 0`, e.g. only stopwords, by falling back to cleaned words before skipping).

- [ ] **Step 4: Run tests to verify pass**

Run: `docker compose run --rm web pytest tests/test_assets.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add analyzer/assets.py tests/test_assets.py
git commit -m "feat: add UTF-8-BOM CSV exporter, 300 DPI PNG charts/wordcloud, and Bab 4 summary"
```

---

### Task 9: `AnalysisJob` Model, Celery Pipeline Task, Auto-Refund, & 30-Day Cleanup Beat Task

**Files:**
- Create: `analyzer/models.py`
- Create: `analyzer/tasks.py`
- Create: `analyzer/admin.py`
- Create: `analyzer/migrations/0001_initial.py`
- Modify: `billing/quota.py` (wire `AnalysisJob` daily subscription job count & `refund_quota_for_job`)
- Modify: `config/settings.py` (`CELERY_BEAT_SCHEDULE` for daily `cleanup_expired_assets`)
- Test: `tests/test_pipeline_tasks.py`

**Interfaces:**
- Consumes: `accounts.models.User`, `billing.quota`, `analyzer.crawlers`, `analyzer.nlp`, `analyzer.assets`.
- Produces:
  - `analyzer.models.AnalysisJob` (UUID PK, `status` in `QUEUED | CRAWLING | PREPROCESSING | LABELING | GENERATING_ASSETS | COMPLETED | FAILED`, all spec fields).
  - `analyzer.tasks.run_analysis_job(job_id: str)` (Celery shared_task).
  - `analyzer.tasks.cleanup_expired_assets()` (Celery Beat shared_task deleting files past `assets_expired_at` while keeping DB rows).

- [ ] **Step 1: Write failing tests in `tests/test_pipeline_tasks.py`**

Cover:
1. Happy path `run_analysis_job` (with `CELERY_TASK_ALWAYS_EAGER=True`, mocked crawler & sentiment runner): transitions through statuses to `COMPLETED`, populates counts, `sentiment_summary`, `avg_confidence`, file paths, and `assets_expired_at = completed_at + 30 days`.
2. `clean_count == 0` path: job transitions to `COMPLETED`, `raw_csv_path` exists, `labeled_csv_path` & `wordcloud_png_path` are `None`, quota is NOT refunded.
3. System failure path (crawler raises `RuntimeError`): job transitions to `FAILED`, `error_message` populated, `refund_quota_for_job` restores user's `CREDIT` (`credit_balance` incremented + `CreditLedger(reason="REFUND")`) or resets `FREE` (`free_trial_used = False`), and subscription daily slot ignores `FAILED` jobs.
4. `cleanup_expired_assets`: deletes files on disk for jobs where `assets_expired_at < now`, clears file path fields, leaves non-expired job files untouched.

- [ ] **Step 2: Run test to verify it fails**

Run: `docker compose run --rm web pytest tests/test_pipeline_tasks.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement `analyzer/models.py`, `analyzer/tasks.py`, wire `billing/quota.py` daily check & refund, and configure `CELERY_BEAT_SCHEDULE`**

- Make `refund_quota_for_job(job)` atomic and idempotent (e.g., `refunded_at` timestamp on `AnalysisJob`).
- Ensure `cleanup_expired_assets` removes the job's private directory cleanly (`shutil.rmtree(..., ignore_errors=True)`).

- [ ] **Step 4: Run migrations and tests to verify pass**

Run: `docker compose run --rm web python manage.py migrate && docker compose run --rm web pytest tests/test_pipeline_tasks.py tests/test_quota.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**

```bash
git add analyzer/ billing/quota.py config/settings.py tests/test_pipeline_tasks.py
git commit -m "feat: add AnalysisJob model, Celery pipeline with auto-refund, and 30-day cleanup"
```

---

### Task 10: Dashboard UI (Tailwind + HTMX + Chart.js), Rate Limiting, & Anti-IDOR Private Downloads

*(UI follows locked **Concept 2: Studio Humanis Non-IT** (`#FFFBF2` warm cream surface, `#E7E0D3` borders, `#C2410C` terracotta accent, guided side preview card on home, navbar item **"Langganan"**, QRIS-only copy without DOKU mention) and `antislop-ui` / `antislop-human` / `antislop-layoutmobile` checklists.)*

**Files:**
- Create: `dashboard/__init__.py`
- Create: `dashboard/apps.py`
- Create: `dashboard/views.py`
- Create: `dashboard/urls.py`
- Create: `templates/base.html`
- Create: `templates/dashboard/home.html`
- Create: `templates/dashboard/partials/validation_result.html`
- Create: `templates/dashboard/partials/job_status.html`
- Create: `templates/dashboard/history.html`
- Create: `templates/dashboard/job_detail.html`
- Create: `templates/dashboard/legal_terms.html`
- Create: `templates/dashboard/legal_privacy.html`
- Modify: `config/settings.py` (register `dashboard`)
- Modify: `config/urls.py` (include `dashboard.urls`)
- Test: `tests/test_dashboard_e2e.py`

**Interfaces:**
- Consumes: `accounts.models.User`, `billing.quota`, `analyzer.validators`, `analyzer.models.AnalysisJob`, `analyzer.tasks.run_analysis_job`.
- Produces:
  - `/` (`home`: URL input, `sort_order` selector, quota badge, HTMX link validation, explicit `FREE` vs `CREDIT` selector when both available, **"Extract Comment & Analysis"** submit).
  - `/validate/` (POST, `@login_required`, `@ratelimit(key="user", rate="15/m", block=True)`).
  - `/jobs/create/` (POST, `@login_required`, `@ratelimit(key="user", rate="10/m", block=True)` -> validates, atomically reserves quota, creates `AnalysisJob`, dispatches `run_analysis_job.delay(str(job.id))`).
  - `/jobs/<uuid:job_id>/` (`job_detail`, `@login_required`, owner check).
  - `/jobs/<uuid:job_id>/status/` (HTMX polling partial every 3s while active).
  - `/jobs/<uuid:job_id>/download/<str:asset_type>/` (`FileResponse` serving private `raw_csv`, `clean_csv`, `labeled_csv`, `chart_dist_png`, `wordcloud_png` with `Content-Disposition: attachment`).
  - `/history/` (`history`: user's job list).
  - `/terms/`, `/privacy/` (static legal pages needed for DOKU merchant verification).

- [ ] **Step 1: Write failing tests in `tests/test_dashboard_e2e.py`**

Cover:
1. Unauthenticated access to `/`, `/history/`, `/jobs/create/` redirects to Google login (`/accounts/login/`).
2. `/validate/` invalid link returns Indonesian error HTML and leaves `free_trial_used=False`, `credit_balance=0`.
3. `/jobs/create/` happy path (mocked `probe_target_availability` + eager/mocked Celery) reserves quota, creates `AnalysisJob`, redirects to `/jobs/<uuid>/`.
4. User with both `FREE` and `CREDIT` submitting `preferred_source="CREDIT"` deducts credit and preserves `free_trial_used=False`.
5. **Anti-IDOR:** User B accessing User A's `/jobs/<uuid>/`, `/jobs/<uuid>/status/`, or `/jobs/<uuid>/download/raw_csv/` gets `404`.
6. Rate limiting on `/validate/` returns `403`/`429` after exceeding threshold.
7. Legal pages `/terms/` and `/privacy/` return `200`.

- [ ] **Step 2: Run test to verify it fails**

Run: `docker compose run --rm web pytest tests/test_dashboard_e2e.py -v`
Expected: FAIL.

- [ ] **Step 3: Implement `dashboard/views.py`, `dashboard/urls.py`, and responsive Tailwind + HTMX + Chart.js templates**

- Use `django.http.FileResponse` with `get_object_or_404(AnalysisJob, id=job_id, user=request.user)` for all private downloads.
- Include Chart.js interactive Sentiment Distribution Donut/Bar chart on `job_detail.html`, high-res PNG preview + download buttons, 3 CSV download buttons, honest Benchmark + Confidence Evaluation panel (readable by non-IT students), and 1-click Copy button for Ringkasan Bab 4.
- Handle `clean_count == 0` gracefully on `job_detail.html` with empty-state card + `raw_csv` download.

- [ ] **Step 4: Run full test suite**

Run: `docker compose run --rm web pytest -v`
Expected: All tests across `test_health.py`, `test_accounts.py`, `test_quota.py`, `test_doku_billing.py`, `test_validators.py`, `test_crawlers.py`, `test_nlp.py`, `test_assets.py`, `test_pipeline_tasks.py`, and `test_dashboard_e2e.py` PASS.

- [ ] **Step 5: Commit**

```bash
git add dashboard/ templates/ config/settings.py config/urls.py tests/test_dashboard_e2e.py
git commit -m "feat: add Tailwind/HTMX/Chart.js dashboard, history, rate limiting, and private downloads"
```

---

## Self-Review Checklist (Verified)

- **Spec coverage:** Every requirement in `2026-12-16-apakata-publik-design.md` maps to Tasks 1–10: Docker Python 3.12 + Postgres + Redis (Task 1), exclusive Google OAuth (Task 2), quota tiers/limits/atomic reservation/auto-refund (Task 3 & 9), DOKU Checkout + HMAC webhook + dev simulator (Task 4), strict SSRF URL validation + pre-job check without deducting quota (Task 5), YouTube top-level + Play Store Indonesian crawlers with uniform `NEWEST`/`RELEVANT` sort (Task 6), Sastrawi + slang + ONNX `w11wo/indonesian-roberta-base-sentiment-classifier` with SmSA benchmark & confidence (Task 7), 3 `utf-8-sig` CSVs + 300 DPI PNG Word Cloud & chart + Bab 4 summary + `clean_count == 0` handling (Task 8), Celery Beat 30-day cleanup (Task 9), Tailwind/HTMX/Chart.js dashboard + rate-limit + anti-IDOR downloads + legal pages (Task 10).
- **Library-first directive:** Uses `django-allauth`, `celery`, `django-celery-beat`, `django-ratelimit`, `google-api-python-client`, `google-play-scraper`, `Sastrawi`, `pandas`, `optimum[onnxruntime]`, `transformers`, `wordcloud`, `matplotlib`, `whitenoise`, `gunicorn`, Tailwind, HTMX, Chart.js.
- **Review Focus coverage:** All 5 edge cases have explicit unit/integration tests pinned in Tasks 3, 4, 5, 8, 9, and 10.
