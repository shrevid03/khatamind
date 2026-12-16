"""Runtime configuration, read from the environment (.env supported)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from dotenv import load_dotenv

load_dotenv()


def _b(name: str, default: str = "false") -> bool:
    return os.getenv(name, default).strip().lower() in {"1", "true", "yes", "on"}


def _f(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, default))
    except ValueError:
        return default


def _s(name: str, default: str = ""):
    return field(default_factory=lambda: os.getenv(name, default).strip())


@dataclass
class Settings:
    # --- Kipps.AI ---------------------------------------------------------------
    kipps_base_url: str = _s("KIPPS_BASE_URL", "https://backend.kipps.ai")
    kipps_api_key: str = _s("KIPPS_API_KEY")
    kipps_auth_prefix: str = _s("KIPPS_AUTH_PREFIX", "Api-Key")  # docs.kipps.ai/developer-api
    kipps_custom_field_key: str = _s("KIPPS_CUSTOM_FIELD_KEY", "name")  # "name" or "id" (verify live)
    kipps_timeout_s: float = field(default_factory=lambda: float(os.getenv("KIPPS_TIMEOUT_S", "10")))
    whatsapp_agent_uuid: str = _s("KIPPS_WHATSAPP_AGENT_UUID")
    voice_campaign_uuid: str = _s("KIPPS_VOICE_CAMPAIGN_UUID")
    # Credit guard (live Kipps only): messages and voice calls go ONLY to these numbers (plus OWNER_WHATSAPP),
    # at most KIPPS_MAX_SENDS_PER_DAY per rolling 24 h. "*" allows everyone (a real shop, not a demo).
    kipps_send_allowlist: str = _s("KIPPS_SEND_ALLOWLIST")
    kipps_max_sends_per_day: int = field(default_factory=lambda: int(os.getenv("KIPPS_MAX_SENDS_PER_DAY", "25")))
    owner_assignee_id: str = _s("KIPPS_OWNER_ASSIGNEE_ID")
    mock_kipps: bool = field(default_factory=lambda: _b("MOCK_KIPPS", "true"))
    # Approved WhatsApp templates, used for business-initiated messages
    templates: dict = field(default_factory=lambda: {
        "owner_alert": os.getenv("TPL_OWNER_ALERT", "km_owner_alert"),
        "owner_digest": os.getenv("TPL_OWNER_DIGEST", "km_owner_digest"),
        "receipt": os.getenv("TPL_RECEIPT", "km_payment_receipt"),
        "welcome": os.getenv("TPL_WELCOME", "km_welcome"),
        "reorder_nudge": os.getenv("TPL_REMINDER", "km_reminder"),
        "festival": os.getenv("TPL_REMINDER", "km_reminder"),
        "cart_reminder": os.getenv("TPL_REMINDER", "km_reminder"),
        "default": os.getenv("TPL_ORDER_UPDATE", "km_order_update"),
    })

    # --- Shop -------------------------------------------------------------------------
    shop_name: str = _s("SHOP_NAME", "Sharma Kirana Store")
    shop_upi_vpa: str = _s("SHOP_UPI_VPA", "sharmakirana@okaxis")
    owner_whatsapp: str = _s("OWNER_WHATSAPP", "+919800000001")
    default_credit_limit: float = field(default_factory=lambda: _f("DEFAULT_CREDIT_LIMIT", 3000))
    # On Render, RENDER_EXTERNAL_URL is set automatically, so PUBLIC_BASE_URL can stay empty there.
    public_base_url: str = field(default_factory=lambda: (
        os.getenv("PUBLIC_BASE_URL", "").strip() or os.getenv("RENDER_EXTERNAL_URL", "").strip()
        or "http://localhost:8000").rstrip("/"))

    # --- Security -------------------------------------------------------------------------
    payment_webhook_secret: str = _s("PAYMENT_WEBHOOK_SECRET", "dev-secret-change-me")   # SIMULATED webhooks only
    # Real Razorpay, TEST MODE ONLY (keys start with rzp_test_). Dashboard → Account & Settings → API Keys / Webhooks.
    razorpay_key_id: str = _s("RAZORPAY_KEY_ID")
    razorpay_key_secret: str = _s("RAZORPAY_KEY_SECRET")
    razorpay_webhook_secret: str = _s("RAZORPAY_WEBHOOK_SECRET")
    tools_api_token: str = _s("TOOLS_API_TOKEN")  # bearer token Kipps API Functions / n8n must send

    # --- AI -----------------------------------------------------------------------------
    anthropic_api_key: str = _s("ANTHROPIC_API_KEY")
    claude_model: str = _s("CLAUDE_MODEL", "claude-opus-5-5")
    # Kipps API Functions time out after ~5 s, so a slow model call must give up early and let the rules answer
    claude_timeout_s: float = field(default_factory=lambda: _f("CLAUDE_TIMEOUT_S", 4.0))

    # --- Guardian thresholds -------------------------------------------------------------
    big_order_amount: float = field(default_factory=lambda: _f("GUARDIAN_BIG_ORDER", 2000))
    duplicate_window_min: float = field(default_factory=lambda: _f("GUARDIAN_DUP_WINDOW_MIN", 10))
    min_ocr_confidence: float = field(default_factory=lambda: _f("MIN_OCR_CONFIDENCE", 0.8))

    # --- Follow-up timing (TIME_SCALE compresses time for demos) -------------------------
    time_scale: float = field(default_factory=lambda: _f("TIME_SCALE", 1))
    pay_reminder_after_h: float = field(default_factory=lambda: _f("PAY_REMINDER_AFTER_H", 24))
    escalation_sla_min: float = field(default_factory=lambda: _f("ESCALATION_SLA_MIN", 30))
    voice_after_h: float = field(default_factory=lambda: _f("VOICE_AFTER_H", 48))
    # reorder reminders: only for staples people can forget, at most one per gap (see khatamind/twin.py, v1 vs v2)
    remind_min_cycle_days: float = field(default_factory=lambda: _f("REMIND_MIN_CYCLE_DAYS", 5))
    remind_gap_days: float = field(default_factory=lambda: _f("REMIND_GAP_DAYS", 7))
    db_path: str = _s("DB_PATH", "khatamind.db")

    def secs(self, hours: float = 0, minutes: float = 0, days: float = 0) -> float:
        """Real seconds for a business delay, compressed by TIME_SCALE for demos."""
        return (days * 86400 + hours * 3600 + minutes * 60) / max(self.time_scale, 1e-9)


settings = Settings()
