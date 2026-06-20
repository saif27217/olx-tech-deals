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
    "internal hard disk", "surveillance hdd", "nas hdd", "sata hdd", "wd red", "wd purple",
    # SSDs
    "512gb ssd", "1tb ssd", "2tb ssd", "4tb ssd", "nvme ssd", "sata ssd",
    "m.2 ssd", "pcie 4 ssd", "external ssd 1tb",
    # DDR5 RAM (16gb+ focus as requested)
    "16gb ddr5", "32gb ddr5", "48gb ddr5", "64gb ddr5", "ddr5 5600", "ddr5 6000",
    "ddr5 6400", "corsair vengeance ddr5", "gskill ddr5", "crucial ddr5",
    "kingston fury ddr5", "ddr5 ram desktop", "ddr5 16gb", "ddr5 32gb",
]

MIN_PRICE = 500  # skip junk listings
MAX_AGE_DAYS = 28  # 4 weeks max

# MSRP ranges (INR) — midpoints used for "real price" scoring
MSRP = {
    # HDDs
    "1tb_hdd": (3000, 5000), "2tb_hdd": (4500, 7500), "4tb_hdd": (7500, 12000),
    "8tb_hdd": (14000, 22000), "nas_hdd": (10000, 20000), "surveillance_hdd": (5500, 10000),
    "wd_hdd": (3500, 9000), "seagate_hdd": (3500, 9000), "sata_hdd": (3000, 8000),
    # SSDs
    "512gb_ssd": (2500, 4500), "1tb_ssd": (5000, 8000), "2tb_ssd": (8000, 14000), "4tb_ssd": (18000, 30000),
    "nvme_ssd": (3500, 9000), "pcie4_ssd": (5000, 10000), "pcie5_ssd": (12000, 22000),
    "external_ssd_1tb": (7500, 12000), "m.2_ssd": (3500, 9000),
    # DDR5 RAM
    "16gb_ddr5": (2500, 4000), "32gb_ddr5": (5500, 8500), "48gb_ddr5": (10000, 15000), "64gb_ddr5": (18000, 30000),
    "ddr5_5600": (3000, 5000), "ddr5_6000": (3500, 6500), "ddr5_6400": (5000, 8000),
    "32gb_ddr5": (5500, 8500), "ddr5_16gb": (2500, 4000),
}

# Full system / bundle / monitor — broad ranges so they score as "unverified" (50) not "suspicious"
MSRP.update({
    "pc_bundle": (20000, 250000),
    "pc_full": (30000, 300000),
    "16gb_ddr5": (2500, 4500),
    "sata_ssd": (2500, 6000),
})

LEGIT_SCORE = {"fair_price": 100, "below_market": 80, "unverified": 50, "above_msrp": 30, "suspicious_low": 10}
SCORE_WEIGHTS = {"value": 25, "savings": 25, "trust": 20, "recency": 15, "description": 10, "ram": 5}
TOO_GOOD_THRESH = 0.70   # <70% MSRP = 🔥🔥
GREAT_DEAL_THRESH = 0.85 # <85% MSRP = 🔥

BUNDLE_KEYWORDS = [
    "pc", "computer", "desktop", "tower", "laptop", "notebook", "mac mini", "imac", "macbook",
    "monitor complete", "gaming pc", "workstation", "all in one", "aio pc",
]
PART_KEYWORDS = [
    "hdd", "ssd", "nvme", "m.2", "sata", "hard disk", "solid state",
    "ddr5", "ram", "memory", "dim",
]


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


