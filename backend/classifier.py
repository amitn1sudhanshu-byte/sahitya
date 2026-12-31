"""
Hindi & Bilingual Literary Classifier, Mojibake Fixer, Splitter & Auto-Tagger.

Automatically converts raw bulk records (Facebook exports, PDFs, DOCX, OCR text)
into clean individual posts, detects whether each work is पद्य (Poetry),
गद्य (Prose), or फ़िल्टर किया गया (Noise/Short status), classifies it into
literary sub-categories, extracts titles, and assigns topic tags.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from typing import List, Optional, Tuple


# ---------------------------------------------------------------------------
# 1. Facebook UTF-8-as-Latin1 Mojibake Fixer
# ---------------------------------------------------------------------------

def fix_facebook_mojibake(text: str) -> str:
    """
    Meta's Facebook JSON exports famously encode UTF-8 strings as Latin-1
    codepoints (e.g., '\\u00e0\\u00a4\\u00ae...' instead of Hindi 'मैं').
    Safely recover genuine UTF-8 Devanagari/Unicode characters.
    """
    if not text:
        return ""

    # Quick heuristic: look for classic UTF-8 lead bytes interpreted as Latin-1
    # Devanagari UTF-8 always starts with byte 0xE0 (à) followed by 0xA4 (¤) or 0xA5 (¥)
    # Smart quotes/emojis start with 0xE2 (â) or 0xF0 (ð)
    suspicious = (
        "\u00e0\u00a4" in text
        or "\u00e0\u00a5" in text
        or "\u00e2\u0080" in text
        or "\u00f0\u009f" in text
        or "\u00c3" in text
        or "\u00c2" in text
    )
    if not suspicious:
        return text

    try:
        fixed = text.encode("latin-1").decode("utf-8")
        # Ensure we actually improved readability (more Devanagari/non-mojibake chars)
        if _devanagari_count(fixed) >= _devanagari_count(text):
            return fixed
    except (UnicodeEncodeError, UnicodeDecodeError):
        # Fallback: repair contiguous mojibake character runs (handles mixed text
        # where valid Devanagari punctuation like '।' touches a mojibake word).
        def _fix_run(match: re.Match) -> str:
            run = match.group(0)
            try:
                return run.encode("latin-1").decode("utf-8")
            except (UnicodeEncodeError, UnicodeDecodeError):
                return run

        joined = re.sub(r"[\u0080-\u00ff\x80-\x9f]+", _fix_run, text)
        if _devanagari_count(joined) > _devanagari_count(text):
            return joined

    return text


def _devanagari_count(text: str) -> int:
    return sum(1 for ch in text if "\u0900" <= ch <= "\u097f")


def normalize_whitespace(text: str) -> str:
    if not text:
        return ""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # Remove invisible zero-width joiners spam while preserving legitimate Hindi ZWJ/ZWNJ
    text = text.replace("\ufeff", "").replace("\xa0", " ")
    # Trim trailing whitespace on each line
    lines = [re.sub(r"[ \t]+$", "", ln) for ln in text.split("\n")]
    # Collapse 3+ blank lines to 2
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()
    return out


def compute_content_hash(text: str) -> str:
    normalized = re.sub(r"[\s\W_]+", "", text.lower())
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()[:24]


# ---------------------------------------------------------------------------
# 2. Literary Categories & Taxonomies
# ---------------------------------------------------------------------------

GENRE_PADYA = "पद्य"
GENRE_GADYA = "गद्य"
GENRE_SKIPPED = "फ़िल्टर"

PADYA_CATEGORIES = [
    "कविता",
    "ग़ज़ल / शेर",
    "दोहा / छंद",
    "गीत / नवगीत",
    "मुक्तक / शायरी",
    "हाइकु",
]

GADYA_CATEGORIES = [
    "कहानी / लघुकथा",
    "निबंध / लेख",
    "संस्मरण / आत्मकथा",
    "यात्रा वृत्तांत",
    "डायरी / विचार",
    "समीक्षा / टिप्पणी",
    "पत्र / संवाद",
    "व्यंग्य",
]

SKIPPED_CATEGORIES = [
    "फ़ेसबुक अपडेट",
    "छोटा संदेश / अभिवादन",
    "केवल लिंक",
    "अति संक्षिप्त / अन्य",
]

TOPIC_KEYWORDS: dict[str, list[str]] = {
    "प्रेम": [
        "प्रेम", "प्यार", "इश्क़", "इश्क", "मोहब्बत", "चाहत", "हृदय", "दिल", "प्रिय",
        "साजन", "महबूब", "मिलन", "धड़कन", "नयन", "आलिंगन", "प्रणय", "अनुराग",
        "love", "heart", "beloved", "affection", "romance",
    ],
    "विरह": [
        "विरह", "जुदाई", "इंतज़ार", "इंतजार", "अकेलापन", "तन्हाई", "तन्हा", "आँसू", "आंसू",
        "बिछड़", "खालीपन", "ख़ामोशी", "खामोशी", "हिज्र", "रुसवा", "ग़म", "गम", "याद",
        "separation", "longing", "tears", "alone", "miss",
    ],
    "प्रकृति": [
        "प्रकृति", "बारिश", "वर्षा", "नदी", "पहाड़", "पर्वत", "फूल", "चाँद", "चांद", "सूरज",
        "आसमान", "बादल", "हवा", "वसंत", "सावन", "पतझड़", "जंगल", "वृक्ष", "पेड़", "पक्षी",
        "कोयल", "समुद्र", "सुबह", "शाम", "भोर", "धूप", "छाँव", "मिट्टी", "ओस", "तारे",
        "nature", "rain", "moon", "river", "mountain", "sky", "flower", "season",
    ],
    "जीवन-दर्शन": [
        "जीवन", "ज़िंदगी", "जिंदगी", "मृत्यु", "सत्य", "दर्शन", "अस्तित्व", "उद्देश्य", "संघर्ष",
        "राह", "मंज़िल", "मंजिल", "सफ़र", "सफर", "यात्रा", "आत्मा", "चेतना", "बोध", "अनुभव",
        "life", "truth", "philosophy", "existence", "journey", "destiny", "meaning",
    ],
    "समाज": [
        "समाज", "जनता", "गरीब", "मज़दूर", "मजदूर", "किसान", "स्त्री", "नारी", "बच्चे", "शिक्षा",
        "व्यवस्था", "न्याय", "समानता", "भीड़", "शहर", "गाँव", "गांव", "इंसान", "इंसानियत",
        "मनुष्य", "मनुष्यता", "परंपरा", "संस्कृति", "society", "people", "justice", "culture",
    ],
    "राष्ट्रभक्ति": [
        "देश", "भारत", "हिंदुस्तान", "राष्ट्र", "मातृभूमि", "तिरंगा", "सैनिक", "शहीद", "आज़ादी",
        "आजादी", "स्वाधीनता", "स्वतंत्रता", "क्रांति", "वतन", "सरहद", "मिट्टी", "nation",
        "country", "india", "freedom", "patriot",
    ],
    "अध्यात्म": [
        "ईश्वर", "भगवान", "प्रभु", "खुदा", "ख़ुदा", "राम", "कृष्ण", "शिव", "बुद्ध", "कबीर",
        "ध्यान", "योग", "भक्ति", "प्रार्थना", "मोक्ष", "मंदिर", "मस्जिद", "साधना", "श्रद्धा",
        "तप", "शांति", "spirit", "god", "prayer", "meditation", "soul", "divine",
    ],
    "स्मृति": [
        "स्मृति", "यादें", "बचपन", "अतीत", "बीते", "कल", "पुरानी", "तस्वीर", "आँगन", "आंगन",
        "दादी", "नानी", "माँ", "पिता", "स्कूल", "गली", "मोहल्ला", "इतिहास", "memory",
        "childhood", "past", "nostalgia",
    ],
    "परिवार": [
        "माँ", "मां", "पिता", "बाबा", "बेटा", "बेटी", "भाई", "बहन", "घर", "परिवार", "आँगन",
        "रसोई", "ममता", "संस्कार", "बुज़ुर्ग", "दोस्त", "मित्र", "दोस्ती", "family", "mother",
        "father", "home", "friend",
    ],
    "समय": [
        "समय", "वक़्त", "वक्त", "घड़ी", "पल", "क्षण", "युग", "सदी", "साल", "दशक", "भविष्य",
        "वर्तमान", "उम्र", "इंतज़ार", "time", "moment", "age", "year", "decade",
    ],
    "आशा-प्रेरणा": [
        "उम्मीद", "आशा", "हौसला", "सपना", "सपने", "किरण", "उजाला", "रोशनी", "साहस", "हिम्मत",
        "जीत", "उड़ान", "संघर्ष", "सवेरा", "hope", "dream", "courage", "light", "inspire",
    ],
    "राजनीति": [
        "राजनीति", "नेता", "सत्ता", "सरकार", "चुनाव", "लोकतंत्र", "संविधान", "क़ानून", "कानून",
        "विरोध", "संसद", "अख़बार", "मीडिया", "politics", "democracy", "government", "election",
    ],
    "हास्य-व्यंग्य": [
        "व्यंग्य", "हँसी", "हंसी", "मुस्कान", "तमाशा", "नाटकीय", "मज़ाक", "मजाक", "दफ़्तर",
        "दफ्तर", "बॉस", "रिश्वत", "कुर्सी", "satire", "humor", "irony", "comedy",
    ],
    "साहित्य-कला": [
        "साहित्य", "कविता", "कवि", "लेखक", "किताब", "पुस्तक", "कलम", "क़लम", "कागज़", "कागज",
        "स्याही", "शब्द", "अक्षर", "छंद", "ग़ज़ल", "संगीत", "गीत", "कला", "literature",
        "poetry", "book", "writer", "pen", "music",
    ],
    "यात्रा": [
        "यात्रा", "सफ़र", "सफर", "ट्रेन", "स्टेशन", "सड़क", "रास्ता", "घाटी", "शिखर", "द्वीप",
        "बनारस", "काशी", "हिमालय", "लद्दाख", "गोवा", "जयपुर", "दिल्ली", "मुंबई", "travel",
        "train", "road", "trip", "city",
    ],
}

# Structural marker keywords
PADYA_MARKERS = {
    "कविता": ["कविता", "काव्य", "poem", "poetry", "verse", "नज़्म", "नज्म"],
    "ग़ज़ल / शेर": [
        "ग़ज़ल", "गजल", "ग़ज़लें", "शेर", "मतला", "मक्ता", "रदीफ़", "क़ाफ़िया", "शायरी",
        "ghazal", "sher", "couplet",
    ],
    "दोहा / छंद": [
        "दोहा", "दोहे", "चौपाई", "सोरठा", "सवैया", "कुंडलिया", "छंद", "छन्द", "कवित्त",
        "बरवै", "रोला", "हरिगीतिका", "श्लोक", "doha", "chhand",
    ],
    "गीत / नवगीत": [
        "गीत", "नवगीत", "गान", "भजन", "तराना", "लोकगीत", "मुखड़ा", "अंतरा", "song",
        "geet", "lyric",
    ],
    "मुक्तक / शायरी": ["मुक्तक", "रुबाई", "क़ता", "कता", "त्रिवेणी", "शायरी", "shayari", "muktak"],
    "हाइकु": ["हाइकु", "haiku", "तांका", "सेदोका"],
}

GADYA_MARKERS = {
    "कहानी / लघुकथा": [
        "कहानी", "लघुकथा", "कथा", "उपन्यास", "किस्सा", "क़िस्सा", "पात्र", "कहा,", "बोला,",
        "बोली,", "पूछा,", "उत्तर दिया", "story", "fiction", "short story", "microfiction",
    ],
    "निबंध / लेख": [
        "निबंध", "लेख", "आलेख", "शोध", "विश्लेषण", "दृष्टिकोण", "विमर्श", "निष्कर्षतः",
        "अतः", "प्रस्तुत लेख", "essay", "article", "editorial",
    ],
    "संस्मरण / आत्मकथा": [
        "संस्मरण", "आत्मकथा", "मुझे याद है", "उन दिनों", "बचपन में", "आज भी याद",
        "बरसों पहले", "मेरी स्मृति", "memoir", "remember", "those days",
    ],
    "यात्रा वृत्तांत": [
        "यात्रा वृत्तांत", "यात्रा-वृत्तांत", "यात्रा संस्मरण", "सफ़रनामा", "रेलगाड़ी",
        "स्टेशन", "हम पहुँचे", "हमारा पड़ाव", "ट्रेन", "सड़क मार्ग", "travelogue",
    ],
    "डायरी / विचार": [
        "डायरी", "दैनिकी", "विचार", "चिंतन", "मनन", "आज सुबह", "आज रात", "सोच रहा था",
        "सोच रही थी", "सुविचार", "diary", "journal", "thought", "reflection",
    ],
    "समीक्षा / टिप्पणी": [
        "समीक्षा", "पुस्तक समीक्षा", "फ़िल्म समीक्षा", "फिल्म समीक्षा", "आलोचना", "टिप्पणी",
        "पठनीय", "कृति", "उपन्यासकार", "निर्देशक", "review", "commentary", "critique",
    ],
    "पत्र / संवाद": [
        "प्रिय ", "आदरणीय ", "सादर प्रणाम", "सप्रेम नमस्ते", "तुम्हारा", "तुम्हारी", "आपका ",
        "भवदीय", "संवाद", "पत्र", "dear ", "yours sincerely", "regards,",
    ],
    "व्यंग्य": [
        "व्यंग्य", "कटाक्ष", "प्रहसन", "विडंबना", "नेताजी", "साहब बोले", "मुफ़्त", "लोकतंत्र की",
        "satire", "irony",
    ],
}

# Connectives very common in prose (गद्य) and rarer in classical/modern poetry
PROSE_CONNECTIVES = [
    "क्योंकि", "इसलिए", "हालांकि", "हालाँकि", "किंतु", "किन्तु", "परंतु", "परन्तु",
    "तथापि", "अर्थात", "अर्थात्", "उदाहरण", "विशेषकर", "फलस्वरूप", "इसके अलावा",
    "इसके बावजूद", "दूसरी ओर", "साथ ही", "उल्लेखनीय", "स्वाभाविक", "साधारणतः",
    "वास्तव में", "सही मायने", "कहा जाता है", "देखा जाए तो", "because", "however",
    "therefore", "although", "moreover", "furthermore", "actually", "meanwhile",
]

# Facebook system update / noise patterns
FB_NOISE_PATTERNS = [
    r"updated (his|her|their) (profile picture|cover photo|status|bio)",
    r"shared a (link|memory|video|photo|post|reel|story|page|group)\.?$",
    r"shared .+'s (post|photo|video|reel|memory|note)",
    r"changed (his|her|their) profile picture",
    r"is (feeling|listening to|watching|reading|eating|drinking|celebrating|traveling)",
    r"was with .+ at .+",
    r"added \d+ new photos?",
    r"checked in at",
    r"tagged .+ in a photo",
    r"created an event",
    r"went live",
    r"ने अपनी प्रोफ़ाइल फ़ोटो अपडेट की",
    r"ने अपनी कवर फ़ोटो अपडेट की",
    r"ने एक लिंक साझा किया",
    r"ने .+ की पोस्ट साझा की",
    r"ने .+ का वीडियो साझा किया",
    r"के साथ हैं",
]

URL_REGEX = re.compile(
    r"(?:https?://\S+|www\.\S+|(?:youtu\.be|youtube\.com|fb\.watch|facebook\.com|m\.facebook\.com|instagram\.com|instagr\.am|twitter\.com|x\.com|t\.co|bit\.ly|tinyurl\.com|lnkd\.in|whatsapp\.com|wa\.me)/\S+)",
    re.IGNORECASE,
)

SHORT_LINK_CALLOUTS = [
    r"\b(must watch|must read|watch this|read this|click here|full video|link in bio|breaking news|via youtube|via facebook)\b",
    r"(ज़रूर देखें|जरूर देखें|ज़रूर पढ़ें|जरूर पढ़ें|पूरा वीडियो|लिंक यहाँ|देखिये|देखें ये|शेयर करें)",
]

RESHARE_MARKERS = [
    r"^(forwarded as received|copy[- ]?paste|whatsapp forward|fb forward)",
    r"^(साभार\s*[:\-–]|स्रोत\s*[:\-–]|via\s+@|credit\s*[:\-–]|copied\s+from)",
]

GREETING_PATTERNS = [
    r"(happy\s+)?(birthday|new year|diwali|holi|eid|christmas|anniversary|good\s+(morning|night|afternoon|evening))\b",
    r"(शुभ\s+)?(प्रभात|रात्रि|दीपावली|दिवाली|होली|नव वर्ष|जन्मदिन|संध्या|शुभकामनाएं|शुभकामनाएँ|बधाई)",
    r"^(धन्यवाद|शुक्रिया|थैंक यू|thank you|thanks|welcome|congrats|congratulations|amen|om|ॐ|जय श्री राम|हर हर महादेव|राधे राधे)\b",
    r"^(rip|rest in peace|ओम शांति|ॐ शांति|विनम्र श्रद्धांजलि|भावपूर्ण श्रद्धांजलि)\b",
]


@dataclass
class ClassifiedPost:
    title: str
    content: str
    genre: str
    category: str
    tags: List[str] = field(default_factory=list)
    confidence: float = 0.75
    reason: str = ""
    word_count: int = 0
    line_count: int = 0
    is_filtered: bool = False
    published_at: Optional[str] = None
    source_type: str = "paste"
    source_name: str = ""
    media_path: Optional[str] = None
    metadata: dict = field(default_factory=dict)


# ---------------------------------------------------------------------------
# 3. Smart Rhyme / Tukant & Poetic Cadence Analyzer
# ---------------------------------------------------------------------------

def _normalize_rhyme_ending(line: str) -> str:
    """Extract normalized last phonetic cluster for Hindi/English tukant matching."""
    cleaned = re.sub(r"[।॥,;:!?\"'“”‘’—–\-\.\(\)\[\]\{\}।]+$", "", line.strip())
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    if not cleaned:
        return ""
    last_word = cleaned.split(" ")[-1].lower()
    # Ignore very tiny stop words as rhyme unless repeated refrain
    if len(last_word) <= 1:
        return ""
    # Devanagari rhyme tail: last 2-3 chars generally capture vowel + ending consonant
    if _devanagari_count(last_word) > 0:
        return last_word[-3:] if len(last_word) >= 3 else last_word
    return last_word[-3:] if len(last_word) >= 3 else last_word


def _compute_rhyme_score(non_empty_lines: List[str]) -> Tuple[float, int]:
    """Return (rhyme_ratio 0..1, matching_pairs) for lines."""
    if len(non_empty_lines) < 2:
        return 0.0, 0
    endings = [_normalize_rhyme_ending(ln) for ln in non_empty_lines]
    endings = [e for e in endings if e]
    if len(endings) < 2:
        return 0.0, 0

    # Check end-word matches or last-2-char matches across adjacent/alternate lines
    matches = 0
    pairs_checked = 0
    for i in range(len(endings)):
        matched_this = False
        # Compare with neighbors within window of 3 (covers AA, ABAB, ghazal AA BA CA)
        for j in range(max(0, i - 3), min(len(endings), i + 4)):
            if i == j:
                continue
            a, b = endings[i], endings[j]
            if a == b or (len(a) >= 2 and len(b) >= 2 and a[-2:] == b[-2:]):
                matched_this = True
                break
        if matched_this:
            matches += 1
        pairs_checked += 1

    # Also check exact refrain / radif (same ending word repeated 2+ times)
    last_words = [
        re.sub(r"[^\w\u0900-\u097f]+$", "", ln.strip()).split(" ")[-1].lower()
        for ln in non_empty_lines
        if ln.strip()
    ]
    word_freq: dict[str, int] = {}
    for w in last_words:
        if len(w) >= 2:
            word_freq[w] = word_freq.get(w, 0) + 1
    repeated_refrains = sum(c for c in word_freq.values() if c >= 2)

    ratio = matches / max(pairs_checked, 1)
    if repeated_refrains >= 3:
        ratio = min(1.0, ratio + 0.25)
    return ratio, matches


def _estimate_syllables_line(line: str) -> int:
    """Rough syllable/akshara count for Hindi (Devanagari) & English lines."""
    dev = _devanagari_count(line)
    if dev > 0:
        # Count base Devanagari consonants + independent vowels (rough akshara count)
        independent_vowels = len(re.findall(r"[\u0904-\u0914]", line))
        consonants = len(re.findall(r"[\u0915-\u0939\u0958-\u095f]", line))
        halants = len(re.findall(r"\u094d", line))
        return max(1, independent_vowels + consonants - halants)
    # English fallback
    words = re.findall(r"[A-Za-z]+", line)
    total = 0
    for w in words:
        groups = re.findall(r"[aeiouyAEIOUY]+", w)
        total += max(1, len(groups))
    return total


# ---------------------------------------------------------------------------
# 4. Title Extractor & Tag Extractor
# ---------------------------------------------------------------------------

def _extract_title_and_clean_body(text: str, genre: str) -> Tuple[str, str]:
    lines = text.split("\n")
    non_empty_indices = [i for i, ln in enumerate(lines) if ln.strip()]
    if not non_empty_indices:
        return "अनाम कृति", text

    first_idx = non_empty_indices[0]
    first_line = lines[first_idx].strip()

    # Strip markdown heading hashes or decorative stars/brackets around title
    heading_match = re.match(
        r"^(?:#{1,4}\s*|\*{1,2}|\[|\(|शीर्षक\s*[:\-–]\s*|title\s*[:\-–]\s*)(.+?)(?:\*{1,2}|\]|\))?\s*$",
        first_line,
        flags=re.IGNORECASE,
    )
    has_explicit_prefix = bool(
        re.match(r"^(?:#{1,4}\s+|शीर्षक\s*[:\-–]|title\s*[:\-–]|\*\*[^*]+\*\*$)", first_line, re.I)
    )

    candidate_clean = heading_match.group(1).strip() if heading_match else first_line
    candidate_clean = re.sub(r"^[0-9०-९]+[\.\)\-–:]\s*", "", candidate_clean).strip()

    # Check if the first line looks like a standalone title followed by blank line
    second_is_blank = (
        len(non_empty_indices) >= 2 and non_empty_indices[1] > first_idx + 1
    )
    short_title = 2 <= len(candidate_clean) <= 68 and not candidate_clean.endswith(("।", "॥", "."))
    ends_with_marker = bool(
        re.match(r"^(कविता|ग़ज़ल|गजल|दोहा|गीत|मुक्तक|कहानी|लघुकथा|निबंध|लेख|संस्मरण|यात्रा|डायरी|समीक्षा|पत्र|व्यंग्य|poem|story|essay)\b", candidate_clean, re.I)
    )

    if len(non_empty_indices) >= 2 and (
        has_explicit_prefix
        or (second_is_blank and short_title)
        or (ends_with_marker and len(candidate_clean) <= 65)
    ):
        title = re.sub(r"[:\-–—]+$", "", candidate_clean).strip()
        # Keep the poem body without duplicating the explicit title line
        remaining = "\n".join(lines[first_idx + 1 :]).strip()
        if remaining and len(remaining) >= 15:
            return title or "अनाम कृति", remaining

    # Otherwise derive a poetic/editorial title from first line without removing it
    words = re.sub(r"[।॥,;:!?\"'“”‘’]+", " ", first_line).split()
    snippet = " ".join(words[:7]).strip()
    if len(words) > 7 or len(snippet) > 48:
        snippet = snippet[:46].rsplit(" ", 1)[0] + "…"
    return snippet or ("अनाम कविता" if genre == GENRE_PADYA else "अनाम रचना"), text


def extract_tags(text: str, category: str, max_tags: int = 5) -> List[str]:
    lower = text.lower()
    scores: List[Tuple[str, int]] = []
    for tag, keywords in TOPIC_KEYWORDS.items():
        hits = sum(1 for kw in keywords if kw in lower)
        if hits > 0:
            scores.append((tag, hits))
    scores.sort(key=lambda x: x[1], reverse=True)
    tags = [t for t, _ in scores[:max_tags]]

    # Also capture explicit #hashtags from Facebook posts (clean Devanagari/English)
    hashtags = re.findall(r"#([\w\u0900-\u097f_]{2,25})", text)
    for ht in hashtags:
        if ht not in tags and len(tags) < max_tags + 2:
            tags.append(ht)
    return tags[:max_tags]


# ---------------------------------------------------------------------------
# 5. Main Classifier
# ---------------------------------------------------------------------------

def classify_text(
    raw_text: str,
    source_type: str = "paste",
    source_name: str = "",
    published_at: Optional[str] = None,
    media_path: Optional[str] = None,
    force_keep: bool = False,
) -> ClassifiedPost:
    text = normalize_whitespace(fix_facebook_mojibake(raw_text))
    if not text:
        return ClassifiedPost(
            title="खाली रिकॉर्ड",
            content="",
            genre=GENRE_SKIPPED,
            category="अति संक्षिप्त / अन्य",
            confidence=1.0,
            reason="इस रिकॉर्ड में कोई पठनीय पाठ नहीं मिला।",
            is_filtered=True,
            published_at=published_at,
            source_type=source_type,
            source_name=source_name,
            media_path=media_path,
        )

    lower = text.lower()
    lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
    words = [w for w in re.split(r"\s+", text) if re.search(r"[\w\u0900-\u097f]", w)]
    word_count = len(words)
    line_count = len(lines)

    # Check noise / URL-only / shared-link / Facebook system update
    if not force_keep:
        urls_found = URL_REGEX.findall(text)
        text_no_urls = normalize_whitespace(URL_REGEX.sub("", text))
        words_no_urls = [w for w in re.split(r"\s+", text_no_urls) if re.search(r"[\w\u0900-\u097f]", w)]

        if not text_no_urls or (len(text_no_urls) < 12 and urls_found):
            return ClassifiedPost(
                title="केवल लिंक साझा किया गया",
                content=text,
                genre=GENRE_SKIPPED,
                category="केवल लिंक",
                confidence=0.97,
                reason="इसमें केवल वेब लिंक था, कोई स्वतंत्र मौलिक रचना नहीं मिली।",
                word_count=word_count,
                line_count=line_count,
                is_filtered=True,
                published_at=published_at,
                source_type=source_type,
                source_name=source_name,
                media_path=media_path,
            )

        # Shared link with brief caption / news headline / video teaser -> filter out!
        if urls_found:
            has_callout = any(re.search(pat, lower) for pat in SHORT_LINK_CALLOUTS)
            is_short_link_share = (len(words_no_urls) < 32 and "\n" not in text_no_urls[:140]) or (
                len(words_no_urls) < 18
            ) or (has_callout and len(words_no_urls) < 42)
            if is_short_link_share:
                return ClassifiedPost(
                    title=(text_no_urls[:52] + ("…" if len(text_no_urls) > 52 else "")) or "साझा किया गया लिंक",
                    content=text,
                    genre=GENRE_SKIPPED,
                    category="साझा किया गया लिंक",
                    confidence=0.95,
                    reason=f"इसमें बाहरी लिंक ({len(urls_found)}) के साथ संक्षिप्त टिप्पणी है — मौलिक रचना नहीं।",
                    word_count=word_count,
                    line_count=line_count,
                    is_filtered=True,
                    published_at=published_at,
                    source_type=source_type,
                    source_name=source_name,
                    media_path=media_path,
                )
            # Long genuine original work with a stray trailing URL -> strip URL cleanly!
            text = text_no_urls
            lower = text.lower()
            lines = [ln.strip() for ln in text.split("\n") if ln.strip()]
            words = [w for w in re.split(r"\s+", text) if re.search(r"[\w\u0900-\u097f]", w)]
            word_count = len(words)
            line_count = len(lines)

        for pat in FB_NOISE_PATTERNS:
            if re.search(pat, lower) and word_count <= 32:
                return ClassifiedPost(
                    title=text[:48] + ("…" if len(text) > 48 else ""),
                    content=text,
                    genre=GENRE_SKIPPED,
                    category="फ़ेसबुक अपडेट",
                    confidence=0.94,
                    reason="यह फ़ेसबुक सिस्टम गतिविधि/रीशेयर अपडेट प्रतीत होता है।",
                    word_count=word_count,
                    line_count=line_count,
                    is_filtered=True,
                    published_at=published_at,
                    source_type=source_type,
                    source_name=source_name,
                    media_path=media_path,
                )

        # Explicit forwarded / credit-only repost markers at the very start
        if any(re.search(pat, lower.strip()) for pat in RESHARE_MARKERS) and word_count <= 140:
            return ClassifiedPost(
                title=text[:48] + ("…" if len(text) > 48 else ""),
                content=text,
                genre=GENRE_SKIPPED,
                category="रीपोस्ट / फ़ॉरवर्ड",
                confidence=0.89,
                reason="यह साभार/फ़ॉरवर्ड की गई पोस्ट प्रतीत होती है, मौलिक रचना नहीं।",
                word_count=word_count,
                line_count=line_count,
                is_filtered=True,
                published_at=published_at,
                source_type=source_type,
                source_name=source_name,
                media_path=media_path,
            )

        if word_count <= 14:
            for pat in GREETING_PATTERNS:
                if re.search(pat, lower):
                    return ClassifiedPost(
                        title=text[:45],
                        content=text,
                        genre=GENRE_SKIPPED,
                        category="छोटा संदेश / अभिवादन",
                        confidence=0.91,
                        reason="यह संक्षिप्त अभिवादन या शुभकामना संदेश है।",
                        word_count=word_count,
                        line_count=line_count,
                        is_filtered=True,
                        published_at=published_at,
                        source_type=source_type,
                        source_name=source_name,
                        media_path=media_path,
                    )

        # Very short plain text without poetic line breaks
        if word_count <= 5 and line_count <= 1:
            return ClassifiedPost(
                title=text[:45],
                content=text,
                genre=GENRE_SKIPPED,
                category="अति संक्षिप्त / अन्य",
                confidence=0.82,
                reason="अति संक्षिप्त प्रविष्टि (5 या कम शब्द)।",
                word_count=word_count,
                line_count=line_count,
                is_filtered=True,
                published_at=published_at,
                source_type=source_type,
                source_name=source_name,
                media_path=media_path,
            )

    # ------------------------------------------------------------------
    # Scoring: पद्य (Poetry) vs गद्य (Prose)
    # ------------------------------------------------------------------
    padya_score = 0.0
    gadya_score = 0.0
    reasons_padya: List[str] = []
    reasons_gadya: List[str] = []

    line_lengths = [len(ln) for ln in lines]
    avg_line_len = sum(line_lengths) / max(line_count, 1)
    max_line_len = max(line_lengths) if line_lengths else 0
    avg_words_per_line = word_count / max(line_count, 1)
    short_lines_ratio = sum(1 for l in line_lengths if l <= 62) / max(line_count, 1)
    long_lines_ratio = sum(1 for l in line_lengths if l >= 120) / max(line_count, 1)
    blank_stanza_breaks = len(re.findall(r"\n\s*\n", text))

    # Line structure & rhythm signals
    if line_count >= 2:
        if avg_line_len <= 56 and short_lines_ratio >= 0.72:
            padya_score += 3.2
            reasons_padya.append(f"{line_count} छोटी, लयबद्ध पंक्तियाँ (औसत {int(avg_line_len)} अक्षर)")
        elif avg_line_len <= 72 and short_lines_ratio >= 0.65 and avg_words_per_line <= 12:
            padya_score += 2.0
            reasons_padya.append("काव्यात्मक पंक्ति-विन्यास")
        elif avg_line_len >= 135 or (long_lines_ratio >= 0.5 and line_count <= 8):
            gadya_score += 3.4
            reasons_gadya.append("विस्तृत गद्यात्मक अनुच्छेद")
        elif avg_line_len >= 95 and avg_words_per_line >= 17:
            gadya_score += 2.4
            reasons_gadya.append("लंबे प्रवाहपूर्ण वाक्य")
    else:
        # Single paragraph/line
        if word_count >= 22:
            gadya_score += 2.5
            reasons_gadya.append("एकल अनुच्छेद गद्य संरचना")
        elif 6 <= word_count <= 20:
            # Could be a quote or one-liner shayari
            if "।" not in text and "," in text:
                padya_score += 0.8
            else:
                gadya_score += 0.8

    # Rhyme / Tukant analysis
    rhyme_ratio, rhyme_matches = _compute_rhyme_score(lines)
    if line_count >= 2 and rhyme_ratio >= 0.45 and avg_line_len <= 85:
        padya_score += 2.8 + min(1.5, rhyme_ratio)
        reasons_padya.append(f"तुकांत/काफ़िया मिलान ({int(rhyme_ratio * 100)}%)")
    elif line_count >= 2 and rhyme_ratio >= 0.28 and avg_line_len <= 75:
        padya_score += 1.4
        reasons_padya.append("आंशिक तुकांत ध्वनि")

    # Stanza breaks (3+ short stanzas)
    if blank_stanza_breaks >= 1 and avg_line_len <= 68 and line_count >= 4:
        padya_score += 1.2
        reasons_padya.append(f"{blank_stanza_breaks + 1} काव्य-छंद/बंद")

    # Double viram ॥ is a classic verse/doha/chaupai marker
    if "॥" in text:
        padya_score += 3.0
        reasons_padya.append("पारंपरिक छंद विराम (॥)")

    # Explicit structural keywords (first line weighted highest!)
    first_line_low = lines[0].lower() if lines else ""
    head_text = " ".join(lines[:3]).lower()
    cat_padya_scores: dict[str, float] = {c: 0.0 for c in PADYA_CATEGORIES}
    cat_gadya_scores: dict[str, float] = {c: 0.0 for c in GADYA_CATEGORIES}

    for cat, kws in PADYA_MARKERS.items():
        for kw in kws:
            if kw in first_line_low:
                padya_score += 4.2
                cat_padya_scores[cat] += 6.5
                reasons_padya.append(f"शीर्षक में '{kw}' संकेत")
                break
            elif kw in head_text:
                padya_score += 3.0
                cat_padya_scores[cat] += 4.2
                reasons_padya.append(f"'{kw}' विधा संकेत")
                break
            elif kw in lower:
                padya_score += 0.8
                cat_padya_scores[cat] += 1.4

    for cat, kws in GADYA_MARKERS.items():
        for kw in kws:
            if kw in first_line_low:
                gadya_score += 4.2
                cat_gadya_scores[cat] += 6.5
                reasons_gadya.append(f"शीर्षक में '{kw}' संकेत")
                break
            elif kw in head_text:
                gadya_score += 3.0
                cat_gadya_scores[cat] += 4.2
                reasons_gadya.append(f"'{kw}' विधा संकेत")
                break
            elif kw in lower:
                gadya_score += 0.8
                cat_gadya_scores[cat] += 1.4

    # Extra letter closing/salutation check (पत्र / संवाद)
    if re.search(r"^(प्रिय|आदरणीय|पूज्य|dear)\b", first_line_low) and re.search(
        r"(तुम्हारा|तुम्हारी|आपका|आपकी|भवदीय|सस्नेह|regards|yours)\b", lower
    ):
        gadya_score += 2.6
        cat_gadya_scores["पत्र / संवाद"] += 5.0
        reasons_gadya.append("पत्र संबोधन व समापन शैली")

    # Prose connectives & narrative dialogue
    connective_hits = sum(1 for conn in PROSE_CONNECTIVES if conn in lower)
    if connective_hits >= 2:
        gadya_score += 1.8 + min(2.0, connective_hits * 0.4)
        reasons_gadya.append(f"गद्यात्मक योजक शब्द ({connective_hits})")
    elif connective_hits == 1 and avg_line_len >= 75:
        gadya_score += 0.9

    # Dialogue punctuation common in stories (कहानी)
    dialogue_marks = len(re.findall(r'[“”"]|\b(कहा|बोला|बोली|पूछा|मुस्कुराया|मुस्कुराई|उत्तर दिया)\b', text))
    if dialogue_marks >= 2:
        gadya_score += 2.2
        cat_gadya_scores["कहानी / लघुकथा"] += 2.8
        reasons_gadya.append("संवाद शैली (कहानी संकेत)")

    # Viram (।) frequency per line: prose has multiple sentences per paragraph
    viram_count = text.count("।") + len(re.findall(r"[A-Za-z]\.\s+[A-Z]", text))
    if line_count > 0 and viram_count / line_count >= 1.6 and avg_line_len >= 85:
        gadya_score += 2.1
        reasons_gadya.append("प्रति अनुच्छेद अनेक पूर्ण वाक्य")

    # Line count specific poetic forms
    if line_count == 3:
        sylls = [_estimate_syllables_line(ln) for ln in lines]
        if max(sylls) <= 11 and sum(sylls) <= 26:
            padya_score += 2.8
            cat_padya_scores["हाइकु"] += 4.2
            reasons_padya.append("3-पंक्ति हाइकु संरचना (लघु वर्ण-मात्रा)")
    elif line_count == 2 and avg_line_len <= 68 and (rhyme_ratio >= 0.4 or "," in lines[0] or "।" in lines[0]):
        padya_score += 2.4
        if "॥" in text or (18 <= _estimate_syllables_line(lines[0]) <= 32 and "।" in lines[0]):
            cat_padya_scores["दोहा / छंद"] += 2.5
        else:
            cat_padya_scores["ग़ज़ल / शेर"] += 2.2
            cat_padya_scores["मुक्तक / शायरी"] += 2.0
        reasons_padya.append("द्विपदी / शेर संरचना")
    elif line_count == 4 and avg_line_len <= 68:
        if rhyme_ratio >= 0.4:
            padya_score += 1.5
            cat_padya_scores["मुक्तक / शायरी"] += 3.5

    # Determine final Genre
    if padya_score > gadya_score:
        genre = GENRE_PADYA
        diff = padya_score - gadya_score
        total = max(padya_score + gadya_score, 1.0)
        confidence = min(0.98, max(0.55, 0.55 + (diff / total) * 0.45))
        category = _pick_padya_category(lines, word_count, rhyme_ratio, blank_stanza_breaks, cat_padya_scores)
        reason_list = reasons_padya[:3] or ["काव्यात्मक पंक्ति-लय और संरचना के आधार पर"]
    else:
        genre = GENRE_GADYA
        diff = gadya_score - padya_score
        total = max(padya_score + gadya_score, 1.0)
        confidence = min(0.98, max(0.55, 0.55 + (diff / total) * 0.45))
        category = _pick_gadya_category(text, word_count, cat_gadya_scores, published_at)
        reason_list = reasons_gadya[:3] or ["अनुच्छेद संरचना और वाक्य-प्रवाह के आधार पर"]

    title, body = _extract_title_and_clean_body(text, genre)
    tags = extract_tags(f"{title} {body}", category)
    reason = " · ".join(reason_list)

    return ClassifiedPost(
        title=title,
        content=body,
        genre=genre,
        category=category,
        tags=tags,
        confidence=round(confidence, 2),
        reason=reason,
        word_count=len([w for w in re.split(r"\s+", body) if re.search(r"[\w\u0900-\u097f]", w)]),
        line_count=len([ln for ln in body.split("\n") if ln.strip()]),
        is_filtered=False,
        published_at=published_at,
        source_type=source_type,
        source_name=source_name,
        media_path=media_path,
    )


def _pick_padya_category(
    lines: List[str],
    word_count: int,
    rhyme_ratio: float,
    stanza_breaks: int,
    cat_scores: dict[str, float],
) -> str:
    # Check if an explicit category scored strongly
    best_cat, best_val = max(cat_scores.items(), key=lambda x: x[1])
    if best_val >= 3.0:
        return best_cat

    n = len(lines)
    text = "\n".join(lines)

    # Haiku check: 3 short lines
    if n == 3:
        sylls = [_estimate_syllables_line(ln) for ln in lines]
        if sum(sylls) <= 26 and max(sylls) <= 12:
            return "हाइकु"

    # Doha / Chhand check: double viram or classical doha markers
    if "॥" in text or (
        n in (2, 4, 6)
        and "," in text
        and any(k in text for k in ["रहिमन", "कबीर", "तुलसी", "बिहारी", "गुरु", "जग ", "नर ", "पावे", "राखिए"])
    ):
        return "दोहा / छंद"

    # Ghazal / Sher check: repeating endings across couplets
    if n == 2 or (n >= 4 and n % 2 == 0 and rhyme_ratio >= 0.48 and stanza_breaks >= 1):
        if n == 2:
            return "मुक्तक / शायरी" if word_count <= 24 else "ग़ज़ल / शेर"
        # Check repeated ending word (radif)
        end_words = [
            re.sub(r"[^\w\u0900-\u097f]+$", "", ln).split(" ")[-1].lower()
            for ln in lines
            if ln.strip()
        ]
        counts = {}
        for w in end_words:
            counts[w] = counts.get(w, 0) + 1
        if any(c >= 3 for c in counts.values()):
            return "ग़ज़ल / शेर"

    # Muktak / Shayari: crisp 2–5 lines standalone piece
    if 2 <= n <= 5 and word_count <= 48:
        return "मुक्तक / शायरी"

    # Geet: structured stanzas with high rhyme and repeated refrain line
    unique_norm = set(re.sub(r"[\s\W]+", "", ln.lower()) for ln in lines)
    if stanza_breaks >= 2 and rhyme_ratio >= 0.42 and (len(unique_norm) < n or best_val >= 1.5):
        if cat_scores.get("गीत / नवगीत", 0) >= 1.5 or (len(unique_norm) < n):
            return "गीत / नवगीत"

    if best_val >= 1.5:
        return best_cat
    return "कविता"


def _pick_gadya_category(
    text: str,
    word_count: int,
    cat_scores: dict[str, float],
    published_at: Optional[str],
) -> str:
    best_cat, best_val = max(cat_scores.items(), key=lambda x: x[1])
    if best_val >= 2.8:
        return best_cat

    lower = text.lower()
    # Salutation letter heuristic
    if re.search(r"^(प्रिय|आदरणीय|पूज्य|dear)\s+", lower.strip()):
        return "पत्र / संवाद"

    # Dialogue-heavy short piece -> story
    if len(re.findall(r'[“”"]', text)) >= 4 or any(
        w in lower for w in ["उसने कहा", "मैंने कहा", "कहने लगा", "कहने लगी", "मुस्कुराकर बोला"]
    ):
        return "कहानी / लघुकथा"

    # Short reflective entry -> diary / vichar
    if word_count <= 85:
        return "डायरी / विचार"

    if best_val >= 1.5:
        return best_cat

    # Longer reflective/analytical prose
    if word_count >= 160:
        return "निबंध / लेख"
    return "डायरी / विचार"


# ---------------------------------------------------------------------------
# 6. Smart Bulk Document Splitter
# ---------------------------------------------------------------------------

def split_bulk_document(text: str, min_chunk_chars: int = 18) -> List[str]:
    """
    Split a multi-work PDF, DOCX, TXT, or pasted collection into individual
    literary pieces (poems, stories, essays, diary entries).
    Respects explicit dividers (***, ---, ===), numbered sections, headings,
    and standalone date headers.
    """
    text = normalize_whitespace(fix_facebook_mojibake(text))
    if not text:
        return []

    # 1. Explicit horizontal separators (most reliable!)
    divider_pattern = re.compile(
        r"\n\s*(?:[\*\-_=~•✦❖]{3,}|[०-९0-9]+\s*[\.\)]\s*[\*\-_]{2,})\s*\n"
    )
    sections = [s.strip() for s in divider_pattern.split(text) if s.strip()]

    final_chunks: List[str] = []
    for section in sections:
        # 2. Check for Markdown headings (`# Title`, `## Title`) or Hindi genre section headers
        # e.g., "कविता 1:", "ग़ज़ल —", "1. शीर्षक", "दिनांक: 12 मार्च 2022"
        marker_pattern = re.compile(
            r"(?m)(?=^(?:#{1,3}\s+\S+|"
            r"(?:कविता|ग़ज़ल|गजल|दोहा|गीत|मुक्तक|हाइकु|कहानी|लघुकथा|निबंध|लेख|संस्मरण|यात्रा\s*वृत्तांत|डायरी|समीक्षा|पत्र|व्यंग्य)\s*(?:[-–—:]\s*|\d+\s*[\.\):-]?|[०-९]+\s*[\.\):-]?)|"
            r"(?:दिनांक|तारीख|date)\s*[:\-–]\s*\d))"
        )
        sub_parts = [p.strip() for p in marker_pattern.split(section) if p.strip()]
        if len(sub_parts) > 1:
            for sp in sub_parts:
                if len(sp) >= min_chunk_chars:
                    final_chunks.append(sp)
            continue

        final_chunks.append(section)

    # Filter out tiny stray fragments like page numbers ("- 12 -" or "Page 3")
    cleaned_chunks = []
    for chunk in final_chunks:
        stripped = re.sub(r"^[\s\-–—]*(\d+|[०-९]+|page\s+\d+)[\s\-–—]*$", "", chunk, flags=re.I).strip()
        if len(stripped) >= min_chunk_chars:
            cleaned_chunks.append(chunk)

    return cleaned_chunks or ([text] if len(text) >= min_chunk_chars else [])
