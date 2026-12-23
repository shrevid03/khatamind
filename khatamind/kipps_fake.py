"""An in-process fake of the Kipps.AI REST API, used for tests and the offline demo.

The real `KippsClient` (kipps.py) talks to this through `httpx.MockTransport`, so tests exercise the same HTTP
code that runs in production: URLs, methods, headers, JSON bodies, pagination and error handling.

The fake is strict on purpose. It only serves paths that exist in Kipps' published OpenAPI schema (plus the
documented `GET /test/` credential check), and it rejects requests the schema or WhatsApp rules would reject:
missing required fields, unknown `source` values, custom-field type mismatches, unknown or unapproved templates,
wrong template parameter names and line breaks inside template parameters.

What it cannot know (and therefore assumes, marked ASSUMED below) is anything the public schema leaves open,
for example whether `custom_fields` are keyed by field name or id. `scripts/kipps_check.py` checks those
assumptions against the live API.
"""
from __future__ import annotations

import itertools
import json
import re
import time
import uuid

import httpx

SOURCES = {"CSV", "META_ADS", "GOOGLE_ADS", "ZOHO_CRM", "LINKEDIN_ADS", "GOOGLE_SHEET", "WEB_CALL", "PHONE_CALL",
           "WHATSAPP", "WORKFLOW_WEBHOOK", "VOICE_CALL", "MANUAL", "MCP", "", None}
FIELD_TYPES = {"text", "number", "date", "boolean", "single_select", "multi_select"}

# The six templates from docs/kipps-setup.md. ASSUMED: template-fields names variables "1", "2", ...
TEMPLATES = {
    "km_order_update": ("UTILITY", 3),
    "km_payment_receipt": ("UTILITY", 3),
    "km_reminder": ("MARKETING", 3),
    "km_welcome": ("UTILITY", 1),
    "km_owner_alert": ("UTILITY", 2),
    "km_owner_digest": ("UTILITY", 2),
}


