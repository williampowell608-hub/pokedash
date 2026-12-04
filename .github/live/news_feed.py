#!/usr/bin/env python3
"""News feed for the dashboard News tab -> news_feed.json (about 40 newest items, balanced across sources, deduped, real items with links only).
Run:  python3 news_feed.py [--keep 40] [--cap 5]        (light: ~6 page fetches, RSS cached 1h, article images cached for ever)
Sources fetched directly (public, no login):
  PokeBeach front-page RSS (Community) · PokeGuardian homepage (Community) · Serebii daily news headings, TCG/event topics only (Community)
  YouTube channel RSS: PokeRev (+ JustInBasil, PokeGuardian when they post) (Community, titles+links only, last 21 days)
Sources the ROUTINE AGENT saves first (the tools cannot be called from a script), then this script reads them:
  news_x/*.json    raw output of the x search_posts_all / get_users_posts tools (official accounts, UK trackers). Handles are allow-listed below.
  news_web/reddit_<sub>.json   WebFetch of https://www.reddit.com/r/<sub>/hot.json?limit=25  (r/PokemonTCG, r/PokeInvesting; Reddit blocks curl)
  news_web/pkuk.json           pokemon.com/uk/news article pages fetched with WebFetch (curl is blocked): slug, title, summary, date, image
  news.json                    signals_scan.py output (PokeBeach + pokemon.com/uk items), used to fill gaps
Badges: Official = pokemon.com, @Pokemon, @PokemonTCG, @playpokemon, Pokemon Center; everything else = Community.
Item: id, source, handle, badge, kind(article|tweet|video|reddit), ts (UTC ISO), precise(bool; false = date only), title, summary, image, avatar, url, cats[], mons[], meta, also[]."""
import argparse, datetime as dt, glob, html, json, os, re, subprocess, time
D = "/workspace/pokecenter_watch"; P = lambda f: os.path.join(D, f); CACHE = "/workspace/.news_cache"
UA = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 Chrome/124 Safari/537.36"
NOW = dt.datetime.now(dt.timezone.utc)
MONS = ["Chansey", "Suicune", "Ho-Oh", "Lugia", "Blastoise", "Venusaur", "Pichu", "Raichu", "Gyarados", "Typhlosion", "Feraligatr", "Steelix", "Regirock", "Regice", "Registeel", "Latios", "Latias", "Kyogre", "Groudon", "Rayquaza", "Houndoom"]
OFFICIAL_X = {"pokemon", "pokemontcg", "playpokemon", "pokemoncenter"}
X_ALLOW = {"pokemon": "Pokémon", "pokemontcg": "Pokémon TCG", "playpokemon": "Play! Pokémon", "pokebeach": "PokeBeach", "pokeguardian": "PokeGuardian",
           "pokemartalerts": "PokeMart Alerts (UK)", "pokemondealstcg": "Pokémon Deals TCG", "tcgplayer": "TCGplayer"}
CATS = {"Releases": r"releas|reveal|launch|expansion|out now|pre-?order|coming|announce|set list|card list|leak|trademark|full art|new set|promo|schedule",
        "Sealed": r"\bbox\b|\btins?\b|collection|\betb\b|elite trainer|bundle|booster|ultra.?premium|\bupc\b|blister|sealed|build (&|and) battle",
        "Market": r"price|market|invest|worth|restock|in stock|sold out|invite|deal|psa|graded|grading|scalp|msrp|resale|\$\d|£\d|spike|crash|stock\b",
        "Japan": r"japan|japanese|\bjp\b|ポケモンカード|ポケカ|pokemon card game|nintendo|tokyo",
        "Events": r"championship|regional|tournament|league|prerelease|event|worlds|play! pok|battle marathon|challenge|cup\b|international|\beuic\b|vegas|london"}
def cats(text, mons):
    t = text.lower(); c = [k for k, p in CATS.items() if re.search(p, t)]
    if mons: c.append("Will's Pokémon")
    return c
def mons_in(text): return [m for m in MONS if re.search(r"(?<![a-z])" + re.escape(m.lower()) + r"(?![a-z])", text.lower())]

