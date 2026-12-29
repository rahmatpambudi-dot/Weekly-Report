"""
Regenerate data_embed.js from the 3 source dashboards:
  - Productivity NDC-RDC   (rahmatpambudi-dot/Productivity)
  - Insentif 2026          (rahmatpambudi-dot/Insentif)
  - LK Internal Fleet      (heylilyloops/lk-internal-fleet-dashboard)

Run with: python3 scripts/generate_data_embed.py
Writes data_embed.js in the repo root.
"""
import os
import re
import json
import time
import urllib.request
from collections import defaultdict

# ---- source URLs ----
PROD_JSON_URL = "https://raw.githubusercontent.com/rahmatpambudi-dot/Productivity/main/data_monthly.json"
INSENTIF_HTML_URL = "https://raw.githubusercontent.com/rahmatpambudi-dot/Insentif/main/dashboard_insentif_2026.html"
FLEET_HTML_URL = "https://raw.githubusercontent.com/heylilyloops/lk-internal-fleet-dashboard/main/index.html"
PROD_RAW_SITE_URLS = {
    "JABABEKA": "https://raw.githubusercontent.com/rahmatpambudi-dot/Productivity/main/data_JABABEKA.json",
    "CIKUPA":   "https://raw.githubusercontent.com/rahmatpambudi-dot/Productivity/main/data_CIKUPA.json",
    "SDA":      "https://raw.githubusercontent.com/rahmatpambudi-dot/Productivity/main/data_SDA.json",
    "TALLO":    "https://raw.githubusercontent.com/rahmatpambudi-dot/Productivity/main/data_TALLO.json",
    "TAMORA":   "https://raw.githubusercontent.com/rahmatpambudi-dot/Productivity/main/data_TAMORA.json",
}

# SDC Timur & Barat: separate daily files published by the Productivity dashboard
# (scripts/sdc_timur.py there). Kept separate from NDC/RDC numbers, same as the source.
SDC_URLS = {
    "TIMUR": "https://raw.githubusercontent.com/rahmatpambudi-dot/Productivity/main/data_SDC_TIMUR.json",
    "BARAT": "https://raw.githubusercontent.com/rahmatpambudi-dot/Productivity/main/data_SDC_BARAT.json",
}
# Fields of the source's daily rows that the Weekly Report uses.
SDC_KEYS = ["ti", "te", "dc", "ds", "do", "sh", "sm", "ct", "cd", "cp", "ol", "oc", "mp", "hn", "hk"]

KEEP_INSENTIF_SITES = {"JBBK", "CKP", "SDA"}
MONTH_SHORT_ID = {'01': 'Jan', '02': 'Feb', '03': 'Mar', '04': 'Apr', '05': 'Mei', '06': 'Jun',
                  '07': 'Jul', '08': 'Agu', '09': 'Sep', '10': 'Okt', '11': 'Nov', '12': 'Des'}
SCOPE_AREAS = ['Jawa Barat', 'Lampung', 'Jawa Timur']


# Local copies of the source repos, freshly rebuilt straight from Google Sheets by the
# workflow (see .github/workflows/update-data-embed.yml). If a local file is missing
# (e.g. running this script by hand), we fall back to the published file on GitHub.
SOURCES_DIR = os.environ.get("SOURCES_DIR", "sources")
LOCAL_MAP = {
    "rahmatpambudi-dot/Productivity/main/": "prod/",
    "rahmatpambudi-dot/Insentif/main/": "insentif/",
    "heylilyloops/lk-internal-fleet-dashboard/main/": "silk/",
}


def fetch(url, use_local=True):
    for repo_path, local_dir in LOCAL_MAP.items():
        if use_local and repo_path in url:
            local = os.path.join(SOURCES_DIR, local_dir, url.split(repo_path, 1)[1])
            if os.path.isfile(local):
                print(f"  [local] {local}")
                with open(local, encoding="utf-8") as f:
                    return f.read()
    last_err = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "data-embed-generator"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                print(f"  [github] {url}")
                return resp.read().decode("utf-8")
        except Exception as e:
            last_err = e
            time.sleep(10 * (attempt + 1))
    raise last_err


