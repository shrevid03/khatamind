"""The AI layer.

* `understand()`  - intent + order items from a customer's WhatsApp message (any Indian language)
* `read_khata()`  - handwritten khata photo -> structured ledger rows with confidence
* `owner_query()` - natural-language business questions from the owner -> query plan

Claude (structured outputs) is used when ANTHROPIC_API_KEY is set. Every function has a
deterministic rule-based fallback so the workflow, tests and demo run offline.
Money is never computed by the model: it only proposes intents/rows; Python does the maths
and the Guardian validates before anything is written.
"""
from __future__ import annotations

import base64
import json
import time
import logging
import re
from typing import Literal

from pydantic import BaseModel, Field

from .config import Settings
from .lang import detect_language

log = logging.getLogger("khatamind.brain")

Intent = Literal["balance", "statement", "order", "repeat_order", "pay_upi", "confirm_khata", "yes", "no", "cancel",
                 "dispute", "human", "consent_on", "consent_off", "greeting", "rating", "hear_receipt", "unknown"]


class OrderItem(BaseModel):
    sku: str
    qty: float = 1


class Understanding(BaseModel):
    intent: Intent = "unknown"
    items: list[OrderItem] = Field(default_factory=list)
    language: str = "hinglish"
    dispute_reason: str = ""
    repeat_period: Literal["last_month", "last_order", "none"] = "none"
    exclude: list[str] = Field(default_factory=list)
    budget: float = 0
    rating: int = 0
    # change to the bill that is already open: add items, remove items, or set a quantity
    # ("aur 2 dal bhi" / "bread hata do" / "nahi 3 kar do", "make it 5"); edit_qty is used when no item is named
    edit: Literal["none", "add", "remove", "set"] = "none"
    edit_qty: float = 0
    engine: str = "rules"


class KhataRow(BaseModel):
    customer_name: str
    phone: str = ""
    date: str = ""
    description: str = ""
    amount: float
    entry_type: Literal["credit", "payment"] = "credit"
    confidence: float = 0.9


class KhataPage(BaseModel):
    rows: list[KhataRow]
    engine: str = "rules"


OwnerQ = Literal["sales_today", "top_udhaar", "total_udhaar", "low_stock", "reorder_due", "at_risk",
                 "pending_approvals", "digest", "approve", "reject", "modify", "restock", "unknown"]


class OwnerQuery(BaseModel):
    query: OwnerQ = "unknown"
    ref_id: int = 0
    text: str = ""
    engine: str = "rules"


# ---------------------------------------------------------------------------- rules
NUM_WORDS = {
    "ek": 1, "one": 1, "एक": 1, "ஒன்று": 1, "ஒரு": 1,
    "do": 2, "two": 2, "दो": 2, "இரண்டு": 2, "दोन": 2,
    "teen": 3, "three": 3, "तीन": 3, "மூன்று": 3,
    "char": 4, "chaar": 4, "four": 4, "चार": 4, "நான்கு": 4,
    "paanch": 5, "panch": 5, "five": 5, "पांच": 5, "पाँच": 5, "ஐந்து": 5, "पाच": 5,
    "aadha": 0.5, "half": 0.5, "आधा": 0.5,
}
DEVANAGARI_DIGITS = str.maketrans("०१२३४५६७८९", "0123456789")
WORDCH = r"a-zऀ-ॿ஀-௿"

# End of a word. Python's \b treats Indic vowel signs (ँ ं ो ் ி …) as non-letters, so "हाँ"\b or "नहीं"\b
# never matched and every Hindi/Marathi/Tamil yes/no fell through. This lookahead works for all scripts.
END = r"(?![\w\u0900-\u0DFF])"

