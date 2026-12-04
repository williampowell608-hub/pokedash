#!/usr/bin/env python3
"""Pokedash LIVE feed builder. Runs in GitHub Actions every ~15 min (.github/workflows/live.yml) and writes PUBLIC market data only:
     <out>/live.json   what the dashboard fetches (news, movers, UK stock, eBay deals, FX), each section with its own updated_at
     <out>/state.json  caches between runs (public card prices, set sizes, eBay item ids already seen)
Never put anything private here (P&L, sales, own listings, Facebook finds, Collectr): this branch is public.
Sources (all public, no login): TCGdex (Cardmarket EUR + TCGplayer USD prices), Frankfurter/ECB FX, PokeBeach RSS, PokeGuardian, Serebii,
YouTube RSS, PokeFocus / Sparkl / Eastover / TCG Invest UK mover boards (market_feeds.py), PokéStockAlerts public restock feed (latest.json) and
Pokémon Center UK queue history page, eBay Browse API (official, OAuth client credentials, EBAY_GB) when EBAY_CLIENT_ID/EBAY_CLIENT_SECRET are set.
Not here: Pokémon Center UK itself (Incapsula bot wall, never bypassed), pokemon.com/uk (Incapsula), Reddit and X (need login/paid API): the box routine covers those.
Each section has a refresh interval so the sources are hit far less often than the 15-minute schedule.
Usage: python3 live_fetch.py --out DIR [--force] [--only news,movers,stock,deals,fx]"""
import argparse, base64, datetime as dt, json, os, re, sys, time, urllib.parse, urllib.request, html as H

HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
NOW = dt.datetime.now(dt.timezone.utc); UA = "Mozilla/5.0 (compatible; pokedash-live/1.0; personal dashboard; +https://williampowell608-hub.github.io/pokedash/)"
CFG = json.load(open(os.path.join(HERE, "config.json")))
EVERY = {"fx": 360, "news": 30, "movers": 180, "stock": 14, "queue": 60, "deals": 14, "wishprices": 120}   # minutes between refreshes per section
FORCE = False; FEE = CFG["fee_rate"]; POST = CFG["postage_card"]; POST_SEALED = CFG["postage_sealed"]

def iso(d=None): return (d or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
def parse_iso(s):
    try: return dt.datetime.fromisoformat(s.replace("Z", "+00:00"))
    except Exception: return None
def age_min(s):
    d = parse_iso(s or ""); return 1e9 if not d else (NOW - d).total_seconds() / 60
def http(url, data=None, headers=None, timeout=25, tries=3, raw=False):
    h = {"User-Agent": UA, "Accept": "application/json, text/html;q=0.9, */*;q=0.5"}; h.update(headers or {})
    last = None
    for i in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, data=data, headers=h), timeout=timeout) as r:
                b = r.read(); return b if raw else b.decode("utf-8", "ignore")
        except urllib.error.HTTPError as e:
            last = e
            if e.code in (400, 401, 403, 404): break
        except Exception as e: last = e
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"{url.split('?')[0]}: {last}")
def jget(url, **k): return json.loads(http(url, **k))

# ---------------- FX ----------------
def fx_section(prev):
    try: r = jget("https://api.frankfurter.dev/v1/latest?base=GBP&symbols=EUR,USD"); rates = r["rates"]; src = "Frankfurter (ECB reference rates)"
    except Exception:
        r = jget("https://open.er-api.com/v6/latest/GBP"); rates = {k: r["rates"][k] for k in ("EUR", "USD")}; src = "open.er-api.com"
    # rates are units per £1 -> convert foreign to GBP by dividing
    return {"updated_at": iso(), "per_gbp": rates, "eur_gbp": round(1 / rates["EUR"], 5), "usd_gbp": round(1 / rates["USD"], 5), "source": src}

# ---------------- TCGdex prices ----------------
def tcgdex_card(cid):
    return jget("https://api.tcgdex.net/v2/en/cards/" + urllib.parse.quote(cid), tries=2)