def fetch(url, hours=1, binary=False):
    os.makedirs(CACHE, exist_ok=True); fn = os.path.join(CACHE, re.sub(r"[^A-Za-z0-9]+", "_", url)[-150:])
    if os.path.exists(fn) and (hours is None or time.time() - os.path.getmtime(fn) < hours * 3600): return open(fn, errors="ignore").read()
    b = subprocess.run(["curl", "-s", "-L", "-m", "30", "-A", UA, url], capture_output=True, text=True, errors="ignore").stdout
    if len(b) > 500 and "Incapsula" not in b[:3000]: open(fn, "w").write(b); return b
    return open(fn, errors="ignore").read() if os.path.exists(fn) else ""
def clean(s): return re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", s or ""))).strip()
def short(s, n): s = s.strip(); return s if len(s) <= n else s[:n].rsplit(" ", 1)[0].rstrip(",;:.") + "…"
def iso(d): return d.astimezone(dt.timezone.utc).isoformat(timespec="seconds")
def date_only(s):
    for f in ("%Y-%m-%d", "%a, %d %b %Y", "%d %b %Y", "%d %B %Y"):
        try: return dt.datetime.strptime(s.strip()[:16 if "," in s else 11], f).replace(tzinfo=dt.timezone.utc, hour=12)
        except Exception: pass
    for f in ("%Y-%m-%d",):
        try: return dt.datetime.strptime(s.strip()[:10], f).replace(tzinfo=dt.timezone.utc, hour=12)
        except Exception: pass
    return None
def item(id, source, kind, badge, ts, precise, title, summary, url, image="", avatar="", handle="", meta="", force_cats=None):
    txt = f"{title} {summary}"; m = mons_in(txt)
    return {"id": id, "source": source, "handle": handle, "badge": badge, "kind": kind, "ts": iso(ts), "precise": precise, "title": title, "summary": summary, "image": image, "avatar": avatar,
            "url": url, "cats": force_cats if force_cats is not None else cats(txt, m), "mons": m, "meta": meta, "also": []}

def og_image(url):
    h = fetch(url, None); m = re.search(r'<meta[^>]+property="og:image"[^>]+content="([^"]+)"', h) or re.search(r'<meta[^>]+content="([^"]+)"[^>]+property="og:image"', h)
    return html.unescape(m.group(1)) if m else ""

def pokebeach(errs):
    s = fetch("https://www.pokebeach.com/forums/forums/front-page-news.18/index.rss"); out = []
    if "<item>" not in s: errs.append("PokeBeach RSS empty"); return out
    for n, it in enumerate(re.findall(r"<item>(.*?)</item>", s, re.S)[:14]):
        t = clean(re.search(r"<title>(.*?)</title>", it, re.S).group(1)); l = re.search(r"<link>(.*?)</link>", it).group(1).strip()
        pd = re.search(r"<pubDate>(.*?)</pubDate>", it); body = re.search(r"<content:encoded><!\[CDATA\[(.*?)\]\]>", it, re.S)
        try: ts = dt.datetime.strptime(pd.group(1).strip(), "%a, %d %b %Y %H:%M:%S %z")
        except Exception: continue
        txt = re.sub(r"Click to expand\.\.\.|Read more", "", clean(body.group(1) if body else ""))
        img = re.search(r'<img[^>]+src="(https?://[^"]+)"', body.group(1)) if body else None
        image = html.unescape(img.group(1)) if img and "smilies" not in img.group(1) else (og_image(l) if n < 8 else "")
        out.append(item("pb:" + l, "PokeBeach", "article", "Community", ts, True, t, short(txt, 230), l, image, "", "pokebeach.com"))
    return out

def pokeguardian(errs):
    h = fetch("https://www.pokeguardian.com/"); out = []
    arts = re.findall(r"<article.*?</article>", h, re.S)
    if not arts: errs.append("PokeGuardian page empty"); return out
    for a in arts[:12]:
        href = re.search(r'class="jw-news-color-heading[^>]*href="([^"]+)"', a) or re.search(r'href="(/\d+_[^"]+)"', a); t = re.search(r'<h2 class="jw-news-post__title">(.*?)</h2>', a, re.S)
        d = re.search(r'<span class="jw-news-date">([^<]+)</span>', a); img = re.search(r"background-image: url\(([^)]+)\)", a); lead = re.search(r'jw-news-post__lead[^>]*>(.*?)</div>', a, re.S)
        if not (href and t and d): continue
        ts = date_only(d.group(1));
        if not ts: continue
        u = "https://www.pokeguardian.com" + href.group(1)
        out.append(item("pg:" + u, "PokeGuardian", "article", "Community", ts, False, clean(t.group(1)), short(clean(lead.group(1)) if lead else "", 230), u, html.unescape(img.group(1)) if img else "", "", "pokeguardian.com"))
    return out