class FakeKippsServer:
    def __init__(self, agent_uuid: str | None = None):
        self.agent_uuid = agent_uuid or str(uuid.UUID(int=1))
        self.contacts: dict[str, dict] = {}
        self.fields: dict[str, dict] = {}
        self.tags: dict[str, dict] = {}
        self.sent: list[dict] = []
        self.inbox: dict[str, list[dict]] = {}
        self.workflow_runs: list[dict] = []
        self.requests: list[tuple[str, str]] = []   # (method, path) for contract tests
        self._ids = itertools.count(1)

    # ------------------------------------------------------------------ plumbing
    def __call__(self, request: httpx.Request) -> httpx.Response:
        path, method = request.url.path, request.method
        self.requests.append((method, path))
        auth = request.headers.get("authorization", "")
        if not re.match(r"^Api-Key \S+$", auth):
            return _err(401, "Authentication credentials were not provided or are invalid.")
        body = None
        if request.content:
            try:
                body = json.loads(request.content)
            except ValueError:
                return _err(400, "JSON parse error")
        q = dict(request.url.params)
        for pattern, verb, handler in self._routes():
            m = re.fullmatch(pattern, path)
            if m and verb == method:
                return handler(body, q, *m.groups())
        return _err(404, "Not found.")

    def _routes(self):
        c = r"/api/v1/contacts"
        return [
            (r"/test/", "GET", lambda b, q: _ok({"message": "Credentials are valid."})),
            (r"/tenant/user-profile/", "GET", lambda b, q: _ok({"id": 1, "first_name": "Demo", "organization": "fake"})),
            (r"/integrations/external/whatsapp/agents/", "GET",
             lambda b, q: _ok([{"id": self.agent_uuid, "name": "KhataMind (fake)", "template_count": len(TEMPLATES)}])),
            (r"/integrations/external/whatsapp/templates/", "GET", lambda b, q: _ok(
                [{"id": n, "name": n, "language": "en_US", "category": cat} for n, (cat, _) in TEMPLATES.items()])),
            (r"/integrations/external/whatsapp/template-fields/", "GET", self._template_fields),
            (r"/integrations/external/whatsapp/send-template/", "POST", self._send_template),
            (r"/integrations/whatsapp-conversation-by-number/", "GET", self._conversation),
            (c + r"/custom-fields/", "GET", lambda b, q: _ok(list(self.fields.values()))),
            (c + r"/custom-fields/", "POST", self._create_field),
            (c + r"/tags/", "GET", lambda b, q: _ok(list(self.tags.values()))),
            (c + r"/tags/", "POST", self._create_tag),
            (c + r"/contacts/", "GET", self._list_contacts),
            (c + r"/contacts/", "POST", self._create_contact),
            (c + r"/contacts/from-call/", "POST", self._from_call),
            (c + r"/contacts/filter/", "POST", self._filter),
            (c + r"/view-details/([^/]+)/", "GET", self._view_details),
            (c + r"/contacts/assignees/", "GET",
             lambda b, q: _ok({"count": 1, "next": None, "previous": None, "results": [{"id": 7, "name": "Shop owner"}]})),
            (c + r"/contacts/bulk_upload_text/", "POST", self._bulk_text),
            (c + r"/contacts/([0-9a-f-]+)/", "GET", lambda b, q, cid: _ok(self.contacts[cid]) if cid in self.contacts else _err(404, "Not found.")),
            (c + r"/contacts/([0-9a-f-]+)/", "PATCH", self._patch_contact),
            (r"/campaign/campaigns/", "GET", lambda b, q: _ok([])),
            (r"/campaign/webhook/([0-9a-f-]+)/inbound/", "POST", self._workflow),
            (r"/campaign/leads/([0-9a-f-]+)/workflow-status/", "GET",
             lambda b, q, lid: _ok({"status": "running", "nodes": [{"node": "whatsapp_template", "status": "done"}]})),
            (r"/speech/voicebot/", "GET", lambda b, q: _ok([])),
        ]

    # ------------------------------------------------------------------ contacts
    def _validate_contact(self, b: dict, partial: bool) -> str | None:
        if not partial and not (b.get("phone_number") or "").strip():
            return "phone_number: This field is required."
        if "source" in b and b["source"] not in SOURCES:
            return f"source: \"{b['source']}\" is not a valid choice."
        if "tags" in b and (not isinstance(b["tags"], list) or not all(isinstance(t, str) and t for t in b["tags"])):
            return "tags: expected a list of tag names."
        for key, val in (b.get("custom_fields") or {}).items():
            f = self.fields.get(key)   # ASSUMED: keyed by field name
            if not f:
                return f"custom_fields: unknown field {key!r}"
            err = _check_type(f, val)
            if err:
                return f"custom_fields.{key}: {err}"
        return None

    def _create_contact(self, b, q):
        b = b or {}
        err = self._validate_contact(b, partial=False)
        if err:
            return _err(400, err)
        if any(c["phone_number"] == b["phone_number"] for c in self.contacts.values()):
            return _err(400, "phone_number: contact with this phone number already exists.")
        cid = str(uuid.UUID(int=next(self._ids)))
        c = {"id": cid, "first_name": b.get("first_name"), "last_name": b.get("last_name"),
             "phone_number": b["phone_number"], "email": b.get("email"), "source": b.get("source"),
             "assignee": b.get("assignee"), "custom_fields": dict(b.get("custom_fields") or {}),
             "tags": [self._tag(t) for t in b.get("tags") or []], "created_at": _now(), "updated_at": _now()}
        self.contacts[cid] = c
        out = {**c, "tags": [t["name"] for t in c["tags"]]}
        return _ok(out, 201)

    def _view_details(self, b, q, phone):
        """ContactMetaResponse: id, email, tags, custom_fields, source (no phone or name in the response)."""
        from urllib.parse import unquote
        phone = unquote(phone)
        for c in self.contacts.values():
            if c["phone_number"] == phone:
                return _ok({"id": c["id"], "email": c.get("email"), "tags": c["tags"],
                            "custom_fields": c["custom_fields"], "source": c.get("source")})
        return _err(404, "Not found.")

    def _patch_contact(self, b, q, cid):
        c = self.contacts.get(cid)
        if not c:
            return _err(404, "Not found.")
        b = b or {}
        err = self._validate_contact(b, partial=True)
        if err:
            return _err(400, err)
        for k, v in b.items():
            if k == "tags":
                c["tags"] = [self._tag(t) for t in v]
            elif k == "custom_fields":
                c["custom_fields"] = dict(v)
            elif k in {"first_name", "last_name", "email", "source", "assignee"}:
                c[k] = v
        c["updated_at"] = _now()
        return _ok(c)

    def _list_contacts(self, b, q):
        s = (q.get("search") or "").lstrip("+")
        rows = [c for c in self.contacts.values() if not s or s in c["phone_number"]
                or s.lower() in (c.get("first_name") or "").lower()]
        return _ok({"count": len(rows), "next": None, "previous": None, "results": rows[: int(q.get("page_size", 100))]})

    def _from_call(self, b, q):
        b = b or {}
        if not b.get("phone_call_id") or not b.get("caller_number"):
            return _err(400, "phone_call_id and caller_number are required.")
        existing = next((c for c in self.contacts.values() if c["phone_number"] == b["caller_number"]), None)
        if existing:
            return _ok({"message": "Contact already exists", "contact_id": existing["id"]})
        r = self._create_contact({"phone_number": b["caller_number"], "source": "PHONE_CALL"}, {})
        return _ok({"message": "Contact created", "contact_id": json.loads(r.content)["id"]})

    def _filter(self, b, q):
        b = b or {}
        rows = list(self.contacts.values())
        for rule in b.get("filters") or []:
            if not all(rule.get(k) for k in ("field", "operator", "value")):
                return _err(400, "filters: field, operator and value are required.")
            field = rule["field"]
            if field.startswith("custom_"):
                fid = field[len("custom_"):]
                f = next((f for f in self.fields.values() if f["id"] == fid), None)
                if not f:
                    return _err(400, f"unknown custom field id {fid}")
                rows = [c for c in rows if _match(c["custom_fields"].get(f["name"]), rule["operator"], rule["value"])]
            else:
                rows = [c for c in rows if _match(c.get(field), rule["operator"], rule["value"])]
        if b.get("tags"):
            want = set(b["tags"])
            rows = [c for c in rows if want & {t["name"] for t in c["tags"]}]
        if "page" not in q:                                     # like live Kipps: no page, no results, still 200
            return _ok({"count": 0, "next": None, "previous": None, "results": []})
        page, size = int(q["page"]), int(q.get("page_size", 100))
        chunk = rows[(page - 1) * size: page * size]
        more = page * size < len(rows)
        return _ok({"count": len(rows), "next": f"?page={page + 1}" if more else None, "previous": None, "results": chunk})

    def _bulk_text(self, b, q):
        text = (b or {}).get("csv_text") or ""
        lines = [ln for ln in text.splitlines() if ln.strip()]
        if not lines or "phone_number" not in lines[0].split(","):
            return _err(400, "csv_text: header must include phone_number")
        return _ok({"total_rows": len(lines) - 1, "created": len(lines) - 1, "updated": 0, "failed": 0, "errors": []})

    # ------------------------------------------------------------------ schema objects
    def _create_field(self, b, q):
        b = b or {}
        if not b.get("name") or b.get("type") not in FIELD_TYPES:
            return _err(400, "name and a valid type are required")
        if b["name"] in self.fields:
            return _err(400, "custom field with this name already exists.")
        f = {"id": str(uuid.uuid4()), "name": b["name"], "type": b["type"], "options": b.get("options"),
             "created_at": _now(), "updated_at": _now()}
        self.fields[b["name"]] = f
        return _ok(f, 201)

    def _create_tag(self, b, q):
        name = (b or {}).get("name")
        if not name:
            return _err(400, "name: This field is required.")
        if name in self.tags:
            return _err(400, "tag with this name already exists.")
        return _ok(self._tag(name), 201)

    def _tag(self, name: str) -> dict:
        if name not in self.tags:
            self.tags[name] = {"id": str(uuid.uuid4()), "name": name, "created_at": _now(), "updated_at": _now()}
        return self.tags[name]

    # ------------------------------------------------------------------ WhatsApp
    def _template_fields(self, b, q):
        tpl = TEMPLATES.get(q.get("template_id", ""))
        if not tpl:
            return _err(404, "Template not found.")
        return _ok([{"name": str(i + 1), "label": f"Variable {i + 1}", "type": "text", "required": True}
                    for i in range(tpl[1])])

    def _send_template(self, b, q):
        b = b or {}
        if not b.get("template_name") or not b.get("to"):
            return _err(400, "template_name and to are required.")
        tpl = TEMPLATES.get(b["template_name"])
        if not tpl:
            return _err(400, f"Template {b['template_name']!r} not found or not approved.")
        params = b.get("parameters") or {}
        want = {str(i + 1) for i in range(tpl[1])}
        if set(params) != want:
            return _err(400, f"parameters must be exactly {sorted(want)}, got {sorted(params)}")
        for k, v in params.items():
            if not isinstance(v, str) or not v.strip():
                return _err(400, f"parameter {k} is empty")
            if "\n" in v or "\t" in v or "     " in v:
                return _err(400, f"parameter {k}: WhatsApp rejects new lines, tabs or more than 4 spaces")
        if len(" ".join(params.values())) > 1024:
            return _err(400, "template body over 1024 characters")
        msg = {"to": b["to"], "template_name": b["template_name"], "parameters": params, "ts": time.time()}
        self.sent.append(msg)
        self.inbox.setdefault(b["to"], []).append({"role": "agent", "text": " | ".join(params.values()),
                                                   "template": b["template_name"]})
        return _ok({"status": "sent", "message_id": f"wamid.fake{len(self.sent)}"})

    def _conversation(self, b, q):
        s = (q.get("search") or "").lstrip("+")
        rows = [{"phone_number": p, "messages": msgs} for p, msgs in self.inbox.items() if s and s in p]
        if q.get("has_user_replied") in {"true", "True", "1"}:
            rows = [r for r in rows if any(m["role"] == "user" for m in r["messages"])]
        return _ok({"count": len(rows), "results": rows})

    # ------------------------------------------------------------------ workflows
    def _workflow(self, b, q, campaign_uuid):
        contacts = b if isinstance(b, list) else (b or {}).get("contacts") or [b or {}]
        leads = []
        for c in contacts:
            if not c.get("phone_number"):
                return _err(400, "each contact needs phone_number")
            lead = str(uuid.uuid4())
            self.workflow_runs.append({"campaign": campaign_uuid, "lead": lead, "contact": c})
            leads.append(lead)
        return _ok({"status": "accepted", "leads": leads})


