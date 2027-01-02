"""Tell the agent which town a postal code is in, so it doesn't guess: half its guesses were wrong (#405)."""

import re
from concurrent.futures import ThreadPoolExecutor, wait

from langchain_core.messages import SystemMessage
from new_scheme.onemap import PlanningAreaService


POSTAL_CODE = re.compile(r"(?<![\d$])\d{6}(?!\d)")
LOOKUP_TIMEOUT_S = 5


def _town(code: str) -> str | None:
    # shortcut: logs in to OneMap for every code (0.6s of about 1.8s), keep the login for a day if this gets common.
    return PlanningAreaService().get_planning_area(code)


def postal_code_note(text: str) -> list[SystemMessage]:
    """OneMap's town for each postal code in the message, to put after it. Later turns then know it too.

    Empty when there is no postal code. When OneMap is slow or down the note says so, and the turn goes on.
    """
    codes = list(dict.fromkeys(POSTAL_CODE.findall(text)))[:3]
    if not codes:
        return []
    pool = ThreadPoolExecutor(len(codes))
    lookups = {code: pool.submit(_town, code) for code in codes}
    wait(lookups.values(), timeout=LOOKUP_TIMEOUT_S)
    pool.shutdown(wait=False)
    towns = {code: lookup.result() if lookup.done() else None for code, lookup in lookups.items()}
    return [
        SystemMessage(
            " ".join(
                f"OneMap lists postal code {code} in {town}." if town else f"OneMap gave no town for {code}."
                for code, town in towns.items()
            )
        )
    ]