KW = {
    "consent_off": [r"^\s*stop\s*$", r"reminder band", r"no more reminders", r"unsubscribe", r"रिमाइंडर बंद",
                    r"(don'?t|do not|never)\s+(send|message|remind)", r"(messages?|reminders?|msgs?)\s+band",
                    r"band\s+karo\s+(messages?|reminders?|msgs?)",
                    # "mujhe message mat bhejo" / "मुझे मैसेज मत भेजो" / "stop reminders"
                    r"(messages?|msgs?|मैसेज|मेसेज|reminders?|रिमाइंडर)\s+(mat|मत|na|ना)\s+(bhej|भेज|kar|कर)",
                    r"\bstop\b.{0,20}\b(reminders?|messages?|msgs?)\b",
                    # "koi reminder nahi chahiye", "कोई रिमाइंडर नहीं चाहिए", "offer wala msg mat bhejna"
                    r"(reminders?|messages?|msgs?|offers?|रिमाइंडर|मैसेज|ऑफ़र)\s+(nahi|नहीं|नको)\s*(chahiye|चाहिए|पाहिजे)?",
                    r"(msgs?|messages?|मैसेज)\s+mat\s+bhejna",
                    r"(मेसेज|मेसेजेस|मैसेज|रिमाइंडर|आठवण)\S*\s+(पाठवू|पाठवणे)\s+(नका|नको)", r"பாட்டு?\s*அனுப்ப வேண்டாம்",
                    r"(மெசேஜ்|நினைவூட்டல்)\S*\s+(அனுப்ப(ாதீங்க|ாதே| வேண்டாம்))"],
    "consent_on": [r"remind", r"yaad dila", r"याद दिला", r"start reminders", r"நினைவூட்டு", r"आठवण"],
    "dispute": [r"galat", r"\bwrong\b", r"गलत", r"ग़लत", r"चूक", r"தவறு", r"maine nahi liya", r"dispute",
                r"not mine", r"zyada likha", r"தப்பு", r"தப்பா",
                r"gadbad", r"gadbadi", r"गड़बड़", r"गड़बड़", r"गडबड", r"galti", r"गलती", r"\bmistake\b",
                # "maine kuch nahi kharida", "charged me twice", "300 ज़्यादा लिखा है", "mere naam pe kyun"
                r"nahi\s+(kharid|khareed|liya|mangaya|mangwaya)", r"नहीं\s+(खरीद|लिया|मंगाया)",
                r"charged?\s+(me\s+)?(twice|double|extra|more)", r"double\s+(charge|entry)",
                r"(zyada|jyada|ज़्यादा|ज्यादा|जास्त)\s*(likh|लिख|लिहि)", r"mere naam (pe|par) kyu", r"मेरे नाम (पे|पर) क्यों",
                r"(isn'?t|is not|wasn'?t|not)\s+(mine|me)\b", r"never (bought|ordered|took)", r"extra\s+(jud|jod|lag|add)",
                r"(hisaab|hisab|khata|account)\s+(galat|wrong)"],
    "human": [r"owner se baat", r"baat karni", r"baat karao", r"call me", r"talk to (the )?owner", r"(talk|speak) (to|with) .{0,20}\b(owner|shopkeeper|manager)\b", r"दुकानदार से",
              r"\bhuman\b", r"insaan", r"मालिक", r"बात करा", r"உரிமையாளர", r"முதலாளி", r"பேசணும்", r"பேச வேண்டும்",
              r"मालकांशी", r"बोलायचं", r"real person", r"\bperson\b.{0,15}\b(talk|speak)|\b(talk|speak)\b.{0,20}\bperson\b",
              r"इंसान", r"आदमी से बात", r"बात करनी है", r"bhaiya se baat", r"seth se baat",
              r"(bhaiya|owner|malik|maalik|seth|uncle|dukaan ?wale)\w*\s+(ko\s+)?(bulao|bulaiye|bulana)",
              r"(भैया|मालिक|दुकानदार)\s+को\s+बुला", r"கடைக்காரர"],
    "pay_upi": [r"\bupi\b", r"\bpay\b", r"payment", r"pay karna", r"भुगतान", r"link bhejo", r"gpay", r"phonepe", r"paytm",
                r"paise bhejne", r"paisa bhejna", r"\blink do\b", r"payment link", r"पैसे भेजने", r"लिंक भेजो",
                r"லிங்க்", r"பணம் (கட்ட|செலுத்த)", r"how (can|do) i pay", r"पेमेंट", r"पैसे (कैसे )?(दूँ|दूं|भरूँ)", r"पैसे भरायचे"],
    "statement": [r"khata", r"statement", r"hisaab", r"hisab", r"हिसाब", r"खाता", r"கணக்கு", r"खाते", r"passbook", r"\bentries\b"],
    "balance": [r"balance", r"baaki", r"\bbaki\b", r"kitna dena", r"udhaar kitna", r"बकाया", r"बाकी", r"बैलेंस", r"நிலுவை",
                r"उधारी", r"\bdue\b", r"\bowe\b", r"கடன்", r"பாக்கி", r"எவ்வளவு", r"बाकी किती",
                r"(paise|paisa|पैसे)\s+(kitne|kitna|कितने)", r"(kitne|kitna|कितने)\s+(paise|paisa|पैसे)",
                # a "how much" question about the account, in any order: "mera kitna hua total",
                # "account mein kitna pending hai", "कितना बाकी है"
                r"(kitna|kitne|कितना|कितने|how much)\b.{0,30}\b(hua|total|pending|account|bana|due)\b",
                r"\b(total|pending|account)\b.{0,30}\b(kitna|kitne|how much)\b"],
    "confirm_khata": [r"udhaa?r", r"उधार", r"khate (me|mein)", r"likh (do|lo|dijiye)", r"\bcredit\b", r"கணக்கில்",
                      r"\bkhata\b", r"कणக்கு", r"கணக்கு", r"கடன்", r"on (my )?account", r"put it on",
                      r"\bmy tab\b", r"\bon tab\b", r"account (pe|par|mein)",
                      r"खाते\s*(में|मे|पर|पे)", r"(लिख|डाल)\s*(दो|दीजिए|दीजिये|लो)", r"खात्यावर", r"खात्यात", r"கணக்குல"],
    "yes": [r"^\s*(haan|han|ha|yes|ok|okay|theek|thik|हाँ|हां|हा|हो|ஆம்|சரி|ji|confirm|bhej do|send)" + END],
    "no": [r"^\s*(nahi|nahin|no|नहीं|नही|नाही|இல்லை|வேண்டாம்)" + END],
    "cancel": [r"cancel", r"रद्द", r"mat bhejo", r"ரத்து", r"rehne do", r"rehne dijiye", r"रहने दो", r"chhod do",
               r"chhodo", r"छोड़ दो", r"छोड़ो", r"leave it", r"\bforget it\b"],
    "hear_receipt": [r"\bsuno\b", r"\bsunao\b", r"sunaiye", r"सुनाओ", r"सुनाइए", r"सुनो" + END, r"ऐकवा", r"ऐकव",
                     r"கேள்", r"\bhear (it|this|the receipt)\b", r"voice (note|receipt)", r"read (it )?(out|aloud)"],
    "greeting": [r"^\s*(hi|hello|namaste|नमस्ते|வணக்கம்|नमस्कार|hey)\s*!*\s*$"],
}