def price_summary(card, fx, first_ed=False, reverse=False):
    p = card.get("pricing") or {}; cm = p.get("cardmarket") or {}; tp = p.get("tcgplayer") or {}
    eur, usd = fx["eur_gbp"], fx["usd_gbp"]
    cm_v = None
    if not first_ed:
        k = "avg30-holo" if reverse else "avg30"; cm_v = cm.get(k) or cm.get("trend-holo" if reverse else "trend")
    order = (["1st-edition-holofoil", "1st-edition-normal"] if first_ed else []) + (["reverse-holofoil"] if reverse else []) + ["holofoil", "unlimited-holofoil", "normal", "unlimited-normal", "reverse-holofoil"]
    tp_v = None; tp_var = ""
    for k in order:
        v = (tp.get(k) or {}).get("marketPrice")
        if v: tp_v, tp_var = v, k; break
    out = {"cm_gbp": round(cm_v * eur, 2) if cm_v else None, "tp_gbp": round(tp_v * usd, 2) if tp_v else None, "tp_variant": tp_var,
           "updated": cm.get("updated") or tp.get("updated") or "", "name": card.get("name"), "set": (card.get("set") or {}).get("name"), "number": card.get("localId"),
           "image": (card.get("image") or "") + "/low.webp" if card.get("image") else ""}
    vs = [v for v in (out["cm_gbp"], out["tp_gbp"]) if v]
    out["agree"] = len(vs) == 2 and max(vs) / min(vs) <= 2.5
    out["value_gbp"] = min(vs) if vs else None
    return out

def wish_prices(fx, prev):
    res = {}; errs = []
    for w in CFG["wishlist"]:
        if not w.get("tcgdex"): continue
        try: res[w["id"]] = price_summary(tcgdex_card(w["tcgdex"]), fx)
        except Exception as e: errs.append(f'{w["id"]}: {e}'); res[w["id"]] = (prev or {}).get("cards", {}).get(w["id"])
        time.sleep(0.15)
    return {"updated_at": iso(), "cards": res, "errors": errs[:5]}

# ---------------- News ----------------
def news_section(prev):
    import news_feed as nf
    nf.CACHE = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "news_cache"); nf.UA = UA
    old_img = {i["url"]: i.get("image", "") for i in (prev or {}).get("items", [])}
    nf.og_image = lambda url: old_img.get(url, "")          # no extra article-page fetches from the runner
    errs = []; items = []
    for fn in (nf.pokebeach, nf.pokeguardian, nf.serebii, nf.youtube):
        try: items += fn(errs)
        except Exception as e: errs.append(f"{fn.__name__}: {e}")
    items.sort(key=lambda i: i["ts"], reverse=True); seen = set(); out = []; per = {}
    for i in items:
        k = re.sub(r"\W+", "", i["title"].lower())[:60]
        if k in seen: continue
        seen.add(k); per[i["source"]] = per.get(i["source"], 0) + 1
        if per[i["source"]] > 8: continue
        out.append({k2: i.get(k2) for k2 in ("id", "source", "badge", "kind", "ts", "precise", "title", "summary", "image", "url", "cats", "mons", "meta")})
    if not out and prev: return dict(prev, errors=errs, stale=True)
    return {"updated_at": iso(), "items": out[:30], "errors": errs}

