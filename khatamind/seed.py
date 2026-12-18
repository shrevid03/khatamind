"""Realistic synthetic kirana data: catalogue (with Hindi/Hinglish/Tamil aliases),
customers and a few months of khata history. Deterministic (seeded)."""
from __future__ import annotations

import json
import random
import time

from .db import DB

# sku, name, hindi, unit, price, stock, category, aliases
CATALOGUE = [
    ("ATTA5", "Aashirvaad Atta 5kg", "आटा 5 किलो", "pack", 285, 18, "staples", ["atta", "aata", "आटा", "gehu", "maavu", "மாவு", "पीठ"]),
    ("RICE5", "Basmati Rice 5kg", "चावल 5 किलो", "pack", 520, 10, "staples", ["rice", "chawal", "चावल", "arisi", "அரிசி", "tandul", "तांदूळ", "basmati", "बासमती"]),
    ("DAL1", "Toor Dal 1kg", "तूर दाल 1 किलो", "kg", 165, 25, "staples", ["dal", "daal", "toor", "arhar", "दाल", "paruppu", "பருப்பு", "डाळ"]),
    ("SUGAR1", "Sugar 1kg", "चीनी 1 किलो", "kg", 46, 40, "staples", ["sugar", "chini", "cheeni", "चीनी", "shakkar", "sakkarai", "சர்க்கரை", "sakhar", "साखर"]),
    ("SALT1", "Tata Salt 1kg", "नमक", "pack", 28, 50, "staples", ["salt", "namak", "नमक", "uppu", "உப்பு", "meeth", "मीठ"]),
    ("OIL1", "Fortune Sunflower Oil 1L", "तेल 1 लीटर", "bottle", 155, 30, "staples", ["oil", "tel", "तेल", "ennai", "எண்ணெய்", "sunflower"]),
    ("MUSTARD1", "Mustard Oil 1L", "सरसों तेल", "bottle", 175, 12, "staples", ["sarson", "mustard", "सरसों"]),
    ("MILK", "Amul Taaza Milk 500ml", "दूध", "packet", 28, 60, "dairy", ["milk", "doodh", "dudh", "दूध", "paal", "பால்"]),
    ("CURD", "Amul Dahi 400g", "दही", "cup", 35, 20, "dairy", ["curd", "dahi", "दही", "thayir", "தயிர்"]),
    ("BUTTER", "Amul Butter 100g", "मक्खन", "pack", 58, 15, "dairy", ["butter", "makhan", "मक्खन", "venna"]),
    ("PANEER", "Paneer 200g", "पनीर", "pack", 90, 10, "dairy", ["paneer", "पनीर"]),
    ("EGGS", "Eggs (6)", "अंडे", "tray", 42, 30, "dairy", ["egg", "eggs", "anda", "ande", "अंडे", "muttai", "முட்டை"]),
    ("BREAD", "Bread", "ब्रेड", "loaf", 45, 15, "bakery", ["bread", "pav", "ब्रेड", "double roti", "ரொட்டி", "பிரெட்"]),
    ("MAGGI", "Maggi Noodles", "मैगी", "pack", 14, 80, "snacks", ["maggi", "noodles", "मैगी"]),
    ("PARLEG", "Parle-G Biscuit", "पारले जी", "pack", 10, 100, "snacks", ["parle", "parle-g", "biscuit", "biskut", "बिस्कुट"]),
    ("CHIPS", "Lays Chips", "चिप्स", "pack", 20, 50, "snacks", ["chips", "lays", "चिप्स"]),
    ("TEA250", "Tata Tea Gold 250g", "चाय पत्ती", "pack", 145, 20, "beverages", ["tea", "chai", "chai patti", "चाय", "theyilai", "தேயிலை", "चहा"]),
    ("COFFEE", "Bru Coffee 100g", "कॉफी", "jar", 175, 10, "beverages", ["coffee", "bru", "kaapi", "காபி"]),
    ("SOAP", "Lifebuoy Soap", "साबुन", "bar", 38, 40, "personal", ["soap", "sabun", "साबुन", "sopu", "சோப்பு", "lifebuoy", "साबण"]),
    ("SHAMPOO", "Clinic Plus Sachet (10)", "शैम्पू", "strip", 20, 30, "personal", ["shampoo", "शैम्पू"]),
    ("TOOTHPASTE", "Colgate 100g", "टूथपेस्ट", "tube", 55, 25, "personal", ["toothpaste", "colgate", "manjan", "मंजन"]),
    ("SURF1", "Surf Excel 1kg", "सर्फ", "pack", 135, 20, "home", ["surf", "detergent", "washing powder", "सर्फ"]),
    ("VIM", "Vim Bar", "विम", "bar", 25, 30, "home", ["vim", "bartan sabun"]),
    ("AGARBATTI", "Agarbatti", "अगरबत्ती", "pack", 30, 25, "pooja", ["agarbatti", "अगरबत्ती", "incense", "oodhubathi"]),
    ("ONION1", "Onion 1kg", "प्याज", "kg", 40, 50, "vegetables", ["onion", "pyaz", "pyaaz", "प्याज", "vengayam", "வெங்காயம்", "kanda", "कांदा"]),
    ("POTATO1", "Potato 1kg", "आलू", "kg", 30, 50, "vegetables", ["potato", "aloo", "alu", "आलू", "urulai", "batata", "बटाटा"]),
    ("TOMATO1", "Tomato 1kg", "टमाटर", "kg", 35, 30, "vegetables", ["tomato", "tamatar", "टमाटर", "thakkali", "தக்காளி"]),
    ("SONA5", "Sona Masoori Rice 5kg", "सोना मसूरी चावल 5 किलो", "pack", 340, 14, "staples", ["sona masoori", "sona rice", "ponni"]),
    ("ATTALOOSE", "Chakki Atta 5kg (loose)", "चक्की आटा 5 किलो", "pack", 230, 20, "staples", ["chakki atta", "loose atta", "khula atta"]),
    ("OILSTORE", "Store-brand Sunflower Oil 1L", "सनफ्लावर तेल (स्टोर ब्रांड)", "bottle", 125, 25, "staples", ["store oil", "sasta tel"]),
    ("TEAPREM", "Tata Tea Premium 250g", "टाटा टी प्रीमियम", "pack", 120, 15, "beverages", ["tata premium", "premium chai"]),
    ("SUJI", "Suji / Rava 500g", "सूजी", "pack", 42, 18, "staples", ["suji", "sooji", "rava", "सूजी", "ravai", "ரவை"]),
    ("POHA1", "Poha 500g", "पोहा", "pack", 38, 0, "staples", ["poha", "पोहा", "aval", "அவல்"]),  # out of stock on purpose
    ("BESAN", "Besan 500g", "बेसन", "pack", 60, 12, "staples", ["besan", "बेसन", "kadalai maavu"]),
    ("GHEE", "Amul Ghee 500ml", "घी", "jar", 330, 8, "dairy", ["ghee", "घी", "nei", "நெய்", "tup", "तूप"]),
]