def _match(key: str, text: str) -> bool:
    return any(re.search(p, text, re.I) for p in KW[key])


QTY = r"(\d+(?:\.\d+)?)"
UNIT = r"(?:\s*(?:kg|kilo|किलो|g|gm|gram|l|ltr|litre|liter|packet|packets|pkt|pack|packs|piece|pcs|bottle|dozen|tray|பாக்கெட்|पैकेट))?"


def _qty_in(seg: str, last: bool) -> float | None:
    nums = list(re.finditer(QTY, seg))
    if nums:
        return float(nums[-1 if last else 0].group(1))
    hits = [(m.start(), v) for w, v in NUM_WORDS.items()
            for m in re.finditer(rf"(?<![{WORDCH}]){re.escape(w)}(?![{WORDCH}])", seg)]
    if hits:
        return sorted(hits)[-1 if last else 0][1]
    return None


def parse_items(text: str, products: list[dict]) -> list[OrderItem]:
    """Find every catalogue alias in the message and attach the quantity written next to it.

    Handles "2 doodh, ek atta", "5 maggi 2 chips" (no separators) and "aloo 2 kg pyaz 1 kg" (quantity after the
    item). The writing style is decided once per message from the first item, so quantities are not stolen
    from a neighbouring item."""
    t = text.lower().translate(DEVANAGARI_DIGITS)
    alias_map = sorted(((a.lower(), p["sku"]) for p in products for a in [p["sku"], *p["aliases"]]),
                       key=lambda x: -len(x[0]))
    taken = [False] * len(t)
    hits = []
    for alias, sku in alias_map:
        for m in re.finditer(rf"(?<![{WORDCH}]){re.escape(alias)}(?![a-z])", t):
            if not any(taken[m.start():m.end()]):
                hits.append((m.start(), m.end(), sku))
                for i in range(m.start(), m.end()):
                    taken[i] = True
    if not hits:
        return []
    hits.sort()
    bounds = [0] + [h[1] for h in hits]
    starts = [h[0] for h in hits] + [len(t)]
    before = [t[bounds[i]:hits[i][0]] for i in range(len(hits))]
    after = [t[hits[i][1]:starts[i + 1]] for i in range(len(hits))]
    qty_after_style = _qty_in(before[0], last=True) is None and \
        re.match(rf"^\s*(?:{QTY}|{'|'.join(map(re.escape, NUM_WORDS))}){UNIT}", after[0]) is not None
    found: dict[str, float] = {}
    for i, (_, _, sku) in enumerate(hits):
        q = _qty_in(after[i], last=False) if qty_after_style else _qty_in(before[i], last=True)
        if q is None:   # fall back to the other side, e.g. "ghee 1" or "bread" with no number
            m = re.match(rf"^\s*{QTY}", after[i])
            q = float(m.group(1)) if m and not qty_after_style else (q or 1)
        found[sku] = found.get(sku, 0) + q
    return [OrderItem(sku=s, qty=q) for s, q in found.items()]