# ---------------- Movers ----------------
def movers_section(fx, prev):
    import market_feeds as mf
    mf.CACHE = os.path.join(os.environ.get("RUNNER_TEMP", "/tmp"), "mkt_cache"); mf.UA = UA
    m = mf.build(fx["usd_gbp"], 5.0)
    if not m["boards"] and prev: return dict(prev, errors=m["errors"], stale=True)
    keep = ("name", "set", "number", "lang", "price", "old", "pct", "extra", "url", "wills")
    boards = [dict({k: b[k] for k in ("id", "kind", "source", "title", "period", "url", "asof", "basis", "count")}, up=[{k: r.get(k) for k in keep} for r in b["up"][:15]],
                   down=[{k: r.get(k) for k in keep} for r in b["down"][:15]]) for b in m["boards"]]
    # compact sealed price index for valuing eBay sealed listings (name, set, GBP)
    idx = {}
    for b in m["boards"]:
        if b["kind"] != "sealed": continue
        for r in b["up"] + b["down"]: idx[(r["name"] + " | " + r["set"]).strip()] = {"gbp": r["price"], "src": b["source"], "url": r["url"]}
    return {"updated_at": iso(), "boards": boards, "errors": m["errors"], "sources": m["sources"], "coverage": m["coverage"]}, idx

# ---------------- UK stock ----------------
def stock_section(prev, queue_prev):
    out = {"updated_at": iso(), "errors": []}
    try:
        d = jget("https://pokestockalerts.com/latest.json", headers={"Accept": "application/json"})
        rows = []
        for a in d.get("alerts", []):
            if a.get("game") not in (None, "pokemon"): continue
            rows.append({"name": a.get("name"), "retailer": a.get("source"), "price": float(a["price"]) if a.get("price") else None, "ts": iso(dt.datetime.fromtimestamp(a["ts"] / 1000, dt.timezone.utc)) if a.get("ts") else None})
        out["restocks"] = rows[:15]; out["restocks_source"] = {"name": "PokéStockAlerts (public live feed)", "url": "https://pokestockalerts.com/"}
    except Exception as e:
        out["errors"].append(f"PokéStockAlerts: {e}"); out["restocks"] = (prev or {}).get("restocks", []); out["restocks_stale"] = True
    q = queue_prev
    if FORCE or not q or age_min(q.get("updated_at")) >= EVERY["queue"]:
        try:
            h = http("https://pokestockalerts.com/pokemon-center-uk-queue")
            t = re.sub(r"\s+", " ", H.unescape(re.sub(r"<[^>]+>", "|", re.sub(r"<script.*?</script>|<style.*?</style>", "", h, flags=re.S))))
            t = re.sub(r"(\|\s*)+", "|", t)
            rows = re.findall(r"\|((?:Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d{1,2} [A-Z][a-z]{2} \d{4})\|(\d{2}:\d{2})(?=\|)", t)
            m = re.search(r"(\d+)\s*\|\s*queues detected since ([A-Za-z]+ \d{4})", t); w = re.search(r"(\d+)% of the queues we've detected started between ([\d:]+) and ([\d:]+) UK time\. The most common day is (\w+)", t)
            q = {"updated_at": iso(), "last": [{"date": d_, "time": t_} for d_, t_ in rows[:5]], "count": int(m.group(1)) if m else None, "since": m.group(2) if m else "",
                 "pattern": f"{w.group(1)}% of queues started {w.group(2)}–{w.group(3)} UK time; most common day {w.group(4)}" if w else "",
                 "source": {"name": "PokéStockAlerts queue history", "url": "https://pokestockalerts.com/pokemon-center-uk-queue"}}
        except Exception as e:
            out["errors"].append(f"PC UK queue history: {e}"); q = dict(queue_prev or {}, stale=True)
    out["pc_queue"] = q
    out["pc_direct"] = "Pokémon Center UK blocks automated checks (Incapsula bot wall), so it is not polled from here; drop dates come from the box routine."
    return out

# ---------------- eBay deals ----------------
EB = "https://api.ebay.com"
def ebay_token(cid, sec):
    auth = base64.b64encode(f"{cid}:{sec}".encode()).decode()
    r = json.loads(http(EB + "/identity/v1/oauth2/token", data=urllib.parse.urlencode({"grant_type": "client_credentials", "scope": "https://api.ebay.com/oauth/api_scope"}).encode(),
                        headers={"Authorization": "Basic " + auth, "Content-Type": "application/x-www-form-urlencoded"}, tries=2))
    return r["access_token"]
