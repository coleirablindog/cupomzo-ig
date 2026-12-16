"""Live trend signals without login: Amazon Brasil Mais Vendidos / Em Alta (category pages).
Mercado Livre public API and pages return 403 / suspicious-traffic wall without auth; Shopee is a JS-only SPA. Both logged as unavailable."""
import gzip, re, random, urllib.request, html, time

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
AMZ_CATS = ["", "electronics", "pet-products", "baby-products", "toys", "sports", "hi", "kitchen", "computers", "hpc",
            "books", "beauty", "videogames", "home", "appliances", "fashion"]

def _get(url, timeout=20):
    """curl (urllib's TLS/header fingerprint gets Amazon's captcha page)."""
    import subprocess
    r = subprocess.run(["curl", "-s", "-L", "--compressed", "-m", str(timeout), "-A", UA, "-H", "Accept-Language: pt-BR,pt;q=0.9",
                        "-H", "Accept: text/html,application/xhtml+xml", url], capture_output=True, timeout=timeout + 5)
    s = r.stdout.decode("utf-8", "replace")
    if "captcha" in s.lower() and len(s) < 20000: raise RuntimeError("captcha page")
    return s

def _get_urllib(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept-Language": "pt-BR,pt;q=0.9", "Accept-Encoding": "gzip",
                                               "Accept": "text/html,application/xhtml+xml"})
    r = urllib.request.urlopen(req, timeout=timeout); b = r.read()
    if r.headers.get("Content-Encoding") == "gzip" or b[:2] == b"\x1f\x8b": b = gzip.decompress(b)
    return b.decode("utf-8", "replace")

def _price(s):
    m = re.search(r"R\$\s?([\d.]+,\d{2})", s)
    return float(m.group(1).replace(".", "").replace(",", ".")) if m else None

def parse_amazon(page, kind, cat):
    out = []; seen = set()
    for i, m in enumerate(re.finditer(r'id="([A-Z0-9]{10})" class="p13n-sc-uncoverable-faceout"', page)):
        asin = m.group(1)
        if asin in seen: continue
        seen.add(asin)
        before = page[max(0, m.start() - 700):m.start()]; after = page[m.end():m.end() + 8000]
        rank = re.findall(r'zg-bdg-text">#(\d+)', before)
        title = re.search(r'line-clamp-\d[^>]*>([^<]{4,300})<', after)
        out.append({"store": "amazon", "external_id": asin, "rank": int(rank[-1]) if rank else len(seen),
                    "title": html.unescape(title.group(1)).strip() if title else None,
                    "live_price": _price(re.sub(r"<[^>]+>", " ", after[:6000])), "kind": kind, "category": cat or "geral"})
    return out

def amazon(n_cats=int(__import__("os").environ.get("TREND_CATS", "3")), seed=None):
    """Bestsellers + movers&shakers for the main page and n random categories. Returns {asin: best signal}, log."""
    rnd = random.Random(seed); cats = [""] + rnd.sample(AMZ_CATS[1:], min(n_cats, len(AMZ_CATS) - 1))
    sig, log = {}, []
    for cat in cats:
        for kind, base in (("mais_vendidos", "https://www.amazon.com.br/gp/bestsellers/"), ("em_alta", "https://www.amazon.com.br/gp/movers-and-shakers/")):
            url = base + cat
            try:
                items = parse_amazon(_get(url), kind, cat)
                log.append(f"OK {len(items):3d} {url}")
            except Exception as e:
                items = []; log.append(f"ERR {url} {str(e)[:80]}")
            for it in items:
                prev = sig.get(it["external_id"])
                if not prev or (it["rank"] or 99) < (prev["rank"] or 99): sig[it["external_id"]] = it
            time.sleep(2)
    return sig, log

def mercadolivre():
    for url in ("https://api.mercadolibre.com/trends/MLB", "https://www.mercadolivre.com.br/mais-vendidos"):
        try:
            s = _get(url)
            if "suspicious-traffic" in s or "UNAUTHORIZED" in s: return {}, [f"BLOCKED {url} (403 / suspicious-traffic wall)"]
            return {}, [f"OK? {url} (not parsed)"]
        except Exception as e:
            last = f"ERR {url} {str(e)[:60]}"
    return {}, [last]

def collect(seed=None):
    a, la = amazon(seed=seed); m, lm = mercadolivre()
    return a, la + lm + ["SKIP shopee (JS-only SPA, no public data without login)"]

if __name__ == "__main__":
    s, log = collect(); print("\n".join(log)); print(len(s), "amazon trending asins")
    for v in list(s.values())[:5]: print(v)