def serebii(errs):
    h = fetch("https://www.serebii.net/index.php", 1) or fetch("https://www.serebii.net/", 1); out = []
    for href, ident, text in re.findall(r'<h2><a href="(/news/\d{4}/[^"]+)" id="([^"]+)">(.*?)</a></h2>', h, re.S)[:6]:
        day = date_only(ident.replace("-", " "))
        if not day: continue
        for tp in [x.strip() for x in clean(text).split(" + ")]:
            tp2 = re.sub(r"^\w+day:\s*", "", tp)
            if re.search(r"trading card game|\btcg\b(?! (pocket|live))|regional championship|card game", tp2, re.I) and not re.search(r"pocket|\blive\b", tp2, re.I):
                out.append(item("sb:" + ident + tp2[:30], "Serebii", "article", "Community", day, False, "Serebii: " + tp2, "From Serebii's daily Pokémon news for " + day.strftime("%-d %B %Y") + ".", "https://www.serebii.net" + href, "", "", "serebii.net"))
    return out

YT = {"PokeRev": "UCUHYM7gs-GZpRGEsskTEqzQ", "JustInBasil": "UCtgOKNZRDs8Atbj7j8VVKGw", "PokeGuardian (YouTube)": "UCd8atw_LNeXe2WMqS50vBMA"}
def youtube(errs):
    out = []
    for name, cid in YT.items():
        x = fetch("https://www.youtube.com/feeds/videos.xml?channel_id=" + cid, 3)
        for e in re.findall(r"<entry>(.*?)</entry>", x, re.S)[:4]:
            try: ts = dt.datetime.fromisoformat(re.search(r"<published>(.*?)</published>", e).group(1))
            except Exception: continue
            if (NOW - ts).days > 21: continue
            t = clean(re.search(r"<title>(.*?)</title>", e, re.S).group(1)); l = re.search(r'<link rel="alternate" href="([^"]+)"', e).group(1)
            th = re.search(r'<media:thumbnail url="([^"]+)"', e)
            out.append(item("yt:" + l, name, "video", "Community", ts, True, t, "New video on " + name.split(" (")[0] + "'s YouTube channel.", l, th.group(1) if th else "", "", "youtube.com", "Video"))
    return out

def load_json_blob(f):
    t = open(f, errors="ignore").read()
    try: return json.JSONDecoder().raw_decode(t, t.index("{"))[0]      # tolerant of header/footer text around the tool output
    except Exception: return None
def xposts(errs):
    out = []; seen = set()
    for f in sorted(glob.glob(P("news_x/*.json"))):
        d = load_json_blob(f)
        if not d or "data" not in d: continue
        users = {u["id"]: u for u in (d.get("includes") or {}).get("users", [])}; media = {m["media_key"]: m for m in (d.get("includes") or {}).get("media", [])}
        for p in d["data"]:
            u = users.get(p.get("author_id"), {}); h = (u.get("username") or "").lower()
            if h not in X_ALLOW or p["id"] in seen: continue
            seen.add(p["id"]); txt = html.unescape(((p.get("note_tweet") or {}).get("text")) or p.get("text") or "")
            if re.match(r"@\w+", txt): continue                                    # replies
            if h == "tcgplayer" and not re.search(r"pok[eé]mon|pikachu|charizard|\bptcg\b", txt, re.I): continue
            txt = re.sub(r"\s*https://t\.co/\w+", "", txt).strip(); txt = re.sub(r"[ \t]+", " ", txt)
            if len(txt) < 25 or re.search(r"sharing my articles|never win|giveaway|follow us|use code|#ad\b", txt, re.I): continue
            img = ""
            for k in (p.get("attachments") or {}).get("media_keys", []):
                m = media.get(k) or {}; img = m.get("url") or m.get("preview_image_url") or ""
                if img: break
            ts = dt.datetime.fromisoformat(p["created_at"].replace("Z", "+00:00")); pm = p.get("public_metrics") or {}
            meta = (f'♥ {pm["like_count"]:,}' if pm.get("like_count") else "")
            it = item("x:" + p["id"], u.get("name") or X_ALLOW[h], "tweet", "Official" if h in OFFICIAL_X else "Community", ts, True, short(txt.split("\n")[0], 110), txt, p.get("url") or f'https://x.com/{u["username"]}/status/{p["id"]}',
                      img, (u.get("profile_image_url") or "").replace("_normal", "_bigger"), "@" + u["username"], meta)
            if h in ("pokemartalerts", "pokemondealstcg") and "Market" not in it["cats"]: it["cats"].append("Market")
            if not it["cats"] and not (h == "pokemontcg"): continue                 # chatter with no TCG/market/event angle
            out.append(it)
    if not out: errs.append("no X posts saved in news_x/ (routine should run the x search first)")
    return out