def ebay_search(tok, q, filt, sort, cat, limit=100):
    params = {"q": q + " -japanese -proxy -custom -orica", "limit": str(limit), "filter": filt}
    if cat: params["category_ids"] = cat
    if sort: params["sort"] = sort
    return jget(EB + "/buy/browse/v1/item_summary/search?" + urllib.parse.urlencode(params),
                headers={"Authorization": "Bearer " + tok, "X-EBAY-C-MARKETPLACE-ID": "EBAY_GB", "X-EBAY-C-ENDUSERCTX": "contextualLocation=country%3DGB%2Czip%3D" + CFG["ebay"]["postcode"], "Accept-Language": "en-GB"}, tries=2)

BAD = re.compile(r"\b(proxy|custom|fake|replica|orica|reprint|fan ?made|unofficial|digital|code cards?|online codes?|jumbo|oversized?|empty|no cards|box only|tin only|sleeves?|binder only|playmat|plush|figure|toy|coin only|deck box|art print|poster|sticker|metal card|gold card|gold plated)\b", re.I)
GRADED = re.compile(r"\b(psa|bgs|cgc|ace|sgc|beckett|graded|slab|tag ?\d)\b", re.I)
LOTW = re.compile(r"\b(job ?lot|joblot|collection|bundle of|bulk|binder|lot of|\d{2,5}\+? ?(?:x )?(?:pokemon )?cards|cards? lot|mixed lot|attic|loft|childhood)\b", re.I)
LOTX = re.compile(r"\b(job ?lot|joblot|bulk|binder|lot of|\d{2,5}\+? ?(?:x )?(?:pokemon )?cards|attic|loft|childhood)\b", re.I)
SEALED = re.compile(r"\b(booster box|display box|elite trainer box|\betb\b|booster bundle|ultra[- ]premium|\bupc\b|premium collection|booster pack|sealed pack|blister|tin)\b", re.I)
JP = re.compile(r"\b(japanese|japan|jpn|\bjp\b|korean|chinese|s-chinese|t-chinese|thai|indonesian)\b", re.I)
NUM = re.compile(r"(?<![\d/])([A-Z]{0,3}\d{1,3})\s*/\s*([A-Z]{0,3}\d{1,3})(?![\d/])")

def bpf(p):  # eBay UK Buyer Protection fee estimate (private sellers): 10p + 7% to £20, 4% £20–£300, 2% £300–£4,000
    f = 0.10 + 0.07 * min(p, 20) + 0.04 * max(0, min(p, 300) - 20) + 0.02 * max(0, min(p, 4000) - 300); return round(f, 2)

def card_from_title(title, state, fx, budget):
    """Find the TCGdex card for 'Name 12/102'-style titles. Returns price summary or None. Uses/extends state['cards'] cache."""
    m = NUM.search(title)
    if not m: return None, "no card number in title"
    n, tot = m.group(1).upper(), m.group(2).upper()
    sets = state.get("sets", {}).get("counts", {})
    cand = [sid for sid, cnt in sets.items() if str(cnt) == tot.lstrip("0") or str(cnt) == tot]
    if not cand: return None, f"no set with {tot} cards"
    words = set(re.findall(r"[a-z]{3,}", title.lower()))
    for sid in cand[:6]:
        key = f"{sid}-{n.lstrip('0') or '0'}"
        c = state["cards"].get(key)
        if c is None or age_min(c.get("_at")) > 24 * 60:
            if budget[0] <= 0: return None, "lookup budget used up this run"
            budget[0] -= 1
            try: card = tcgdex_card(key)
            except Exception:
                try: card = tcgdex_card(f"{sid}-{n.zfill(3)}")
                except Exception: card = None
            c = {"_at": iso(), "miss": True} if not card else dict(price_summary(card, fx), _at=iso(), id=card.get("id"))
            state["cards"][key] = c; time.sleep(0.1)
        if c.get("miss") or not c.get("name"): continue
        nm = set(re.findall(r"[a-z]{3,}", c["name"].lower().replace("é", "e")))
        if nm and nm <= words: return c, ""
    return None, "number matched but name did not"

