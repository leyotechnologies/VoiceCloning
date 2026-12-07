"""Tamil/English text normalization, Tanglish transliteration, code-switch segmentation, and lexicon overrides."""

from __future__ import annotations

import re
from typing import Dict, List, Optional, Tuple

# ---------------------------------------------------------------------------
# English Number / Ordinal / Currency / Unit Helpers (T2.3)
# ---------------------------------------------------------------------------

_EN_ONES = [
    "zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
    "seventeen", "eighteen", "nineteen",
]
_EN_TENS = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]
_EN_MONTHS = {
    1: "January", 2: "February", 3: "March", 4: "April", 5: "May", 6: "June",
    7: "July", 8: "August", 9: "September", 10: "October", 11: "November", 12: "December",
}
_EN_ORDINALS = {
    "one": "first", "two": "second", "three": "third", "five": "fifth",
    "eight": "eighth", "nine": "ninth", "twelve": "twelfth",
}
_EN_UNITS = {
    "kg": "kilograms",
    "g": "grams",
    "km": "kilometers",
    "m": "meters",
    "cm": "centimeters",
    "mm": "millimeters",
    "hr": "hours",
    "hrs": "hours",
    "min": "minutes",
    "mins": "minutes",
    "sec": "seconds",
    "secs": "seconds",
    "mb": "megabytes",
    "gb": "gigabytes",
    "hz": "hertz",
    "khz": "kilohertz",
}
_EN_ABBREV = [
    (re.compile(r"\bDr\.", re.IGNORECASE), "Doctor"),
    (re.compile(r"\bMr\.", re.IGNORECASE), "Mister"),
    (re.compile(r"\bMrs\.", re.IGNORECASE), "Misses"),
    (re.compile(r"\bMs\.", re.IGNORECASE), "Ms"),
    (re.compile(r"\be\.g\.", re.IGNORECASE), "for example"),
    (re.compile(r"\bi\.e\.", re.IGNORECASE), "that is"),
    (re.compile(r"\betc\.", re.IGNORECASE), "etcetera"),
    (re.compile(r"\bvs\.?", re.IGNORECASE), "versus"),
]


def int_to_english(n: int) -> str:
    if n < 0:
        return "minus " + int_to_english(-n)
    if n < 20:
        return _EN_ONES[n]
    if n < 100:
        ten, rem = divmod(n, 10)
        return _EN_TENS[ten] if rem == 0 else f"{_EN_TENS[ten]} {_EN_ONES[rem]}"
    if n < 1000:
        hun, rem = divmod(n, 100)
        base = f"{_EN_ONES[hun]} hundred"
        return base if rem == 0 else f"{base} {int_to_english(rem)}"
    for scale, label in ((1_000_000_000, "billion"), (1_000_000, "million"), (1_000, "thousand")):
        if n >= scale:
            lead, rem = divmod(n, scale)
            base = f"{int_to_english(lead)} {label}"
            return base if rem == 0 else f"{base} {int_to_english(rem)}"
    return str(n)


def ordinal_to_english(n: int) -> str:
    words = int_to_english(n).split()
    last = words[-1]
    if last in _EN_ORDINALS:
        words[-1] = _EN_ORDINALS[last]
    elif last.endswith("y"):
        words[-1] = last[:-1] + "ieth"
    else:
        words[-1] = last + "th"
    return " ".join(words)


# ---------------------------------------------------------------------------
# Tamil Number / Currency / Unit Helpers (T2.3)
# ---------------------------------------------------------------------------

