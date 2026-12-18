"""Language detection and the reply catalogue (Hindi, Hinglish, English, Tamil, Marathi).

Every customer-facing sentence lives here so that replies are deterministic,
reviewable and safe; the LLM decides *what* to do, not the wording of money facts.
"""
from __future__ import annotations

import re

SUPPORTED = ("hi", "hinglish", "en", "ta", "mr")

HINGLISH_WORDS = {"hai", "kya", "kitna", "kitne", "chahiye", "nahi", "haan", "bhai", "ji", "mujhe", "mera",
                  "meri", "karo", "kar", "lena", "abhi", "bhejo", "dena", "do", "aur", "wala", "paise", "kal"}
MARATHI_HINTS = {"आहे", "माझा", "माझी", "किती", "पाहिजे", "द्या", "करा", "नाही", "हवे", "हवं", "पाठवा", "आणि", "माझे", "तुमची"}


ENGLISH_WORDS = {"the", "my", "is", "what", "please", "i", "want", "how", "much", "send", "need", "can", "you",
                 "me", "show", "pay", "order", "and", "of", "for", "to", "it", "yes", "no", "talk", "owner", "wrong"}


def detect_language(text: str, default: str = "hinglish") -> str:
    """Script-based for Indic scripts; for Latin text, Hinglish vs English by function words.
    Ambiguous Latin text ("khata dikhao", "2 milk") keeps the customer's current language."""
    if re.search(r"[\u0B80-\u0BFF]", text):
        return "ta"
    if re.search(r"[\u0900-\u097F]", text):
        return "mr" if any(w in text for w in MARATHI_HINTS) else "hi"
    if re.search(r"[\u0980-\u09FF]", text):
        return "bn"
    if re.search(r"[\u0C00-\u0C7F]", text):
        return "te"
    words = set(re.findall(r"[a-z]+", text.lower()))
    hing, eng = len(words & HINGLISH_WORDS), len(words & ENGLISH_WORDS)
    if hing > eng:
        return "hinglish"
    if eng >= 2 and eng > hing:
        return "en"
    return default


def rupees(x: float) -> str:
    x = round(x, 2)
    return f"₹{int(x):,}" if x == int(x) else f"₹{x:,.2f}"


