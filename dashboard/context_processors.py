import re

from django.conf import settings


def _normalize_whatsapp_digits(raw: str) -> str:
    digits = re.sub(r"\D+", "", raw or "")
    if digits.startswith("0"):
        digits = "62" + digits[1:]
    return digits


def support_and_site(request) -> dict:
    """Expose support contact channels and absolute base URL metadata to all templates."""
    email = getattr(settings, "SUPPORT_EMAIL", "rajamaulidin063@gmail.com") or ""
    wa_display = getattr(settings, "SUPPORT_WHATSAPP", "") or ""
    wa_digits = _normalize_whatsapp_digits(wa_display)
    wa_url = f"https://wa.me/{wa_digits}" if len(wa_digits) >= 9 else ""

    configured_base = (getattr(settings, "SITE_BASE_URL", "") or "").rstrip("/")
    if configured_base:
        base_url = configured_base
    else:
        base_url = request.build_absolute_uri("/").rstrip("/")

    return {
        "support_contact": {
            "email": email,
            "whatsapp_display": wa_display if wa_url else "",
            "whatsapp_url": wa_url,
        },
        "site_base_url": base_url,
    }
