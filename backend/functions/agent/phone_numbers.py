"""Singapore phone numbers in free text, as digits, so a reply's numbers can be checked against the
sources the turn read (#514). Digits only, no names, so it works in every reply language."""

import re

from .crisis_lines import CRISIS_LINES_TEXT


# Between digit groups: hyphen, U+2010/U+2011 hyphens, en dash, space, no-break space or dot.
DIGIT_SEP = "[-\u2010\u2011\u2013 \u00a0.]?"
# 1800 toll-free numbers and 8-digit numbers starting 3, 6, 8 or 9, with an optional +65.
# 3-4 digit service codes read like amounts and years, so only the crisis skill's are matched, below.
# shortcut: other short codes (1777, 1800 hotlines written short) never trigger the check; add them if replies use them.
_PHONE = re.compile(
    rf"(?<![\d$])(?:\+?65{DIGIT_SEP})?(?:1800{DIGIT_SEP}\d{{3}}{DIGIT_SEP}\d{{4}}|[3689]\d{{3}}{DIGIT_SEP}\d{{4}})(?!\d)"
)


def _digits(written: str) -> str:
    digits = re.sub(r"\D", "", written)
    return digits[2:] if digits.startswith("65") and len(digits) in (10, 13) else digits


def phone_numbers(text: str) -> list[tuple[str, str]]:
    """Each phone number in `text`: (as written, its digits without the +65 country code)."""
    return [(match.group(), _digits(match.group())) for match in _PHONE.finditer(text)]


def _names(name: str, short: str) -> set[str]:
    """The names a reply may give a line under: in full, its abbreviation, and its first distinctive
    word ("National Mindline" -> "Mindline", "Samaritans of Singapore" -> "Samaritans")."""
    distinctive = name.removeprefix("National ").split()[0]
    return {name, distinctive, *([short] if short else [])}


# The crisis skill's lines as digits, each with the names it writes them under:
# "- Samaritans of Singapore (SOS): 1767" gives {"1767": {"Samaritans of Singapore", "Samaritans", "SOS"}}.
CRISIS_LINES = {
    re.sub(r"\D", "", number): _names(name.strip(), short)
    for name, short, number in re.findall(r"-\s*([^:(\n]+?)\s*(?:\(([^)]+)\))?:\s*([\d-]+)", CRISIS_LINES_TEXT)
}
CRISIS_LINE_DIGITS = set(CRISIS_LINES)
# Names match as whole words: Malay "sosial" (social) is not SOS.
_NAME_PATTERNS = {
    digits: re.compile(rf"\b(?:{'|'.join(map(re.escape, sorted(names)))})\b", re.IGNORECASE)
    for digits, names in CRISIS_LINES.items()
}
# 999 and 995 are often written bare ("call 999"); bare, they need no name. "ComCare: 999" does.
_EMERGENCY = {"999", "995"}
# Its short codes on their own, not inside a longer number, a year like 1999, or an amount like $995.
_CRISIS_SHORT_CODE = re.compile(
    rf"(?<![\d$,.])(?:{'|'.join(sorted(d for d in CRISIS_LINE_DIGITS if len(d) <= 4))})(?!\d|[,.]\d)"
)
# Right before a short code, these make it an amount or an HDB block: "SGD 995", "$ 1767", "Blk 995".
_NOT_A_LINE_BEFORE = re.compile(r"(?:\$|\bSGD|\bUSD|\bRM|\bBlk\.?|\bBlock)\s*$", re.IGNORECASE)


# A number's label is the text just before it, back to a clause break or the previous number.
# shortcut: "SOS, 1767" loses its label at the comma and gets the note; the safe direction.
_LABEL_REACH = 80
_CLAUSE_BREAK = re.compile(r"[\n;,，；。]|[.!?](?=\s)")


def needs_number_check(reply: str, crisis_turn: bool) -> bool:
    """Whether the reply gives a phone number the user should check on the official website: any
    number, except a crisis line a crisis turn labels with its own name. The crisis skill also loads
    on plain hardship, so "ComCare: 1800-777-0000" in such a turn is still checked (#514)."""
    found = [(m.start(), m.end(), _digits(m.group())) for m in _PHONE.finditer(reply)]
    found += [
        (m.start(), m.end(), m.group())
        for m in _CRISIS_SHORT_CODE.finditer(reply)
        if not _NOT_A_LINE_BEFORE.search(reply, max(0, m.start() - 8), m.start())
    ]
    found.sort()
    previous_end = 0
    for start, end, digits in found:
        label_start = max(start - _LABEL_REACH, previous_end)
        breaks = [b.end() for b in _CLAUSE_BREAK.finditer(reply, label_start, start)]
        label = reply[breaks[-1] if breaks else label_start : start]
        previous_end = end
        named = digits in _NAME_PATTERNS and _NAME_PATTERNS[digits].search(label)
        bare_emergency = digits in _EMERGENCY and not re.search("[:：]", label)
        if crisis_turn and (named or bare_emergency):
            continue
        return True
    return False