def reddit(errs):
    out = []; dec = json.JSONDecoder()
    for f in sorted(glob.glob(P("news_web/reddit_*.json"))):
        sub = os.path.basename(f)[7:-5]; t = open(f, errors="ignore").read(); n = 0
        for m in re.finditer(r'\{"kind": "t3", "data": ', t):
            try: o, _ = dec.raw_decode(t, m.end())              # tolerant of a WebFetch-truncated tail
            except Exception: continue
            if o.get("stickied") or o.get("over_18") or o.get("score", 0) < 100 or re.search(r"megathread|weekly|daily|discord|patreon", o.get("title", ""), re.I): continue
            ts = dt.datetime.fromtimestamp(o["created_utc"], dt.timezone.utc)
            if ts > NOW + dt.timedelta(hours=1) or (NOW - ts).days > 3: continue
            th = html.unescape(o.get("thumbnail") or ""); prev = ((o.get("preview") or {}).get("images") or [{}])[0].get("source", {}).get("u", "")
            img = html.unescape(prev) if prev else (th if th.startswith("http") else "")
            body = short(clean(html.unescape(o.get("selftext") or "")), 220) or "Discussion on r/" + sub + "."
            out.append(item("rd:" + o["id"], "r/" + sub, "reddit", "Community", ts, True, html.unescape(o["title"]), body, "https://www.reddit.com" + o["permalink"], img, "", "r/" + sub,
                            f'▲ {o["score"]:,} · {o["num_comments"]:,} comments'))
    if not out: errs.append("no Reddit posts saved in news_web/ (routine should WebFetch the hot.json pages)")
    return out

def pkuk(errs):
    out = []; seen = set(); f = P("news_web/pkuk.json")
    if os.path.exists(f):
        for x in json.load(open(f))["items"]:
            ts = date_only(x["date"]); u = "https://www.pokemon.com/uk/news/" + x["slug"]; seen.add(x["slug"])
            if ts: out.append(item("pkuk:" + x["slug"], "pokemon.com/uk", "article", "Official", ts, False, x["title"], x["summary"], u, x.get("image", ""), "", "pokemon.com/uk"))
    return out, seen

def newsjson(known_urls, seen_slugs):
    out = []
    if not os.path.exists(P("news.json")): return out
    for x in json.load(open(P("news.json")))["items"]:
        ts = date_only(x.get("date") or "") or dt.datetime.fromisoformat(x["added"])
        if x["src"] == "pokemon.com/uk":
            slug = x["id"].split(":", 1)[1]
            if slug in seen_slugs: continue
            out.append(item(x["id"], "pokemon.com/uk", "article", "Official", ts, False, re.sub(r"\bTcg\b", "TCG", x["title"].replace("pokemon", "Pokémon").replace("Pokemon", "Pokémon").replace("tcg", "TCG")), "Official announcement on pokemon.com/uk.", x["url"], "", "", "pokemon.com/uk"))
        elif x["url"] not in known_urls:
            out.append(item(x["id"], "PokeBeach", "article", "Community", ts, False, x["title"], x.get("why", ""), x["url"], "", "", "pokebeach.com"))
    return out