T: dict[str, dict[str, str]] = {
    "balance": {
        "hi": "🙏 {name} जी, आपका बकाया (उधार) {amount} है। आख़िरी लेन-देन: {last}.",
        "hinglish": "🙏 {name} ji, aapka udhaar balance {amount} hai. Last entry: {last}.",
        "en": "🙏 {name}, your outstanding balance is {amount}. Last entry: {last}.",
        "ta": "🙏 {name}, உங்கள் நிலுவைத் தொகை {amount}. கடைசி பதிவு: {last}.",
        "mr": "🙏 {name}, तुमची उधारी {amount} आहे. शेवटची नोंद: {last}.",
    },
    "balance_zero": {
        "hi": "🙏 {name} जी, आपका कोई बकाया नहीं है। धन्यवाद!",
        "hinglish": "🙏 {name} ji, aapka koi udhaar baaki nahi hai. Dhanyavaad!",
        "en": "🙏 {name}, you have no outstanding balance. Thank you!",
        "ta": "🙏 {name}, உங்களுக்கு நிலுவை இல்லை. நன்றி!",
        "mr": "🙏 {name}, तुमची कोणतीही उधारी बाकी नाही. धन्यवाद!",
    },
    "statement_header": {
        "hi": "📒 आपका खाता (पिछली {n} एंट्री):", "hinglish": "📒 Aapka khata (last {n} entries):",
        "en": "📒 Your khata (last {n} entries):", "ta": "📒 உங்கள் கணக்கு (கடைசி {n} பதிவுகள்):",
        "mr": "📒 तुमचे खाते (शेवटच्या {n} नोंदी):",
    },
    "statement_footer": {
        "hi": "कुल बकाया: {amount}। कोई एंट्री ग़लत लगे तो \"गलत\" लिखें।",
        "hinglish": "Total baaki: {amount}. Koi entry galat lage to \"galat\" likhiye.",
        "en": "Total due: {amount}. Reply \"wrong\" if any entry looks incorrect.",
        "ta": "மொத்த நிலுவை: {amount}. ஏதேனும் தவறு இருந்தால் \"தவறு\" என்று எழுதவும்.",
        "mr": "एकूण बाकी: {amount}. काही चूक वाटल्यास \"चूक\" लिहा.",
    },
    "order_summary": {
        "hi": "🧾 आपका बिल:\n{lines}\nकुल: {total}\nउधार में लिखूँ या UPI से भुगतान? (\"उधार\" / \"UPI\")",
        "hinglish": "🧾 Aapka bill:\n{lines}\nTotal: {total}\nKhate mein likhun ya UPI se pay karenge? (\"udhaar\" / \"UPI\")",
        "en": "🧾 Your bill:\n{lines}\nTotal: {total}\nAdd to khata or pay by UPI? (\"khata\" / \"UPI\")",
        "ta": "🧾 உங்கள் பில்:\n{lines}\nமொத்தம்: {total}\nகணக்கில் எழுதவா அல்லது UPI? (\"கணக்கு\" / \"UPI\")",
        "mr": "🧾 तुमचे बिल:\n{lines}\nएकूण: {total}\nउधारीत लिहू की UPI ने भरणार? (\"उधार\" / \"UPI\")",
    },
    "out_of_stock": {
        "hi": "⚠️ {items} अभी स्टॉक में नहीं है।", "hinglish": "⚠️ {items} abhi stock mein nahi hai.",
        "en": "⚠️ {items} is out of stock right now.", "ta": "⚠️ {items} இப்போது கையிருப்பில் இல்லை.",
        "mr": "⚠️ {items} सध्या स्टॉकमध्ये नाही.",
    },
    "suggest_alt": {
        "hi": "इसकी जगह {alt} भेज दूँ?", "hinglish": "Iski jagah {alt} bhej doon?",
        "en": "Shall I send {alt} instead?", "ta": "அதற்கு பதிலாக {alt} அனுப்பலாமா?",
        "mr": "त्याऐवजी {alt} पाठवू का?",
    },
    "order_confirmed_khata": {
        "hi": "✅ ऑर्डर #{id} कन्फ़र्म! {total} आपके खाते में जोड़ दिया। नया बकाया: {balance}। जल्द ही डिलीवर करेंगे 🛵",
        "hinglish": "✅ Order #{id} confirm! {total} khate mein jod diya. Naya balance: {balance}. Jaldi deliver karenge 🛵",
        "en": "✅ Order #{id} confirmed! {total} added to your khata. New balance: {balance}. Delivering soon 🛵",
        "ta": "✅ ஆர்டர் #{id} உறுதி! {total} கணக்கில் சேர்க்கப்பட்டது. புதிய நிலுவை: {balance}. விரைவில் டெலிவரி 🛵",
        "mr": "✅ ऑर्डर #{id} पक्की! {total} खात्यात जोडले. नवी बाकी: {balance}. लवकरच डिलिव्हरी 🛵",
    },
    "pay_link": {
        "hi": "💳 {amount} का UPI लिंक: {link}\nभुगतान होते ही रसीद भेज दूँगा।",
        "hinglish": "💳 {amount} ka UPI link: {link}\nPayment hote hi receipt bhej dunga.",
        "en": "💳 UPI link for {amount}: {link}\nI'll send a receipt as soon as it's paid.",
        "ta": "💳 {amount}க்கான UPI இணைப்பு: {link}\nபணம் வந்தவுடன் ரசீது அனுப்புகிறேன்.",
        "mr": "💳 {amount} साठी UPI लिंक: {link}\nपैसे मिळताच पावती पाठवतो.",
    },
    "receipt": {
        "hi": "🧾 रसीद: {amount} मिल गए (Txn {txn})। बाकी बकाया: {balance}। धन्यवाद 🙏 🔊 सुनने के लिए 'सुनाओ' लिखें।",
        "hinglish": "🧾 Receipt: {amount} mil gaye (Txn {txn}). Baaki balance: {balance}. Dhanyavaad 🙏 🔊 Sunne ke liye 'suno' likhiye.",
        "en": "🧾 Receipt: received {amount} (Txn {txn}). Remaining balance: {balance}. Thank you 🙏 🔊 Reply 'hear it' for a voice note.",
        "ta": "🧾 ரசீது: {amount} பெறப்பட்டது (Txn {txn}). மீதி: {balance}. நன்றி 🙏 🔊 கேட்க 'கேள்' என்று அனுப்புங்கள்.",
        "mr": "🧾 पावती: {amount} मिळाले (Txn {txn}). उरलेली बाकी: {balance}. धन्यवाद 🙏 🔊 ऐकण्यासाठी 'ऐकवा' लिहा.",
    },
    "receipt_spoken": {
        "hi": "{name} जी, {when} को आपके {amount} मिल गए थे। अब बाकी बकाया {balance} है। धन्यवाद।",
        "hinglish": "{name} ji, {when} ko aapke {amount} mil gaye the. Ab baaki balance {balance} hai. Dhanyavaad.",
        "en": "{name}, we received {amount} from you on {when}. Your remaining balance is {balance}. Thank you.",
        "ta": "{name}, {when} அன்று உங்கள் {amount} பெறப்பட்டது. மீதி {balance}. நன்றி.",
        "mr": "{name}, {when} रोजी तुमचे {amount} मिळाले. उरलेली बाकी {balance} आहे. धन्यवाद.",
    },
    "no_receipt": {
        "hi": "अभी तक कोई भुगतान दर्ज नहीं है। आपका बकाया {balance} है।",
        "hinglish": "Abhi tak koi payment record nahi hai. Aapka balance {balance} hai.",
        "en": "There is no payment on record yet. Your balance is {balance}.",
        "ta": "இதுவரை பணம் எதுவும் பதிவாகவில்லை. உங்கள் மீதி {balance}.",
        "mr": "अजून कोणतेही पेमेंट नोंदलेले नाही. तुमची बाकी {balance} आहे.",
    },
    "screenshot": {
        "hi": "📸 स्क्रीनशॉट मिला, धन्यवाद! बैंक से पुष्टि होते ही खाता अपडेट होगा (स्क्रीनशॉट अकेले मान्य नहीं)।",
        "hinglish": "📸 Screenshot mil gaya, shukriya! Bank se confirm hote hi khata update hoga (sirf screenshot se nahi).",
        "en": "📸 Got the screenshot, thanks! Your khata updates once the bank confirms the payment (a screenshot alone isn't proof).",
        "ta": "📸 ஸ்கிரீன்ஷாட் கிடைத்தது! வங்கி உறுதி செய்தவுடன் கணக்கு புதுப்பிக்கப்படும்.",
        "mr": "📸 स्क्रीनशॉट मिळाला! बँकेकडून खात्री होताच खाते अपडेट होईल.",
    },
    "guardian_hold": {
        "hi": "🛡️ यह ऑर्डर दुकानदार की मंज़ूरी के लिए भेजा है ({reason})। कुछ मिनट में बताता हूँ।",
        "hinglish": "🛡️ Ye order shop owner ki approval ke liye bheja hai ({reason}). Kuch minute mein batata hoon.",
        "en": "🛡️ I've sent this order to the shop owner for approval ({reason}). I'll update you in a few minutes.",
        "ta": "🛡️ இந்த ஆர்டர் கடை உரிமையாளரின் ஒப்புதலுக்கு அனுப்பப்பட்டது ({reason}).",
        "mr": "🛡️ ही ऑर्डर दुकानदाराच्या मंजुरीसाठी पाठवली आहे ({reason}).",
    },
    "guardian_block": {
        "hi": "🛡️ यह ऑर्डर पहले ही दर्ज है (#{id}), दोबारा नहीं जोड़ा।",
        "hinglish": "🛡️ Ye order pehle hi darj hai (#{id}), dobara nahi joda.",
        "en": "🛡️ This order is already recorded (#{id}), so I didn't add it twice.",
        "ta": "🛡️ இந்த ஆர்டர் ஏற்கனவே பதிவு செய்யப்பட்டுள்ளது (#{id}).",
        "mr": "🛡️ ही ऑर्डर आधीच नोंदवली आहे (#{id}).",
    },
    "owner_rejected": {
        "hi": "🙏 माफ़ कीजिए, दुकानदार ने अभी यह ऑर्डर उधार पर मंज़ूर नहीं किया। UPI से भुगतान करना चाहें तो \"UPI\" लिखें।",
        "hinglish": "🙏 Maaf kijiye, owner ne abhi ye order udhaar pe approve nahi kiya. UPI se pay karna ho to \"UPI\" likhiye.",
        "en": "🙏 Sorry, the owner couldn't approve this on credit right now. Reply \"UPI\" to pay online instead.",
        "ta": "🙏 மன்னிக்கவும், உரிமையாளர் இதை கடனில் ஒப்புக்கொள்ளவில்லை. UPI மூலம் செலுத்த \"UPI\" என எழுதவும்.",
        "mr": "🙏 माफ करा, दुकानदाराने ही ऑर्डर उधारीवर मंजूर केली नाही. UPI साठी \"UPI\" लिहा.",
    },
    "dispute_ack": {
        "hi": "📝 आपकी शिकायत दर्ज हो गई (#{id})। दुकानदार जाँच करके जवाब देंगे; तब तक यह एंट्री विवादित रहेगी।",
        "hinglish": "📝 Aapki complaint darj ho gayi (#{id}). Owner check karke batayenge; tab tak ye entry disputed rahegi.",
        "en": "📝 Your dispute is logged (#{id}). The owner will review it; the entry is on hold until then.",
        "ta": "📝 உங்கள் புகார் பதிவு செய்யப்பட்டது (#{id}). உரிமையாளர் சரிபார்ப்பார்.",
        "mr": "📝 तुमची तक्रार नोंदवली (#{id}). दुकानदार तपासून सांगतील.",
    },
    "human": {
        "hi": "🙋 दुकानदार को आपकी बात भेज दी है, वो जल्द संपर्क करेंगे।",
        "hinglish": "🙋 Owner ko aapka message bhej diya hai, woh jaldi contact karenge.",
        "en": "🙋 I've passed this to the shop owner; they'll get back to you shortly.",
        "ta": "🙋 உங்கள் செய்தியை உரிமையாளருக்கு அனுப்பினேன்.",
        "mr": "🙋 तुमचा संदेश दुकानदाराला पाठवला आहे.",
    },
    "consent_on": {
        "hi": "🔔 ठीक है! अब ज़रूरत का सामान ख़त्म होने से पहले याद दिलाऊँगा। बंद करने के लिए \"STOP\" लिखें।",
        "hinglish": "🔔 Theek hai! Ab saaman khatam hone se pehle yaad dila dunga. Band karne ke liye \"STOP\" likhiye.",
        "en": "🔔 Done! I'll remind you before your regular items run out. Reply \"STOP\" anytime.",
        "ta": "🔔 சரி! பொருட்கள் தீரும் முன் நினைவூட்டுகிறேன். நிறுத்த \"STOP\".",
        "mr": "🔔 ठीक आहे! सामान संपण्याआधी आठवण करून देईन. बंद करण्यासाठी \"STOP\".",
    },
    "consent_off": {
        "hi": "🔕 ठीक है, अब कोई रिमाइंडर नहीं भेजूँगा।", "hinglish": "🔕 Theek hai, ab koi reminder nahi bhejunga.",
        "en": "🔕 Okay, no more reminders.", "ta": "🔕 சரி, இனி நினைவூட்டல்கள் இல்லை.",
        "mr": "🔕 ठीक आहे, आता रिमाइंडर नाही.",
    },
    "reorder_nudge": {
        "hi": "🛒 नमस्ते {name} जी! आपका {items} शायद ख़त्म होने वाला होगा। वही ऑर्डर फिर भेज दूँ? \"हाँ\" लिखें। (रिमाइंडर बंद: STOP)",
        "hinglish": "🛒 Namaste {name} ji! Aapka {items} shayad khatam hone wala hoga. Wahi order phir bhej doon? \"haan\" likhiye. (Reminders band: STOP)",
        "en": "🛒 Hi {name}! You may be running low on {items}. Shall I repeat your usual order? Reply \"yes\". (STOP to opt out)",
        "ta": "🛒 வணக்கம் {name}! உங்கள் {items} தீரப்போகிறது போல. அதே ஆர்டரை அனுப்பவா? \"ஆம்\" என எழுதவும். (STOP)",
        "mr": "🛒 नमस्कार {name}! तुमचे {items} संपत आले असेल. तीच ऑर्डर पाठवू का? \"हो\" लिहा. (STOP)",
    },
    "pay_reminder": {
        "hi": "🔔 {name} जी, आपने जो {amount} का UPI लिंक माँगा था वो अभी बाकी है: {link} (एक बार का रिमाइंडर)",
        "hinglish": "🔔 {name} ji, aapne jo {amount} ka UPI link manga tha woh abhi pending hai: {link} (sirf ek reminder)",
        "en": "🔔 {name}, the {amount} UPI link you requested is still pending: {link} (one-time reminder)",
        "ta": "🔔 {name}, நீங்கள் கேட்ட {amount} UPI இணைப்பு நிலுவையில் உள்ளது: {link}",
        "mr": "🔔 {name}, तुम्ही मागितलेली {amount} ची UPI लिंक बाकी आहे: {link}",
    },
    "welcome_missed_call": {
        "hi": "🙏 {shop} में आपका स्वागत है! मिस्ड कॉल मिली। सामान का नाम लिखें या बोलकर भेजें, जैसे \"2 दूध, 1 ब्रेड\"। आज के ऑफ़र: {offers}",
        "hinglish": "🙏 {shop} mein swagat hai! Missed call mili. Saaman ka naam likhiye ya voice note bhejiye, jaise \"2 doodh, 1 bread\". Aaj ke offers: {offers}",
        "en": "🙏 Welcome to {shop}! Got your missed call. Type or send a voice note with what you need, e.g. \"2 milk, 1 bread\". Today's offers: {offers}",
        "ta": "🙏 {shop} க்கு வரவேற்கிறோம்! தேவையான பொருட்களை எழுதவும், எ.கா. \"2 பால், 1 ரொட்டி\". இன்றைய சலுகைகள்: {offers}",
        "mr": "🙏 {shop} मध्ये स्वागत! हवे ते सामान लिहा, उदा. \"2 दूध, 1 ब्रेड\". आजच्या ऑफर: {offers}",
    },
    "discover": {
        "hi": "✨ कुछ नया: {item}। आपके जैसे ग्राहक (जो {because} लेते हैं) अक्सर इसे भी लेते हैं।",
        "hinglish": "✨ Kuch naya: {item}. Aap jaise grahak (jo {because} lete hain) aksar yeh bhi lete hain.",
        "en": "✨ New for you: {item}. Customers with baskets like yours (with {because}) often buy it too.",
        "ta": "✨ புதியது: {item}. உங்களைப் போன்ற வாடிக்கையாளர்கள் ({because} வாங்குபவர்கள்) இதையும் வாங்குகிறார்கள்.",
        "mr": "✨ काहीतरी नवीन: {item}. तुमच्यासारखे ग्राहक ({because} घेणारे) हेही घेतात.",
    },
    "discover_plain": {
        "hi": "✨ कुछ नया: {item}।", "hinglish": "✨ Kuch naya try karein: {item}.", "en": "✨ New for you: {item}.",
        "ta": "✨ புதியது: {item}.", "mr": "✨ काहीतरी नवीन: {item}.",
    },
    "recommend": {
        "hi": "💡 आप अक्सर {items} भी लेते हैं, साथ में जोड़ दूँ?",
        "hinglish": "💡 Aap aksar {items} bhi lete hain, saath mein jod doon?",
        "en": "💡 You usually also pick up {items}. Add them too?",
        "ta": "💡 நீங்கள் வழக்கமாக {items} வாங்குவீர்கள், சேர்க்கவா?",
        "mr": "💡 तुम्ही नेहमी {items} पण घेता, जोडू का?",
    },
    "not_understood": {
        "hi": "🙏 मैं मदद कर सकता हूँ: \"बकाया\", \"खाता\", सामान ऑर्डर (जैसे \"2 दूध\"), \"UPI\", या \"दुकानदार से बात\"।",
        "hinglish": "🙏 Main help kar sakta hoon: \"balance\", \"khata\", order (jaise \"2 doodh\"), \"UPI\", ya \"owner se baat\".",
        "en": "🙏 I can help with: \"balance\", \"statement\", ordering (e.g. \"2 milk\"), \"UPI\", or \"talk to owner\".",
        "ta": "🙏 உதவ முடியும்: \"balance\", \"கணக்கு\", ஆர்டர் (எ.கா. \"2 பால்\"), \"UPI\".",
        "mr": "🙏 मी मदत करू शकतो: \"बाकी\", \"खाते\", ऑर्डर (उदा. \"2 दूध\"), \"UPI\".",
    },
    "nothing_pending": {
        "hi": "कोई पेंडिंग ऑर्डर नहीं है। सामान का नाम लिखें 🙂", "hinglish": "Koi pending order nahi hai. Saaman ka naam likhiye 🙂",
        "en": "There's no pending order. Tell me what you need 🙂", "ta": "நிலுவையில் ஆர்டர் இல்லை 🙂",
        "mr": "कोणतीही ऑर्डर बाकी नाही 🙂",
    },
    "cancelled": {
        "hi": "❌ ऑर्डर रद्द कर दिया।", "hinglish": "❌ Order cancel kar diya.", "en": "❌ Order cancelled.",
        "ta": "❌ ஆர்டர் ரத்து செய்யப்பட்டது.", "mr": "❌ ऑर्डर रद्द केली.",
    },
}