# Products a customer would accept in place of each other (used for substitutions).
SUBSTITUTES = [
    {"RICE5", "SONA5"}, {"ATTA5", "ATTALOOSE"}, {"OIL1", "OILSTORE", "MUSTARD1"}, {"TEA250", "TEAPREM"},
    {"POHA1", "SUJI"},
]

CUSTOMERS = [
    # phone, name, language, consent, credit_limit, persona(favs, cycle_days, pays_upi)
    ("+919810000101", "Ramesh Gupta", "hinglish", 1, 3000, (["ATTA5", "MILK", "DAL1", "SUGAR1"], 7, True)),
    ("+919810000102", "Sunita Devi", "hi", 1, 2000, (["MILK", "BREAD", "EGGS", "TEA250"], 3, False)),
    ("+919810000103", "Lakshmi Iyer", "ta", 1, 2500, (["RICE5", "DAL1", "CURD", "COFFEE"], 10, True)),
    ("+919810000104", "Anil Patil", "mr", 0, 1500, (["ONION1", "POTATO1", "OIL1"], 6, True)),
    ("+919810000105", "Mohd. Irfan", "hinglish", 1, 3000, (["MAGGI", "CHIPS", "PARLEG", "MILK"], 4, True)),
    ("+919810000106", "Priya Sharma", "en", 1, 4000, (["PANEER", "BUTTER", "BREAD", "MILK"], 5, True)),
    ("+919810000107", "Kamla Bai", "hi", 0, 1000, (["ATTA5", "SALT1", "MUSTARD1"], 14, False)),
    ("+919810000108", "Rajesh Kumar", "hinglish", 1, 2500, (["SURF1", "SOAP", "TOOTHPASTE"], 20, False)),
    ("+919810000109", "Meena Joshi", "hi", 1, 2000, (["TEA250", "SUGAR1", "PARLEG", "MILK"], 7, True)),
    ("+919810000110", "Venkat Rao", "en", 1, 3000, (["RICE5", "GHEE", "DAL1"], 12, True)),
]


