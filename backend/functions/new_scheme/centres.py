"""The centres that a scheme runs from: one line each in the Slack review form, and lists in the same order in Firestore.

`address`, `phone`, `email` and `planning_area` are matched by position, as the scheme page does (buildContacts in
frontend/src/lib/scheme-mappers.ts), so a centre with no phone or email keeps its place with an empty value.

This file is copied as it is to scheme-processor/app/clients/centres.py, which deploys separately (a test compares them)."""

import re
from concurrent.futures import ThreadPoolExecutor
from threading import Thread
from typing import Any, Dict, List, NamedTuple, Optional, Tuple

from .onemap import PLANNING_AREAS, PlanningAreaService


NO_AREA = "No Location"
FORM_CHARS = 2900  # Slack refuses a text box with more than 3000
EMAILS = re.compile(r"[^\s@,]+@[^\s@,]+\.[^\s@,]+(?:[,\s]+[^\s@,]+@[^\s@,]+\.[^\s@,]+)*")  # not a name such as SASCO@WestCoast
PHONES = re.compile(r"(?!\d{6}$)[+\d][\d\s,-]{6,}")
LOOKUP_SECONDS = 1.5  # Slack gives up on a form after 3 seconds, and saving takes up to 1.3


class Centre(NamedTuple):
    address: str = ""
    phone: str = ""
    email: str = ""
    area: str = ""


def _values(value: Any) -> List[str]:
    return [" ".join(str(item or "").split()) for item in (value if isinstance(value, list) else [value] if value else [])]


def _key(address: str) -> str:
    """What makes two addresses the same place: the postal code, or else the words."""
    postal = re.search(r"(?<!\d)\d{6}(?!\d)", address)  # also S460005
    return postal.group() if postal else " ".join(re.findall(r"\w+", address.lower()))


def read_centres(fields: Dict[str, Any], planning_area: Any) -> List[Centre]:
    """The centres in a draft or a live scheme."""
    address, area = _values(fields.get("address")), _values(planning_area)
    count = len(address) if len(address) > 1 else max(1, len(area))
    if count == 1:
        one = Centre(*(", ".join(filter(None, _values(fields.get(name)))) for name in ("address", "phone", "email")), "".join(area))
        return [one] if any(one[:3]) or one.area not in ("", NO_AREA) else []

    def column(value: Any) -> List[str]:
        values = _values(value) if isinstance(value, list) else _values(value) * count  # one phone for every centre
        values += [""] * (count - len(values))
        return [*values[: count - 1], ", ".join(filter(None, values[count - 1 :]))]

    address += [""] * (count - len(address))
    areas = area if len(area) == count else [""] * count  # otherwise nobody can tell which centre each is for
    return [Centre(*each) for each in zip(address, column(fields.get("phone")), column(fields.get("email")), areas)]


def same_place(one: Centre, other: Centre) -> bool:
    """Two centres can share a building, and so a postal code: then the unit numbers differ."""
    units = [re.search(r"#\s*(\w+-\w+)", each.address) for each in (one, other)]
    same_unit = not all(units) or units[0][1] == units[1][1]
    return _key(one.address or one.area) == _key(other.address or other.area) and same_unit


def left_out(draft: List[Centre], live: List[Centre]) -> List[Centre]:
    """The live centres that the draft doesn't have, when there are several."""
    missing = list(live) if len(live) > 1 else []
    for each in draft:
        if found := next((one for one in missing if same_place(each, one)), None):
            missing.remove(found)
    return missing


def with_live(draft: List[Centre], live: List[Centre]) -> List[Centre]:
    """The live centres with what the draft says about them, and the draft's new ones, so that approving never drops one by
    accident. The reviewer removes those that closed. Not for a draft that gives a list, even of one: that is complete."""
    if len(live) < 2:
        return draft
    merged = list(live)
    for each in filter(lambda one: one.address, draft):
        at = next((at for at, one in enumerate(merged) if same_place(each, one)), len(merged))
        old = merged[at] if at < len(merged) else Centre()
        merged[at:at + 1] = [Centre(each.address, each.phone or old.phone, each.email or old.email, each.area or old.area)]
    return merged


