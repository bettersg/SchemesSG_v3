"""Singapore phone numbers in free text, as digits, so a reply's numbers can be checked against the
sources the turn read (#514). Digits only, no names, so it works in every reply language."""

import re


# Between digit groups: hyphen, U+2010/U+2011 hyphens, en dash, space, no-break space or dot.
DIGIT_SEP = "[-\u2010\u2011\u2013 \u00a0.]?"
# 1800 toll-free numbers and 8-digit numbers starting 3, 6, 8 or 9, with an optional +65.
# shortcut: 3-4 digit service codes (999, 995, 1767, 1771) are skipped, since they read like amounts and years.
_PHONE = re.compile(
    rf"(?<![\d$])(?:\+?65{DIGIT_SEP})?(?:1800{DIGIT_SEP}\d{{3}}{DIGIT_SEP}\d{{4}}|[3689]\d{{3}}{DIGIT_SEP}\d{{4}})(?!\d)"
)


def phone_numbers(text: str) -> list[tuple[str, str]]:
    """Each phone number in `text`: (as written, its digits without the +65 country code)."""
    found = []
    for match in _PHONE.finditer(text):
        digits = re.sub(r"\D", "", match.group())
        if digits.startswith("65") and len(digits) in (10, 13):
            digits = digits[2:]
        found.append((match.group(), digits))
    return found
