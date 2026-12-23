"""Kipps.AI adapter (https://backend.kipps.ai/api/docs/, https://docs.kipps.ai/developer-api).

Every call uses an endpoint from Kipps' published OpenAPI schema (copy in tests/fixtures/), except the
documented credential check `GET /test/`:

  Auth             GET  /test/                                      Authorization: Api-Key <key>
  Contacts (CRM)   GET/POST/PATCH /api/v1/contacts/contacts/        find, create, update (tags, custom fields, assignee)
                   POST /api/v1/contacts/contacts/from-call/        missed call -> contact
                   POST /api/v1/contacts/contacts/filter/           audiences, e.g. reminder_consent = true
                   POST /api/v1/contacts/contacts/bulk_upload_text/ digitised khata -> contacts in one call
                   GET  /api/v1/contacts/contacts/assignees/        owner as assignee (handoff)
                   GET/POST /api/v1/contacts/custom-fields/ | tags/
  WhatsApp         GET  /integrations/external/whatsapp/agents/ | templates/ | template-fields/
                   POST /integrations/external/whatsapp/send-template/   business-initiated messages
                   GET  /integrations/whatsapp-conversation-by-number/  has the customer replied?
  Workflows        POST /campaign/webhook/{campaign_uuid}/inbound/      missed-call / voice follow-up workflow
                   GET  /campaign/leads/{uuid}/workflow-status/

Offline, the same client runs against `FakeKippsServer` (kipps_fake.py) through httpx.MockTransport, so
tests and the demo exercise the real HTTP code path.
"""
from __future__ import annotations

import logging
import re
import uuid as uuid_mod
import time
from typing import Any
from urllib.parse import quote

import httpx

from .config import Settings
from .kipps_fake import FakeKippsServer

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


# Template variables, in order, for each kind of business-initiated message (docs/kipps-setup.md, step 4).
KIND_VARS = {"owner_alert": ("shop", "message"), "owner_digest": ("shop", "message"), "welcome": ("shop",)}
DEFAULT_VARS = ("name", "shop", "message")
RETRY_STATUSES = {429, 502, 503, 504}


def template_safe(text: str, limit: int = 700) -> str:
    """WhatsApp rejects template parameters with new lines, tabs or more than 4 spaces in a row."""
    text = re.sub(r"\s*\n\s*", " · ", str(text)).replace("\t", " ")
    text = re.sub(r" {2,}", " ", text).strip(" ·")
    return text if len(text) <= limit else text[: limit - 1] + "…"


