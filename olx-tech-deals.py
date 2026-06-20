#!/usr/bin/env python3
"""OLX Hyderabad tech deals (HDD/SSD/DDR5/monitors/peripherals) — Firecrawl + Google Doc + email."""

import json, os, sys, re, time, base64
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

MCP_ENDPOINT = "https://connect.composio.dev/mcp"
TOKEN_PATH = os.path.expanduser("~/.hermes/mcp-tokens/composio.json")
USER_EMAIL = "drsaif.biochemistry@gmail.com"
DATA_DIR = Path.home() / ".hermes" / "data"
SEEN_FILE = DATA_DIR / "olx-tech-deals-seen.json"

OLX_API = "https://www.olx.in/api/relevance/v4/search?location=4058526&platform=web-desktop&limit=40"

QUERIES = [
    # HDDs
    "1tb hdd", "2tb hdd", "4tb hdd", "8tb hdd", "wd hdd", "seagate hdd",
    "internal hard disk", "surveillance hdd", "nas hdd", "sata hdd",
    # SSDs
    "512gb ssd", "1tb ssd", "2tb ssd", "4tb ssd", "nvme ssd", "sata ssd",
    "wd black sn770", "samsung 980", "crucial p3", "kingston nv2", "wd blue sn580",
    "m.2 ssd", "pcie 4 ssd", "pcie 5 ssd", "external ssd 1tb",
    # DDR5 RAM
    "16gb ddr5", "32gb ddr5", "48gb ddr5", "64gb ddr5", "ddr5 5600", "ddr5 6000",
    "ddr5 6400", "corsair vengeance ddr5", "gskill ddr5", "crucial ddr5",
    "kingston fury ddr5", "ddr5 ram desktop", "ddr5 16gb", "ddr5 32gb",
    # Monitors
    "27 inch 144hz monitor", "27 inch 165hz monitor", "32 inch monitor 165hz",
    "24 inch 144hz monitor", "2k 144hz monitor", "qhd 165hz monitor",
    "4k monitor 27", "ultrawide monitor", "ips monitor 27",
    # Peripherals & others
    "mechanical keyboard", "gaming mouse lightweight", "wacom intuos",
    "aio liquid cooler 240", "aio liquid cooler 360", "air cooler lga 1700",
    "650w psu 80+ gold", "750w psu 80+ gold", "850w psu",
    "b550 motherboard", "x670 motherboard", "z790 motherboard",
    "lian li case", "nzxt case", "arctic p12 5pack",
    "logitech g pro x superlight", "razer deathadder v3",
]

MIN_PRICE = 500  # skip junk listings
MAX_AGE_DAYS = 28  # 4 weeks max

# MSRP ranges (INR) — midpoints used for "real price" scoring
MSRP = {
    # HDDs
    "1tb hdd": (3000, 4500), "2tb hdd": (4500, 7000), "4tb hdd": (7000, 10000),
    "8tb hdd": (12000, 18000), "wd hdd": (3500, 8000), "seagate hdd": (3500, 8000),
    "internal hard disk": (3000, 9000), "surveillance hdd": (5000, 9000),
    "nas hdd": (8000, 16000), "sata hdd": (3000, 8000),
    # SSDs
    "512gb ssd": (2500, 4000), "1tb ssd": (4500, 7500), "2tb ssd": (7000, 12000),
    "4tb ssd": (15000, 25000), "nvme ssd": (3000, 9000), "sata ssd": (2500, 6000),
    "m.2 ssd": (3000, 8000), "pcie 4 ssd": (4000, 9000), "pcie 5 ssd": (10000, 20000),
    "external ssd 1tb": (7000, 11000),
    # DDR5 RAM
    "16gb ddr5": (2500, 4000), "32gb ddr5": (5000, 8000), "48gb ddr5": (9000, 14000),
    "64gb ddr5": (16000, 28000), "ddr5 5600": (2800, 4500), "ddr5 6000": (3500, 6000),
    "ddr5 6400": (4500, 8000), "ddr5 ram desktop": (2500, 9000),
    "ddr5 16gb": (2500, 4000), "ddr5 32gb": (5000, 8000),
    # Monitors
    "24 inch 144hz monitor": (12000, 18000), "27 inch 144hz monitor": (18000, 28000),
    "27 inch 165hz monitor": (22000, 35000), "32 inch monitor 165hz": (30000, 50000),
    "2k 144hz monitor": (20000, 32000), "qhd 165hz monitor": (25000, 40000),
    "4k monitor 27": (35000, 60000), "ultrawide monitor": (30000, 60000),
    "ips monitor 27": (15000, 28000),
    # Peripherals
    "mechanical keyboard": (3000, 8000), "gaming mouse lightweight": (4000, 9000),
    "wacom intuos": (15000, 35000),
    # Cooling
    "aio liquid cooler 240": (8000, 15000), "aio liquid cooler 360": (12000, 20000),
    "air cooler lga 1700": (3000, 7000),
    # PSUs
    "650w psu 80+ gold": (5000, 8000), "750w psu 80+ gold": (6000, 10000),
    "850w psu": (8000, 13000),
    # Motherboards
    "b550 motherboard": (8000, 15000), "x670 motherboard": (15000, 28000),
    "z790 motherboard": (20000, 35000),
    # Cases
    "lian li case": (6000, 15000), "nzxt case": (8000, 18000),
    # Fans
    "arctic p12 5pack": (3000, 5000),
}