def extract_const(content, name):
    """Extract a JS const array/object literal by name using bracket counting
    (handles nested brackets/strings that regex can't reliably match)."""
    marker = f"const {name}"
    idx = content.index(marker)
    eq_idx = content.index('=', idx)
    start = eq_idx + 1
    while content[start] in ' \n\t':
        start += 1
    open_ch = content[start]
    close_ch = ']' if open_ch == '[' else '}'
    depth = 0
    i = start
    in_str = False
    str_ch = ''
    escape = False
    while i < len(content):
        ch = content[i]
        if in_str:
            if escape:
                escape = False
            elif ch == '\\':
                escape = True
            elif ch == str_ch:
                in_str = False
        else:
            if ch in ('"', "'"):
                in_str = True
                str_ch = ch
            elif ch == open_ch:
                depth += 1
            elif ch == close_ch:
                depth -= 1
                if depth == 0:
                    return content[start:i + 1]
        i += 1
    raise ValueError(f"Unbalanced brackets for {name}")


def load_checked(url, parse, label):
    """Load a source and parse it. If the freshly rebuilt LOCAL copy parses to empty
    (a Sheets read that 'succeeded' but returned nothing, e.g. 2026-12-03 SILK RAW = []),
    fall back to the published file on GitHub instead of crashing or publishing blanks."""
    content = fetch(url)
    data = parse(content)
    if not data:
        print(f"::warning::{label}: hasil rebuild lokal kosong, pakai versi yang sudah publish di GitHub")
        content = fetch(url, use_local=False)
        data = parse(content)
        if not data:
            raise SystemExit(f"::error::{label}: data kosong di rebuild lokal DAN versi publish")
    return content, data


def extract_js_object_literal(raw):
    """Convert a JS object literal with single-quoted keys/values into valid JSON."""
    fixed = re.sub(r"'([^']*)'", r'"\1"', raw)
    fixed = re.sub(r',\s*\}', '}', fixed)
    return json.loads(fixed)


def safe_float(v):
    try:
        return float(v)
    except (TypeError, ValueError):
        return 0.0


def build_sdc(region, url):
    """Compact one SDC region file: per site per day, the source's daily fields plus the fleet
    status counted from the per-nopol strings ('.'=not in fleet, N=NA, I=idle, digit=trips that day).
    Plate numbers are not embedded."""
    _, d = load_checked(url, lambda c: (lambda j: j if j.get("daily") and j.get("sites") else None)(json.loads(c)),
                        f"Productivity data_SDC_{region}.json")
    idx = {k: i + 2 for i, k in enumerate(d["keys"])}
    days = defaultdict(lambda: [0] * (len(SDC_KEYS) + 5))
    for r in d["daily"]:
        row = days[(r[0], r[1])]
        for i, k in enumerate(SDC_KEYS):
            row[i] = r[idx[k]]
        row[-1] = 1  # has LC data that day
    n = len(SDC_KEYS)
    for f in d["fleet"]:
        for i, c in enumerate(f["d"]):
            if c == '.':
                continue
            row = days[(f["s"], i)]
            row[n] += 1                      # asset
            if c == 'N':
                row[n + 1] += 1              # na
            elif c != 'I':
                row[n + 2] += 1              # util
                row[n + 3] += int(c)         # rit
    return {
        "timestamp": d["timestamp"], "date0": d["date0"], "days": d["days"], "mpp_start": d["mpp_start"],
        "sites": [{k: x.get(k) for k in ("key", "start", "last", "roster", "nocin")} for x in d["sites"]],
        "keys": SDC_KEYS + ["asset", "na", "util", "rit", "has"],
        "daily": [[k[0], k[1]] + v for k, v in sorted(days.items())],
    }


# Mirrors SAVING_SCOPE / isScopeRow() in the SILK dashboard. Read from SILK itself in main(),
# so a scope change there is followed automatically.
def is_scope_row(r, scope):
    areas = scope.get(r[0]) or []
    # Lampung is a jalur (r[2]); its area is 'Sumatera Bagian Selatan'
    return ('Lampung' in areas and r[2] == 'Lampung') or r[1] in areas