def sealed_value(title, idx):
    t = title.lower(); best = None
    for k, v in idx.items():
        name, _, setn = k.partition(" | "); toks = [x for x in re.findall(r"[a-z0-9]{3,}", name.lower()) if x not in ("pokemon", "pokémon", "the", "and", "tcg", "box")]
        if len(toks) >= 2 and all(x in t for x in toks):
            if not best or len(toks) > best[0]: best = (len(toks), dict(v, match=name + (" · " + setn if setn else "")))
    return best[1] if best else None

def assess(it, kind, state, fx, idx, budget, wish):
    title = it.get("title", "")
    auction = "AUCTION" in it.get("buyingOptions", []) and "FIXED_PRICE" not in it.get("buyingOptions", [])
    pr = (it.get("currentBidPrice") if auction and it.get("currentBidPrice") else it.get("price")) or {}
    price = float(pr.get("value") or 0)
    ship = None
    for s in it.get("shippingOptions") or []:
        v = (s.get("shippingCost") or {}).get("value")
        if v is not None: ship = float(v) if ship is None else min(ship, float(v))
    sellr = it.get("seller") or {}
    d = {"id": it.get("itemId"), "title": title, "url": (it.get("itemWebUrl") or "").split("?")[0], "image": ((it.get("image") or {}).get("imageUrl") or ((it.get("thumbnailImages") or [{}])[0]).get("imageUrl") or ""),
         "price": round(price, 2), "ship": ship, "format": "Auction" if auction else "Buy It Now", "bids": it.get("bidCount"), "ends": it.get("itemEndDate"),
         "listed": it.get("itemCreationDate") or it.get("itemOriginDate"), "condition": it.get("condition"), "seller_fb": sellr.get("feedbackScore"), "seller_pct": sellr.get("feedbackPercentage"),
         "location": ((it.get("itemLocation") or {}).get("postalCode") or "")[:4], "kind": kind, "value": None, "value_basis": "", "call": "Pass", "margin": None, "max_price": None, "why": "", "wish": None, "best_offer": "BEST_OFFER" in it.get("buyingOptions", [])}
    if BAD.search(title) or JP.search(title): d["why"] = "excluded (accessory/fake/non-English wording)"; return d
    cost = price + (ship or 0) + bpf(price)
    val = None; conf = False; post = POST
    w = wish(title)
    if w:
        d["wish"] = w["id"]
        lp = (state.get("wishprices") or {}).get(w["id"]) or {}
        ref, live_v = w.get("ref_gbp"), (lp.get("value_gbp") if lp.get("agree") else None)
        if GRADED.search(title): d["why"] = "graded copy of a wishlist card; raw comps do not apply"; d["call"] = "Watch"; return d
        if ref and live_v and max(ref, live_v) / min(ref, live_v) <= 2.5: val = min(ref, live_v); conf = True; d["value_basis"] = f"lower of wishlist ref £{ref:.0f} and live TCGdex £{live_v:.0f}"
        elif ref: val = ref; conf = False; d["value_basis"] = f"wishlist ref £{ref:.0f} (live prices disagree or missing)"
    elif (kind == "lot" or LOTW.search(title)) and not (SEALED.search(title) and not LOTX.search(title)):
        d["kind"] = "lot"; m = re.search(r"(\d{2,5})\+?\s*(?:x\s*)?(?:pokemon\s*)?cards", title, re.I)
        if m: d["per_card"] = round(cost / int(m.group(1)), 3)
        d["call"] = "Watch" if (sellr.get("feedbackScore") or 0) < 150 or re.search(r"attic|loft|childhood|vintage|wotc|base set|old", title, re.I) else "Pass"
        d["why"] = "lot: no automatic comp, check the photos" + (f"; about £{d['per_card']:.2f} a card" if d.get("per_card") else "") + ("; small/private-looking seller" if (sellr.get("feedbackScore") or 0) < 150 else "")
        return d
    elif kind == "sealed" or SEALED.search(title):
        d["kind"] = "sealed"; post = POST_SEALED; s = sealed_value(title, idx)
        if s: val = s["gbp"]; conf = False; d["value_basis"] = f'{s["src"]} price for {s["match"]}'
    else:
        if GRADED.search(title): d["why"] = "graded: raw comps do not apply"; return d
        c, why = card_from_title(title, state, fx, budget)
        if c and c.get("value_gbp"):
            first = bool(re.search(r"1st ed|first ed", title, re.I)); rev = bool(re.search(r"reverse", title, re.I))
            if first or rev:
                try: c = price_summary(tcgdex_card(c["id"]), fx, first, rev) if c.get("id") and budget[0] > 0 else c; budget[0] -= 1
                except Exception: pass
            val = c.get("value_gbp"); conf = bool(c.get("agree")); d["value_basis"] = f'TCGdex {c.get("name")} · {c.get("set")} {c.get("number")}: ' + " / ".join(x for x in ((f'Cardmarket £{c["cm_gbp"]:.2f}' if c.get("cm_gbp") else ""), (f'TCGplayer £{c["tp_gbp"]:.2f}' if c.get("tp_gbp") else "")) if x)
        else: d["why"] = why
    if not val: d["why"] = d["why"] or "no reliable comp"; d["call"] = "Watch" if d["kind"] in ("sealed",) else "Pass"; return d
    net = val * (1 - FEE) - post; margin = net - cost; mm = max(CFG["min_margin_gbp"], CFG["min_margin_pct"] * cost)
    d.update(value=round(val, 2), net=round(net, 2), margin=round(margin, 2), cost=round(cost, 2))
    lo, hi = 0.0, max(0.0, net)                       # highest price that still leaves the minimum margin
    for _ in range(40):
        mid = (lo + hi) / 2
        if mid + (ship or 0) + bpf(mid) <= net - CFG["min_margin_gbp"]: lo = mid
        else: hi = mid
    d["max_price"] = round(lo, 2)
    if margin >= mm and conf and not auction: d["call"] = "Buy"; d["why"] = f"about £{margin:.0f} after fees, postage and buyer fee" + ("; comps assume near-mint, check the photos" if d["kind"] != "sealed" else "")
    elif margin > 0: d["call"] = "Watch"; d["why"] = (f"auction: worth up to about £{d['max_price']:.0f} (current £{price:.2f})" if auction else f"thin margin about £{margin:.0f}" if conf else f"possible £{margin:.0f} but the comps disagree or only one source")
    else: d["call"] = "Pass"; d["why"] = f"over value by £{-margin:.0f}"
    if d["condition"] and re.search(r"damaged|poor|heavily", d["condition"] + " " + title, re.I) and d["call"] == "Buy": d["call"] = "Watch"; d["why"] += "; condition flagged"
    return d

