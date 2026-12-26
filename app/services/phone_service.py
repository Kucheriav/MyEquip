"""Phone numbers are stored as +7XXXXXXXXXX whatever form they were typed in."""
import re


def normalize_phone(value: str) -> str:
    """``+7 999 123-45-67``, ``8 (999) 123-45-67``, ``79991234567`` and
    ``9991234567`` all become ``+79991234567``."""
    cleaned = re.sub(r"[\s()\-]", "", (value or "").strip())
    if not cleaned:
        return ""
    if re.fullmatch(r"8\d{10}", cleaned):
        return "+7" + cleaned[1:]
    if re.fullmatch(r"7\d{10}", cleaned):
        return "+" + cleaned
    if re.fullmatch(r"\d{10}", cleaned):
        return "+7" + cleaned
    return cleaned