T.update({
    "repeat_header": {
        "hi": "🔁 आपका {date} वाला ऑर्डर ({n} आइटम, {total}) फिर से तैयार किया:",
        "hinglish": "🔁 Aapka {date} wala order ({n} items, {total}) dobara taiyaar kiya:",
        "en": "🔁 I rebuilt your {date} order ({n} items, {total}):",
        "ta": "🔁 உங்கள் {date} ஆர்டரை ({n} பொருட்கள், {total}) மீண்டும் தயார் செய்தேன்:",
        "mr": "🔁 तुमची {date} ची ऑर्डर ({n} वस्तू, {total}) पुन्हा तयार केली:",
    },
    "repeat_none": {
        "hi": "🙏 आपका पिछला ऑर्डर नहीं मिला। सामान का नाम लिखें, जैसे \"2 दूध, 1 आटा\"।",
        "hinglish": "🙏 Aapka pichla order nahi mila. Saaman ka naam likhiye, jaise \"2 doodh, 1 atta\".",
        "en": "🙏 I couldn't find a previous order. Tell me what you need, e.g. \"2 milk, 1 atta\".",
        "ta": "🙏 முந்தைய ஆர்டர் இல்லை. தேவையானதை எழுதவும்.", "mr": "🙏 मागची ऑर्डर सापडली नाही. सामान लिहा.",
    },
    "chg_removed": {"hi": "❌ {item} हटा दिया (आपने कहा)", "hinglish": "❌ {item} hata diya (aapne kaha tha)",
                    "en": "❌ Removed {item} (as you asked)", "ta": "❌ {item} நீக்கப்பட்டது", "mr": "❌ {item} काढले (तुम्ही सांगितले)"},
    "chg_substituted": {"hi": "🔄 {item} स्टॉक में नहीं, उसकी जगह {to}", "hinglish": "🔄 {item} stock mein nahi, uski jagah {to}",
                        "en": "🔄 {item} is out of stock, swapped for {to}", "ta": "🔄 {item} இல்லை, பதிலாக {to}",
                        "mr": "🔄 {item} स्टॉकमध्ये नाही, त्याऐवजी {to}"},
    "chg_unavailable": {"hi": "⚠️ {item} अभी उपलब्ध नहीं", "hinglish": "⚠️ {item} abhi available nahi",
                        "en": "⚠️ {item} isn't available right now", "ta": "⚠️ {item} இப்போது இல்லை", "mr": "⚠️ {item} सध्या उपलब्ध नाही"},
    "chg_partial": {"hi": "⚠️ {item}: सिर्फ़ {got} बचे हैं ({wanted} चाहिए थे)", "hinglish": "⚠️ {item}: sirf {got} bache hain ({wanted} chahiye the)",
                    "en": "⚠️ {item}: only {got} left (you had {wanted})", "ta": "⚠️ {item}: {got} மட்டுமே உள்ளது",
                    "mr": "⚠️ {item}: फक्त {got} शिल्लक"},
    "chg_cheaper": {"hi": "💸 बजट के लिए {item} → {to} ({saving} बचत)", "hinglish": "💸 Budget ke liye {item} → {to} ({saving} bachat)",
                    "en": "💸 For your budget: {item} → {to} (saves {saving})", "ta": "💸 பட்ஜெட்டுக்காக {item} → {to} ({saving} சேமிப்பு)",
                    "mr": "💸 बजेटसाठी {item} → {to} ({saving} बचत)"},
    "chg_reduced": {"hi": "➖ {item}: {a} की जगह {b}", "hinglish": "➖ {item}: {a} ki jagah {b}",
                    "en": "➖ {item}: {b} instead of {a}", "ta": "➖ {item}: {a} பதிலாக {b}", "mr": "➖ {item}: {a} ऐवजी {b}"},
    "chg_dropped": {"hi": "➖ {item} इस बार छोड़ा (बजट)", "hinglish": "➖ {item} is baar chhod diya (budget)",
                    "en": "➖ Left out {item} this time (budget)", "ta": "➖ {item} இம்முறை விடப்பட்டது (பட்ஜெட்)",
                    "mr": "➖ {item} या वेळी वगळले (बजेट)"},
    "budget_ok": {"hi": "✅ कुल {total}, आपके बजट {budget} के अंदर।", "hinglish": "✅ Total {total}, aapke budget {budget} ke andar.",
                  "en": "✅ Total {total}, within your {budget} budget.", "ta": "✅ மொத்தம் {total}, உங்கள் {budget} பட்ஜெட்டுக்குள்.",
                  "mr": "✅ एकूण {total}, तुमच्या {budget} बजेटमध्ये."},
    "budget_impossible": {"hi": "⚠️ बजट {budget} में यह संभव नहीं हुआ, सबसे कम {total} है।",
                          "hinglish": "⚠️ Budget {budget} mein possible nahi hua, sabse kam {total} hai.",
                          "en": "⚠️ I couldn't fit {budget}; the lowest I can do is {total}.",
                          "ta": "⚠️ {budget}க்குள் முடியவில்லை; குறைந்தது {total}.", "mr": "⚠️ {budget} मध्ये बसले नाही; किमान {total}."},
})