# Words the intent rules and the catalogue know. A customer's typo of one of these ("balnce", "bred") is
# corrected before matching. Deliberately conservative: latin script only, the typo must be at least 4
# letters, the known word at least 5, one edit apart (insert, delete, substitute or swap), same first
# letter, and the match must be unique. Common Hinglish words are never "corrected".
INTENT_WORDS = {"balance", "statement", "hisaab", "payment", "udhaar", "cancel", "remind", "reminder", "reminders",
                "message", "messages", "wrong", "galat", "owner", "repeat", "dispute", "account", "pending",
                "confirm", "credit", "total", "gadbad", "mistake", "human", "insaan", "under", "within", "budget",
                "pichle", "pichla", "pichli", "dobara", "usual", "mahine", "month"}
NEVER_FIX = {"bhai", "bhaiya", "kitna", "kitne", "mera", "meri", "mere", "bhejo", "bhej", "karo", "kardo", "dena",
             "chahiye", "chahie", "wala", "wali", "aur", "abhi", "kal", "aaj", "sale", "send", "please", "thanks",
             "dedo", "lena", "liya", "diya", "nahi", "haan", "mujhe", "hamko", "humko", "sabhi", "sab", "ek", "do",
             "teen", "char", "paanch", "packet", "pack", "kilo", "litre", "liter", "bottle", "dozen", "piece"}


def _one_edit(a: str, b: str) -> bool:
    if a == b or abs(len(a) - len(b)) > 1:
        return False
    if len(a) == len(b):
        diff = [i for i in range(len(a)) if a[i] != b[i]]
        return len(diff) == 1 or (len(diff) == 2 and diff[1] == diff[0] + 1 and a[diff[0]] == b[diff[1]]
                                  and a[diff[1]] == b[diff[0]])
    short, long_ = (a, b) if len(a) < len(b) else (b, a)
    return any(long_[:i] + long_[i + 1:] == short for i in range(len(long_)))


def fix_spelling(text: str, products: list[dict]) -> str:
    """Correct one-letter typos of known words. A product name is only corrected when a quantity stands next
    to it ("1 bred" → "1 bread"), so "pay kana hai" never turns into an onion ("kanda") order."""
    product_words = set()
    for p in products:
        for a in p["aliases"]:
            if re.fullmatch(r"[a-z]+", a.lower()):
                product_words.add(a.lower())
    vocab = INTENT_WORDS | product_words
    toks = re.findall(r"\S+", text.lower().translate(DEVANAGARI_DIGITS))
    qty_words = set(NUM_WORDS)

    def near_qty(word: str) -> bool:
        for i, t in enumerate(toks):
            if re.sub(r"[^a-z]", "", t) == word:
                for j in (i - 1, i + 1):
                    if 0 <= j < len(toks) and (re.fullmatch(r"\d+(?:\.\d+)?x?", toks[j]) or toks[j] in qty_words):
                        return True
        return False

    def fix(m: re.Match) -> str:
        w = m.group(0)
        low = w.lower()
        if len(low) < 4 or low in vocab or low in NEVER_FIX:
            return w
        cands = sorted((v for v in vocab if len(v) >= 5 and v[0] == low[0] and _one_edit(low, v)), key=len)
        if not cands:
            return w
        # "remindr" is one edit from both "remind" and "reminder": a dropped letter is the likelier typo
        if len(cands) > 1 and not (len(cands[-1]) > len(cands[-2]) and len(cands[-1]) == len(low) + 1):
            return w
        c = cands[-1]
        if c in product_words and c not in INTENT_WORDS and not near_qty(low):
            return w
        return c
    return re.sub(r"[A-Za-z]+", fix, text)