# ---------------------------------------------------------------------- helpers
def _ok(data, status: int = 200) -> httpx.Response:
    return httpx.Response(status, json=data)


def _err(status: int, detail: str) -> httpx.Response:
    return httpx.Response(status, json={"detail": detail})


def _now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _check_type(f: dict, val) -> str | None:
    t = f["type"]
    if val is None:
        return None
    if t == "number" and not isinstance(val, (int, float)):
        return "expected a number"
    if t == "boolean" and not isinstance(val, bool):
        return "expected true/false"
    if t == "date" and not (isinstance(val, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", val)):
        return "expected YYYY-MM-DD"
    if t == "single_select" and val not in (f.get("options") or []):
        return f"{val!r} is not one of the options"
    if t == "text" and not isinstance(val, str):
        return "expected text"
    return None


def _match(actual, op: str, value: str) -> bool:
    a = "" if actual is None else (str(actual).lower() if not isinstance(actual, bool) else str(actual).lower())
    v = value.lower()
    if op == "equals":
        return a == v
    if op == "not_equals":
        return a != v
    if op == "contains":
        return v in a
    if op == "not_contains":
        return v not in a
    if op in {"greater_than", "less_than"}:
        try:
            x, y = float(actual), float(value)
        except (TypeError, ValueError):
            return a > v if op == "greater_than" else a < v
        return x > y if op == "greater_than" else x < y
    return False