_TA_ONES = [
    "பூஜ்ஜியம்", "ஒன்று", "இரண்டு", "மூன்று", "நான்கு", "ஐந்து",
    "ஆறு", "ஏழு", "எட்டு", "ஒன்பது", "பத்து",
    "பதினொன்று", "பன்னிரண்டு", "பதிமூன்று", "பதினான்கு", "பதினைந்து",
    "பதினாறு", "பதினேழு", "பதினெட்டு", "பத்தொன்பது",
]
_TA_TENS = ["", "", "இருபது", "முப்பது", "நாற்பது", "ஐம்பது", "அறுபது", "எழுபது", "எண்பது", "தொண்ணூறு"]
_TA_TENS_JOIN = ["", "", "இருபத்தி", "முப்பத்தி", "நாற்பத்தி", "ஐம்பத்தி", "அறுபத்தி", "எழுபத்தி", "எண்பத்தி", "தொண்ணூற்றி"]
_TA_HUNDREDS = ["", "நூறு", "இருநூறு", "முன்னூறு", "நானூறு", "ஐந்நூறு", "அறுநூறு", "எழுநூறு", "எண்ணூறு", "தொள்ளாயிரம்"]
_TA_HUNDREDS_JOIN = ["", "நூற்றி", "இருநூற்றி", "முன்னூற்றி", "நானூற்றி", "ஐந்நூற்றி", "அறுநூற்றி", "எழுநூற்றி", "எண்ணூற்றி", "தொள்ளாயிரத்து"]
_TA_MONTHS = {
    1: "ஜனவரி", 2: "பிப்ரவரி", 3: "மார்ச்", 4: "ஏப்ரல்", 5: "மே", 6: "ஜூன்",
    7: "ஜூலை", 8: "ஆகஸ்ட்", 9: "செப்டம்பர்", 10: "அக்டோபர்", 11: "நவம்பர்", 12: "டிசம்பர்",
}
_TA_UNITS = {
    "kg": "கிலோ",
    "g": "கிராம்",
    "km": "கிலோமீட்டர்",
    "m": "மீட்டர்",
    "hr": "மணி",
    "hrs": "மணி",
    "min": "நிமிடம்",
    "mins": "நிமிடம்",
    "sec": "வினாடி",
    "secs": "வினாடி",
    "gb": "ஜிகாபைட்",
    "mb": "மெகாபைட்",
}


def int_to_tamil(n: int) -> str:
    if n < 0:
        return "மைனஸ் " + int_to_tamil(-n)
    if n < 20:
        return _TA_ONES[n]
    if n < 100:
        ten, rem = divmod(n, 10)
        return _TA_TENS[ten] if rem == 0 else f"{_TA_TENS_JOIN[ten]} {_TA_ONES[rem]}"
    if n < 1000:
        hun, rem = divmod(n, 100)
        return _TA_HUNDREDS[hun] if rem == 0 else f"{_TA_HUNDREDS_JOIN[hun]} {int_to_tamil(rem)}"
    if n < 100_000:
        thou, rem = divmod(n, 1000)
        if thou == 1:
            lead = "ஆயிரம்" if rem == 0 else "ஆயிரத்து"
        elif thou == 2:
            lead = "இரண்டாயிரம்" if rem == 0 else "இரண்டாயிரத்து"
        else:
            lead = f"{int_to_tamil(thou)} ஆயிரம்" if rem == 0 else f"{int_to_tamil(thou)} ஆயிரத்து"
        return lead if rem == 0 else f"{lead} {int_to_tamil(rem)}"
    if n < 10_000_000:
        lakh, rem = divmod(n, 100_000)
        lead = f"{int_to_tamil(lakh)} லட்சம்" if rem == 0 else f"{int_to_tamil(lakh)} லட்சத்து"
        return lead if rem == 0 else f"{lead} {int_to_tamil(rem)}"
    crore, rem = divmod(n, 10_000_000)
    lead = f"{int_to_tamil(crore)} கோடி" if rem == 0 else f"{int_to_tamil(crore)} கோடியே"
    return lead if rem == 0 else f"{lead} {int_to_tamil(rem)}"


# ---------------------------------------------------------------------------
# Pronunciation Lexicon Overrides (T2.6)
# ---------------------------------------------------------------------------

DEFAULT_LEXICON_EN: Dict[str, str] = {
    "VOXORA": "Voxora",
    "API": "A P I",
    "TTS": "T T S",
    "GPU": "G P U",
    "VRAM": "V RAM",
    "AI": "A I",
    "UI": "U I",
    "LEYO": "Leyo",
}

DEFAULT_LEXICON_TA: Dict[str, str] = {
    "VOXORA": "வொக்ஸோரா",
    "AI": "ஏ ஐ",
    "API": "ஏ பி ஐ",
    "GPU": "ஜி பி யூ",
    "TTS": "டி டி எஸ்",
    "LEYO": "லேயோ",
}


def apply_pronunciation_lexicon(
    text: str, language: str = "en", custom_lexicon: Optional[Dict[str, str]] = None
) -> str:
    """Replace domain terms or brand names using case-sensitive/token boundaries."""
    lex = dict(DEFAULT_LEXICON_TA if language == "ta" else DEFAULT_LEXICON_EN)
    if custom_lexicon:
        lex.update(custom_lexicon)
    out = text
    for term, spoken in sorted(lex.items(), key=lambda kv: len(kv[0]), reverse=True):
        out = re.sub(rf"\b{re.escape(term)}\b", spoken, out)
    return out