class KippsClient:
    def __init__(self, s: Settings, transport: httpx.BaseTransport | None = None, fake: FakeKippsServer | None = None):
        self.s = s
        self.fake = fake
        if transport is None and fake is None and (s.mock_kipps or not s.kipps_api_key):
            self.fake = FakeKippsServer(s.whatsapp_agent_uuid or None)
        if self.fake is not None:
            transport = httpx.MockTransport(self.fake)
        key = s.kipps_api_key if not self.fake else "offline-demo-key"
        self.mode = "fake" if self.fake else "live"
        self.http = httpx.Client(base_url=s.kipps_base_url, timeout=s.kipps_timeout_s, transport=transport,
                                 headers={"Authorization": f"{s.kipps_auth_prefix or 'Api-Key'} {key}".strip(),
                                          "Content-Type": "application/json"})
        self.events: list[dict] = []   # last calls, for the dashboard
        self.sent: list[dict] = []     # successfully sent templates (with the rendered text)
        self._tpl_fields: dict[str, list[str]] = {}
        self._field_ids: dict[str, str] = {}
        self._schema_ready = False

    # -- HTTP --------------------------------------------------------------------
    def _req(self, method: str, path: str, **kw) -> Any:
        delay = 0.5
        for attempt in range(3):
            r = self.http.request(method, path, **kw)
            if r.status_code not in RETRY_STATUSES or attempt == 2:
                break
            time.sleep(float(r.headers.get("retry-after") or delay))   # docs: back off on 429
            delay *= 2
        self._log(method, path, r.status_code, kw.get("json") or kw.get("params"))
        if r.status_code >= 400:
            raise httpx.HTTPStatusError(f"{method} {path} -> {r.status_code}: {r.text[:300]}",
                                        request=r.request, response=r)
        return r.json() if r.content else {}

    def _log(self, method, path, status, body):
        self.events.append({"ts": time.time(), "call": f"{method} {path}", "status": status, "body": body,
                            "mode": self.mode})
        del self.events[:-200]
        log.info("kipps[%s] %s %s -> %s", self.mode, method, path, status)

    def _list(self, path: str, **params) -> list[dict]:
        data = self._req("GET", path, params={"page_size": 200, **params})
        return data.get("results", []) if isinstance(data, dict) else data

    # -- account -------------------------------------------------------------------
    def verify(self) -> dict:
        """Documented credential check; falls back to the user profile endpoint."""
        try:
            return self._req("GET", "/test/")
        except httpx.HTTPStatusError as e:
            if e.response.status_code == 401:
                raise
            return self._req("GET", "/tenant/user-profile/")

    def list_agents(self) -> list[dict]:
        return self._req("GET", "/integrations/external/whatsapp/agents/")

    def list_templates(self) -> list[dict]:
        return self._req("GET", "/integrations/external/whatsapp/templates/",
                         params={"agent_uuid": self.agent_uuid()})

    def agent_uuid(self) -> str | None:
        if not self.s.whatsapp_agent_uuid:
            agents = self.list_agents()
            if len(agents) == 1:   # only one agent: use it
                self.s.whatsapp_agent_uuid = agents[0]["id"]
        return self.s.whatsapp_agent_uuid or None

    def template_fields(self, template: str) -> list[str]:
        if template not in self._tpl_fields:
            try:
                rows = self._req("GET", "/integrations/external/whatsapp/template-fields/",
                                 params={"agent_uuid": self.agent_uuid(), "template_id": template})
                self._tpl_fields[template] = [r["name"] for r in rows]
            except httpx.HTTPError as e:
                log.warning("template-fields for %s failed (%s); using 1..n", template, e)
                return []
        return self._tpl_fields[template]

    def assignees(self) -> list[dict]:
        return self._list("/api/v1/contacts/contacts/assignees/")

    # -- schema --------------------------------------------------------------------
    def ensure_schema(self) -> None:
        existing = {f["name"]: f for f in self._list("/api/v1/contacts/custom-fields/")}
        for name, ftype, options in CUSTOM_FIELDS:
            if name not in existing:
                existing[name] = self._req("POST", "/api/v1/contacts/custom-fields/",
                                           json={"name": name, "type": ftype, "options": options})
        self._field_ids = {n: f["id"] for n, f in existing.items()}
        tags = {t["name"] for t in self._list("/api/v1/contacts/tags/")}
        for t in TAGS:
            if t not in tags:
                self._req("POST", "/api/v1/contacts/tags/", json={"name": t})
        self._schema_ready = True

    def _ensure(self) -> None:
        if not self._schema_ready:
            self.ensure_schema()

    def _cf_out(self, fields: dict) -> dict:
        """Custom fields keyed the way this Kipps account expects (KIPPS_CUSTOM_FIELD_KEY)."""
        if self.s.kipps_custom_field_key == "id":
            return {self._field_ids.get(k, k): v for k, v in fields.items()}
        return fields

    def _cf_in(self, contact: dict) -> dict:
        names = {v: k for k, v in self._field_ids.items()}
        c = dict(contact)
        c["custom_fields"] = {names.get(k, k): v for k, v in (contact.get("custom_fields") or {}).items()}
        c["tags"] = _tag_names(contact.get("tags"))
        return c

    # -- contacts ----------------------------------------------------------------------
    def find_contact(self, phone: str) -> dict | None:
        """List search first (returns full contacts); if no exact match, the exact lookup
        `/contacts/view-details/{phone_number}/` catches numbers stored in another format. Its phone format (with or
        without '+') is not documented: scripts/kipps_check.py reports which one works."""
        self._ensure()
        for c in self._list("/api/v1/contacts/contacts/", search=phone.lstrip("+")):
            if normalize_phone(c.get("phone_number", "")) == phone:
                return self._cf_in(c)
        try:
            meta = self._req("GET", f"/api/v1/contacts/view-details/{quote(phone, safe='')}/")
        except httpx.HTTPStatusError as e:
            if e.response.status_code in (400, 404):
                return None
            raise
        if isinstance(meta, dict) and meta.get("id"):
            return self._cf_in(self._req("GET", f"/api/v1/contacts/contacts/{meta['id']}/"))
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
            merged = sorted(set(existing["tags"]) | set(tags))
            fields = {**existing["custom_fields"], **custom_fields}
            return self.update_contact(existing["id"], tags=merged, custom_fields=fields)
        body = {"phone_number": phone, "tags": sorted(set(tags)), "custom_fields": self._cf_out(custom_fields),
                "source": source, "first_name": first_name or "Customer"}
        created = self._req("POST", "/api/v1/contacts/contacts/", json=body)
        return self._cf_in(created) if created.get("id") else (self.find_contact(phone) or created)

    def update_contact(self, contact_id: str, **patch) -> dict:
        patch = {k: v for k, v in patch.items() if v is not None}
        if "custom_fields" in patch:
            patch["custom_fields"] = self._cf_out(patch["custom_fields"])
        res = self._req("PATCH", f"/api/v1/contacts/contacts/{contact_id}/", json=patch)
        return self._cf_in({"id": contact_id, **res})

    def assign_to_owner(self, phone: str) -> bool:
        """Native handoff: make the shop owner the contact's assignee in Kipps."""
        if not self.s.owner_assignee_id:
            return False
        c = self.find_contact(phone)
        if c:
            self.update_contact(c["id"], assignee=self.s.owner_assignee_id)
        return bool(c)

    def audience(self, field: str, operator: str, value: str, tags: list[str] | None = None) -> list[str]:
        """Phones of contacts matching a custom-field rule, filtered by Kipps (not by paging everything)."""
        self._ensure()
        body: dict = {"filters": [{"field": f"custom_{self._field_ids[field]}", "operator": operator, "value": value}]}
        if tags:
            body["tags"] = tags
        # `page` is required: without it live Kipps answers 200 with no results instead of an error (live check, 23 Dec).
        phones: list[str] = []
        for page in range(1, 51):                                   # 50 pages × 1,000 is far beyond one shop
            data = self._req("POST", "/api/v1/contacts/contacts/filter/", params={"page": page, "page_size": 1000}, json=body)
            phones += [normalize_phone(c["phone_number"]) for c in data.get("results", [])]
            if not data.get("next"):
                break
        return phones

    def bulk_upload(self, rows: list[dict]) -> dict:
        """Create/update many contacts at once (e.g. after digitising a khata page)."""
        if not rows:
            return {"created": 0, "updated": 0, "failed": 0}
        cols = ["phone_number", "first_name", "tags"] + sorted({k for r in rows for k in r} - {"phone_number", "first_name", "tags"})
        esc = lambda v: '"' + str(v).replace('"', "'") + '"' if any(ch in str(v) for ch in ',"') else str(v)
        lines = [",".join(cols)] + [",".join(esc(r.get(c, "")) for c in cols) for r in rows]
        return self._req("POST", "/api/v1/contacts/contacts/bulk_upload_text/", json={"csv_text": "\n".join(lines)})

    # -- WhatsApp agent ----------------------------------------------------------------
    def spend_guard(self, to: str, what: str) -> str | None:
        """Live mode only: protect the account's credits and never message numbers nobody approved
        (the demo's synthetic customers have made-up numbers that may belong to real people)."""
        if self.fake is not None:
            return None
        allowed = {normalize_phone(x) for x in (self.s.kipps_send_allowlist or "").split(",") if x.strip()}
        if "*" not in (self.s.kipps_send_allowlist or "") and normalize_phone(to) not in allowed | {normalize_phone(self.s.owner_whatsapp)}:
            return f"{what} to {to[:5]}… blocked: not in KIPPS_SEND_ALLOWLIST"
        now = time.time()
        self._spent = [t for t in getattr(self, "_spent", []) if now - t < 86400]
        if len(self._spent) >= self.s.kipps_max_sends_per_day:
            return f"{what} blocked: KIPPS_MAX_SENDS_PER_DAY={self.s.kipps_max_sends_per_day} reached"
        self._spent.append(now)
        return None

    def send_template(self, to: str, template: str, params: dict | None = None) -> dict:
        reason = self.spend_guard(to, f"template {template}")
        if reason:
            self._log("SKIP", reason, 0, None)
            return {"skipped": reason}
        body = {"agent_uuid": self.agent_uuid(), "to": to, "template_name": template, "parameters": params or {}}
        return self._req("POST", "/integrations/external/whatsapp/send-template/", json=body)

    def notify(self, to: str, kind: str, text: str, ctx: dict | None = None) -> dict:
        """Business-initiated WhatsApp message via an approved template.

        `text` is KhataMind's full, localised message; it fills the template's message variable."""
        tpl = self.s.templates.get(kind) or self.s.templates["default"]
        values = {"name": "ji", "shop": self.s.shop_name, **(ctx or {}), "message": text}
        ordered = [template_safe(values.get(v) or "-") for v in KIND_VARS.get(kind, DEFAULT_VARS)]
        names = self.template_fields(tpl) or [str(i + 1) for i in range(len(ordered))]
        if len(names) < len(ordered):   # fewer variables than we have: fold the rest into the last one
            ordered = ordered[: len(names) - 1] + [" · ".join(ordered[len(names) - 1:])]
        params = dict(zip(names, ordered))
        res = self.send_template(to, tpl, params)
        if not (isinstance(res, dict) and res.get("skipped")):
            self.sent.append({"to": to, "template_name": tpl, "parameters": params, "kind": kind, "text": text})
        return res

    def get_conversation(self, phone: str) -> list[dict]:
        data = self._req("GET", "/integrations/whatsapp-conversation-by-number/",
                         params={"search": phone.lstrip("+"), "agent": self.agent_uuid() or "all"})
        return parse_conversation(data)

    # -- workflows / voice ---------------------------------------------------------------
    def trigger_workflow(self, campaign_uuid: str, phone: str, name: str, context: dict) -> dict:
        reason = self.spend_guard(phone, "workflow/voice call")
        if reason:
            self._log("SKIP", reason, 0, None)
            return {"skipped": reason}
        return self._req("POST", f"/campaign/webhook/{campaign_uuid}/inbound/",
                         json={"phone_number": phone, "first_name": name, **context})

    def trigger_voice_callback(self, phone: str, name: str, context: dict) -> dict:
        if not self.s.voice_campaign_uuid and not self.fake:
            self._log("SKIP", "voice workflow (KIPPS_VOICE_CAMPAIGN_UUID unset)", 0, None)
            return {"skipped": "voice campaign not configured (KIPPS_VOICE_CAMPAIGN_UUID)"}
        return self.trigger_workflow(self.s.voice_campaign_uuid or str(uuid_mod.UUID(int=99)), phone, name, context)

    def workflow_status(self, lead_uuid: str) -> dict:
        return self._req("GET", f"/campaign/leads/{lead_uuid}/workflow-status/")

    # -- offline demo helpers ---------------------------------------------------------------
    def add_user_message(self, phone: str, text: str) -> None:
        if self.fake:
            self.fake.inbox.setdefault(phone, []).append({"role": "user", "text": text})


def MockKipps(s: Settings) -> KippsClient:  # noqa: N802 - kept for backwards compatibility
    """The real client wired to the in-process fake Kipps server (never touches the network)."""
    return KippsClient(s, fake=FakeKippsServer(s.whatsapp_agent_uuid or None))


def _tag_names(tags: Any) -> list[str]:
    out = []
    for t in tags or []:
        out.append(t.get("name") if isinstance(t, dict) else str(t))
    return [t for t in out if t]


def make_client(s: Settings) -> KippsClient:
    return KippsClient(s)