def identify_category_multi(text):
    """Return (primary_cat, is_full_pc_or_bundle, title_fragment_for_price_sanity)."""
    t = text.lower()
    # Full PC / workstation / laptop / tower = bundle path
    for kw in ["gaming pc", "workstation", "tower", "desktop pc", "i3 pc", "i5 pc", "i7 pc", "i9 pc",
               "ryzen pc", "complete pc", "full system", "all in one"]:
        if kw in t:
            return "pc_full", True, kw

    for kw in ["laptop", "notebook", "mac mini", "imac", "macbook", "mini pc"]:
        if kw in t:
            return "pc_full", True, kw

    # Monitor standalone
    if "monitor" in t:
        return "24inch_144hz_monitor", False, "monitor"

    # DDR5 RAM (must come before HDD/SSD to avoid false matches)
    if "ddr5" in t or "ddr 5" in t:
        cap = re.search(r'(\d+)\s*GB', t, re.IGNORECASE)
        if not cap:
            cap = re.search(r'(\d+)\s*G\b', t, re.IGNORECASE)
        if cap:
            gb = int(cap.group(1))
            if gb >= 64: return "64gb_ddr5", False, f"{gb}gb ddr5"
            if gb >= 48: return "48gb_ddr5", False, f"{gb}gb ddr5"
            if gb >= 32: return "32gb_ddr5", False, f"{gb}gb ddr5"
            return "16gb_ddr5", False, f"{gb}gb ddr5"
        return "32gb_ddr5", False, "32gb ddr5"

    # HDD
    if any(w in t for w in ["hdd", "hard disk", "internal hard", "surveillance"]):
        if "nas" in t: return "nas_hdd", False, "nas hdd"
        if "surveillance" in t: return "surveillance_hdd", False, "surveillance hdd"
        cap = re.search(r'(\d+)\s*T', t, re.IGNORECASE)
        if cap:
            size = int(cap.group(1))
            if size >= 8: return "8tb_hdd", False, f"{size}tb hdd"
            if size >= 4: return "4tb_hdd", False, f"{size}tb hdd"
            if size >= 2: return "2tb_hdd", False, f"{size}tb hdd"
            return "1tb_hdd", False, f"{size}tb hdd"
        return "2tb_hdd", False, "unknown hdd"

    # SSD variants
    if "external ssd" in t:
        return "external_ssd_1tb", False, "external ssd"

    if any(w in t for w in ["pcie 5", "pcie5"]):
        return "pcie5_ssd", False, "pcie5 ssd"

    if any(w in t for w in ["pcie 4", "pcie4"]):
        return "pcie4_ssd", False, "pcie4 ssd"

    if "nvme" in t or "m.2" in t:
        return "nvme_ssd", False, "nvme ssd"

    if "sata ssd" in t or "sata" in t:
        # ensure "sata" doesn't get matched because of "sata hdd" query noise
        if "ssd" in t: return "sata_ssd", False, "sata ssd"

    if "ssd" in t or "solid state" in t:
        return "nvme_ssd", False, "ssd"

    # Heuristic SSD catch for titles like "Samsung 980 PRO 1TB" (no 'ssd' keyword)
    if any(brand in t for brand in ["samsung 980", "samsung 990", "wd black", "wd blue", "crucial p3", "crucial p5", "kingston nv2", "seagate firecuda"]):
        return "nvme_ssd", False, "known ssd model"

    # If nothing matched but we have a storage-only listing (capacity hint)
    cap_tb = re.search(r'(\d+\.?\d*)\s*TB', t, re.IGNORECASE)
    cap_gb = re.search(r'(\d+\.?\d*)\s*GB', t, re.IGNORECASE)
    if cap_tb or cap_gb:
        if any(w in t for w in ["nas", "surveillance", "red", "purple", "ironwolf", "exos"]):
            return "nas_hdd", False, "nas hdd"
        if any(w in t for w in ["nvme", "m.2", "pcie", "ssd", "solid state"]):
            return "nvme_ssd", False, "inferred storage"
        return "nvme_ssd", False, "inferred storage"
    return "pc_bundle", False, "unknown part"


def get_msrp_lookup(cat_key):
    """Return (low, high) for category key."""
    if cat_key in MSRP:
        return MSRP[cat_key]
    for k, v in MSRP.items():
        if k in cat_key or cat_key in k:
            return v
    # Unknown category — broad fallback so we score as unverified not suspicious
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
    if high == 0 or low == 0: return ["unverified"]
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


