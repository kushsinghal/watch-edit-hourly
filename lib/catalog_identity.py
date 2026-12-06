import re


HOME_TYPES = {
    "towel": "BTW",
    "bedsheet": "BDS",
    "curtain": "CRN",
    "sofa cover": "SLI",
    "chair cover": "SLI",
    "blanket": "BLA",
    "dohar": "BLA",
    "comforter": "BLA",
    "mattress protector": "MTP",
}

SECTIONS = {
    "watches": "Watches", "home": "Home Essentials", "personal-care": "Personal Care",
    "electronics": "Electronics", "grocery": "Grocery", "other": "Other Deals",
}

PRODUCT_TYPES = {
    "home": (
        ("towel", r"\btowels?\b"), ("bedsheet", r"\bbed\s?sheets?\b"), ("curtain", r"\bcurtains?\b"),
        ("sofa cover", r"\bsofa covers?\b"), ("chair cover", r"\bchair covers?\b"),
        ("mattress protector", r"\bmattress protectors?\b"),
        ("household", r"\b(?:blankets?|comforters?|dohars?|detergents?|floor cleaner|dishwash|cookware|frying pans?|mops?)\b"),
    ),
    "personal-care": (
        ("baby care", r"\b(?:baby skin|baby care|baby lotion|baby shampoo|baby wash|baby wipes|diapers?)\b"),
        ("hair care", r"\b(?:shampoos?|hair oils?|hair conditioners?|hair serums?|scalp treatment|hair masks?)\b"),
        ("bath & body", r"\b(?:body wash|hand wash|shower gel|soaps?|body lotion|body butter|body scrub|body care)\b"),
        ("skin care", r"\b(?:skin care|skincare|face wash|cleansers?|sunscreens?|moisturi[sz]ers?|face serums?)\b"),
        ("fragrance & grooming", r"\b(?:perfumes?|deodorants?|fragrances?|toothpaste|toothbrush(?:es)?|trimmers?|razors?|shaving)\b"),
    ),
    "electronics": (("electronics", r"\b(?:earbuds?|headphones?|smart\s?watch(?:es)?|smartphones?|laptops?|monitors?|power banks?|chargers?|speakers?|keyboards?|routers?)\b"),),
    "grocery": (("grocery", r"\b(?:coffee|tea bags?|snacks?|rice|ghee|protein bars?|biscuits?|honey|dry fruits?|cooking oil|oats)\b"),),
}


def valid_catalog_pid(pid, prefix=None):
    return (isinstance(pid, str) and bool(re.fullmatch(r"[A-Z0-9]{16}", pid))
            and (prefix is None or pid.startswith(prefix)))


def section_for(candidate):
    return candidate.get("section") or ("home" if candidate.get("productType") else "watches")


def classify(pid, title):
    if valid_catalog_pid(pid, "WAT"):
        return "watches", None
    for section, rules in PRODUCT_TYPES.items():
        for product_type, pattern in rules:
            if re.search(pattern, title, re.I):
                return section, product_type
    return "other", None


def dealloot_candidates(rows):
    candidates = []
    skipped = {"priority": 0, "missingDetails": 0}
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict) or row.get("priority") is not False:
            skipped["priority"] += 1
            continue
        pid = row.get("productId")
        lid = row.get("trackedListingId") or row.get("listingId")
        title = row.get("title")
        if (not valid_catalog_pid(pid) or not isinstance(lid, str) or len(lid) > 40
                or not re.fullmatch(r"LST" + pid + r"[A-Z0-9]+", lid)
                or not isinstance(title, str) or not title.strip()):
            skipped["missingDetails"] += 1
            continue
        section, product_type = classify(pid, title)
        candidates.append((index, {"productId": pid, "listingId": lid, "title": title.strip()[:400],
                                   "image": row.get("imageUrl"), "section": section, "productType": product_type,
                                   "imported": True}))
    return candidates, skipped