T.update({
    "waitlisted": {"hi": "🔔 {items} वापस आते ही आपको WhatsApp कर दूँगा।", "hinglish": "🔔 {items} wapas aate hi aapko WhatsApp kar dunga.",
                   "en": "🔔 I'll WhatsApp you as soon as {items} is back in stock.", "ta": "🔔 {items} வந்தவுடன் தெரிவிக்கிறேன்.",
                   "mr": "🔔 {items} परत आले की कळवतो."},
    "restocked": {"hi": "📦 {item} वापस आ गया! आपके लिए {qty} रख दूँ? खाते में लिखने के लिए \"उधार\", अभी देने के लिए \"UPI\" लिखें।",
                  "hinglish": "📦 {item} wapas aa gaya! Aapke liye {qty} rakh doon? Khate mein ke liye \"udhaar\", abhi dene ke liye \"UPI\" likhiye.",
                  "en": "📦 {item} is back! Shall I keep {qty} for you? Reply \"khata\" to put it on your account or \"UPI\" to pay now.",
                  "ta": "📦 {item} மீண்டும் வந்துவிட்டது! {qty} வைக்கவா? கணக்கில் எழுத \"கணக்கு\", இப்போது செலுத்த \"UPI\".",
                  "mr": "📦 {item} परत आले! {qty} ठेवू का? खात्यावर लिहिण्यासाठी \"उधार\", आता देण्यासाठी \"UPI\" लिहा."},
    "cart_reminder": {"hi": "🛒 {name} जी, आपका {total} का ऑर्डर अधूरा है। कन्फ़र्म करने के लिए \"उधार\" या \"UPI\" लिखें।",
                      "hinglish": "🛒 {name} ji, aapka {total} ka order adhoora hai. Confirm ke liye \"udhaar\" ya \"UPI\" likhiye.",
                      "en": "🛒 {name}, your {total} order is still waiting. Reply \"khata\" or \"UPI\" to confirm.",
                      "ta": "🛒 {name}, உங்கள் {total} ஆர்டர் நிலுவையில் உள்ளது. \"கணக்கு\" அல்லது \"UPI\".",
                      "mr": "🛒 {name}, तुमची {total} ची ऑर्डर अपूर्ण आहे. \"उधार\" किंवा \"UPI\" लिहा."},
    "feedback_ask": {"hi": "🙏 {name} जी, कल का सामान ठीक मिला? 1 से 5 में रेटिंग भेजें (5 = बहुत बढ़िया)।",
                     "hinglish": "🙏 {name} ji, kal ka saaman theek mila? 1 se 5 rating bhejiye (5 = bahut badhiya).",
                     "en": "🙏 {name}, did yesterday's order arrive okay? Rate us 1-5 (5 = great).",
                     "ta": "🙏 {name}, நேற்றைய பொருட்கள் சரியாக வந்ததா? 1-5 மதிப்பீடு அனுப்பவும்.",
                     "mr": "🙏 {name}, कालचे सामान नीट मिळाले का? 1-5 रेटिंग पाठवा."},
    "feedback_thanks": {"hi": "🙏 धन्यवाद!", "hinglish": "🙏 Shukriya!", "en": "🙏 Thank you!", "ta": "🙏 நன்றி!", "mr": "🙏 धन्यवाद!"},
    "feedback_issue": {"hi": "😔 माफ़ कीजिए। दुकानदार को बता दिया है, वो आपसे बात करेंगे।",
                       "hinglish": "😔 Maaf kijiye. Owner ko bata diya hai, woh aapse baat karenge.",
                       "en": "😔 Sorry about that. I've told the owner; they'll get in touch.",
                       "ta": "😔 மன்னிக்கவும். உரிமையாளரிடம் தெரிவித்தேன்.", "mr": "😔 माफ करा. दुकानदाराला कळवले आहे."},
    "owner_modified": {"hi": "✏️ दुकानदार ने आपका ऑर्डर बदला:\n{lines}\nकुल: {total}\nयह ठीक है? पक्का करने के लिए \"हाँ\", रद्द करने के लिए \"नहीं\" लिखें।",
                       "hinglish": "✏️ Owner ne aapka order thoda badla:\n{lines}\nTotal: {total}\nYe theek hai? Pakka karne ke liye \"haan\", cancel ke liye \"nahi\" likhiye.",
                       "en": "✏️ The owner adjusted your order:\n{lines}\nTotal: {total}\nIs this okay? Reply \"yes\" to confirm or \"no\" to cancel.",
                       "ta": "✏️ உரிமையாளர் உங்கள் ஆர்டரை மாற்றினார்:\n{lines}\nமொத்தம்: {total}\nசரியா? உறுதி செய்ய \"ஆம்\", ரத்து செய்ய \"இல்லை\".",
                       "mr": "✏️ दुकानदाराने ऑर्डर बदलली:\n{lines}\nएकूण: {total}\nठीक आहे? पक्के करण्यासाठी \"हो\", रद्द करण्यासाठी \"नाही\" लिहा."},
    "stock_changed": {"hi": "⚠️ माफ़ कीजिए, इसी बीच {items} का स्टॉक कम हो गया, ऑर्डर पूरा नहीं हुआ। कुछ नहीं काटा गया। बाकी सामान फिर से लिखें।",
                      "hinglish": "⚠️ Maaf kijiye, isi beech {items} ka stock kam ho gaya, order poora nahi hua. Kuch charge nahi hua. Baaki saaman phir se likhiye.",
                      "en": "⚠️ Sorry, {items} ran short in the meantime, so the order wasn't placed. Nothing was charged. Please send the rest again.",
                      "ta": "⚠️ மன்னிக்கவும், {items} கையிருப்பு குறைந்தது; ஆர்டர் செய்யப்படவில்லை. எதுவும் வசூலிக்கப்படவில்லை.",
                      "mr": "⚠️ माफ करा, {items} चा स्टॉक कमी पडला, ऑर्डर झाली नाही. काहीही आकारले नाही."},
    "which_item": {"hi": "किस सामान की मात्रा बदलूँ? {items}। जैसे \"दूध 3\" लिखें।",
                   "hinglish": "Kis item ki quantity badloon? {items}. Jaise \"doodh 3\" likhiye.",
                   "en": "Which item should I change? {items}. For example, reply \"milk 3\".",
                   "ta": "எந்த பொருளின் அளவை மாற்ற வேண்டும்? {items}.", "mr": "कोणत्या वस्तूचे प्रमाण बदलू? {items}."},
    "order_already_done": {"hi": "ℹ️ यह ऑर्डर पहले ही प्रोसेस हो चुका है।", "hinglish": "ℹ️ Ye order pehle hi process ho chuka hai.",
                           "en": "ℹ️ That order has already been processed.", "ta": "ℹ️ அந்த ஆர்டர் ஏற்கனவே செயல்படுத்தப்பட்டது.",
                           "mr": "ℹ️ ही ऑर्डर आधीच झाली आहे."},
    "which_payment": {"hi": "🙏 बिल {amount} का है। खाते में (उधार) लिखूँ या UPI से देंगे? \"उधार\" या \"UPI\" लिखें।",
                      "hinglish": "🙏 Bill {amount} ka hai. Khate mein (udhaar) likhun ya UPI se denge? \"udhaar\" ya \"UPI\" likhiye.",
                      "en": "🙏 The bill is {amount}. Shall I write it on your khata, or will you pay by UPI? Reply \"khata\" or \"UPI\".",
                      "ta": "🙏 பில் {amount}. கணக்கில் எழுதவா, UPI-யில் செலுத்துவீர்களா? \"கணக்கு\" அல்லது \"UPI\".",
                      "mr": "🙏 बिल {amount} आहे. खात्यावर लिहू की UPI ने देणार? \"उधार\" किंवा \"UPI\" लिहा."},
})


