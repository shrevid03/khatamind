"""Public "try it" sandbox for the showcase website.

Visitors chat with the real KhataMind engine, but in a separate in-memory shop with SYNTHETIC data, the strict
fake Kipps server (no network, no credits) and the rule-based language layer (no paid LLM calls). Nothing a
visitor types reaches the live shop, Kipps or WhatsApp.
"""
from __future__ import annotations

import dataclasses
import json
import re
import threading
import time
from collections import defaultdict, deque

from .brain import Brain
from .config import Settings
from .db import DB
from .engine import KhataMind
from .kipps import MockKipps
from .lang import TTS_LOCALE
from .narrate import Narrator
from .seed import seed

PERSONAS = {
    "ramesh": {"phone": "+919810000101", "name": "Ramesh Gupta", "lang": "Hinglish"},
    "sunita": {"phone": "+919810000102", "name": "Sunita Devi", "lang": "हिन्दी"},
    "lakshmi": {"phone": "+919810000103", "name": "Lakshmi Iyer", "lang": "தமிழ்"},
    "priya": {"phone": "+919810000106", "name": "Priya Sharma", "lang": "English"},
}
OWNER = "+919800000999"
MAX_PER_MIN = 20          # per visitor IP
RESET_AFTER_S = 30 * 60   # the shared sandbox shop is rebuilt after 30 quiet minutes
MAX_TIMELINE_ROWS = 20_000  # ...or when it grows large, so a busy public page cannot exhaust memory


def _unlink(text: str) -> str:
    """Payment links point at the live shop, not this sandbox, so they are shown as a placeholder."""
    return re.sub(r"https?://\S+", "[UPI payment link · sandbox]", text or "")


def _mask(text: str) -> str:
    """Trace details never show full phone numbers, even synthetic ones."""
    return re.sub(r"\+?\d{2}(\d{4})\d{2}(\d{4})", lambda m: m.group(0)[:3] + "•••••" + m.group(0)[-4:], text or "")


class Sandbox:
    def __init__(self, base: Settings):
        self.s = dataclasses.replace(base, mock_kipps=True, kipps_api_key="", anthropic_api_key="",
                                     owner_whatsapp=OWNER, kipps_send_allowlist="", tools_api_token="",
                                     razorpay_key_id="", razorpay_key_secret="", razorpay_webhook_secret="")
        self.lock = threading.RLock()
        self.hits: dict[str, deque] = defaultdict(deque)
        self._build()

    def _build(self) -> None:
        self.db = DB(":memory:")
        seed(self.db)
        self.km = KhataMind(self.s, self.db, MockKipps(self.s), Brain(self.s))
        self.last = time.time()

    def allow(self, ip: str) -> bool:
        now, q = time.time(), self.hits[ip]
        while q and now - q[0] > 60:
            q.popleft()
        if len(q) >= MAX_PER_MIN:
            return False
        q.append(now)
        return True

    def _phone(self, who: str) -> str:
        if who == "owner":
            return OWNER
        return PERSONAS.get(who, PERSONAS["ramesh"])["phone"]

    def send(self, who: str, text: str = "", kind: str = "text") -> dict:
        with self.lock:
            if time.time() - self.last > RESET_AFTER_S or \
                    self.db.one("SELECT COUNT(*) n FROM timeline")["n"] > MAX_TIMELINE_ROWS:
                self._build()
            self.last = time.time()
            phone = self._phone(who)
            text = (text or "").strip()[:300]
            mark = self.db.one("SELECT COALESCE(MAX(id), 0) m FROM timeline")["m"]
            if kind == "approve":
                return self._approve()
            if kind == "missed_call" and who != "owner":
                res = self.km.traced("missed-call", phone, "missed call",
                                     lambda: self.km.missed_call(phone, f"try-{int(time.time() * 1000)}"))
            elif kind == "voice" and who != "owner":
                res = self.km.handle_customer_message(phone, text, media_type="audio/ogg", deliver=False)
            else:
                res = self.km.handle_customer_message(phone, text, deliver=False)
            tr = self.db.one("SELECT * FROM traces WHERE phone=? ORDER BY ts DESC LIMIT 1", (phone,))
            steps = json.loads(tr["steps"]) if tr else []
            lang = (self.db.customer(phone) or {}).get("language") or "hinglish"
            return {
                "label": "SANDBOX · synthetic shop · fake Kipps server · no real messages",
                "reply": _unlink(res.get("reply") or res.get("message") or self._last_out(phone, mark)),
                "voice_text": res.get("voice_text", ""),
                "tts_locale": res.get("tts_locale") or TTS_LOCALE.get(lang, "hi-IN"),
                "intent": res.get("intent", ""), "engine": res.get("engine", ""),
                "balance": self.db.balance(phone) if who != "owner" else None,
                "total_ms": round(tr["total_ms"], 1) if tr else None,
                "steps": self._narrate(steps, phone),
                "story": Narrator.from_db(self.db, OWNER).story(steps, phone, res.get("intent", "")),
                "pending": self.db.one("SELECT COUNT(*) n FROM escalations WHERE status='open'")["n"],
            }

    def _narrate(self, rows: list[dict], phone: str) -> list[dict]:
        nar = Narrator.from_db(self.db, OWNER)
        out = []
        for r in rows[:40]:
            e = nar.event(r["actor"], r["step"], r["detail"], r.get("phone") or phone)
            out.append({"actor": r["actor"], "step": r["step"], "detail": _mask(str(r["detail"]))[:160], **e})
        return out

    def _last_out(self, phone: str, after: int) -> str:
        r = self.db.one("SELECT detail FROM timeline WHERE phone=? AND id>? AND step LIKE 'outbound:%' "
                        "ORDER BY id DESC LIMIT 1", (phone, after))
        return r["detail"] if r else ""

    def _approve(self) -> dict:
        """Owner taps Approve on the newest pending Guardian escalation (the human-in-the-loop step)."""
        e = self.db.one("SELECT * FROM escalations WHERE status='open' ORDER BY id DESC LIMIT 1")
        if not e:
            return {"label": "SANDBOX", "reply": "Nothing is waiting for approval.", "steps": [], "pending": 0}
        mark = self.db.one("SELECT COALESCE(MAX(id), 0) m FROM timeline")["m"]
        outcome = self.km.resolve_escalation(e["id"], True, by="owner")
        return {"label": "SANDBOX", "reply": outcome, "customer_phone": e["phone"],
                "customer_update": _unlink(self._last_out(e["phone"], mark)),
                "balance": self.db.balance(e["phone"]),
                "pending": self.db.one("SELECT COUNT(*) n FROM escalations WHERE status='open'")["n"],
                "story": "The owner approved the request → the customer was told on WhatsApp.",
                "steps": self._narrate(self.db.q("SELECT * FROM timeline WHERE id>? ORDER BY id", (mark,)), OWNER)}

    def khata(self, who: str) -> dict:
        with self.lock:
            return {"balance": None if who == "owner" else self.db.balance(self._phone(who)),
                    "pending": self.db.one("SELECT COUNT(*) n FROM escalations WHERE status='open'")["n"]}

    def reset(self) -> None:
        with self.lock:
            self._build()