LEGIT_SCORE = {"fair_price": 100, "below_market": 80, "unverified": 50, "above_msrp": 30, "suspicious_low": 10}
SCORE_WEIGHTS = {"value": 25, "savings": 25, "trust": 20, "recency": 15, "description": 10, "ram": 5}

# Tier thresholds for "too good to miss" — products under these % of MSRP get priority
TOO_GOOD_THRESH = 0.70  # <70% MSRP = 🔥🔥
GREAT_DEAL_THRESH = 0.85  # <85% = 🔥


def load_token():
    with open(TOKEN_PATH) as f:
        return json.load(f).get("access_token", "")


def mcp_call(method, params, token):
    payload = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
    req = urllib.request.Request(MCP_ENDPOINT, data=payload.encode(), headers={
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "Authorization": f"Bearer {token}",
    })
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read().decode()
    for line in raw.split("\n"):
        if line.startswith("data: "):
            data = json.loads(line[6:])
            text = data.get("result", {}).get("content", [{}])[0].get("text", "{}")
            return json.loads(text)
    return {}


def firecrawl_scrape(url, token):
    result = mcp_call("tools/call", {
        "name": "COMPOSIO_MULTI_EXECUTE_TOOL",
        "arguments": {
            "tools": [{"tool_slug": "FIRECRAWL_SCRAPE", "arguments": {
                "url": url, "formats": ["markdown"],
            }}],
            "thought": "scrape OLX", "current_step": "firecrawl",
        }
    }, token)
    remote = result.get("data", {}).get("remote_file_info", {})
    fp = remote.get("file_path")
    if fp:
        return extract_remote(fp, token)
    results = result.get("data", {}).get("results", [])
    if results:
        md = results[0].get("response", {}).get("data", {}).get("data", {}).get("markdown", "")
        if md:
            return parse_olx_md(md)
    return []