EDIT_SET = r"(?:make it|change (?:it )?to|kar ?do|karo|kar dijiye|कर दो|करो|कर दीजिए|ஆக்கு)"
EDIT_REMOVE = r"(?:hata\w*|remove|nikal\w*|nikaal\w*|हटा\w*|निकाल\w*|minus|without|mat (?:bhejo|dena|do)|मत (?:भेजो|देना)|nahi chahiye|नहीं चाहिए|வேண்டாம்|नको|cancel|रद्द)"
EDIT_ADD = r"(?:\baur\b|\bbhi\b|also|\btoo\b|\badd\b|\bmore\b|\bplus\b|और|भी|மேலும்|पण)"


def _cart_edit(text: str, products: list[dict]) -> tuple[str, list[OrderItem], float] | None:
    """A message that changes the open bill instead of starting a new one. None if it isn't an edit."""
    low = text.lower().translate(DEVANAGARI_DIGITS)
    found = parse_items(text, products)
    if found and re.search(EDIT_REMOVE, low):
        return "remove", found, 0
    if _match("pay_upi", text) or re.search(r"paid|pay kiya|bhej diya|de diya|दे दिया|भेज दिया|जमा", low):
        return None     # "500 kar diya" is a payment claim, never a quantity change
    num = re.search(QTY, low)
    if num and re.search(EDIT_SET, low) and 0 < float(num.group(1)) <= 50:
        return "set", found, float(num.group(1))
    if found and re.search(EDIT_ADD, low):
        return "add", found, 0
    return None


def understand_rules(text: str, products: list[dict], ctx: dict) -> Understanding:
    lang = detect_language(text, ctx.get("language", "hinglish"))
    text = fix_spelling(text, products)
    u = Understanding(language=lang)
    pending = ctx.get("pending_order")
    m = re.match(r"^\s*([1-5])\s*(?:/\s*5)?\s*(?:⭐|stars?)?\s*(.*)$", text.translate(DEVANAGARI_DIGITS), re.I | re.S)
    if ctx.get("feedback_pending") and m:
        u.intent, u.rating, u.dispute_reason = "rating", int(m.group(1)), m.group(2)[:200]
        return u
    if pending and not _match("consent_off", text) and not _match("dispute", text):
        edit = _cart_edit(text, products)
        if edit:
            u.intent, u.edit, u.items, u.edit_qty = "order", edit[0], edit[1], edit[2]
            return u
    if _match("consent_off", text):
        u.intent = "consent_off"
    elif _match("dispute", text):
        u.intent, u.dispute_reason = "dispute", text[:200]
    elif _match("human", text):
        u.intent = "human"
    elif _match("consent_on", text) and not re.search(
            r"\b(band|stop|mat|nahi|nahin|don'?t|do not|never|no more)\b|बंद|मत|नहीं|नको|வேண்டாம்", text, re.I):
        u.intent = "consent_on"   # never read "remindr band karo" as a request FOR reminders
    elif pending and re.search(r"udhaa?r|उधार|\bcredit\b|on (my )?(account|tab)|khate (me|mein)|खाते\s*(में|मे)|கணக்கில்", text, re.I) \
            and not re.search(r"\b(nahi|nahin|not|no|don'?t)\b|नहीं|मत", text, re.I):
        u.intent = "confirm_khata"
    elif pending and _match("pay_upi", text):
        u.intent = "pay_upi"
    elif pending and _match("cancel", text):
        u.intent = "cancel"
    elif pending and _match("confirm_khata", text):
        u.intent = "confirm_khata"
    elif pending and _match("yes", text):
        u.intent = "yes"            # the engine asks "khata or UPI?" unless the owner already fixed the mode
    elif pending and _match("no", text):
        u.intent = "cancel"
    else:
        from .basket import parse_repeat_request
        rep = parse_repeat_request(text, products)
        items = parse_items(text, products) if not rep else []
        if rep:
            u.intent, u.repeat_period = "repeat_order", rep["period"]
            u.exclude, u.budget = rep["exclude"], rep["budget"] or 0
        elif items:
            u.intent, u.items = "order", items
        elif _match("hear_receipt", text):
            u.intent = "hear_receipt"
        elif _match("pay_upi", text):
            u.intent = "pay_upi"
        elif _match("statement", text):
            u.intent = "statement"
        elif _match("balance", text) or re.search(r"udhaa?r|उधार", text, re.I):
            u.intent = "balance"
        elif _match("yes", text):
            u.intent = "yes"
        elif _match("no", text) or _match("cancel", text):
            u.intent = "no"
        elif _match("greeting", text):
            u.intent = "greeting"
    return u