def t(key: str, lang: str, **kw) -> str:
    table = T[key]
    tpl = table.get(lang) or table["hinglish"]
    return tpl.format(**kw)


RUPEE_WORD = {"hi": "रुपये", "hinglish": "rupaye", "en": "rupees", "ta": "ரூபாய்", "mr": "रुपये"}
TTS_LOCALE = {"hi": "hi-IN", "hinglish": "hi-IN", "en": "en-IN", "ta": "ta-IN", "mr": "mr-IN"}


def speakable(text: str, lang: str = "hinglish") -> str:
    """Text for a TTS voice note: no emoji, links or transaction ids; ₹1,250 → "1250 rupaye"."""
    import unicodedata
    word = RUPEE_WORD.get(lang, "rupees")
    s = re.sub(r"🔊[^\n]*", "", text)                        # the "reply suno to hear this" hint
    s = re.sub(r"https?://\S+", "", s)
    s = re.sub(r"\(?\bTxn\s+\S+?\)?(?=[\s.।]|$)", "", s)
    s = re.sub(r"[−-]?₹\s?([\d,]+(?:\.\d+)?)", lambda m: m.group(1).replace(",", "") + " " + word, s)
    s = "".join(ch for ch in s if unicodedata.category(ch) not in ("So", "Sk", "Cs") and ch not in "\ufe0f\u200d")
    s = re.sub(r"[ \t]+", " ", s)
    s = re.sub(r"\s*\n\s*", ". ", s).strip(" .")
    s = re.sub(r"\s+([.,।:])", r"\1", s)
    return re.sub(r":\s*\.", ".", s).strip()
