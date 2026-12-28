# /// script
# dependencies = ["requests"]
# ///
"""Validate Singapore addresses and get each URA planning area via OneMap, as the production pipeline does.

usage: pa_lookup.py "address" ...   (reads ONEMAP_* from $SSG_ENV or backend/functions/.env.prod; never prints them)
"""
import os
import re
import sys
from pathlib import Path
import requests

env_file = os.environ.get("SSG_ENV") or Path(__file__).resolve().parents[3] / "backend" / "functions" / ".env.prod"
env = {k: v.strip().strip("\"'") for k, v in (l.strip().split("=", 1) for l in open(env_file) if l.startswith("ONEMAP_"))}
tok = requests.post("https://www.onemap.gov.sg/api/auth/post/getToken", timeout=10,
                    json={"email": env["ONEMAP_EMAIL"], "password": env["ONEMAP_EMAIL_PASSWORD"]}).json()["access_token"]
auth = {"Authorization": tok}
for addr in sys.argv[1:]:
    m = re.search(r"\b(\d{6})\b", addr)
    res = requests.get("https://www.onemap.gov.sg/api/common/elastic/search", headers=auth, timeout=10,
                       params={"searchVal": m.group(1) if m else addr, "returnGeom": "Y", "getAddrDetails": "Y",
                               "pageNum": 1}).json().get("results", [])
    if not res:
        print(f"NOT FOUND | {addr}")
        continue
    r = res[0]
    pa = requests.get("https://www.onemap.gov.sg/api/public/popapi/getPlanningarea", headers=auth, timeout=10,
                      params={"latitude": r["LATITUDE"], "longitude": r["LONGITUDE"]}).json()
    print(f"{pa[0].get('pln_area_n') if pa else '?'} | OneMap: {r['ADDRESS']} | input: {addr}")