# ---------------------------------------------------------------------------
# Normalization Pipelines (T2.3)
# ---------------------------------------------------------------------------

def _normalize_date_en(m: re.Match) -> str:
    p1, p2, p3 = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if len(m.group(1)) == 4:  # YYYY-MM-DD
        year, month, day = p1, p2, p3
    else:  # DD/MM/YYYY or DD-MM-YYYY
        day, month, year = p1, p2, p3
    month_name = _EN_MONTHS.get(month, str(month))
    return f"{month_name} {ordinal_to_english(day)}, {int_to_english(year)}"


def _normalize_date_ta(m: re.Match) -> str:
    p1, p2, p3 = int(m.group(1)), int(m.group(2)), int(m.group(3))
    if len(m.group(1)) == 4:
        year, month, day = p1, p2, p3
    else:
        day, month, year = p1, p2, p3
    month_name = _TA_MONTHS.get(month, int_to_tamil(month))
    return f"{int_to_tamil(day)} {month_name} {int_to_tamil(year)}"


def normalize_english_text(text: str, lexicon: Optional[Dict[str, str]] = None) -> str:
    out = text.strip()
    for pat, rep in _EN_ABBREV:
        out = pat.sub(rep, out)
    # Dates YYYY-MM-DD or DD/MM/YYYY
    out = re.sub(r"\b(\d{4}|\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", _normalize_date_en, out)
    # Currency Rs. 500, INR 500, ₹500, $25
    out = re.sub(
        r"(?:₹|Rs\.?|INR)\s*(\d+(?:,\d{3})*(?:\.\d+)?)",
        lambda m: f"{int_to_english(int(float(m.group(1).replace(',', ''))))} rupees",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\$\s*(\d+(?:,\d{3})*(?:\.\d+)?)",
        lambda m: f"{int_to_english(int(float(m.group(1).replace(',', ''))))} dollars",
        out,
    )
    # Percentages
    out = re.sub(r"(\d+(?:\.\d+)?)\s*%", lambda m: f"{m.group(1)} percent", out)
    # Units (10 kg -> 10 kilograms)
    out = re.sub(
        r"\b(\d+)\s*(kg|km|cm|mm|hrs?|mins?|secs?|mb|gb|khz|hz|g|m)\b",
        lambda m: f"{int_to_english(int(m.group(1)))} {_EN_UNITS.get(m.group(2).lower(), m.group(2))}",
        out,
        flags=re.IGNORECASE,
    )
    # Ordinals 1st, 2nd, 3rd, 4th
    out = re.sub(r"\b(\d+)(?:st|nd|rd|th)\b", lambda m: ordinal_to_english(int(m.group(1))), out, flags=re.IGNORECASE)
    # Decimals (before integers)
    out = re.sub(
        r"\b(\d+)\.(\d+)\b",
        lambda m: f"{int_to_english(int(m.group(1)))} point " + " ".join(int_to_english(int(d)) for d in m.group(2)),
        out,
    )
    # Integers (with optional commas)
    out = re.sub(r"\b(\d{1,3}(?:,\d{3})+|\d+)\b", lambda m: int_to_english(int(m.group(1).replace(",", ""))), out)
    out = apply_pronunciation_lexicon(out, language="en", custom_lexicon=lexicon)
    return re.sub(r"\s+", " ", out).strip()