def deals_section(prev, state, fx, idx):
    cid, sec = os.environ.get("EBAY_CLIENT_ID", "").strip(), os.environ.get("EBAY_CLIENT_SECRET", "").strip()
    if not (cid and sec): return {"updated_at": iso(), "status": "no_keys", "note": "eBay API keys not set yet (repo secrets EBAY_CLIENT_ID / EBAY_CLIENT_SECRET).", "items": (prev or {}).get("items", [])[:0]}
    try: tok = ebay_token(cid, sec)
    except Exception as e: return dict(prev or {}, updated_at=(prev or {}).get("updated_at"), status="auth_error", note=f"eBay sign-in failed: {str(e)[:160]}")
    mons = sorted({w["mon"] for w in CFG["wishlist"]})
    def wish(title):
        t = title.lower()
        for w in CFG["wishlist"]:
            if w["mon"].lower().replace("-", "") not in t.replace("-", ""): continue
            num = w["number"]; tot = w.get("total")
            if not tot and not re.search(r"promo|black star", title, re.I): continue
            pat = (r"(?<![\w/])0*" + re.escape(num.lstrip("0") or num) + r"\s*/\s*0*" + re.escape(tot)) if tot else (r"(?<![\w/])0*" + re.escape(num.lstrip("0") or num) + r"(?![\w/])")
            if re.search(pat, title, re.I): return w
        return None
    end_soon = iso(NOW + dt.timedelta(hours=CFG["ebay"]["auction_hours"]))
    since = iso(NOW - dt.timedelta(hours=CFG["ebay"]["new_hours"]))
    base = "itemLocationCountry:GB,deliveryCountry:GB,priceCurrency:GBP,price:[3..3000]"
    newf = f"{base},itemStartDate:[{since}]"; endf = f"{base},itemEndDate:[..{end_soon}]"; C = CFG["ebay"]["categories"]
    # (kind, keywords, filter, sort, category). buyingOptions only works with a LEAF category, so the lots search (no category) uses no buyingOptions filter.
    Q = [("wish", "pokemon (" + ",".join(mons) + ")", "buyingOptions:{FIXED_PRICE|BEST_OFFER}," + newf, "newlyListed", C["singles"]),
         ("single", "pokemon (holo,vintage,wotc,shining,1st,neo,gold)", "buyingOptions:{FIXED_PRICE|BEST_OFFER}," + newf, "newlyListed", C["singles"]),
         ("lot", "pokemon cards (joblot,lot,collection,bundle,binder,bulk,attic,loft)", "sellerAccountTypes:{INDIVIDUAL}," + newf, "newlyListed", ""),
         ("sealed", "pokemon (booster,etb,elite,bundle,upc,collection) sealed", "buyingOptions:{FIXED_PRICE|BEST_OFFER}," + newf, "newlyListed", C["sealed"]),
         ("wish", "pokemon (" + ",".join(mons) + ")", "buyingOptions:{AUCTION}," + endf, "endingSoonest", C["singles"]),
         ("single", "pokemon (holo,vintage,wotc,shining,1st,neo)", "buyingOptions:{AUCTION}," + endf, "endingSoonest", C["singles"])]
    seen = state.setdefault("seen", {}); items = {x["id"]: x for x in (prev or {}).get("items", []) if x.get("id")}
    budget = [CFG["ebay"]["tcgdex_lookups_per_run"]]; errs = []; scanned = 0; calls = 0
    for kind, q, f, sort, cat in Q:
        try: r = ebay_search(tok, q, f, sort, cat); calls += 1
        except Exception as e: errs.append(f"{kind}: {str(e)[:140]}"); continue
        for it in r.get("itemSummaries", []) or []:
            scanned += 1; iid = it.get("itemId")
            first = iid not in seen; seen.setdefault(iid, iso())
            if not first and iid in items and items[iid].get("format") == "Buy It Now": continue   # already assessed
            d = assess(it, kind, state, fx, idx, budget, wish); d["first_seen"] = seen[iid]
            items[iid] = d
    # prune: drop ended auctions, items older than keep window, cap size; sort: Buy, then wish, then margin
    keep_after = NOW - dt.timedelta(hours=CFG["ebay"]["keep_hours"])
    def alive(x):
        e = parse_iso(x.get("ends") or ""); fs = parse_iso(x.get("first_seen") or "")
        return (not e or e > NOW) and (not fs or fs > keep_after)
    rank = {"Buy": 0, "Watch": 1, "Pass": 2}
    lst = sorted([x for x in items.values() if alive(x)], key=lambda x: (rank.get(x["call"], 3), x.get("wish") is None, -(x.get("margin") or -999), x.get("first_seen") or ""))
    shown = [x for x in lst if x["call"] != "Pass"][:CFG["ebay"]["max_items"]] + [x for x in lst if x["call"] == "Pass" and x.get("value")][:10]
    state["seen"] = {k: v for k, v in seen.items() if age_min(v) < 72 * 60}
    return {"updated_at": iso(), "status": "ok" if calls else "error", "calls": calls, "scanned": scanned, "errors": errs, "items": shown,
            "counts": {"buy": sum(x["call"] == "Buy" for x in lst), "watch": sum(x["call"] == "Watch" for x in lst), "tracked": len(lst)},
            "rules": f"Margin = value x (1 - {FEE:.1%}) - postage - price - shipping - est. Buyer Protection fee. Buy needs >= £{CFG['min_margin_gbp']} and {CFG['min_margin_pct']:.0%} of cost with two agreeing comps; auctions are Watch with a max price."}