def is_complete(fields: Dict[str, Any]) -> bool:
    """A list of addresses, even with one or none in it, is every centre that should stay. Plain text is only what was found."""
    return isinstance(fields.get("address"), list)


def to_lines(centres: List[Centre]) -> Tuple[str, List[Centre]]:
    """The text of the form's box, and the centres that don't fit in it."""
    text = ""
    for at, each in enumerate(centres):
        place = each.address or (each.area if each.area != NO_AREA else "")
        line = " | ".join(part.replace("|", "/") for part in (place, each.phone, each.email)).rstrip(" |").strip()
        if len(text) + len(line) > FORM_CHARS:
            return text, centres[at:]
        text += f"{line}\n"
    return text.rstrip("\n"), []


def parse_lines(text: str) -> List[Centre]:
    """What the reviewer typed: address | phone | email. A planning area alone, such as BEDOK, can stand for the address."""
    centres = []
    for line in filter(str.strip, (text or "").splitlines()):
        parts = [part.strip() for part in line.split("|")]
        if EMAILS.fullmatch(parts[0]) or PHONES.fullmatch(parts[0]):
            parts.insert(0, "")  # no address
        if len(parts) == 2 and EMAILS.fullmatch(parts[1]):
            parts.insert(1, "")  # no phone
        if len(parts) > 3:
            raise ValueError(f'Write each centre as: address | phone | email. This line has too many parts: "{line.strip()[:80]}"')
        address, phone, email = parts + [""] * (3 - len(parts))
        if address.upper() in PLANNING_AREAS:
            centres.append(Centre("", phone, email, address.upper()))
        elif address or phone or email:
            centres.append(Centre(address, phone, email))
    return centres


def _look_up(addresses: List[str], seconds: Optional[float] = None) -> Dict[str, str]:
    """Areas from OneMap, for as many addresses as it answers in time."""
    found: Dict[str, str] = {}

    def run() -> None:
        service = PlanningAreaService()
        with ThreadPoolExecutor(8) as pool:
            for address, area in zip(addresses, pool.map(service.get_planning_area, addresses)):
                found[address] = area or ""

    worker = Thread(target=run, daemon=True)
    worker.start()
    worker.join(seconds or LOOKUP_SECONDS)
    return dict(found)


def add_areas(centres: List[Centre], known: List[Centre], seconds: Optional[float] = None) -> List[Centre]:
    """Each centre with its planning area. Only addresses that the reviewer added or changed are looked up, for `seconds` at most."""
    typed = {each.area for each in known if not each.address}  # old listings have areas such as "South East District"
    centres = [Centre("", each.phone, each.email, each.address) if each.address in typed else each for each in centres]
    areas = {_key(each.address): each.area for each in known if each.address and each.area not in ("", NO_AREA)}
    new = list(dict.fromkeys(each.address for each in centres if each.address and _key(each.address) not in areas))
    found = _look_up(new, seconds) if new else {}
    return [each._replace(area=each.area or areas.get(_key(each.address)) or found.get(each.address) or "") for each in centres]


def to_fields(centres: List[Centre], complete: bool = False) -> Dict[str, Any]:
    """The four Firestore fields: plain text for one centre, lists in the same order for several. `complete` gives lists in any
    case, for a draft that must not get live centres back."""
    if len(centres) < 2 and not complete:
        one = centres[0] if centres else Centre()
        return {"address": one.address, "phone": one.phone, "email": one.email, "planning_area": one.area or NO_AREA}
    fields: Dict[str, Any] = {name: [getattr(each, name) for each in centres] for name in ("address", "phone", "email")}
    fields = {name: values if any(values) or complete else "" for name, values in fields.items()}
    return {**fields, "planning_area": [each.area or NO_AREA for each in centres]}
