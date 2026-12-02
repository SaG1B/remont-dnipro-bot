import re

DNIPRO_CITY_PATTERNS = [
    r"\bдн[іi]про\b",
    r"\bднепр\b",
    r"\bdnepr\b",
    r"\bdnipro\b",
]

EXCLUDED_OTHER_CITIES_PATTERNS = [
    r"\bкривий\s*р[іi]г\b",
    r"\bкривой\s*рог\b",
    r"\bн[іi]кополь\b",
    r"\bникополь\b",
    r"\bпавлоград\b",
    r"\bкам'?янськ\w*\b",
    r"\bкаменск\w*\b",
    r"\bновомосковськ\w*\b",
    r"\bсамар\b",
    r"\bсинельник\w*\b",
    r"\bпокров\b",
    r"\bмарганець\b",
    r"\bмарганец\b",
    r"\bж[оo]вті\s*води\b",
    r"\bжелтые\s*воды\b",
]


def is_valid_dnipro_region(title: str = "", description: str = "", address: str = "") -> bool:
    """Перевіряє, що замовлення стосується саме міста Дніпра, а не інших міст області."""
    addr_lower = (address or "").lower()
    combined_lower = f"{title} {description} {address}".lower()

    if any(re.search(pat, addr_lower) for pat in EXCLUDED_OTHER_CITIES_PATTERNS):
        return False

    has_dnipro_in_addr = any(re.search(pat, addr_lower) for pat in DNIPRO_CITY_PATTERNS)
    if has_dnipro_in_addr:
        return True

    if any(re.search(pat, combined_lower) for pat in EXCLUDED_OTHER_CITIES_PATTERNS):
        return False

    return any(re.search(pat, combined_lower) for pat in DNIPRO_CITY_PATTERNS)