def toks(s): return set(w for w in re.findall(r"[a-z0-9é]+", s.lower()) if len(w) > 2) - {"the", "and", "for", "with", "pokemon", "pokémon", "card", "game", "tcg"}
RANK = {"article": 3, "video": 2, "reddit": 1, "tweet": 0}
def dedupe(items):
    items = sorted(items, key=lambda i: (-RANK[i["kind"]] - (0.5 if i["image"] else 0), i["ts"]))
    keep = []
    for it in items:
        tk = toks(it["title"]); dup = None
        for k in keep:
            if it["url"] == k["url"]: dup = k; break
            a = toks(k["title"]);
            if tk and a and len(tk & a) / len(tk | a) >= 0.6 and abs((dt.datetime.fromisoformat(it["ts"]) - dt.datetime.fromisoformat(k["ts"])).days) <= 3: dup = k; break
        if dup:
            nm = it["handle"] or it["source"]
            if nm != (dup["handle"] or dup["source"]) and nm not in dup["also"]: dup["also"].append(nm)
        else: keep.append(it)
    return keep

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--keep", type=int, default=40); ap.add_argument("--cap", type=int, default=8); o = ap.parse_args()
    errs = []; items = []; per = {}
    pk, slugs = pkuk(errs)
    for name, fn in (("PokeBeach", lambda: pokebeach(errs)), ("PokeGuardian", lambda: pokeguardian(errs)), ("Serebii", lambda: serebii(errs)), ("YouTube", lambda: youtube(errs)),
                     ("X", lambda: xposts(errs)), ("Reddit", lambda: reddit(errs))):
        try: got = fn()
        except Exception as e: got = []; errs.append(f"{name}: {e}")
        per[name] = len(got); items += got
    items += pk; per["pokemon.com/uk"] = len(pk)
    items += newsjson({i["url"] for i in items}, slugs)
    items = [i for i in items if (NOW - dt.datetime.fromisoformat(i["ts"])).days <= 21 and dt.datetime.fromisoformat(i["ts"]) <= NOW + dt.timedelta(hours=14)]
    items = dedupe(items); items.sort(key=lambda i: i["ts"], reverse=True)
    out = []; cnt = {}
    for i in items:                                                   # balance: cap per source (X handles count separately, lower cap)
        key = i["handle"] if i["kind"] == "tweet" else i["source"]; cap = 4 if i["kind"] == "tweet" else (3 if i["kind"] == "reddit" else o.cap)
        if cnt.get(key, 0) >= cap: continue
        cnt[key] = cnt.get(key, 0) + 1; out.append(i)
        if len(out) >= o.keep: break
    for i in out:
        age = (NOW - dt.datetime.fromisoformat(i["ts"])).total_seconds() / 3600
        i["breaking"] = age < 24 if i["precise"] else dt.datetime.fromisoformat(i["ts"]).date() == NOW.date()
    cand = [i for i in out if i["image"] and i["kind"] in ("article", "tweet") and (NOW - dt.datetime.fromisoformat(i["ts"])).total_seconds() < 72 * 3600]
    best = max(cand, key=lambda i: (i["badge"] == "Official") * 1.2 + (i["kind"] == "article") * 1.5 + len(i["cats"]) * .3 + (i["breaking"]) * 2.5 + len(i["also"]) * .4, default=None)
    for i in out: i["top"] = i is best
    res = {"generated_at": iso(NOW), "counts": {"items": len(out), "official": sum(i["badge"] == "Official" for i in out), "community": sum(i["badge"] == "Community" for i in out),
           "sources": len(cnt), "fetched": per}, "errors": errs, "items": out}
    json.dump(res, open(P("news_feed.json"), "w"), indent=1, ensure_ascii=False)
    print(f'news_feed.json: {len(out)} items ({res["counts"]["official"]} Official, {res["counts"]["community"]} Community) from {len(cnt)} sources; raw fetched {per}')
    if errs: print("notes:", "; ".join(errs))
    by = {}
    for i in out: by[i["source"] if i["kind"] != "tweet" else i["handle"]] = by.get(i["source"] if i["kind"] != "tweet" else i["handle"], 0) + 1
    print("per source:", by)
    for i in out[:6]: print(f'  [{i["badge"][:3]}] {i["ts"][5:16]} {i["source"]}{" " + i["handle"] if i["kind"]=="tweet" else ""}: {i["title"][:90]} {"(TOP)" if i["top"] else ""} {"BREAKING" if i["breaking"] else ""} {i["cats"]}')
if __name__ == "__main__": main()