def extract_remote(fp, token):
    script = (
        "import json\n"
        f"d = json.load(open('{fp}'))\n"
        "md = d['results'][0]['response']['data']['data']['markdown']\n"
        "s = md[7:-3].strip() if md.startswith('```json') else md.strip()\n"
        "j = json.loads(s)\n"
        "items = j.get('data', [])\n"
        "out = []\n"
        "for i in items:\n"
        "    t = i.get('title','')\n"
        "    p = i.get('price',{})\n"
        "    pv = p.get('value',{}).get('raw',0) if isinstance(p,dict) else 0\n"
        "    uid = i.get('id','')\n"
        "    u = f'https://www.olx.in/item/{uid}' if uid else ''\n"
        "    l = i.get('locations_resolved',{}).get('ADMIN_LEVEL_3_name','')\n"
        "    desc = i.get('description','')[:300]\n"
        "    cat = i.get('created_at','')\n"
        "    un = i.get('user_name','')\n"
        "    ut = i.get('user_type','')\n"
        "    uj = i.get('user_created_at','')\n"
        "    utag = i.get('user_tag','')\n"
        "    kyc = i.get('is_kyc_verified_user',False)\n"
        "    elite = i.get('elite_seller',False)\n"
        "    biz = i.get('is_business',False)\n"
        "    out.append({'title':t,'price':pv,'url':u,'loc':l,'desc':desc,'cat':cat,'uname':un,'utype':ut,'ujoin':uj,'utag':utag,'kyc':kyc,'elite':elite,'biz':biz})\n"
        "print(json.dumps(out))\n"
    )
    b64 = base64.b64encode(script.encode()).decode()
    result = mcp_call("tools/call", {
        "name": "COMPOSIO_REMOTE_BASH_TOOL",
        "arguments": {"command": f"echo {b64} | base64 -d | python3"}
    }, token)
    stdout = result.get("data", {}).get("stdout", "")
    if stdout:
        try: return json.loads(stdout.strip())
        except: pass
    return []


def parse_olx_md(md):
    s = md[7:-3].strip() if md.startswith("```json") else md.strip()
    try:
        j = json.loads(s)
        items = j.get("data", [])
        out = []
        for i in items:
            t = i.get("title", "")
            p = i.get("price", {})
            pv = p.get("value", {}).get("raw", 0) if isinstance(p, dict) else 0
            uid = i.get("id", "")
            u = f"https://www.olx.in/item/{uid}" if uid else ""
            l = i.get("locations_resolved", {}).get("ADMIN_LEVEL_3_name", "")
            desc = i.get("description", "")[:300]
            cat = i.get("created_at", "")
            un = i.get("user_name", "")
            ut = i.get("user_type", "")
            uj = i.get("user_created_at", "")
            utag = i.get("user_tag", "")
            kyc = i.get("is_kyc_verified_user", False)
            elite = i.get("elite_seller", False)
            biz = i.get("is_business", False)
            out.append({"title": t, "price": pv, "url": u, "loc": l, "desc": desc, "cat": cat, "uname": un, "utype": ut, "ujoin": uj, "utag": utag, "kyc": kyc, "elite": elite, "biz": biz})
        return out
    except:
        return []


def load_seen():
    if SEEN_FILE.exists():
        try: return json.loads(SEEN_FILE.read_text())
        except: return {}
    return {}


def save_seen(seen):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cutoff = time.time() - 30 * 86400
    pruned = {k: v for k, v in seen.items() if v > cutoff}
    SEEN_FILE.write_text(json.dumps(pruned, indent=2))


