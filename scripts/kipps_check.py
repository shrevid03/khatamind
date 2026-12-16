"""Verify the Kipps.AI integration against the LIVE API and record the evidence.

    python scripts/kipps_check.py --test-contact +91XXXXXXXXXX [--send] [--voice] [--offline]

Each check prints PASS / FAIL / SKIP with the HTTP status and is written to docs/kipps-verification.json.
PROJECT_STATUS.md moves a capability to REAL + VERIFIED only when this file shows a live PASS for it.
--offline runs the same checks against the in-process fake (useful to test this script; never counts as
verification). Secrets are never printed or written: the report holds statuses, ids and field names only.
"""
from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import httpx  # noqa: E402

from khatamind.config import settings  # noqa: E402
from khatamind.kipps import CUSTOM_FIELDS, TAGS, KippsClient, MockKipps, normalize_phone  # noqa: E402

REQUIRED_TEMPLATES = sorted({v for v in settings.templates.values()})


class SkipCheck(Exception):
    pass


class Report:
    def __init__(self, mode: str):
        self.mode, self.rows = mode, []

    def run(self, name: str, fn, capability: str):
        t0 = time.time()
        try:
            detail, status, ok = fn(), "PASS", True
        except SkipCheck as e:
            status, ok, detail = "SKIP", None, str(e)
        except httpx.HTTPStatusError as e:
            status, ok, detail = "FAIL", False, f"HTTP {e.response.status_code}: {e.response.text[:200]}"
        except Exception as e:  # noqa: BLE001 - report any failure
            status, ok, detail = "FAIL", False, f"{type(e).__name__}: {e}"[:300]
        self.rows.append({"check": name, "capability": capability, "status": status, "ok": ok,
                          "detail": detail, "ms": round((time.time() - t0) * 1000)})
        print(f"[{status:4}] {name:42} {json.dumps(detail, default=str)[:110]}")
        return ok

    def save(self):
        out = ROOT / "docs" / ("kipps-verification.json" if self.mode == "live" else "kipps-verification.offline.json")
        out.write_text(json.dumps({"mode": self.mode, "checked_at": time.strftime("%Y-%m-%d %H:%M:%S %Z"),
                                   "base_url": settings.kipps_base_url, "checks": self.rows}, indent=2, default=str))
        print(f"\nWrote {out.relative_to(ROOT)}  ({sum(r['ok'] is True for r in self.rows)} pass, "
              f"{sum(r['ok'] is False for r in self.rows)} fail, {sum(r['ok'] is None for r in self.rows)} skip)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--test-contact", help="your own phone number, used as the test contact")
    ap.add_argument("--send", action="store_true", help="also send one km_order_update template to the test contact")
    ap.add_argument("--voice", action="store_true", help="also start the voice follow-up workflow for the test contact")
    ap.add_argument("--offline", action="store_true", help="run against the in-process fake (not a verification)")
    a = ap.parse_args()
    if a.offline:
        settings.mock_kipps = True
        k, mode = MockKipps(settings), "offline-fake"
    else:
        if not settings.kipps_api_key:
            sys.exit("Set KIPPS_API_KEY in .env (and MOCK_KIPPS=false) first. See docs/kipps-setup.md.")
        settings.mock_kipps = False
        k, mode = KippsClient(settings), "live"
    r = Report(mode)
    phone = normalize_phone(a.test_contact) if a.test_contact else None

    def need_phone():
        if not phone:
            raise SkipCheck("pass --test-contact")

    r.run("auth: GET /test/", k.verify, "auth")

    def agents():
        ags = k.list_agents()
        if not ags:
            raise RuntimeError("no WhatsApp agents on this account")
        k.agent_uuid()
        return {"agents": [x["name"] for x in ags], "using": settings.whatsapp_agent_uuid or "set KIPPS_WHATSAPP_AGENT_UUID"}
    r.run("whatsapp: list agents", agents, "whatsapp_agent")

    def templates():
        names = {t["name"] for t in k.list_templates()}
        missing = [t for t in REQUIRED_TEMPLATES if t not in names]
        if missing:
            raise RuntimeError(f"not approved/visible yet: {missing}")
        return f"all {len(REQUIRED_TEMPLATES)} km_* templates visible"
    r.run("whatsapp: required templates", templates, "whatsapp_templates")

    def fields():
        out = {t: k.template_fields(t) for t in REQUIRED_TEMPLATES}
        if not any(out.values()):
            raise RuntimeError("template-fields returned nothing")
        return out
    r.run("whatsapp: template variable names", fields, "whatsapp_templates")

    def schema():
        k.ensure_schema()
        have = {f["name"] for f in k._list("/api/v1/contacts/custom-fields/")}
        tags = {t["name"] for t in k._list("/api/v1/contacts/tags/")}
        miss = [f[0] for f in CUSTOM_FIELDS if f[0] not in have] + [t for t in TAGS if t not in tags]
        if miss:
            raise RuntimeError(f"missing after create: {miss}")
        return f"{len(CUSTOM_FIELDS)} custom fields + {len(TAGS)} tags present"
    r.run("contacts: custom fields + tags", schema, "contacts_schema")

    def contact():
        need_phone()
        k.upsert_contact(phone, tags=["khatamind", "consent-yes"], source="MANUAL", first_name="KhataMind test",
                         custom_fields={"language": "hinglish", "udhaar_balance": 123.0, "reminder_consent": True,
                                        "khata_stage": "active"})
        back = k.find_contact(phone)
        if not back:
            raise RuntimeError("created but not found by search")
        cf = back["custom_fields"]
        if cf.get("udhaar_balance") in (None, "") or "khatamind" not in back["tags"]:
            raise RuntimeError(f"custom fields/tags did not round-trip (KIPPS_CUSTOM_FIELD_KEY="
                               f"{settings.kipps_custom_field_key}); got keys {sorted(cf)[:6]}")
        k.update_contact(back["id"], custom_fields={**cf, "khata_stage": "order_placed"})
        return {"id": back["id"], "stage_after_update": (k.find_contact(phone) or {}).get("custom_fields", {}).get("khata_stage")}
    r.run("contacts: create, read back, update", contact, "contacts_crud")

    def view_details():
        """Which phone format does /contacts/view-details/{phone_number}/ accept? (not documented)"""
        need_phone()
        from urllib.parse import quote
        ok = []
        for label, val in (("+91…", phone), ("91… (no +)", phone.lstrip("+")), ("last 10 digits", phone[-10:])):
            try:
                if (k._req("GET", f"/api/v1/contacts/view-details/{quote(val, safe='')}/") or {}).get("id"):
                    ok.append(label)
            except Exception:
                pass
        if not ok:
            raise RuntimeError("no phone format found the test contact; KhataMind falls back to list search")
        return f"exact lookup works with: {', '.join(ok)}"
    r.run("contacts: exact lookup by phone (view-details)", view_details, "contacts_view_details")

    def audience():
        need_phone()
        phones = k.audience("reminder_consent", "equals", "true")
        if phone not in phones:
            raise RuntimeError(f"test contact not in consent audience ({len(phones)} returned)")
        return f"{len(phones)} consented contacts"
    r.run("contacts: consent audience via filter", audience, "contacts_filter")

    r.run("contacts: assignees (owner handoff)", lambda: f"{len(k.assignees())} assignee(s) found (names not recorded)",
          "contacts_assignee")

    def conversation():
        need_phone()
        return f"{len(k.get_conversation(phone))} messages parsed"
    r.run("whatsapp: conversation by number", conversation, "whatsapp_conversation")

    def send():
        if not (a.send and phone):
            raise SkipCheck("pass --send and --test-contact")
        return k.notify(phone, "reply", "KhataMind integration test. Please ignore.", {"name": "Test"})
    r.run("whatsapp: send km_order_update", send, "whatsapp_send")

    def voice():
        if not (a.voice and phone):
            raise SkipCheck("pass --voice and --test-contact")
        if not settings.voice_campaign_uuid and mode == "live":
            raise SkipCheck("set KIPPS_VOICE_CAMPAIGN_UUID")
        return k.trigger_voice_callback(phone, "Test", {"reason": "integration test"})
    r.run("workflow: start voice follow-up", voice, "voice_workflow")

    r.save()


if __name__ == "__main__":
    main()