# ---------------- main ----------------
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--out", required=True); ap.add_argument("--force", action="store_true"); ap.add_argument("--only", default="")
    global FORCE
    a = ap.parse_args(); os.makedirs(a.out, exist_ok=True); FORCE = a.force
    LP, SP = os.path.join(a.out, "live.json"), os.path.join(a.out, "state.json")
    live = json.load(open(LP)) if os.path.exists(LP) else {}; state = json.load(open(SP)) if os.path.exists(SP) else {}
    state.setdefault("cards", {}); only = set(x for x in a.only.split(",") if x)
    due = lambda k, sec=None: (not only or k in only) and (a.force or age_min((sec if sec is not None else live.get(k) or {}).get("updated_at")) >= EVERY[k] - 0.5)
    log = []
    def run(k, fn):
        t = time.time()
        try: r = fn(); log.append(f"{k}: ok {time.time()-t:.1f}s"); return r
        except Exception as e: log.append(f"{k}: FAILED {str(e)[:200]}"); return None
    if due("fx") or "fx" not in live: live["fx"] = run("fx", lambda: fx_section(live.get("fx"))) or live.get("fx")
    fx = live["fx"]
    if not fx: print("no FX, stopping"); sys.exit(1)
    if not state.get("sets") or age_min(state["sets"].get("updated_at")) > 24 * 60:
        s = run("sets", lambda: jget("https://api.tcgdex.net/v2/en/sets"))
        if s: state["sets"] = {"updated_at": iso(), "counts": {x["id"]: (x.get("cardCount") or {}).get("official") for x in s}}
    if due("wishprices", state.get("wishprices_meta") or {}):
        r = run("wishprices", lambda: wish_prices(fx, {"cards": state.get("wishprices") or {}}))
        if r: state["wishprices"] = r["cards"]; state["wishprices_meta"] = {"updated_at": r["updated_at"]}; live["wishprices"] = r
    if due("news"): live["news"] = run("news", lambda: news_section(live.get("news"))) or live.get("news")
    if due("movers"):
        r = run("movers", lambda: movers_section(fx, live.get("movers")))
        if r: live["movers"], state["sealed_idx"] = r[0], r[1]
    if due("stock"): live["stock"] = run("stock", lambda: stock_section(live.get("stock"), (live.get("stock") or {}).get("pc_queue"))) or live.get("stock")
    if due("deals"):
        idx = {k: v for k, v in (state.get("sealed_idx") or {}).items()}
        live["deals"] = run("deals", lambda: deals_section(live.get("deals"), state, fx, idx)) or live.get("deals")
    # prune card cache
    state["cards"] = {k: v for k, v in state["cards"].items() if age_min(v.get("_at")) < 7 * 24 * 60}
    live["generated_at"] = iso(); live["schema"] = 1; live["log"] = log
    live["about"] = "Public market data for Will's Pokedash, refreshed by GitHub Actions about every 15 minutes (GitHub can delay scheduled runs)."
    json.dump(live, open(LP, "w"), ensure_ascii=False, separators=(",", ":"))
    json.dump(state, open(SP, "w"), ensure_ascii=False, separators=(",", ":"))
    print("\n".join(log)); print(f"live.json {os.path.getsize(LP)//1024} KB, state.json {os.path.getsize(SP)//1024} KB")
if __name__ == "__main__": main()