def seed(db: DB, *, history_days: int = 60, rng_seed: int = 7) -> None:
    if db.one("SELECT 1 x FROM products"):
        return
    for sku, name, hi, unit, price, stock, cat, aliases in CATALOGUE:
        db.x("INSERT INTO products VALUES (?,?,?,?,?,?,?,?)", (sku, name, hi, unit, price, stock, cat, json.dumps(aliases)))

    rng = random.Random(rng_seed)
    now = time.time()
    prices = {c[0]: c[4] for c in CATALOGUE}
    for phone, name, lang, consent, limit, (favs, cycle, upi) in CUSTOMERS:
        db.upsert_customer(phone, name=name, language=lang, reminder_consent=consent,
                           credit_limit=limit, stage="active", segment="regular", source="seed")
        t = now - history_days * 86400
        while t < now - cycle * 86400 * 0.6:
            items = [{"sku": s, "qty": rng.choice([1, 1, 2]), "price": prices[s]} for s in rng.sample(favs, k=min(len(favs), rng.randint(2, 4)))]
            total = sum(i["qty"] * i["price"] for i in items)
            kind = "upi_sale" if upi and rng.random() < 0.5 else "credit_sale"
            if kind == "upi_sale":
                db.add_entry(phone, "upi_sale", 0, items=items, source="seed", note=f"paid ₹{total} by UPI", ts=t)
            else:
                db.add_entry(phone, "credit_sale", total, items=items, source="seed", ts=t)
                if rng.random() < 0.55:  # settles part of the khata a few days later
                    db.add_entry(phone, "payment", -round(total * rng.choice([0.5, 1, 1]), 0),
                                 source="seed", ref="CASH", ts=t + 3 * 86400)
            t += cycle * 86400 * rng.uniform(0.8, 1.25)
    # Ramesh's monthly stock-up order ~24 days ago (flagship "repeat last month" demo)
    monthly = [("ATTA5", 2), ("RICE5", 1), ("DAL1", 2), ("SUGAR1", 2), ("OIL1", 2), ("TEA250", 1),
               ("POHA1", 2), ("GHEE", 1), ("SURF1", 1), ("SALT1", 1)]
    items = [{"sku": s_, "qty": q, "price": prices[s_]} for s_, q in monthly]
    db.add_entry("+919810000101", "credit_sale", sum(i["qty"] * i["price"] for i in items), items=items,
                 source="seed", ref="MONTHLY", ts=now - 24 * 86400)
    # one customer who went quiet (churn risk demo)
    db.x("UPDATE ledger SET ts = ts - 40*86400 WHERE phone='+919810000107'")
