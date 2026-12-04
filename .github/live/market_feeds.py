#!/usr/bin/env python3
"""Market-wide Pokemon price movers, pulled from sites that already publish them (one light request per page, cached 6h).
Nothing is scanned product by product; every row is a figure the source published, with its source, period and link.
Boards (singles / sealed, risers and fallers):
  PokeFocus Market Pulse   7-day, sales-backed singles movers + declines; sealed 7d vs 30d median      (TCGplayer/eBay sales, USD)
  Sparkl price trends      24-hour singles risers/fallers (>= $20) + 30-day moves confirmed on Cardmarket (TCGplayer, USD; includes Japanese)
  Eastover Collects        30-day singles movers/decliners (>= $10); all tracked sealed products ranked by 30D change (TCGCSV/TCGplayer, USD)
  TCG Invest UK            24H / 7D risers, raw cards and sealed incl. Japanese boxes (GBP; page only publishes risers)
USD rows are converted to GBP with the pokeprice rate. Singles under the GBP floor are dropped. CardTrack sits behind a Vercel bot check, so it is not used.
Library: build(fx_usd, floor_gbp) -> dict.   CLI: python3 market_feeds.py  (prints summary, writes nothing)."""
import html, os, re, subprocess, time, datetime as dt
CACHE = "/workspace/.mkt_cache"; UA = "Mozilla/5.0 (X11; Linux x86_64) Chrome/124"
MONS = ["Chansey", "Suicune", "Ho-Oh", "Lugia", "Blastoise", "Venusaur", "Pichu", "Raichu", "Gyarados", "Typhlosion", "Feraligatr", "Steelix",
        "Regirock", "Regice", "Registeel", "Latios", "Latias", "Kyogre", "Groudon", "Rayquaza", "Houndoom"]
def wills(n): return [m for m in MONS if m.lower() in (n or "").lower()]

def fetch(url, hours=6):
    os.makedirs(CACHE, exist_ok=True); fn = os.path.join(CACHE, re.sub(r"[^A-Za-z0-9]+", "_", url)[-150:])
    if os.path.exists(fn) and time.time() - os.path.getmtime(fn) < hours * 3600: return open(fn, errors="ignore").read()
    b = subprocess.run(["curl", "-s", "-L", "-m", "45", "-A", UA, url], capture_output=True, text=True, errors="ignore").stdout
    if len(b) > 5000 and "Security Checkpoint" not in b[:3000]: open(fn, "w").write(b); return b
    return open(fn, errors="ignore").read() if os.path.exists(fn) else ""

def piped(h):
    t = re.sub(r"<script.*?</script>|<style.*?</style>", "", h, flags=re.S); t = re.sub(r"<[^>]+>", "|", t)
    return re.sub(r"\s+", " ", re.sub(r"(\|\s*)+", "|", html.unescape(t)))
def num(s): return float(s.replace(",", "").replace("$", "").replace("£", ""))
def pc(s):
    s = s.strip(); neg = s.startswith("-") or s.startswith("−") or s.startswith("(")
    v = float(re.sub(r"[^\d.]", "", s)); return -v if neg else v

def board(id, kind, source, title, period, url, asof, basis, up, down, count):
    return {"id": id, "kind": kind, "source": source, "title": title, "period": period, "url": url, "asof": asof, "basis": basis, "up": up, "down": down, "count": count}