def normalize_tamil_text(text: str, lexicon: Optional[Dict[str, str]] = None) -> str:
    out = text.strip()
    out = re.sub(r"\b(\d{4}|\d{1,2})[/-](\d{1,2})[/-](\d{2,4})\b", _normalize_date_ta, out)
    out = re.sub(
        r"(?:₹|Rs\.?|INR)\s*(\d+(?:,\d{3})*(?:\.\d+)?)",
        lambda m: f"{int_to_tamil(int(float(m.group(1).replace(',', ''))))} ரூபாய்",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\$\s*(\d+(?:,\d{3})*)",
        lambda m: f"{int_to_tamil(int(m.group(1).replace(',', '')))} டாலர்",
        out,
    )
    out = re.sub(r"(\d+)\s*%", lambda m: f"{int_to_tamil(int(m.group(1)))} சதவீதம்", out)
    out = re.sub(
        r"\b(\d+)\s*(kg|km|hrs?|mins?|secs?|mb|gb|g|m)\b",
        lambda m: f"{int_to_tamil(int(m.group(1)))} {_TA_UNITS.get(m.group(2).lower(), m.group(2))}",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(
        r"\b(\d+)\.(\d+)\b",
        lambda m: f"{int_to_tamil(int(m.group(1)))} புள்ளி " + " ".join(int_to_tamil(int(d)) for d in m.group(2)),
        out,
    )
    out = re.sub(r"\b(\d{1,3}(?:,\d{3})+|\d+)\b", lambda m: int_to_tamil(int(m.group(1).replace(",", ""))), out)
    out = apply_pronunciation_lexicon(out, language="ta", custom_lexicon=lexicon)
    return re.sub(r"\s+", " ", out).strip()


# ---------------------------------------------------------------------------
# Tanglish -> Tamil Transliteration (T2.4) & Code-Switch Segmentation (T2.5)
# ---------------------------------------------------------------------------

TANGLISH_WORD_LEXICON: Dict[str, str] = {
    "vanakkam": "வணக்கம்",
    "vanakam": "வணக்கம்",
    "eppadi": "எப்படி",
    "epdi": "எப்படி",
    "irukka": "இருக்க",
    "irukkinga": "இருக்கீங்க",
    "irukinga": "இருக்கீங்க",
    "irukken": "இருக்கேன்",
    "iruken": "இருக்கேன்",
    "iruku": "இருக்கு",
    "irukku": "இருக்கு",
    "nandri": "நன்றி",
    "nanri": "நன்றி",
    "nanba": "நண்பா",
    "nanbargale": "நண்பர்களே",
    "anna": "அண்ணா",
    "akka": "அக்கா",
    "thambi": "தம்பி",
    "amma": "அம்மா",
    "appa": "அப்பா",
    "enna": "என்ன",
    "ethu": "எது",
    "enga": "எங்க",
    "eppothu": "எப்போது",
    "ippo": "இப்போ",
    "innaiku": "இன்னைக்கு",
    "innaikku": "இன்னைக்கு",
    "nalaiku": "நாளைக்கு",
    "naalaiku": "நாளைக்கு",
    "nethu": "நேத்து",
    "romba": "ரொம்ப",
    "nalla": "நல்ல",
    "nallathu": "நல்லது",
    "super": "சூப்பர்",
    "sari": "சரி",
    "seri": "சரி",
    "illa": "இல்ல",
    "illai": "இல்லை",
    "aama": "ஆமா",
    "aamaam": "ஆமாம்",
    "vaanga": "வாங்க",
    "vanga": "வாங்க",
    "ponga": "போங்க",
    "sollunga": "சொல்லுங்க",
    "kelunga": "கேளுங்க",
    "parunga": "பாருங்க",
    "paarunga": "பாருங்க",
    "saptingala": "சாப்டீங்களா",
    "saaptingala": "சாப்டீங்களா",
    "sapten": "சாப்டேன்",
    "kudunga": "குடுங்க",
    "kodunga": "கொடுங்க",
    "pannunga": "பண்ணுங்க",
    "panren": "பண்றேன்",
    "pannuren": "பண்ணுறேன்",
    "pannen": "பண்ணேன்",
    "poga": "போக",
    "pogalam": "போகலாம்",
    "varalam": "வரலாம்",
    "varen": "வரேன்",
    "varuva": "வருவா",
    "theriyum": "தெரியும்",
    "theriyala": "தெரியல",
    "puriyuthu": "புரியுது",
    "puriyala": "புரியல",
    "pudikkum": "பிடிக்கும்",
    "pidikkum": "பிடிக்கும்",
    "tamil": "தமிழ்",
    "thamizh": "தமிழ்",
    "tamizh": "தமிழ்",
    "pechu": "பேச்சு",
    "pesalam": "பேசலாம்",
    "pesunga": "பேசுங்க",
    "kural": "குரல்",
    "naan": "நான்",
    "nee": "நீ",
    "neenga": "நீங்க",
    "avanga": "அவங்க",
    "ivanga": "இவங்க",
    "naanga": "நாங்க",
    "namma": "நம்ம",
    "ungalukku": "உங்களுக்கு",
    "enakku": "எனக்கு",
    "enaku": "எனக்கு",
    "unakku": "உனக்கு",
    "avangalukku": "அவங்களுக்கு",
    "veedu": "வீடு",
    "veetla": "வீட்ல",
    "ooru": "ஊரு",
    "oorukku": "ஊருக்கு",
    "kaalai": "காலை",
    "maalai": "மாலை",
    "iravu": "இரவு",
    "mazhai": "மழை",
    "veyil": "வெயில்",
    "thanni": "தண்ணி",
    "saapadu": "சாப்பாடு",
    "velai": "வேலை",
    "padippu": "படிப்பு",
    "sandhosham": "சந்தோஷம்",
    "santhosham": "சந்தோஷம்",
    "kavala": "கவலை",
    "kavalai": "கவலை",
    "mudiyum": "முடியும்",
    "mudiyathu": "முடியாது",
    "venum": "வேணும்",
    "vendaam": "வேண்டாம்",
    "konjam": "கொஞ்சம்",
    "adhigam": "அதிகம்",
    "miga": "மிக",
    "periya": "பெரிய",
    "chinna": "சின்ன",
    "puthu": "புது",
    "pazhaya": "பழைய",
    "indha": "இந்த",
    "andha": "அந்த",
    "inga": "இங்க",
    "anga": "அங்க",
    "la": "ல",
    "da": "டா",
    "di": "டி",
    "pa": "ப்பா",
    "ma": "ம்மா",
}

ENGLISH_KEEP_WORDS = {
    "a", "an", "and", "api", "app", "are", "at", "audio", "be", "but", "by", "call",
    "cloud", "code", "computer", "data", "demo", "doctor", "email", "english", "file",
    "for", "from", "good", "google", "gpu", "hello", "help", "hi", "home", "in",
    "internet", "is", "it", "laptop", "meeting", "mic", "mobile", "model", "morning",
    "my", "name", "new", "no", "office", "ok", "okay", "on", "online", "or", "phone",
    "please", "project", "report", "room", "server", "sorry", "system", "team",
    "test", "thanks", "thank", "the", "this", "time", "today", "tomorrow", "to",
    "update", "user", "video", "voice", "voxora", "we", "web", "whatsapp", "with",
    "work", "yes", "you", "your",
}

_TA_INDEP_VOWELS = [
    ("au", "ஔ"), ("ou", "ஔ"), ("ai", "ஐ"), ("aa", "ஆ"), ("ii", "ஈ"), ("ee", "ஈ"),
    ("uu", "ஊ"), ("oo", "ஊ"), ("ae", "ஏ"), ("oa", "ஓ"),
    ("a", "அ"), ("i", "இ"), ("u", "உ"), ("e", "எ"), ("o", "ஒ"),
]
_TA_VOWEL_SIGNS = [
    ("au", "ௌ"), ("ou", "ௌ"), ("ai", "ை"), ("aa", "ா"), ("ii", "ீ"), ("ee", "ீ"),
    ("uu", "ூ"), ("oo", "ூ"), ("ae", "ே"), ("oa", "ோ"),
    ("a", ""), ("i", "ி"), ("u", "ு"), ("e", "ெ"), ("o", "ொ"),
]
_TA_CONSONANTS = [
    ("ng", "ங"), ("nj", "ஞ"), ("th", "த"), ("dh", "த"), ("ch", "ச"),
    ("sh", "ஷ"), ("zh", "ழ"), ("k", "க"), ("g", "க"), ("c", "ச"),
    ("j", "ஜ"), ("t", "ட"), ("d", "ட"), ("n", "ந"), ("p", "ப"),
    ("b", "ப"), ("m", "ம"), ("y", "ய"), ("r", "ர"), ("l", "ல"),
    ("v", "வ"), ("w", "வ"), ("s", "ச"), ("h", "ஹ"), ("L", "ள"),
    ("R", "ற"), ("N", "ண"),
]


def _transliterate_token_phonetic(word: str) -> str:
    low = word.lower()
    if low in TANGLISH_WORD_LEXICON:
        return TANGLISH_WORD_LEXICON[low]

    out: List[str] = []
    i = 0
    n = len(word)
    while i < n:
        matched_cons = None
        for c_pat, c_tamil in _TA_CONSONANTS:
            if word[i:].startswith(c_pat) or (c_pat.islower() and word[i:].lower().startswith(c_pat)):
                matched_cons = (c_pat, c_tamil)
                break
        if matched_cons:
            c_pat, c_tamil = matched_cons
            i += len(c_pat)
            # Doubled consonant rule (e.g., kk, pp, tt, mm) -> consonant + pulli + next
            matched_v = None
            for v_pat, v_sign in _TA_VOWEL_SIGNS:
                if word[i:].lower().startswith(v_pat):
                    matched_v = (v_pat, v_sign)
                    break
            if matched_v:
                v_pat, v_sign = matched_v
                out.append(c_tamil + v_sign)
                i += len(v_pat)
            else:
                out.append(c_tamil + "்")
            continue

        matched_iv = None
        for v_pat, v_char in _TA_INDEP_VOWELS:
            if word[i:].lower().startswith(v_pat):
                matched_iv = (v_pat, v_char)
                break
        if matched_iv:
            out.append(matched_iv[1])
            i += len(matched_iv[0])
            continue

        out.append(word[i])
        i += 1
    return "".join(out)


def _is_tanglish_token(token: str) -> bool:
    low = token.lower()
    if low in TANGLISH_WORD_LEXICON:
        return True
    if low in ENGLISH_KEEP_WORDS:
        return False
    # Heuristic Tamil phonetic suffixes / stems
    return any(
        low.endswith(suf)
        for suf in ("nga", "la", "kku", "uku", "tta", "ten", "ren", "nen", "aama", "poga", "panna", "vaanga")
    )


def transliterate_tanglish_to_tamil(
    text: str, keep_english_loanwords: bool = True
) -> str:
    """Convert Tanglish words to Tamil script while preserving English loanwords when requested."""
    parts = re.findall(r"[A-Za-z]+|[^A-Za-z]+", text)
    rendered: List[str] = []
    for part in parts:
        if not part.isalpha():
            rendered.append(part)
            continue
        low = part.lower()
        if low in TANGLISH_WORD_LEXICON:
            rendered.append(TANGLISH_WORD_LEXICON[low])
        elif keep_english_loanwords and low in ENGLISH_KEEP_WORDS:
            rendered.append(part)
        else:
            rendered.append(_transliterate_token_phonetic(part))
    return "".join(rendered)


def segment_code_switch(text: str) -> List[Dict[str, str]]:
    """Segment mixed Tamil/Tanglish/English text into contiguous language-tagged spans."""
    tokens = re.findall(r"[\u0B80-\u0BFF]+|[A-Za-z0-9']+|\s+|[^\w\s]", text)
    segments: List[Dict[str, str]] = []
    for tok in tokens:
        if re.search(r"[\u0B80-\u0BFF]", tok):
            lang = "ta"
        elif tok.isalpha():
            lang = "tanglish" if _is_tanglish_token(tok) else "en"
        elif segments:
            lang = segments[-1]["lang"]
        else:
            lang = "en"

        if segments and segments[-1]["lang"] == lang:
            segments[-1]["text"] += tok
        else:
            segments.append({"text": tok, "lang": lang})
    return segments


def normalize_text_for_speech(
    text: str,
    language: str = "en",
    custom_lexicon: Optional[Dict[str, str]] = None,
) -> str:
    lang = (language or "en").strip().lower()
    if lang in ("ta", "tamil"):
        return normalize_tamil_text(text, lexicon=custom_lexicon)
    if lang in ("ta-en", "tanglish"):
        segs = segment_code_switch(text)
        out_parts: List[str] = []
        for seg in segs:
            if seg["lang"] == "tanglish":
                out_parts.append(transliterate_tanglish_to_tamil(seg["text"], keep_english_loanwords=True))
            elif seg["lang"] == "ta":
                out_parts.append(normalize_tamil_text(seg["text"], lexicon=custom_lexicon))
            else:
                out_parts.append(normalize_english_text(seg["text"], lexicon=custom_lexicon))
        return re.sub(r"\s+", " ", " ".join(p.strip() for p in out_parts if p.strip())).strip()
    return normalize_english_text(text, lexicon=custom_lexicon)


def preprocess_for_synthesis(
    text: str,
    language: str = "en",
    *,
    normalize: bool = True,
    custom_lexicon: Optional[Dict[str, str]] = None,
) -> Tuple[str, List[Dict[str, str]]]:
    """Run full language front-end and return normalized text + code-switch segments."""
    segments = segment_code_switch(text)
    if not normalize:
        return text, segments
    processed = normalize_text_for_speech(text, language=language, custom_lexicon=custom_lexicon)
    return processed, segments