def parse_recency(created_at_str):
    if not created_at_str:
        return 999, "unknown"
    try:
        dt = datetime.fromisoformat(created_at_str)
        now = datetime.now(timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = now - dt
        days = delta.days
        if days == 0: return 0, "today"
        elif days == 1: return 1, "1d ago"
        elif days < 7: return days, f"{days}d ago"
        elif days < 30: return days, f"{days//7}w ago"
        elif days < 365: return days, f"{days//30}mo ago"
        else: return days, f"{days//365}y ago"
    except:
        return 999, "unknown"


def parse_user_join_date(ujoin_str):
    if not ujoin_str or ujoin_str == "N/A":
        return -1, "hidden"
    try:
        dt = datetime.fromisoformat(ujoin_str)
        now = datetime.now(timezone.utc)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        delta = now - dt
        days = delta.days
        if days < 30: return days, f"{days}d"
        elif days < 365: return days, f"{days//30}mo"
        else: return days, f"{days//365}y"
    except:
        return -1, "hidden"


def user_trust_score(utype, ujoin_days, kyc, elite, biz, utag):
    score = 50
    if kyc: score += 20
    if elite: score += 15
    if biz: score += 10
    if ujoin_days > 365: score += 10
    elif ujoin_days > 180: score += 5
    if utag and "disapproved" in utag.lower(): score -= 20
    if utype == "Business": score += 10
    return max(0, min(100, score))


def identify_category(text):
    """Return broad category + suggested MSRP key hint."""
    t = text.lower()
    # Storage
    if any(w in t for w in ["nvme", "m.2", "pcie 4", "pcie 5"]):
        return "nvme_ssd"
    if "external ssd" in t:
        return "external_ssd"
    if "ssd" in t or "solid state" in t:
        return "sata_ssd"
    if any(w in t for w in ["hdd", "hard disk", "internal hard", "surveillance"]):
        if "nas" in t: return "nas_hdd"
        if "surveillance" in t: return "surveillance_hdd"
        cap = re.search(r'(\d+)\s*T', t)
        if cap:
            size = int(cap.group(1))
            if size >= 8: return "8tb_hdd"
            if size >= 4: return "4tb_hdd"
            if size >= 2: return "2tb_hdd"
            return "1tb_hdd"
        return "2tb_hdd"
    # RAM
    if "ddr5" in t or "ddr 5" in t:
        cap = re.search(r'(\d+)\s*GB', t)
        if cap:
            gb = int(cap.group(1))
            if gb >= 64: return "64gb_ddr5"
            if gb >= 48: return "48gb_ddr5"
            if gb >= 32: return "32gb_ddr5"
            return "16gb_ddr5"
        return "32gb_ddr5"
    # Monitors
    if "ultrawide" in t:
        return "ultrawide_monitor"
    if "4k" in t:
        return "4k_monitor"
    if any(w in t for w in ["144hz", "165hz", "180hz"]):
        if any(w in t for w in ["32", "31.5"]): return "32inch_165hz_monitor"
        if any(w in t for w in ["27", "26.5"]): return "27inch_165hz_monitor"
        if any(w in t for w in ["24", "23.8"]): return "24inch_144hz_monitor"
        return "27inch_144hz_monitor"
    if "qhd" in t or "2k" in t or "1440" in t:
        if any(w in t for w in ["32", "31.5"]): return "32inch_165hz_monitor"
        return "27inch_165hz_monitor"
    if "monitor" in t:
        if "27" in t: return "27inch_165hz_monitor"
        if "24" in t: return "24inch_144hz_monitor"
        return "27inch_165hz_monitor"
    # Peripherals
    if "mechanical keyboard" in t: return "mechanical_keyboard"
    if "gaming mouse" in t or "lightweight mouse" in t or "superlight" in t:
        return "gaming_mouse"
    if "wacom" in t or "tablet" in t: return "wacom_tablet"
    # Cooling
    if "aio" in t or "liquid cooler" in t:
        if "360" in t or "420" in t: return "aio_360"
        return "aio_240"
    if "air cooler" in t or "cpu cooler" in t: return "air_cooler"
    # PSU
    if "psu" in t or "power supply" in t:
        if "850w" in t or "850" in t: return "850w_psu"
        if "750w" in t or "750" in t: return "750w_psu"
        return "650w_psu"
    # Motherboard
    if "motherboard" in t or "mobo" in t:
        if "x670" in t or "x770" in t: return "x670_motherboard"
        if "b650" in t or "b760" in t: return "b550_motherboard"
        if "z790" in t or "z890" in t: return "z790_motherboard"
        return "b550_motherboard"
    # Cases
    if "lian li" in t or "case" in t: return "pc_case"
    # Fans
    if "arctic p12" in t or "fan 5pack" in t or "case fan" in t: return "case_fan"
    return None


def get_msrp_lookup(cat_key):
    """Return (low, high) for category key, or best match."""
    if cat_key in MSRP:
        return MSRP[cat_key]
    # Partial match fallback
    for k, v in MSRP.items():
        if k in cat_key or cat_key in k:
            return v
    return (0, 0)


def value_score(price, cat_key):
    low, high = get_msrp_lookup(cat_key)
    if high == 0: return 50
    mid = (low + high) / 2
    return max(0, min(100, int((mid - price) / mid * 100 + 50)))


def real_price(cat_key):
    low, high = get_msrp_lookup(cat_key)
    if high == 0: return 0
    return (low + high) // 2


def bargain_price(price, cat_key):
    low, high = get_msrp_lookup(cat_key)
    if high == 0: return int(price * 0.85)
    target = int(price * 0.90)
    floor = int(low * 0.70)
    return max(target, floor)


def legitimacy(price, cat_key):
    low, high = get_msrp_lookup(cat_key)
    if high == 0: return ["unverified"]
    if price < low * 0.4: return ["suspicious_low"]
    if price < low * 0.7: return ["below_market"]
    if price <= high * 1.15: return ["fair_price"]
    return ["above_msrp"]


def description_score(desc):
    if not desc: return 0
    score = 0
    d = desc.lower()
    if len(desc) > 150: score += 20
    if len(desc) > 250: score += 10
    if any(w in d for w in ["brand new", "sealed", "box pack"]): score += 15
    if any(w in d for w in ["warranty", "warranty valid", "under warranty"]): score += 15
    if any(w in d for w in ["used", "like new", "mint", "excellent condition"]): score += 10
    if any(w in d for w in ["reason", "upgrade", "selling", "buying"]): score += 10
    if any(w in d for w in ["invoice", "bill", "box", "charger", "cable"]): score += 5
    if any(w in d for w in ["want to buy", "wtb", "looking for", "need"]): score -= 30
    if any(w in d for w in ["damaged", "broken", "parts only", "not working"]): score -= 20
    return max(0, min(100, score))


def recency_score(days_ago):
    if days_ago <= 0: return 100
    if days_ago <= 1: return 95
    if days_ago <= 3: return 90
    if days_ago <= 7: return 80
    if days_ago <= 14: return 65
    if days_ago <= 21: return 50
    if days_ago <= 28: return 35
    return 20


def composite_score(price, cat_key, utrust, days_ago, desc, legs):
    low, high = get_msrp_lookup(cat_key)
    if high == 0:
        vs = 50
        rp = 0
        savings_pct = 0
    else:
        mid = (low + high) / 2
        vs = max(0, min(100, int((mid - price) / mid * 100 + 50)))
        rp = (low + high) // 2
        if rp > 0:
            savings_pct = max(0, (rp - price) / rp * 100)
        else:
            savings_pct = 0

    if savings_pct <= 30:
        savings = min(100, int(savings_pct * 3.3))
    elif savings_pct <= 50:
        savings = max(30, 100 - int((savings_pct - 30) * 3.5))
    else:
        savings = max(0, 30 - int((savings_pct - 50) * 2))

    trust = utrust
    rec = recency_score(days_ago)
    desc_s = description_score(desc)
    ram_s = 0  # not applicable for most tech

    total = (
        vs * SCORE_WEIGHTS["value"] / 100
        + savings * SCORE_WEIGHTS["savings"] / 100
        + trust * SCORE_WEIGHTS["trust"] / 100
        + rec * SCORE_WEIGHTS["recency"] / 100
        + desc_s * SCORE_WEIGHTS["description"] / 100
        + ram_s * SCORE_WEIGHTS["ram"] / 100
    )

    if "suspicious_low" in legs:
        total *= 0.3
    elif "above_msrp" in legs:
        total *= 0.7
    return round(total, 1)


def run():
    token = load_token()
    seen = load_seen()
    all_deals = []

    for query in QUERIES:
        url = OLX_API + "&query=" + query.replace(" ", "+")
        print(f"[INFO] Scraping: {query}", file=sys.stderr)
        try:
            items = firecrawl_scrape(url, token)
            print(f"[INFO] Got {len(items)} items for '{query}'", file=sys.stderr)
            for item in items:
                title = item.get("title", "")
                price = item.get("price", 0)
                olx_url = item.get("url", "")
                loc = item.get("loc", "")
                desc = item.get("desc", "")
                created = item.get("cat", "")
                uname = item.get("uname", "")
                utype = item.get("utype", "")
                ujoin = item.get("ujoin", "")
                utag = item.get("utag", "")
                kyc = item.get("kyc", False)
                elite = item.get("elite", False)
                biz = item.get("biz", False)

                if "hyderabad" not in loc.lower() and loc:
                    continue
                if price < MIN_PRICE:
                    continue

                cat_key = identify_category(title + " " + desc)
                if not cat_key:
                    continue

                deal_id = f"{olx_url}:{price}"
                if deal_id in seen:
                    continue

                legs = legitimacy(price, cat_key)
                leg_score = min(LEGIT_SCORE.get(l, 0) for l in legs)
                days_ago, recency = parse_recency(created)

                if days_ago > MAX_AGE_DAYS:
                    continue

                ujoin_days, ujoin_str = parse_user_join_date(ujoin)
                utrust = user_trust_score(utype, ujoin_days, kyc, elite, biz, utag)

                rp = real_price(cat_key)
                bp = bargain_price(price, cat_key)
                cs = composite_score(price, cat_key, utrust, days_ago, desc, legs)

                # "Too good to miss" tag
                if rp > 0 and price < rp * TOO_GOOD_THRESH:
                    deal_tag = "🔥🔥 TOO GOOD"
                elif rp > 0 and price < rp * GREAT_DEAL_THRESH:
                    deal_tag = "🔥 GREAT"
                else:
                    deal_tag = ""

                all_deals.append({
                    "title": title[:80],
                    "price": price,
                    "price_fmt": f"Rs.{int(price):,}",
                    "real_price": rp,
                    "real_price_fmt": f"Rs.{rp:,}" if rp else "—",
                    "bargain_price": bp,
                    "bargain_price_fmt": f"Rs.{bp:,}",
                    "url": olx_url,
                    "category": cat_key,
                    "days_ago": days_ago,
                    "recency": recency,
                    "desc": desc[:250].replace("\n", " ").replace("\r", ""),
                    "uname": uname[:30],
                    "utype": utype,
                    "ujoin": ujoin_str,
                    "utrust": utrust,
                    "kyc": kyc,
                    "elite": elite,
                    "score": cs,
                    "legitimacy": legs,
                    "legit_score": leg_score,
                    "deal_tag": deal_tag,
                })
                seen[deal_id] = time.time()
            time.sleep(2)
        except Exception as e:
            print(f"[WARN] '{query}' failed: {e}", file=sys.stderr)

    seen_urls = set()
    unique = []
    for d in all_deals:
        if d["url"] not in seen_urls:
            seen_urls.add(d["url"])
            unique.append(d)

    filtered = [d for d in unique if d["score"] >= 20]

    # Sort: recency DESC, score DESC, price ASC
    all_deals = sorted(filtered, key=lambda d: (-d["days_ago"], -d["score"], d["price"]))
    save_seen(seen)

    if not all_deals:
        print("[SILENT] No new OLX Hyderabad tech deals found.")
        return

    legit_count = sum(1 for d in all_deals if d["legit_score"] >= 80)
    warn_count = sum(1 for d in all_deals if d["legit_score"] <= 30)
    hot_count = sum(1 for d in all_deals if d["deal_tag"])
    top_deals = [d for d in all_deals if d["legit_score"] >= 80][:3]
    if len(top_deals) < 3:
        top_deals = all_deals[:3]

    print(f"**OLX Hyderabad Tech Deals: {len(all_deals)}** ({legit_count} legit, {hot_count} hot, {warn_count} suspicious)\n")
    for d in all_deals[:25]:
        tag = f" [{d['deal_tag']}]" if d["deal_tag"] else ""
        print(f"[{d['legit_score']}] **{d['category'].upper()}** - {d['price_fmt']}{tag} [{d['recency']}]")
        print(f"  {d['title']}")
        print(f"  Desc: {d['desc'][:100]}...")
        print(f"  Score: {d['score']}/100 | Link: {d['url']}\n")

    # Google Doc
    try:
        def stars(score):
            if score >= 70: return "⭐⭐⭐"
            elif score >= 50: return "⭐⭐"
            elif score >= 20: return "⭐"
            else: return ""

        def leg_emoji(leg_score):
            if leg_score >= 100: return "✅"
            elif leg_score >= 80: return "🟢"
            elif leg_score >= 50: return "🟡"
            elif leg_score >= 30: return "🟠"
            else: return "🔴"

        def recency_badge(days):
            if days == 0: return "🆕 TODAY"
            elif days <= 1: return "🟢 1d"
            elif days <= 7: return f"🟡 {days}d"
            elif days <= 30: return f"🟠 {days//7}w"
            else: return f"🔴 {days//30}mo"

        top_items = []
        for d in top_deals:
            savings = d["real_price"] - d["price"] if d["real_price"] > 0 else 0
            savings_str = f" (save Rs.{savings:,})" if savings > 0 else ""
            top_items.append(
                f"• **{d['category'].upper()}** — {d['price_fmt']}{savings_str} "
                f"[Score: {d['score']}] [{d['recency']}] {d['deal_tag']}"
            )

        hot_deals = [d for d in all_deals if d["deal_tag"]][:5]
        hot_items = []
        for d in hot_deals:
            pct = ""
            if d["real_price"] > 0:
                discount = int((d["real_price"] - d["price"]) / d["real_price"] * 100)
                pct = f" ({discount}% off)"
            hot_items.append(
                f"• **{d['category'].upper()}**{pct} — {d['price_fmt']} [{d['recency']}] {d['deal_tag']}\n"
                f"  {d['title'][:50]} · [Link]({d['url']})"
            )

        summary = f"""# 💻 OLX Hyderabad Tech Deals — {datetime.now().strftime('%d %B %Y')}

---

## 📊 Quick Stats
| Metric | Value |
|--------|-------|
| **Total Deals** | {len(all_deals)} |
| **✅ Legit (Fair/Below)** | {legit_count} |
| **🔥 Hot Deals** | {hot_count} |
| **🔴 Suspicious** | {warn_count} |

---

## 🔥 Too Good To Miss
{chr(10).join(hot_items) if hot_items else "No super-hot deals today, but check legit picks below."}

---

## 🏆 Top Legit Deals
{chr(10).join(top_items)}

---

## 📋 All Deals (newest first → highest score)

| # | Tag | Score | Status | Recency | Category | Price | Real Price | Description | Seller | Since | Trust | Link |
|---|-----|-------|--------|---------|----------|-------|------------|-------------|--------|-------|-------|------|
"""

        for i, d in enumerate(all_deals[:50], 1):
            sc = d["score"]
            star = stars(sc)
            score_badge = f"{star} {sc}" if star else f"⚠️ {sc}"
            tag = d["deal_tag"]
            leg = leg_emoji(d["legit_score"])
            rec = recency_badge(d["days_ago"])
            price_val = d["price"]
            if price_val >= 200000: price_color = f"🟠 {d['price_fmt']}"
            elif price_val >= 80000: price_color = f"🟢 {d['price_fmt']}"
            else: price_color = f"🟡 {d['price_fmt']}"
            desc_short = d["desc"][:70].replace("|", "/") if d["desc"] else "—"
            seller = d["uname"][:20] if d["uname"] else "?"
            kyc_badge = " ✓" if d.get("kyc") else ""
            elite_badge = " ⭐" if d.get("elite") else ""
            partner = " 🏪" if d.get("utype") == "Business" else ""
            since = d["ujoin"] if d["ujoin"] and d["ujoin"] != "hidden" else "—"
            trust = f"{d['utrust']}/100"
            summary += (
                f"| {i} | {tag} | {score_badge} | {leg} | {rec} | {d['category']} | "
                f"{price_color} | {d['real_price_fmt']} | {desc_short} | "
                f"{seller}{kyc_badge}{elite_badge}{partner} | {since} | {trust} | "
                f"[{d['url'][:40]}...]({d['url']}) |\n"
            )

        summary += """
---

## 🔍 Legend
- **🔥🔥** = <70% of MSRP (exceptional)
- **🔥** = <85% of MSRP (great deal)
- **✅** = Fair price | **🟢** = Below market | **🟡** = Unverified | **🟠** = Above MSRP | **🔴** = Suspicious
- **⭐⭐⭐** = ≥70 score | **⭐⭐** = ≥50 | **⭐** = ≥20 | **⚠️** = Low
- **🆕** = Today | **🟢** = 1d | **🟡** = <7d | **🟠** = <30d
- **✓** = KYC verified | **⭐** = Elite seller | **🏪** = Business
- **Trust** = Seller reliability (0-100)
- **Sorted by:** Recency → Score → Price
- **Status filter:** Only deals ≥20 score shown (scams removed)
- **Real Price** = market midpoint | **Bargain** = suggested target

---
*Generated by Hermes Agent — OLX Hyderabad Tech Scanner*
"""

        title = f"OLX Hyderabad Tech Deals - {datetime.now().strftime('%Y-%m-%d')}"
        result = mcp_call("tools/call", {
            "name": "COMPOSIO_MULTI_EXECUTE_TOOL",
            "arguments": {
                "tools": [{"tool_slug": "GOOGLEDOCS_CREATE_DOCUMENT_MARKDOWN", "arguments": {
                    "title": title, "markdown_text": summary,
                }}],
                "thought": "create doc", "current_step": "gdoc",
            }
        }, token)
        text = json.dumps(result)
        doc_match = re.search(r'"documentId"\s*:\s*"([^"]+)"', text)
        if doc_match:
            doc_id = doc_match.group(1)
            doc_url = f"https://docs.google.com/document/d/{doc_id}/edit"
            print(f"\nGoogle Doc: {doc_url}")

            mcp_call("tools/call", {
                "name": "COMPOSIO_MULTI_EXECUTE_TOOL",
                "arguments": {
                    "tools": [{"tool_slug": "GOOGLEDRIVE_CREATE_PERMISSION", "arguments": {
                        "file_id": doc_id, "type": "user", "role": "reader",
                        "email_address": USER_EMAIL,
                    }}],
                    "thought": "share", "current_step": "share",
                }
            }, token)

            # Email with top 3 + hot deals
            top_html = "".join(
                f"<li><b>{d['category'].upper()}</b> - {d['price_fmt']} ({d['score']}/100) "
                f"{d['deal_tag']} <a href='{d['url']}'>View</a></li>"
                for d in top_deals
            )
            hot_html = "".join(
                f"<li><b>{d['category'].upper()}</b> - {d['price_fmt']} "
                f"{d['deal_tag']} <a href='{d['url']}'>View</a></li>"
                for d in hot_deals[:3]
            ) if hot_deals else ""

            body = (
                f"<h2>💻 OLX Hyderabad Tech Deals</h2>"
                f"<p>Found <b>{len(all_deals)}</b> deals ({legit_count} legit, {hot_count} hot).</p>"
                f"<p><a href='{doc_url}'>📄 View Full Report</a></p>"
                f"<h3>🏆 Top Legit:</h3><ul>{top_html}</ul>"
            )
            if hot_html:
                body += f"<h3>🔥 Too Good To Miss:</h3><ul>{hot_html}</ul>"
            body += "<p>- Hermes Agent</p>"

            mcp_call("tools/call", {
                "name": "COMPOSIO_MULTI_EXECUTE_TOOL",
                "arguments": {
                    "tools": [{"tool_slug": "GMAIL_SEND_EMAIL", "arguments": {
                        "to": USER_EMAIL,
                        "subject": f"OLX Tech Deals - {len(all_deals)} deals ({hot_count} hot)",
                        "is_html": True,
                        "body": body,
                    }}],
                    "thought": "email", "current_step": "email",
                }
            }, token)
            print(f"Email sent to {USER_EMAIL}")
    except Exception as e:
        print(f"\n[WARN] Google actions failed: {e}", file=sys.stderr)

    print("\n---JSON_SUMMARY---")
    print(json.dumps({
        "total": len(all_deals),
        "legit": legit_count,
        "hot": hot_count,
        "top": [{"title": d["title"], "category": d["category"], "price": d["price_fmt"],
                 "recency": d["recency"], "tag": d["deal_tag"],
                 "legitimacy": d["legitimacy"][0], "url": d["url"]} for d in all_deals[:10]],
    }, indent=2))


if __name__ == "__main__":
    run()