def pokefocus(usd, floor):
    idx = fetch("https://pokefocus.com/market-pulse", 6)
    ds = sorted(set(re.findall(r"/market-pulse/(20\d\d-\d\d-\d\d)-market-pulse", idx)))
    if not ds: raise RuntimeError("no PokeFocus report found")
    d = ds[-1]; url = f"https://pokefocus.com/market-pulse/{d}-market-pulse"; t = piped(fetch(url))
    rows = []
    for n, s, pr, ch, s7, s30 in re.findall(r"\|([^|]+)\|([^|]+ · #[^|]+)\|Market\|\$([\d,.]+)\|7d move\|([+\-−][\d.]+)%\|Sales\|(\d+) / (\d+)\|7d / 30d", t):
        g = num(pr) * usd
        if g < floor: continue
        rows.append({"name": n.strip(), "set": s.split(" · ")[0], "number": s.split("#")[-1], "lang": "EN", "price": round(g, 2), "old": round(g / (1 + pc(ch) / 100), 2) if pc(ch) > -100 else None,
                     "pct": pc(ch), "extra": f"{s7} sales in 7d, {s30} in 30d", "url": url, "wills": wills(n)})
    for n, nm_, st_, ch, pr, s7, s30 in re.findall(r"(?:^|\|)([^|]+?) #([^ |]+) from \|([^|]+)\|(?:fell|decreased|declined|dropped|slid|slipped|lost)\w* (?:by )?([\d.]+)% to \$([\d,.]+) with (\d+) raw sales in 7 days and (\d+) in 30", t):
        g = num(pr) * usd
        if g < floor: continue
        rows.append({"name": n.strip(), "set": st_.strip(), "number": nm_, "lang": "EN", "price": round(g, 2), "old": round(g / (1 - float(ch) / 100), 2), "pct": -float(ch),
                     "extra": f"{s7} sales in 7d, {s30} in 30d", "url": url, "wills": wills(n)})
    seal = []
    for n, s, cur, ch, m7, m30, n30 in re.findall(r"\|([^|]+)\|([^|]+)\|Current\|\$([\d,.]+)\|Median comparison\|([+\-−][\d.]+)%\|7d / 30d median\|\$([\d,.]+) / \$([\d,.]+)\|7d / 30d\|30d sales\|(\d+)", t):
        g = num(cur) * usd
        if g < 20: continue
        seal.append({"name": n.strip(), "set": s.strip(), "lang": "EN", "price": round(g, 2), "old": round(num(m30) * usd, 2), "pct": pc(ch), "extra": f"7d median ${m7} vs 30d ${m30}, {n30} sales in 30d", "url": url, "wills": wills(n)})
    srt = lambda r, rev: sorted(r, key=lambda x: x["pct"], reverse=rev)
    return [board("pf-s", "singles", "PokeFocus", "Market Pulse: singles", "7 days", url, d, "Market price vs 7 days ago, with 7-day and 30-day raw sale counts", srt([r for r in rows if r["pct"] > 0], True), srt([r for r in rows if r["pct"] < 0], False), len(rows)),
            board("pf-z", "sealed", "PokeFocus", "Market Pulse: sealed", "7d vs 30d median", url, d, "7-day sales median vs 30-day sales median", srt([r for r in seal if r["pct"] > 0], True), srt([r for r in seal if r["pct"] < 0], False), len(seal))]

def sparkl(usd, floor):
    url = "https://sparkl.gg/pokemon/price-trends/"; h = fetch(url); tabs = re.findall(r"<table.*?</table>", h, re.S)
    if len(tabs) < 2: raise RuntimeError("Sparkl layout changed")
    t = re.sub(r"<[^>]+>", "", re.search(r"<h1.*?</h1>", h, re.S).group(0)) if "<h1" in h else ""
    m = re.search(r"Cite this list: “Pokémon card price trends, ([A-Za-z]+ \d+, \d{4})”", html.unescape(h)); asof = m.group(1) if m else ""
    def rows(tab, conf=False):
        out = []
        for r in re.findall(r"<tr>(?:(?!</tr>).)*<td.*?</tr>", tab, re.S):
            a = re.search(r'<td class="tr-c"><a href="([^"]+)">([^<]+)</a><span>(.*?)</span>', r, re.S)
            if not a: continue
            meta = [x.strip() for x in re.split(r"·", html.unescape(re.sub(r"<[^>]+>", "", a.group(3)).replace("\xa0", " ")))]
            b = re.search(r'class="tr-b">\$([\d,.]+)', r); p = re.search(r'class="tr-p">\$([\d,.]+)', r); x = re.findall(r'class="tr-x">.*?([+\-−])</i>([\d.]+)%|class="tr-x"><b class="tr-chg tr-[ud]"><i>([+\-−])</i>([\d.]+)%', r, re.S)
            ch = re.search(r'class="tr-x"[^>]*>.*?<i>([+\-−])</i>([\d.]+)%', r, re.S)
            if not (b and p): continue
            o = re.search(r'class="tr-o"[^>]*>(?:<span[^>]*>)?([+\-−]?[\d.]+)%', r); pct = None
            if ch: pct = (-1 if ch.group(1) in "-−" else 1) * float(ch.group(2))
            if conf:
                tp = re.search(r'class="tr-x"[^>]*><b[^>]*><i>([+\-−])</i>([\d.]+)%', r); cm = re.search(r'class="tr-o"[^>]*><span[^>]*>([+\-−]?[\d.]+)%', r)
                pct = (-1 if tp and tp.group(1) in "-−" else 1) * float(tp.group(2)) if tp else None
            g = num(p.group(1)) * usd
            if pct is None or g < floor: continue
            jp = "/pokemon/japanese/" in a.group(1)
            ex = ("30-day move confirmed on Cardmarket " + cm.group(1) + "%") if conf and cm else (f"30-day {o.group(1)}%" if o else "")
            out.append({"name": html.unescape(a.group(2)), "set": meta[0], "number": next((x.lstrip("#") for x in meta if x.startswith("#")), ""), "lang": "JP" if jp else "EN", "price": round(g, 2),
                        "old": round(num(b.group(1)) * usd, 2), "pct": pct, "extra": ex, "url": "https://sparkl.gg" + a.group(1), "wills": wills(a.group(2))})
        return out
    up = rows(tabs[0]); dn = rows(tabs[1]); cf = rows(tabs[2], True) if len(tabs) > 2 else []
    res = [board("sp-24", "singles", "Sparkl", "Price trends: 24 hours", "24 hours", url, asof, "TCGplayer market price (Near Mint), yesterday to today, cards worth $20+; one-day moves over 50% are excluded by Sparkl",
                 sorted(up, key=lambda r: -r["pct"]), sorted(dn, key=lambda r: r["pct"]), len(up) + len(dn))]
    if cf: res.append(board("sp-30", "singles", "Sparkl", "Confirmed 30-day moves", "30 days", url, asof, "TCGplayer move over 30 days, listed only when Cardmarket moved the same way by 20%+",
                            sorted([r for r in cf if r["pct"] > 0], key=lambda r: -r["pct"]), sorted([r for r in cf if r["pct"] < 0], key=lambda r: r["pct"]), len(cf)))
    return res