def composite_score(price, cat_key, utrust, days_ago, desc, legs, is_bundle=False):
    low, high = get_msrp_lookup(cat_key)
    is_unknown = (high == 0 or low == 0)

    if is_unknown:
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
    ram_s = 0

    total = (
        vs * SCORE_WEIGHTS["value"] / 100
        + savings * SCORE_WEIGHTS["savings"] / 100
        + trust * SCORE_WEIGHTS["trust"] / 100
        + rec * SCORE_WEIGHTS["recency"] / 100
        + desc_s * SCORE_WEIGHTS["description"] / 100
        + ram_s * SCORE_WEIGHTS["ram"] / 100
    )

    # Unknown category penalty (no MSRP = no value evidence)
    if is_unknown:
        total *= 0.8
    # Bundles are inherently hard to score
    elif is_bundle:
        total *= 0.9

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

                cat_key, is_bundle, _ = identify_category_multi(title + " " + desc)
                if not cat_key:
                    continue
                # Skip obvious Mac/Apple full-device listings (Mac scan owns those)
                if any(k in (title + " " + desc).lower() for k in ["mac mini", "imac", "macbook", "mac pro"]):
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
                cs = composite_score(price, cat_key, utrust, days_ago, desc, legs, is_bundle=is_bundle)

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
                    "is_bundle": is_bundle,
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

    filtered = [d for d in unique if d["score"] >= 20 and d["days_ago"] <= MAX_AGE_DAYS]
    # Sort: recency DESC, score DESC, price ASC
    all_deals = sorted(filtered, key=lambda d: (-d["days_ago"], -d["score"], d["price"]))
    save_seen(seen)

    if not all_deals:
        print("[SILENT] No new OLX Hyderabad tech deals found.")
        return

    legit_count = sum(1 for d in all_deals if d["legit_score"] >= 80)
    warn_count = sum(1 for d in all_deals if d["legit_score"] <= 30)
    hot_count = sum(1 for d in all_deals if d["deal_tag"])

    # Top 3: prefer legit, then hot, then best score
    legit3 = [d for d in all_deals if d["legit_score"] >= 80][:3]
    if len(legit3) < 3:
        scored = sorted(all_deals, key=lambda d: (-d["score"], d["price"]))
        top_deals = legit3 + [d for d in scored if d not in legit3][:3 - len(legit3)]
    else:
        top_deals = legit3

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
            bundle_note = " *(bundle)*" if d["is_bundle"] else ""
            top_items.append(
                f"• **{d['category'].upper()}{bundle_note}** — {d['price_fmt']}{savings_str} "
                f"[Score: {d['score']}] [{d['recency']}] {d['deal_tag']}"
            )

        hot_deals = [d for d in all_deals if d["deal_tag"]][:5]
        hot_items = []
        for d in hot_deals:
            pct = ""
            if d["real_price"] > 0:
                discount = int((d["real_price"] - d["price"]) / d["real_price"] * 100)
                pct = f" ({discount}% off)"
            bundle_note = " *(bundle)*" if d["is_bundle"] else ""
            hot_items.append(
                f"• **{d['category'].upper()}{bundle_note}**{pct} — {d['price_fmt']} [{d['recency']}] {d['deal_tag']}\n"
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

| # | Tag | Score | Status | Recency | Category | Price | MSRP Range | Title | Seller | Since | Trust | Link |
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
            # Broad price color bands
            if price_val >= 150000: price_color = f"🟠 {d['price_fmt']}"
            elif price_val >= 80000: price_color = f"🟢 {d['price_fmt']}"
            elif price_val >= 20000: price_color = f"🔵 {d['price_fmt']}"
            else: price_color = f"🟡 {d['price_fmt']}"
            title_short = d["title"][:70].replace("|", "/") if d.get("title") else "—"
            seller = d["uname"][:20] if d["uname"] else "?"
            kyc_badge = " ✓" if d.get("kyc") else ""
            elite_badge = " ⭐" if d.get("elite") else ""
            partner = " 🏪" if d.get("utype") == "Business" else ""
            since = d["ujoin"] if d["ujoin"] and d["ujoin"] != "hidden" else "—"
            trust = f"{d['utrust']}/100"
            low, high = get_msrp_lookup(d["category"])
            msrp_range = f"Rs.{low:,}–Rs.{high:,}" if high > 0 else "—"
            summary += (
                f"| {i} | {tag} | {score_badge} | {leg} | {rec} | {d['category']} | "
                f"{price_color} | {msrp_range} | {title_short} | "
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
- **Bundles/full PCs** are tagged *(bundle)* and scored more conservatively (0.9x)
- **Status filter:** Only deals ≥20 score shown (scams removed)
- **Real Price** = market midpoint | **Bargain** = suggested target
- **Apple Mac/iMac/MacBook full-device listings are excluded** (see Mac Deals cron)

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

            top3 = top_deals[:3]
            top_html = "".join(
                f"<li><b>{d['category'].upper()}</b> - {d['price_fmt']} ({d['score']}/100) "
                f"{d['deal_tag']} <a href='{d['url']}'>View</a></li>"
                for d in top3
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
