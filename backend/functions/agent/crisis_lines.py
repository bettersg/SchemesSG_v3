"""The crisis lines, with no imports, so the phone-number check and the eval can read them without
loading the agent's tools."""

# One source for the crisis skill text and the content-filter fallback in router.py.
# Numbers checked on official sites, Dec 2026: police.gov.sg, gov.sg, sos.org.sg,
# moh.gov.sg, msf.gov.sg. Partner E reviews the list and replies before production (#499).
# ponytail: call lines only; Police SMS 70999 and the SOS/Mindline WhatsApp lines
# need sms:/WhatsApp links in the UI, add them with that.
LINES_TO_TALK = "- Samaritans of Singapore (SOS): 1767\n- National Mindline: 1771\n"  # both answer day and night
CRISIS_LINES_TEXT = (
    "- Police: 999\n"
    "- Ambulance (SCDF): 995\n"
    f"{LINES_TO_TALK}"
    "- National Anti-Violence and Sexual Harassment Helpline: 1800-777-0000"
)