def eastover(usd, floor):
    url = "https://eastovercollects.com/"; t = piped(fetch(url)); asof = (re.search(r"Updated ([A-Za-z]+ \d+, \d{4}) · TCGCSV", t) or [None, ""])[1]
    seg = t[t.find("This month’s movers"):t.find("The Eastover Market Note")]
    parts = re.split(r"▲ Top 30-day movers|▼ Top 30-day decliners", seg)[1:]   # modern up/down, all-eras up/down
    use = parts[-2:] if len(parts) >= 4 else parts[:2]
    pat = re.compile(r"\|([^|]+)\|([\w.\-]+) · ([^|]+)\|(?:([a-z][a-z ]+)\|)?\$([\d,.]+)\|\$([\d,.]+)\|([+\-(][\d.]+%?\)?\+?)\|([+\-(]\$[\d,.]+\)?)\|")
    def parse(s):
        out = []
        for n, setc, fin, tag, now, then, ch, dch in pat.findall(s):
            now, then = num(now), num(then); pct = pc(ch.replace("%", "").replace("+", "")) if ch.startswith(("+", "(")) else None
            if pct is None or (pct > 0) != (not dch.startswith("(")): continue   # sanity: the published % and $ change must point the same way
            if now * usd < floor: continue
            out.append({"name": n.strip(), "set": setc.upper(), "number": "", "lang": "EN", "price": round(now * usd, 2), "old": None, "pct": pct,
                        "extra": "% as published by Eastover · " + fin + (" · " + tag if tag else ""), "url": url, "wills": wills(n)})
        return out
    up = parse(use[0]) if use else []; dn = parse(use[1]) if len(use) > 1 else []
    res = [board("ea-s", "singles", "Eastover Collects", "30-day movers (all eras)", "30 days", url, asof, "TCGplayer market price now vs ~30 days ago via TCGCSV, actively traded cards $10+",
                 sorted(up, key=lambda r: -r["pct"]), sorted(dn, key=lambda r: r["pct"]), len(up) + len(dn))]
    surl = "https://eastovercollects.com/sealed"; h = fetch(surl); items = {}
    for tr in re.findall(r"<tr>.*?</tr>", h, re.S):
        if "sealed-ret" not in tr: continue
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S); clean = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", x))).strip() for x in tds]
        if len(clean) < 6: continue
        _, name, typ, setn, price, ch = clean[:6]; setn = re.sub(r"\s+[A-Z0-9.]{2,}$", "", setn)
        if not ch or ch == "—" or not price.startswith("$"): continue
        try: pr = num(price); p30 = pc(ch.replace("%", ""))
        except Exception: continue
        items[(name, setn)] = {"name": name, "set": setn, "lang": "EN", "price": round(pr * usd, 2), "old": round(pr / (1 + p30 / 100) * usd, 2) if p30 > -100 else None, "pct": p30, "extra": typ, "url": surl, "wills": wills(name)}
    allz = [r for r in items.values() if r["price"] >= 20 and r["pct"] != 0]
    res.append(board("ea-z", "sealed", "Eastover Collects", "Sealed tracker: 30D change", "30 days", surl, asof, "TCGplayer market price vs ~30 days ago for every sealed product Eastover tracks (£20+), ranked here",
                     sorted([r for r in allz if r["pct"] > 0], key=lambda r: -r["pct"]), sorted([r for r in allz if r["pct"] < 0], key=lambda r: r["pct"]), len(items)))
    return res

