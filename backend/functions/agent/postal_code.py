"""Tell the agent which town a postal code is in, so it doesn't guess: half its guesses were wrong (#405)."""

import re
from concurrent.futures import ThreadPoolExecutor, wait

from langchain_core.messages import SystemMessage
from new_scheme.onemap import PlanningAreaService


# Six digits on their own, but not an amount ($120000) or a map position (1.352083).
POSTAL_CODE = re.compile(r"(?<!\d\.)(?<![\d$])\d{6}(?!\d)")
LOOKUP_TIMEOUT_S = 5


def _town(code: str) -> str | None:
    # shortcut: logs in to OneMap for every code (0.6s of about 1.8s), keep the login for a day if this gets common.
    return PlanningAreaService().get_planning_area(code)


def postal_code_note(text: str) -> list[SystemMessage]:
    """OneMap's town for each postal code in the message, to put after it. Later turns then know it too.

    Empty when there is no postal code. When OneMap has no town, is down or takes too long, the note says so: without it,
    chat went back to guessing.
    """
    codes = list(dict.fromkeys(POSTAL_CODE.findall(text)))[:3]
    if not codes:
        return []
    pool = ThreadPoolExecutor(len(codes))
    lookups = {code: pool.submit(_town, code) for code in codes}
    wait(lookups.values(), timeout=LOOKUP_TIMEOUT_S)
    pool.shutdown(wait=False)
    towns = {code: lookup.result() if lookup.done() else None for code, lookup in lookups.items()}
    notes = [
        f"If {code} is the postal code of an address they gave, it is in {town} (from OneMap). If it is a case number, "
        "a reference or an amount, it says nothing about where they are: do not use or mention its town."
        if town
        else f"OneMap gave no town for {code}. If it is the postal code of an address they gave, do not guess its "
        "town: ask for it."
        for code, town in towns.items()
    ]
    return [SystemMessage(" ".join(notes))]
