"""Thin client for the Kipps.AI REST API (https://backend.kipps.ai/api/docs/).

Only endpoints that exist in Kipps' published OpenAPI schema are used:

  Contacts (CRM)   POST/PATCH /api/v1/contacts/contacts/            create / update contact
                   POST       /api/v1/contacts/contacts/from-call/  contact from a phone call
                   GET        /api/v1/contacts/contacts/?search=    find by phone
                   GET/POST   /api/v1/contacts/custom-fields/       stage, score, language...
                   GET/POST   /api/v1/contacts/tags/
  WhatsApp agent   POST /integrations/external/whatsapp/send-template/
                   GET  /integrations/whatsapp-conversation-by-number/
                   GET  /integrations/external/whatsapp/agents/ | templates/
  Voice fallback   POST /campaign/webhook/{campaign_uuid}/inbound/  (starts a voice-call workflow)

`MockKipps` has the same interface and keeps everything in memory, so the whole
workflow can be demoed and tested without credentials.
"""
from __future__ import annotations

import itertools
import logging
import time
import uuid
from typing import Any

import httpx

from .config import Settings

log = logging.getLogger("khatamind.kipps")

# Custom fields KhataMind keeps on every Kipps contact (the CRM view of the khata).
CUSTOM_FIELDS = [
    ("khata_stage", "single_select",
     ["new", "active", "order_placed", "awaiting_payment", "paid", "dispute", "dormant", "at_risk"]),
    ("udhaar_balance", "number", None),
    ("credit_limit", "number", None),
    ("language", "single_select", ["hi", "hinglish", "en", "ta", "mr", "bn", "te", "kn", "gu"]),
    ("reminder_consent", "boolean", None),
    ("favourite_items", "text", None),
    ("reorder_cycle_days", "number", None),
    ("next_reorder_date", "date", None),
    ("lifetime_value", "number", None),
    ("customer_segment", "single_select", ["champion", "regular", "new", "at_risk", "dormant"]),
    ("last_ai_summary", "text", None),
]
TAGS = ["khatamind", "khata-digitized", "missed-call", "udhaar", "upi-payer", "dispute",
        "needs-owner", "reorder-due", "at-risk", "consent-yes", "consent-no", "voice-callback", "festival-2026"]


def normalize_phone(raw: str) -> str:
    digits = "".join(ch for ch in raw if ch.isdigit())
    if len(digits) == 10:  # Indian mobile without country code
        digits = "91" + digits
    return "+" + digits