KHATA_LINE = re.compile(
    r"^\s*(?P<name>[^|\d₹]+?)\s*\|\s*(?P<date>[^|]*)\|\s*(?P<desc>[^|]*)\|\s*₹?\s*(?P<amt>\d+(?:\.\d+)?)\s*"
    r"(?:\|\s*(?P<type>[^|\[]+?))?\s*(?:\[(?P<conf>[\d.]+)\])?\s*$", re.I)
PAYMENT_WORDS = {"jama", "paid", "payment", "जमा", "diya", "दिया", "வரவு"}


def read_khata_text(text: str) -> KhataPage:
    """Fallback for typed/transcribed khata lines: `Name | date | items | amount | udhaar/jama [conf]`."""
    rows = []
    for line in text.translate(DEVANAGARI_DIGITS).splitlines():
        m = KHATA_LINE.match(line)
        if not m:
            continue
        typ = (m.group("type") or "udhaar").strip().lower()
        rows.append(KhataRow(
            customer_name=m.group("name").strip(), date=m.group("date").strip(),
            description=m.group("desc").strip(), amount=float(m.group("amt")),
            entry_type="payment" if typ in PAYMENT_WORDS else "credit",
            confidence=float(m.group("conf")) if m.group("conf") else 0.95))
    return KhataPage(rows=rows, engine="text-parser")


def owner_query_rules(text: str) -> OwnerQuery:
    low = text.lower().translate(DEVANAGARI_DIGITS)
    m = re.search(r"(?:modify|change|badlo|badal)\s*#?\s*(\d+)\s+(.+)", low)
    if m:
        return OwnerQuery(query="modify", ref_id=int(m.group(1)), text=m.group(2))
    m = re.search(r"(?:stock|restock|aaya|aa gaya|आया)\s+(.+?)\s+(\d+)\s*$", low) or re.search(r"^\s*(?:stock|restock)\s+(\d+)\s+(.+)$", low)
    if m:
        a, b = m.groups()
        qty, item = (b, a) if b.isdigit() else (a, b)
        return OwnerQuery(query="restock", ref_id=int(qty), text=item)
    m = re.search(r"(approve|haan|ok|yes|reject|nahi|no|मंज़ूर|मना)\s*#?\s*(\d+)", low)
    if m:
        return OwnerQuery(query="reject" if m.group(1) in {"reject", "nahi", "no", "मना"} else "approve",
                          ref_id=int(m.group(2)))
    table = [
        ("sales_today", [r"aaj kitna", r"today.*sale", r"sales today", r"aaj ki (sale|bikri)", r"आज कितना", r"बिक्री"]),
        ("top_udhaar", [r"sabse zyada udhaar", r"top (udhaar|credit|debtors)", r"kiska udhaar", r"सबसे ज़्यादा उधार", r"who owes"]),
        ("total_udhaar", [r"total udhaar", r"kul udhaar", r"कुल उधार", r"total (credit|outstanding)"]),
        ("low_stock", [r"stock", r"khatam", r"स्टॉक", r"inventory"]),
        ("reorder_due", [r"reorder", r"kaun (aayega|order karega)"]),
        ("at_risk", [r"risk", r"nahi aa rahe", r"churn", r"gayab", r"dormant"]),
        ("pending_approvals", [r"pending", r"approval", r"escalation", r"मंज़ूरी"]),
        ("digest", [r"digest", r"report", r"summary", r"रिपोर्ट"]),
    ]
    for q, pats in table:
        if any(re.search(p, low) for p in pats):
            return OwnerQuery(query=q)
    return OwnerQuery()


