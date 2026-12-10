"""Named entity matching: turn messy bank descriptions into one clean merchant name.

    "SQ *BLUEBTL 0423 NY", "BLUE BOTTLE COFFEE #12", "TST* BLUE BOTTLE - BRYANT PK"
        -> "Blue Bottle Coffee"

Steps, cheapest first:
  1. alias  - a known spelling appears in the text (KNOWN_MERCHANTS below)
  2. p2p    - Zelle/Venmo: the person's name is the "merchant" ("Zelle to Maya R" -> "Maya R")
  3. fuzzy  - close enough to a known name despite typos/abbreviations (RapidFuzz)
  4. plaid  - Plaid's own merchant_name, when it gave one
  5. raw    - tidy up the description itself; low confidence, a candidate for review

The method is stored with each transaction, so the eval and the review queue can see
how each name was decided.
"""
import re

from rapidfuzz import fuzz, process, utils

# Canonical name -> lowercase spellings seen in bank descriptions. Order matters only
# where one name contains another: "Uber Eats" must be checked before "Uber".
KNOWN_MERCHANTS = {
    "Uber Eats": ["uber *eats", "uber eats", "ubereats"],
    "Uber": ["uber *trip", "uber trip", "uber"],
    "DoorDash": ["doordash"],
    "Grubhub": ["grubhub"],
    "Seamless": ["seamlss", "seamless"],
    "Blue Bottle Coffee": ["bluebtl", "blue bottle", "bluebottle"],
    "Starbucks": ["starbucks", "sbux"],
    "Joe's Pizza": ["joes pizza", "joe's pizza", "joe s pizza"],
    "Chipotle": ["chipotle"],
    "Sweetgreen": ["sweetgreen", "sweetgrn"],
    "Shake Shack": ["shake shack", "shakeshack"],
    "Carbone": ["carbone"],
    "Lilia": ["lilia"],
    "Buddakan": ["buddakan"],
    "Trader Joe's": ["trader joe"],
    "Whole Foods": ["wholefds", "whole foods"],
    "Key Food": ["key food", "keyfood"],
    "Amazon": ["amzn", "amazon"],
    "Target": ["target"],
    "Uniqlo": ["uniqlo"],
    "CVS": ["cvs"],
    "MTA": ["mta*", "nyct", "omny"],
    "Spotify": ["spotify"],
    "Netflix": ["netflix"],
    "iCloud": ["apple.com/bill", "icloud"],
    "AMC Theatres": ["amc "],
    "Robinhood": ["robinhood"],
}

P2P_PATTERN = re.compile(
    r"\b(zelle|venmo|cash app)\b.*?\b(?:from|to)\s+([a-z]+(?:\s+[a-z]\.?)?)", re.IGNORECASE
)
# Payment-processor prefixes and store numbers that hide the real name.
NOISE = re.compile(r"^(sq|tst|sp|py|pp)\s*\*\s*|#?\b\d{3,}\b|\bpending\b|[*#]", re.IGNORECASE)

FUZZY_THRESHOLD = 85
_CANONICAL = list(KNOWN_MERCHANTS)


def _clean(text: str) -> str:
    text = NOISE.sub(" ", text)
    return re.sub(r"\s+", " ", text).strip(" -")


def normalize(description: str | None, plaid_merchant: str | None = None) -> tuple[str, str]:
    """Return (clean merchant name, method used)."""
    raw = (description or "").strip()
    text = f"{raw} {plaid_merchant or ''}".lower()

    for canonical, aliases in KNOWN_MERCHANTS.items():
        if any(alias in text for alias in aliases):
            return canonical, "alias"

    p2p = P2P_PATTERN.search(raw)
    if p2p:
        return p2p.group(2).title().strip(), "p2p"

    cleaned = _clean(raw)
    if cleaned:
        # default_process lowercases and strips punctuation; RapidFuzz 3.x doesn't by default.
        match = process.extractOne(cleaned, _CANONICAL, scorer=fuzz.token_set_ratio,
                                   processor=utils.default_process)
        if match and match[1] >= FUZZY_THRESHOLD:
            return match[0], "fuzzy"

    if plaid_merchant:
        return plaid_merchant, "plaid"
    return (cleaned.title() or "Unknown"), "raw"


def match_query(query: str, names: list[str], limit: int = 5) -> list[tuple[str, float]]:
    """Match what the user typed ("blue bottle", "bluebottle") to merchant names in the data."""
    hits = process.extract(query, names, scorer=fuzz.WRatio, processor=utils.default_process, limit=limit)
    return [(name, round(score, 1)) for name, score, _ in hits if score >= 60]