def parse_conversation(payload: Any) -> list[dict]:
    """Turn Kipps' conversation payload into [{'role': 'user'|'agent', 'text': str}].

    The endpoint's schema is a free-form object, so this is deliberately tolerant:
    it walks the payload looking for message-like dicts.
    """
    out: list[dict] = []

    def visit(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                visit(item)
        elif isinstance(node, dict):
            text = node.get("text") or node.get("message") or node.get("content") or node.get("body")
            role = (node.get("role") or node.get("sender") or node.get("from_type")
                    or node.get("direction") or node.get("type") or "")
            if isinstance(text, str) and text.strip() and isinstance(role, str):
                r = role.lower()
                is_user = r in {"user", "customer", "human", "incoming", "inbound", "contact"}
                out.append({"role": "user" if is_user else "agent", "text": text.strip()})
                return
            for key in ("results", "messages", "conversation", "conversations", "data", "chat", "history"):
                if key in node:
                    visit(node[key])

    visit(payload)
    return out


class KippsClient:
    def __init__(self, s: Settings):
        self.s = s
        auth = f"{s.kipps_auth_prefix} {s.kipps_api_key}".strip()
        self.http = httpx.Client(base_url=s.kipps_base_url, timeout=30,
                                 headers={"Authorization": auth, "Content-Type": "application/json"})
        self.events: list[dict] = []  # for the dashboard

    # -- helpers -------------------------------------------------------------
    def _req(self, method: str, path: str, **kw) -> Any:
        r = self.http.request(method, path, **kw)
        self._log(method, path, r.status_code, kw.get("json") or kw.get("params"))
        if r.status_code >= 400:
            raise httpx.HTTPStatusError(f"{method} {path} -> {r.status_code}: {r.text[:300]}",
                                        request=r.request, response=r)
        return r.json() if r.content else {}

    def _log(self, method, path, status, body):
        self.events.append({"ts": time.time(), "call": f"{method} {path}", "status": status, "body": body})
        log.info("kipps %s %s -> %s", method, path, status)

    # -- setup ---------------------------------------------------------------
    def ensure_schema(self) -> None:
        existing = {f["name"] for f in self._list("/api/v1/contacts/custom-fields/")}
        for name, ftype, options in CUSTOM_FIELDS:
            if name not in existing:
                self._req("POST", "/api/v1/contacts/custom-fields/",
                          json={"name": name, "type": ftype, "options": options})
        tags = {t["name"] for t in self._list("/api/v1/contacts/tags/")}
        for t in TAGS:
            if t not in tags:
                self._req("POST", "/api/v1/contacts/tags/", json={"name": t})

    def _list(self, path: str) -> list[dict]:
        data = self._req("GET", path, params={"page_size": 200})
        return data.get("results", data) if isinstance(data, dict) else data

    # -- contacts --------------------------------------------------------------
    def find_contact(self, phone: str) -> dict | None:
        data = self._req("GET", "/api/v1/contacts/contacts/", params={"search": phone.lstrip("+")})
        for c in data.get("results", []):
            if normalize_phone(c.get("phone_number", "")) == phone:
                return c
        return None

    def contact_from_call(self, phone: str, call_id: str) -> str | None:
        """Kipps-native path when the missed call came through a Kipps phone number."""
        res = self._req("POST", "/api/v1/contacts/contacts/from-call/",
                        json={"phone_call_id": call_id, "caller_number": phone})
        return res.get("contact_id")

    def upsert_contact(self, phone: str, *, tags: list[str], custom_fields: dict,
                       source: str = "PHONE_CALL", first_name: str | None = None) -> dict:
        existing = self.find_contact(phone)
        if existing:
            merged = sorted(set(_tag_names(existing.get("tags"))) | set(tags))
            fields = {**(existing.get("custom_fields") or {}), **custom_fields}
            return self.update_contact(existing["id"], tags=merged, custom_fields=fields)
        body = {"phone_number": phone, "tags": tags, "custom_fields": custom_fields,
                "source": source, "first_name": first_name or "Customer"}
        created = self._req("POST", "/api/v1/contacts/contacts/", json=body)
        return created if created.get("id") else (self.find_contact(phone) or created)

    def update_contact(self, contact_id: str, **patch) -> dict:
        patch = {k: v for k, v in patch.items() if v is not None}
        res = self._req("PATCH", f"/api/v1/contacts/contacts/{contact_id}/", json=patch)
        return {"id": contact_id, **res}

    # -- WhatsApp agent ----------------------------------------------------------
    def send_template(self, to: str, template: str, params: dict | None = None) -> dict:
        body = {"agent_uuid": self.s.whatsapp_agent_uuid or None, "to": to,
                "template_name": template, "parameters": params or {}}
        return self._req("POST", "/integrations/external/whatsapp/send-template/", json=body)

    def notify(self, to: str, kind: str, text: str, params: dict | None = None) -> dict:
        """Business-initiated message via an approved template; `text` is the rendered body."""
        tpl = self.s.templates.get(kind, kind)
        return self.send_template(to, tpl, {"message": text, **(params or {})})

    def get_conversation(self, phone: str) -> list[dict]:
        data = self._req("GET", "/integrations/whatsapp-conversation-by-number/",
                         params={"search": phone.lstrip("+"), "agent": self.s.whatsapp_agent_uuid or "all"})
        return parse_conversation(data)

    # -- voice fallback --------------------------------------------------------
    def trigger_voice_callback(self, phone: str, name: str, context: dict) -> dict:
        if not self.s.voice_campaign_uuid:
            self._log("SKIP", "voice campaign (KIPPS_VOICE_CAMPAIGN_UUID unset)", 0, None)
            return {}
        return self._req("POST", f"/campaign/webhook/{self.s.voice_campaign_uuid}/inbound/",
                         json={"phone_number": phone, "name": name, **context})


class MockKipps(KippsClient):
    """In-memory stand-in with the same interface. Used for demos and tests."""

    def __init__(self, s: Settings):  # noqa: D401 - no HTTP client
        self.s = s
        self.events = []
        self.contacts: dict[str, dict] = {}
        self.sent: list[dict] = []
        self.inbox: dict[str, list[dict]] = {}
        self._ids = itertools.count(1)

    def _req(self, method, path, **kw):  # pragma: no cover - never used
        raise RuntimeError("MockKipps makes no HTTP calls")

    def ensure_schema(self):
        self._log("MOCK", "ensure custom fields + tags", 200, [f[0] for f in CUSTOM_FIELDS])

    def find_contact(self, phone):
        return next((c for c in self.contacts.values() if c["phone_number"] == phone), None)

    def contact_from_call(self, phone, call_id):
        c = self.upsert_contact(phone, tags=["missed-call"], custom_fields={})
        return c["id"]

    def upsert_contact(self, phone, *, tags, custom_fields, source="PHONE_CALL", first_name=None):
        c = self.find_contact(phone)
        if c is None:
            c = {"id": str(uuid.UUID(int=next(self._ids))), "phone_number": phone,
                 "first_name": first_name or "Customer", "tags": [], "custom_fields": {},
                 "source": source, "assignee": None}
            self.contacts[c["id"]] = c
            self._log("POST", "/api/v1/contacts/contacts/", 201, {"phone_number": phone, "tags": tags})
        c["tags"] = sorted(set(c["tags"]) | set(tags))
        c["custom_fields"].update(custom_fields)
        return dict(c)

    def update_contact(self, contact_id, **patch):
        c = self.contacts[contact_id]
        for k, v in patch.items():
            if v is None:
                continue
            if k == "custom_fields":
                c["custom_fields"].update(v)
            else:
                c[k] = v
        self._log("PATCH", f"/api/v1/contacts/contacts/{contact_id}/", 200, patch)
        return dict(c)

    def send_template(self, to, template, params=None):
        msg = {"to": to, "template_name": template, "parameters": params or {}}
        self.sent.append(msg)
        body = (params or {}).get("message") or str(params or "")
        self.inbox.setdefault(to, []).append({"role": "agent", "text": body, "template": template})
        self._log("POST", "/integrations/external/whatsapp/send-template/", 200, msg)
        return {"status": "queued"}

    def get_conversation(self, phone):
        return list(self.inbox.get(phone, []))

    def add_user_message(self, phone: str, text: str) -> None:
        self.inbox.setdefault(phone, []).append({"role": "user", "text": text})

    def trigger_voice_callback(self, phone, name, context):
        self._log("POST", "/campaign/webhook/{voice_campaign}/inbound/", 200, {"phone_number": phone, **context})
        return {"status": "started"}


def _tag_names(tags: Any) -> list[str]:
    out = []
    for t in tags or []:
        out.append(t.get("name") if isinstance(t, dict) else str(t))
    return [t for t in out if t]


def make_client(s: Settings) -> KippsClient:
    return MockKipps(s) if s.mock_kipps or not s.kipps_api_key else KippsClient(s)