def tcginvest(usd, floor):
    url = "https://tcginvest.uk/markets"; h = fetch(url); arts = re.findall(r"<article.*?</article>", h, re.S); sing, seal = [], []; asof = ""
    for a in arts:
        typ = re.search(r'font-medium px-1.5 py-0.5 rounded border truncate[^>]*>([^<]+)<', a); nm = re.search(r"<h2[^>]*>([^<]+)</h2>", a); pr = re.search(r"£([\d,.]+)</p>", a)
        o = re.search(r'title="Price observed ([\d-]+)"', a); ch = re.findall(r'(24H|7D)</span><span class="[^"]*">([+\-−])<!-- -->£([\d,.]+)<span[^>]*>[+\-−]<!-- -->([\d.]+)<!-- -->%', a)
        href = re.search(r'<a class="px-2.5[^"]*" href="([^"]+)"', a)
        if not (typ and nm and pr and ch): continue
        asof = o.group(1) if o else asof; d = {k: (-1 if s in "-−" else 1) * float(p) for k, s, g, p in ch}
        if "24H" not in d: continue
        typ = html.unescape(typ.group(1)); name = html.unescape(nm.group(1)); price = num(pr.group(1)); setn = re.search(r'title="([^"]+)" class="text-\[9px\] rounded bg-sky', a)
        raw = typ in ("RAW card", "Chase card")
        if raw:
            cl = re.sub(r"<[^>]+>", "|", a); cn = re.search(r"\|(\d{1,3}/\d{1,3}|[A-Z0-9-]+/[A-Z0-9]+)\|([^|]+)\|", re.sub(r"(\|\s*)+", "|", cl))
        row = {"name": name, "set": html.unescape(setn.group(1)) if setn else "", "lang": "JP" if "Japanese" in typ else "EN", "price": round(price, 2), "old": round(price / (1 + d["24H"] / 100), 2),
               "pct": d["24H"], "extra": f"{typ} · 7D {d.get('7D', 0):+.1f}%", "url": "https://tcginvest.uk" + href.group(1) if href and raw is False else url, "wills": wills(name)}
        if raw:
            if price >= floor: sing.append(row)
        elif price >= 20: seal.append(row)
    pull = lambda r: sorted([x for x in r if x["pct"] > 0], key=lambda x: -x["pct"])
    return [board("ti-z", "sealed", "TCG Invest UK", "Market movers: sealed", "24 hours", url, asof, "GBP price vs previous day, top risers per product category (ETB, booster box, bundle, UPC, Japanese box). The page publishes risers only", pull(seal), [], len(seal)),
            board("ti-s", "singles", "TCG Invest UK", "Market movers: raw cards", "24 hours", url, asof, "GBP price vs previous day, top risers per card category; cards under the floor are dropped", pull(sing), [], len(sing))]

def build(usd, floor=5.0):
    boards, errs, cover = [], [], {}
    for name, fn in (("PokeFocus", pokefocus), ("Sparkl", sparkl), ("Eastover", eastover), ("TCG Invest UK", tcginvest)):
        try: boards += fn(usd, floor)
        except Exception as e: errs.append(f"{name}: {e}")
    for k in ("singles", "sealed"):
        cover[k] = sum(b["count"] for b in boards if b["kind"] == k)
    return {"boards": boards, "errors": errs, "coverage": cover, "floor_gbp": floor, "sources": sorted({b["source"] for b in boards})}

if __name__ == "__main__":
    import sys; sys.path.insert(0, "/workspace"); import pokeprice
    m = build(pokeprice.rates()["USD"]); print("errors:", m["errors"], "coverage:", m["coverage"])
    for b in m["boards"]:
        print(f'\n{b["id"]} {b["source"]} {b["title"]} [{b["period"]}] asof {b["asof"]} rows {b["count"]} up {len(b["up"])} down {len(b["down"])}')
        for r in b["up"][:3] + b["down"][:2]: print(f'   {r["pct"]:+7.1f}% {r["name"]} ({r["set"]}) {r["lang"]} £{r["price"]} {r["extra"]}')