def main():
    print("Fetching Productivity data...")
    _, prod = load_checked(PROD_JSON_URL, lambda c: (lambda d: d if d.get("monthly") else None)(json.loads(c)),
                           "Productivity data_monthly.json")
    PROD_DATA = {"timestamp": prod["timestamp"], "monthly": prod["monthly"]}
    print(f"  PROD_DATA: {PROD_DATA['timestamp']}, {len(PROD_DATA['monthly'])} rows")

    # ---- per-jalur breakdown by delivery type (td): Demand DO Customer, Store CBM,
    # Trip Customer/Store/Satelite/Hub. Pulled from the per-site raw trip-level JSON
    # files (data_<SITE>.json), not the pre-aggregated data_monthly.json, since only
    # the raw files carry the per-trip 'td' (delivery type) classification.
    # NOTE: "Demand DO Customer" combines td 'customer' + 'customer via hub' (per
    # user confirmation). The 4 Trip-count metrics use a straight 1:1 td match
    # (Trip Hub = td=='hub' only, does NOT include 'customer via hub').
    print("Fetching Productivity per-site raw data (for Demand/Trip breakdown)...")
    td_agg = defaultdict(lambda: {"doCustomer": 0.0, "storeCbm": 0.0, "tripCustomer": 0,
                                   "tripStore": 0, "tripSatelite": 0, "tripHub": 0})
    for site_key, url in PROD_RAW_SITE_URLS.items():
        _, site_raw = load_checked(url, lambda c: (lambda d: d if d.get("rows") else None)(json.loads(c)),
                                   f"Productivity data_{site_key}.json")
        site_map = site_raw["maps"]["site"]
        td_map = site_raw["maps"]["td"]
        for r in site_raw["rows"]:
            site_name = site_map[r["site"]]
            month = r["date"][:7]
            td = td_map[r["td"]]
            key = (site_name, month)
            if td in ("customer", "customer via hub"):
                td_agg[key]["doCustomer"] += safe_float(r["do"])
            if td == "store":
                td_agg[key]["storeCbm"] += safe_float(r["cbm"])
                td_agg[key]["tripStore"] += 1
            if td == "customer":
                td_agg[key]["tripCustomer"] += 1
            if td == "satelite":
                td_agg[key]["tripSatelite"] += 1
            if td == "hub":
                td_agg[key]["tripHub"] += 1
        print(f"  {site_key}: {len(site_raw['rows'])} raw rows")

    merged = 0
    for row in PROD_DATA["monthly"]:
        key = (row["site"], row["month"])
        extra = td_agg.get(key)
        if extra:
            row["doCustomer"] = round(extra["doCustomer"])
            row["storeCbm"] = round(extra["storeCbm"], 1)
            row["tripCustomer"] = extra["tripCustomer"]
            row["tripStore"] = extra["tripStore"]
            row["tripSatelite"] = extra["tripSatelite"]
            row["tripHub"] = extra["tripHub"]
            merged += 1
        else:
            row["doCustomer"] = row["storeCbm"] = 0
            row["tripCustomer"] = row["tripStore"] = row["tripSatelite"] = row["tripHub"] = 0
    print(f"  merged Demand/Trip breakdown into {merged}/{len(PROD_DATA['monthly'])} monthly rows")

    print("Fetching SDC data...")
    SDC_DATA = {}
    for region, url in SDC_URLS.items():
        # An SDC problem must not block the NDC/RDC update.
        try:
            SDC_DATA[region] = build_sdc(region, url)
            print(f"  SDC {region}: {len(SDC_DATA[region]['sites'])} site, {len(SDC_DATA[region]['daily'])} site-hari")
        except (Exception, SystemExit) as e:
            print(f"::warning::SDC {region} gagal dibaca, bagian SDC {region} kosong: {e}")

    print("Fetching Insentif data...")
    ins_html, all_mpp_raw = load_checked(INSENTIF_HTML_URL, lambda c: json.loads(extract_const(c, "ALL_MPP")),
                                         "Insentif ALL_MPP")
    ins_month_keys = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"]
    INS_DATA = []
    for r in all_mpp_raw:
        if r.get("site") not in KEEP_INSENTIF_SITES:
            continue
        row = {"nik": r["nik"], "name": r["name"], "site": r["site"], "role": r["role"], "total": r["total"]}
        for m in ins_month_keys:
            row[m] = r.get(m, 0)
        INS_DATA.append(row)
    print(f"  INS_DATA: {len(INS_DATA)} rows (JBBK/CKP/SDA)")

    # INSIGHT_DATA: monthly MoM/YoY efficiency comparison, used by the Efisiensi MoM/YoY section
    INSIGHT_DATA = json.loads(extract_const(ins_html, "INSIGHT_DATA"))
    print(f"  INSIGHT_DATA: {len(INSIGHT_DATA)} months")

    # DAILY_INS_DATA: per-day insentif/trip/DO/DP for JBBK/CKP/SDA, used for the adaptive
    # (daily vs monthly) Trend Insentif chart when a short date range is selected.
    daily_raw = json.loads(extract_const(ins_html, "DAILY"))
    DAILY_INS_DATA = []
    for site in KEEP_INSENTIF_SITES:
        for date, v in daily_raw.get(site, {}).items():
            DAILY_INS_DATA.append({
                "site": site, "date": date, "trips": v["trips"], "do": v["do_"],
                "dp": v["dp"], "ujp": v["ujp"], "ins": v["ins"], "cbm": v["cbm"],
            })
    DAILY_INS_DATA.sort(key=lambda r: (r["site"], r["date"]))
    print(f"  DAILY_INS_DATA: {len(DAILY_INS_DATA)} rows")

    print("Fetching Fleet data...")
    fleet_html, raw = load_checked(FLEET_HTML_URL, lambda c: json.loads(extract_const(c, "RAW")),
                                   "SILK RAW (fleet internal)")
    # RAW columns: [site,area,jalur,ci,ce,armada,del_type,del_date,do,cbm,lt_ow,ujp,mpp,sewa,kap,owner]
    # RAW = trips fulfilled by internal (company-owned) fleet.
    ext_agg = json.loads(extract_const(fleet_html, "EXT_AGG"))
    ext_jalur = json.loads(extract_const(fleet_html, "EXT_JALUR"))
    # EXT_AGG = trips fulfilled by external (rented) fleet, already aggregated per site/date/area.

    fleet_agg = defaultdict(lambda: [0, 0.0])
    # Saving follows SILK's calcKpi(): apple-to-apple, so Cost Int only counts trips that have an
    # external benchmark rate (ce). "S" = saving scope areas, "A" = all areas with a benchmark.
    saving_scope = extract_js_object_literal(extract_const(fleet_html, "SAVING_SCOPE"))
    if not isinstance(saving_scope, dict) or not saving_scope:
        raise SystemExit("::error::SAVING_SCOPE SILK tidak terbaca")
    # [trips, ci, tripsA, ciA, ceA, tripsS, ciS, ceS]
    cost_agg = defaultdict(lambda: [0, 0.0, 0, 0.0, 0.0, 0, 0.0, 0.0])
    for r in raw:
        site, date, cbm, ci, ce = r[0], r[7], r[9] or 0, r[3] or 0, r[4] or 0
        key = (site, date)
        fleet_agg[key][0] += 1
        fleet_agg[key][1] += cbm
        ca = cost_agg[key]
        ca[0] += 1
        ca[1] += ci
        if ce:
            ca[2] += 1
            ca[3] += ci
            ca[4] += ce
            if is_scope_row(r, saving_scope):
                ca[5] += 1
                ca[6] += ci
                ca[7] += ce

    FLEET_DATA = sorted(
        [{"site": k[0], "date": k[1], "trips": v[0], "cbm": round(v[1], 1)} for k, v in fleet_agg.items()],
        key=lambda x: (x["site"], x["date"])
    )
    FLEET_COST_DATA = sorted(
        [{"site": k[0], "date": k[1], "trips": v[0], "costInt": round(v[1]), "costExt": round(v[4]),
          "tripsA": v[2], "costIntA": round(v[3]), "tripsS": v[5], "costIntS": round(v[6]), "costExtS": round(v[7])}
         for k, v in cost_agg.items()],
        key=lambda x: (x["site"], x["date"])
    )
    print(f"  FLEET_DATA: {len(FLEET_DATA)} rows, up to {max(r['date'] for r in FLEET_DATA)}")

    # EXT_FLEET_DATA: external-fleet trips per site/date, summed across ALL destination areas
    # (no area filter needed here since this is a per-site total, not per-area like area_contrib).
    ext_fleet_agg = defaultdict(lambda: [0, 0.0])
    for e in ext_agg:
        key = (e['site'], e['date'])
        ext_fleet_agg[key][0] += e.get('trips', 0) or 0
        ext_fleet_agg[key][1] += e.get('cbm', 0) or 0

    EXT_FLEET_DATA = sorted(
        [{"site": k[0], "date": k[1], "trips": v[0], "cbm": round(v[1], 1)} for k, v in ext_fleet_agg.items()],
        key=lambda x: (x["site"], x["date"])
    )
    print(f"  EXT_FLEET_DATA: {len(EXT_FLEET_DATA)} rows")

    # ---- trend: 2025 vs 2026 monthly trip totals ----
    trip2025 = json.loads(extract_const(fleet_html, "TRIP2025"))
    m2025 = defaultdict(int)
    for r in trip2025:
        m2025[r["date"][:7]] += r["trips"]
    m2026 = defaultdict(int)
    for r in raw:
        m2026[r[7][:7]] += 1
    months_2026 = sorted(m2026.keys())
    labels = [MONTH_SHORT_ID[m[5:7]] for m in months_2026]
    data2026 = [m2026[m] for m in months_2026]
    data2025 = [m2025.get(f"2025-{m[5:7]}", 0) for m in months_2026]

    # ---- area_contrib: internal vs external per area, scoped per site (matches dashboard's own logic) ----
    # NOTE: pinned to a fixed date window (AREA_CONTRIB_DATE_FROM..TO) so it matches the SILK
    # dashboard's "Kontribusi Internal per Area" snapshot exactly. SILK computes this section using
    # whatever date filter is active on its page, not a full-year cumulative — so to stay in sync this
    # is pinned rather than rolling. The window is now derived automatically (see below).
    # Automatic window: month-to-date, i.e. the 1st of the latest data month up to the latest
    # trip date in the data. It rolls forward by itself every day/month, no manual edit needed.
    # (Assumption: SILK's snapshot is month-to-date. If SILK's filter differs, only these two
    # lines need to change.)
    AREA_CONTRIB_DATE_TO = max(r[7] for r in raw)
    AREA_CONTRIB_DATE_FROM = AREA_CONTRIB_DATE_TO[:7] + "-01"

    ALL_FLEET_SITES = ['AHI Jababeka', 'HCI Jababeka', 'HCI Cikupa', 'Corp Sidoarjo',
                        'IND Jababeka', 'Corp Tamora', 'Corp Tallo']

    def in_window(date_str):
        return AREA_CONTRIB_DATE_FROM <= date_str <= AREA_CONTRIB_DATE_TO

    def scope_sites_for_area(area):
        # SILK's scopeSitesForArea() no longer gates by SAVING_SCOPE (see its own comment:
        # "nggak di-gate ke SAVING_SCOPE lagi") — it uses ALL_SITES regardless of area, and lets the
        # row/entry's own area/jalur field do the area filtering. We mirror that here, keeping only
        # the Retail-segment filter (exclude 'IND Jababeka').
        return [site for site in ALL_FLEET_SITES if site != 'IND Jababeka']

    area_contrib = []
    for area in SCOPE_AREAS:
        sites = scope_sites_for_area(area)
        if area == 'Lampung':
            internal = sum(1 for r in raw if r[0] in sites and r[2] == 'Lampung' and in_window(r[7]))
            external = sum(e['trips'] for e in ext_jalur if e['site'] in sites and e.get('jalur') == 'Lampung' and in_window(e.get('date', '')))
        else:
            internal = sum(1 for r in raw if r[0] in sites and r[1] == area and in_window(r[7]))
            external = sum(e['trips'] for e in ext_agg if e['site'] in sites and e.get('area') == area and in_window(e.get('date', '')))
        area_contrib.append({"area": area, "internal": internal, "external": external})

    SUPPORT_LK_DATA = {
        "trend": {"labels": labels, "data2025": data2025, "data2026": data2026,
                  "total2025": sum(data2025), "total2026": sum(data2026)},
        "area_contrib": area_contrib
    }
    print("  SUPPORT_LK_DATA area_contrib:", area_contrib)

    out = [
        "const PROD_DATA = " + json.dumps(PROD_DATA, separators=(', ', ': ')) + ";",
        "const INS_DATA = " + json.dumps(INS_DATA, separators=(', ', ': ')) + ";",
        "const INSIGHT_DATA = " + json.dumps(INSIGHT_DATA, separators=(', ', ': ')) + ";",
        "const DAILY_INS_DATA = " + json.dumps(DAILY_INS_DATA, separators=(', ', ': ')) + ";",
        "const FLEET_DATA = " + json.dumps(FLEET_DATA, separators=(', ', ': ')) + ";",
        "const EXT_FLEET_DATA = " + json.dumps(EXT_FLEET_DATA, separators=(', ', ': ')) + ";",
        "const FLEET_COST_DATA = " + json.dumps(FLEET_COST_DATA, separators=(', ', ': ')) + ";",
        "const SUPPORT_LK_DATA = " + json.dumps(SUPPORT_LK_DATA, separators=(', ', ': ')) + ";",
        "const SDC_DATA = " + json.dumps(SDC_DATA, separators=(',', ':')) + ";",
    ]

    with open("data_embed.js", "w") as f:
        f.write("\n".join(out) + "\n")
    print("\nWrote data_embed.js")


if __name__ == "__main__":
    main()
