"""Look up which town a postal code is in, so chat doesn't guess: half its guesses were wrong (#405)."""

import re
from concurrent.futures import ThreadPoolExecutor, wait

from new_scheme.onemap import PlanningAreaService


# Six digits on their own, but not an amount ($120000) or a map position (1.352083).
POSTAL_CODE = re.compile(r"(?<!\d\.)(?<![\d$])\d{6}(?!\d)")
LOOKUP_TIMEOUT_S = 5


def town_of(postal_code: str) -> str | None:
    """OneMap's planning area. None when it has no such postal code, is down or takes too long: the turn goes on."""
    # shortcut: logs in to OneMap every time (0.6s of about 1.8s), keep the login for a day if this gets common.
    pool = ThreadPoolExecutor(1)
    lookup = pool.submit(lambda: PlanningAreaService().get_planning_area(postal_code))
    wait([lookup], timeout=LOOKUP_TIMEOUT_S)
    pool.shutdown(wait=False)
    return lookup.result() if lookup.done() else None