# ---------------------------------------------------------------------------- Claude
def strict_schema(model: type[BaseModel]) -> dict:
    """JSON schema acceptable to structured outputs: no defaults, every field required, no extras."""
    schema = model.model_json_schema()

    def fix(node):
        if isinstance(node, dict):
            for k in ("default", "title"):
                node.pop(k, None)
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"])
            for v in node.values():
                fix(v)
        elif isinstance(node, list):
            for v in node:
                fix(v)
    fix(schema)
    return schema


class Brain:
    """Claude when configured and healthy, the rule engine otherwise. Every answer says which engine produced it.

    Fallback ladder: Claude (server-side refusal fallback to another Claude model) → rules on any error,
    timeout or refusal. After 3 failures in a row Claude is skipped for 60 s (circuit breaker), so a
    WhatsApp customer never waits on a broken model."""
    BREAKER_FAILS, BREAKER_COOLDOWN_S = 3, 60.0

    def __init__(self, s: Settings, http_client=None):
        self.s = s
        self.client = None
        self.fail_streak, self.open_until, self.last_error = 0, 0.0, ""
        self.calls = {"claude": 0, "fallback": 0, "skipped_breaker": 0}
        self._model_check: dict | None = None
        if s.anthropic_api_key:
            import anthropic
            self.client = anthropic.Anthropic(api_key=s.anthropic_api_key, timeout=s.claude_timeout_s, max_retries=0,
                                              http_client=http_client)

    @property
    def ai(self) -> bool:
        return self.client is not None

    def _usable(self) -> bool:
        if not self.ai:
            return False
        if time.time() < self.open_until:
            self.calls["skipped_breaker"] += 1
            return False
        return True

    def _failed(self, e: Exception) -> str:
        self.fail_streak += 1
        self.calls["fallback"] += 1
        self.last_error = f"{type(e).__name__}: {str(e)[:120]}"
        if self.fail_streak >= self.BREAKER_FAILS:
            self.open_until = time.time() + self.BREAKER_COOLDOWN_S
        return self.last_error

    def _succeeded(self) -> None:
        self.fail_streak = 0
        self.calls["claude"] += 1

    def status(self) -> dict:
        """Which engine is answering right now, for /health and the dashboard."""
        if not self.ai:
            return {"engine": "rules", "why": "no ANTHROPIC_API_KEY", "model": None}
        st = {"engine": "claude", "model": self.s.claude_model, "calls": dict(self.calls),
              "last_error": self.last_error or None, "model_check": self._model_check}
        if time.time() < self.open_until:
            st.update(engine="rules", why=f"Claude paused after {self.BREAKER_FAILS} failures; retrying in "
                                          f"{self.open_until - time.time():.0f} s")
        return st

    def verify_model(self, force: bool = False) -> dict:
        """Ask the Models API whether the configured model id exists for this key (cached)."""
        if not self.ai:
            return {"ok": False, "why": "no ANTHROPIC_API_KEY"}
        if self._model_check is None or force:
            try:
                m = self.client.models.retrieve(self.s.claude_model)
                self._model_check = {"ok": True, "model": m.id, "checked_at": time.time()}
            except Exception as e:
                self._model_check = {"ok": False, "model": self.s.claude_model, "error": f"{type(e).__name__}: {str(e)[:160]}",
                                     "checked_at": time.time()}
        return self._model_check

    def _json(self, system: str, content, model: type[BaseModel]) -> dict:
        resp = self.client.beta.messages.create(
            model=self.s.claude_model,
            max_tokens=8000,
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            output_config={"effort": "low", "format": {"type": "json_schema", "schema": strict_schema(model)}},
            system=system,
            messages=[{"role": "user", "content": content}],
        )
        if resp.stop_reason == "refusal":
            raise RuntimeError("model refused")
        return json.loads("".join(b.text for b in resp.content if getattr(b, "type", "") == "text"))

    # customer messages -------------------------------------------------------------
    def understand(self, text: str, products: list[dict], ctx: dict) -> Understanding:
        rules = understand_rules(text, products, ctx)
        if not self._usable():
            if self.ai:
                rules.engine = "rules-fallback"
            return rules
        catalogue = "\n".join(f"{p['sku']}: {p['name']} / {p['name_hi']} (aliases: {', '.join(p['aliases'][:6])})"
                              for p in products)
        system = (
            "You are the intent parser for KhataMind, a WhatsApp assistant for an Indian kirana store. "
            "Customers write in Hindi, Hinglish, English, Tamil, Marathi or other Indian languages, sometimes "
            "as transcribed voice notes. Classify the message into one intent and, for orders, map every "
            "product to a SKU from the catalogue with a quantity. Intents: balance (asks what they owe), "
            "statement (wants khata/hisaab entries), order (wants items), pay_upi (wants to pay online / UPI "
            "link), confirm_khata (agrees to add the pending order to credit), yes, no, cancel, dispute (says "
            "an entry or amount is wrong), human (wants the owner or a person), consent_on (wants restock "
            "reminders), consent_off (STOP / no reminders), greeting, hear_receipt (wants the last receipt or "
            "balance read out as a voice note, e.g. 'suno', 'sunao'), unknown. If there is a pending order and "
            "they say udhaar/khata/likh do/haan, that is confirm_khata. language is one of hi, hinglish, en, "
            "ta, mr, bn, te, kn, gu. dispute_reason: short English paraphrase, else empty.")
        ctx_line = f"Pending order awaiting confirmation: {bool(ctx.get('pending_order'))}."
        try:
            data = self._json(system, f"{ctx_line}\nCatalogue:\n{catalogue}\n\nMessage: {text}", Understanding)
            u = Understanding.model_validate(data)
            valid = {p["sku"] for p in products}
            u.items = [i for i in u.items if i.sku in valid and 0 < i.qty <= 100]
            u.exclude = [x for x in u.exclude if x in valid]
            if u.intent == "repeat_order" and u.repeat_period == "none":
                u.repeat_period = "last_order"
            if u.intent == "order" and not u.items:
                u.intent = "unknown"
            u.engine = "claude"
            self._succeeded()
            return u
        except Exception as e:  # never block a customer on the model
            log.warning("Claude understand failed, using rules: %s", self._failed(e))
            rules.engine = "rules-fallback"
            return rules

    # khata photos ------------------------------------------------------------------
    def read_khata(self, data: bytes, media_type: str) -> KhataPage:
        if media_type.startswith("text/"):
            return read_khata_text(data.decode("utf-8", "replace"))
        if not self.ai:
            raise RuntimeError("Reading photos needs ANTHROPIC_API_KEY (or upload a .txt transcription)")
        system = (
            "You digitise handwritten Indian kirana khata (credit ledger) pages written in Hindi, English, "
            "Hinglish, Marathi or Tamil. Return one row per entry: customer_name (as written, transliterated "
            "to Latin script), phone if written else empty, date as written, description (items, in English), "
            "amount in rupees, entry_type credit (udhaar given) or payment (jama / paid / crossed-off), and your "
            "confidence 0-1 for that row. Use confidence below 0.8 for smudged or ambiguous digits or names. "
            "Never invent rows; skip totals and headings. engine: \"claude-vision\".")
        content = [
            {"type": "image", "source": {"type": "base64", "media_type": media_type,
                                         "data": base64.b64encode(data).decode()}},
            {"type": "text", "text": "Extract every ledger entry on this khata page."},
        ]
        page = KhataPage.model_validate(self._json(system, content, KhataPage))
        page.engine = "claude-vision"
        return page

    # owner questions ------------------------------------------------------------------
    def owner_query(self, text: str) -> OwnerQuery:
        rules = owner_query_rules(text)
        if rules.query != "unknown" or not self._usable():
            return rules
        system = ("Map a kirana shop owner's WhatsApp question (Hindi/Hinglish/English/Tamil/Marathi) to one "
                  "query: sales_today, top_udhaar, total_udhaar, low_stock, reorder_due, at_risk, "
                  "pending_approvals, digest, approve (ref_id = escalation number), reject (ref_id), unknown. "
                  "ref_id is 0 when not given.")
        try:
            q = OwnerQuery.model_validate(self._json(system, text, OwnerQuery))
            q.engine = "claude"
            self._succeeded()
            return q
        except Exception as e:
            log.warning("Claude owner_query failed: %s", self._failed(e))
            rules.engine = "rules-fallback"
            return rules
