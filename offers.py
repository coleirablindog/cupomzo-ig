"""Read active offers/coupons of cupomzo.com.br (public read-only Supabase REST, same data the site shows)."""
import os, json, urllib.request, collections
HERE = os.path.dirname(os.path.abspath(__file__))

def _env():
    if os.environ.get("SUPABASE_URL") and os.environ.get("SUPABASE_PUBLISHABLE_KEY"):
        return {"SUPABASE_URL": os.environ["SUPABASE_URL"], "SUPABASE_PUBLISHABLE_KEY": os.environ["SUPABASE_PUBLISHABLE_KEY"]}
    env = {}
    for line in open(os.path.join(HERE, "supabase.env")):
        if "=" in line:
            k, v = line.strip().split("=", 1); env[k] = v
    return env

def _get(path):
    e = _env(); out = []; off = 0
    while True:
        sep = "&" if "?" in path else "?"
        req = urllib.request.Request(f"{e['SUPABASE_URL']}/rest/v1/{path}{sep}limit=1000&offset={off}",
                                     headers={"apikey": e["SUPABASE_PUBLISHABLE_KEY"], "User-Agent": "cupomzo-ig/1.0"})
        d = json.load(urllib.request.urlopen(req, timeout=30)); out += d
        if len(d) < 1000: return out
        off += 1000

PCOLS = "id,store,external_id,title,price_brl,old_price_brl,image_url,category,rank,highlight,product_url,affiliate_url,short_code,first_seen_at,last_seen_at,price_seen_at"
CCOLS = "id,store,code,title,description,discount_text,min_purchase_brl,expires_at,verified_at,url,affiliate_url"

def products(require_photo=True):
    rows = _get(f"products?select={PCOLS}&is_active=eq.true&order=rank.asc.nullslast")
    out = []
    for r in rows:
        if require_photo and not (r.get("image_url") or "").startswith("https://"): continue
        r["price"] = float(r["price_brl"]) if r["price_brl"] is not None else None
        r["old_price"] = float(r["old_price_brl"]) if r["old_price_brl"] is not None else None
        r["discount_pct"] = round((1 - r["price"] / r["old_price"]) * 100) if r["price"] and r["old_price"] and r["old_price"] > r["price"] else None
        r["site_link"] = f"https://cupomzo.com.br/ir/{r['id']}"       # tracked redirect used by the site
        r["site_image"] = f"https://cupomzo.com.br/img/{r['id']}"     # same-origin proxy of the photo
        out.append(r)
    return out

def coupons():
    rows = _get(f"coupons?select={CCOLS}&is_active=eq.true&order=verified_at.desc.nullslast")
    for r in rows:
        r["site_link"] = f"https://cupomzo.com.br/ir/cupom/{r['id']}"
    return rows

if __name__ == "__main__":
    P = products(False); C = coupons()
    print("products", len(P), "with photo", sum(1 for p in P if p["image_url"]))
    print(collections.Counter(p["store"] for p in P))
    print("with old price/discount", sum(1 for p in P if p.get("old_price") and p.get("price") and p["old_price"] > p["price"]))
    print("coupons", len(C), collections.Counter(c["store"] for c in C), "with code", sum(1 for c in C if c["code"]), "with expiry", sum(1 for c in C if c["expires_at"]))
    json.dump(products(True), open(os.path.join(HERE, "products.json"), "w"), ensure_ascii=False, indent=1)
    json.dump(C, open(os.path.join(HERE, "coupons.json"), "w"), ensure_ascii=False, indent=1)

def ensure_short_code(product_id):
    """Return products.short_code for this product, assigning one in the DB if missing (RPC, idempotent).
    Used only for products that are about to be posted on Telegram. Returns None on failure."""
    e = _env()
    req = urllib.request.Request(f"{e['SUPABASE_URL']}/rest/v1/rpc/cupomzo_assign_short_code",
                                 data=json.dumps({"p_id": product_id}).encode(), method="POST",
                                 headers={"apikey": e["SUPABASE_PUBLISHABLE_KEY"], "Content-Type": "application/json",
                                          "User-Agent": "cupomzo-ig/1.0"})
    try:
        code = json.load(urllib.request.urlopen(req, timeout=30))
    except Exception:
        return None
    return code if isinstance(code, str) and code else None
