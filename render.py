#!/usr/bin/env python3
"""Cupomzo Instagram renderer: 1080x1350 feed images (Pillow). Templates: offer, coupon, promo.
Usage: python3 render.py offer <product_id> out.png | coupon <coupon_id> out.png | promo [variant 0-3] out.png | samples
"""
import io, os, sys, json, urllib.request, datetime
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageOps
HERE = os.path.dirname(os.path.abspath(__file__))
W, H = 1080, 1350
ORANGE = (255, 107, 44); DARK = (28, 28, 30); GRAY = (110, 110, 116); LIGHT = (255, 244, 237); WHITE = (255, 255, 255); GREEN = (22, 163, 74); RED = (220, 38, 38)
M = 72  # safe margin (also keeps content inside the 4:5 / 3:4 profile-grid crops)
FD = os.path.join(HERE, "fonts", "Montserrat-")
def F(w, size): return ImageFont.truetype(FD + w + ".ttf", size)
STORE = {"amazon": ("Amazon", (35, 47, 62)), "mercadolivre": ("Mercado Livre", (255, 205, 0)), "shopee": ("Shopee", (238, 77, 45))}
STORE_TXT = {"amazon": WHITE, "mercadolivre": (45, 50, 130), "shopee": WHITE}
CTA = "Link na bio  •  cupomzo.com.br"

def save(img, out):
    """Saves out (png or jpg) and always also a .jpg sibling: Instagram Graph API publishing accepts JPEG only."""
    rgb = img.convert("RGB"); rgb.save(out, quality=95)
    if not out.lower().endswith((".jpg", ".jpeg")): rgb.save(os.path.splitext(out)[0] + ".jpg", quality=92, optimize=True)

def brl(v): return "R$ " + f"{v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
def brl_int(v): return "R$ " + f"{v:,.0f}".replace(",", ".")
def tw(d, t, f): return d.textlength(t, font=f)

def wrap(d, text, font, maxw, maxlines):
    words, lines, cur = text.split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if tw(d, t, font) <= maxw: cur = t
        else:
            lines.append(cur); cur = w
    lines.append(cur)
    if len(lines) > maxlines:
        lines = lines[:maxlines]; l = lines[-1]
        while tw(d, l + "…", font) > maxw and " " in l: l = l.rsplit(" ", 1)[0]
        lines[-1] = l.rstrip(" ,.-–|") + "…"
    return lines

def clean_title(t):
    t = " ".join(t.split())
    return t

def center(d, y, text, font, fill, cx=W // 2):
    d.text((cx - tw(d, text, font) / 2, y), text, font=font, fill=fill)

def ticket(size, color=WHITE, mark=ORANGE):
    """Logo mark: coupon ticket with %."""
    w, h = size, int(size * 0.72)
    s = 4; im = Image.new("RGBA", (w * s, h * s), (0, 0, 0, 0)); d = ImageDraw.Draw(im)
    d.rounded_rectangle((0, 0, w * s - 1, h * s - 1), radius=int(h * s * .14), fill=color)
    r = int(h * s * .13)
    for x in (0, w * s):
        d.ellipse((x - r, h * s // 2 - r, x + r, h * s // 2 + r), fill=(0, 0, 0, 0))
    # transparent notch needs alpha cut
    f = F("ExtraBold", int(h * s * .62)); t = "%"
    bb = d.textbbox((0, 0), t, font=f)
    d.text(((w * s - (bb[2] - bb[0])) / 2 - bb[0], (h * s - (bb[3] - bb[1])) / 2 - bb[1] + h * s * .03), t, font=f, fill=mark)
    return im.resize((w, h), Image.LANCZOS)

def logo(img, x, y, h=64, dark_text=False):
    d = ImageDraw.Draw(img)
    t = ticket(int(h * 1.35), color=WHITE if not dark_text else ORANGE, mark=ORANGE if not dark_text else WHITE)
    img.paste(t, (x, y + (h - t.height) // 2), t)
    f = F("ExtraBold", int(h * .78))
    d.text((x + t.width + 16, y + (h - int(h * .78)) // 2 - 4), "cupomzo", font=f, fill=WHITE if not dark_text else ORANGE)
    return x + t.width + 16 + int(tw(d, "cupomzo", f))

def header(img, tag=None):
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, 190), fill=ORANGE)
    logo(img, M, 58, 72)
    if tag:
        f = F("Bold", 30); w = tw(d, tag, f) + 48
        d.rounded_rectangle((W - M - w, 70, W - M, 126), radius=28, fill=WHITE)
        d.text((W - M - w + 24, 79), tag, font=f, fill=ORANGE)

def footer(img, text=CTA):
    d = ImageDraw.Draw(img)
    d.rectangle((0, H - 150, W, H), fill=ORANGE)
    f = F("ExtraBold", 44)
    center(d, H - 150 + (150 - 44) // 2 - 6, text, f, WHITE)

def pill(d, x, y, text, bg, fg, size=32, padx=28, pady=12):
    f = F("Bold", size); w = tw(d, text, f) + 2 * padx; h = size + 2 * pady + 6
    d.rounded_rectangle((x, y, x + w, y + h), radius=h // 2, fill=bg)
    d.text((x + padx, y + pady - 1), text, font=f, fill=fg)
    return w, h

def fetch_image(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 cupomzo-ig/1.0"})
    return Image.open(io.BytesIO(urllib.request.urlopen(req, timeout=30).read())).convert("RGBA")

def product_photo(p):
    for u in (p.get("site_image"), p.get("image_url")):
        if not u: continue
        try: return fetch_image(u)
        except Exception as e: print("img fail", u, e, file=sys.stderr)
    raise RuntimeError("no photo for product " + p["id"] + " (never publish without photo)")

def drop_shadow(img, box, radius, blur=24, off=10, alpha=40):
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0)); sd = ImageDraw.Draw(sh)
    x0, y0, x1, y1 = box
    sd.rounded_rectangle((x0, y0 + off, x1, y1 + off), radius=radius, fill=(0, 0, 0, alpha))
    sh = sh.filter(ImageFilter.GaussianBlur(blur)); img.alpha_composite(sh)

# ------------------------------------------------------------------ (a) offer
def offer_card(p, out):
    img = Image.new("RGBA", (W, H), LIGHT); header(img, "ACHADO DO DIA" if not p.get("discount_pct") else "OFERTA")
    d = ImageDraw.Draw(img)
    box = (M, 230, W - M, 230 + 640)
    drop_shadow(img, box, 40); d = ImageDraw.Draw(img)
    d.rounded_rectangle(box, radius=40, fill=WHITE)
    ph = product_photo(p); pad = 36
    iw, ih = box[2] - box[0] - 2 * pad, box[3] - box[1] - 2 * pad
    bg = Image.new("RGBA", ph.size, WHITE); bg.alpha_composite(ph); ph = bg.convert("RGB")
    ph = ImageOps.contain(ph, (iw, ih), Image.LANCZOS)
    img.paste(ph, (box[0] + pad + (iw - ph.width) // 2, box[1] + pad + (ih - ph.height) // 2))
    # store pill (top-left on card)
    name, col = STORE.get(p["store"], (p["store"], ORANGE)); d = ImageDraw.Draw(img)
    pill(d, box[0] + 28, box[1] + 28, name, col, STORE_TXT.get(p["store"], WHITE), 30, 24, 8)
    # discount badge (top-right on card)
    if p.get("discount_pct"):
        cx, cy, r = box[2] - 28 - 92, box[1] + 28 + 92, 92
        d.ellipse((cx - r, cy - r, cx + r, cy + r), fill=RED)
        center(d, cy - 62, f"-{p['discount_pct']}%", F("ExtraBold", 64), WHITE, cx)
        center(d, cy + 12, "OFF", F("ExtraBold", 46), WHITE, cx)
    # title
    ft = F("Bold", 42); y = box[3] + 40
    for l in wrap(d, clean_title(p["title"]), ft, W - 2 * M, 2):
        d.text((M, y), l, font=ft, fill=DARK); y += 54
    # price
    y += 14
    if p.get("price"):
        if p.get("old_price") and p["old_price"] > p["price"]:
            fo = F("Medium", 36); old = "de " + brl(p["old_price"]); d.text((M, y), old, font=fo, fill=GRAY)
            pw = tw(d, "de ", fo); lw = tw(d, old, fo); d.line((M + pw, y + 24, M + lw, y + 24), fill=GRAY, width=3)
            y += 46
            d.text((M, y - 6), "por", font=F("Medium", 36), fill=DARK)
            d.text((M + 76, y - 22), brl(p["price"]), font=F("ExtraBold", 86), fill=ORANGE)
        else:
            d.text((M, y), brl(p["price"]), font=F("ExtraBold", 96), fill=ORANGE)
    footer(img); save(img, out); return out

# ------------------------------------------------------------------ (b) coupon
def coupon_card(c, out):
    img = Image.new("RGBA", (W, H), LIGHT); header(img, "CUPOM")
    d = ImageDraw.Draw(img)
    name, col = STORE.get(c["store"], (c["store"], ORANGE))
    box = (M, 240, W - M, 1130); drop_shadow(img, box, 48); d = ImageDraw.Draw(img)
    d.rounded_rectangle(box, radius=48, fill=WHITE)
    # ticket notches
    ny = 770
    for x in (box[0], box[2]): d.ellipse((x - 44, ny - 44, x + 44, ny + 44), fill=LIGHT)
    for x in range(box[0] + 70, box[2] - 70, 36): d.line((x, ny, x + 18, ny), fill=(225, 205, 192), width=4)
    pill(d, M + 44, 296, name, col, STORE_TXT.get(c["store"], WHITE), 34, 30, 10)
    disc = c.get("discount_text") or "Desconto"
    fs = 170
    while tw(d, disc, F("ExtraBold", fs)) > box[2] - box[0] - 100: fs -= 10
    center(d, 385, disc, F("ExtraBold", fs), ORANGE)
    ft = F("Bold", 36)
    t = c.get("title") or ""
    y = 385 + fs + 40
    for l in wrap(d, t, ft, box[2] - box[0] - 120, 2):
        center(d, y, l, ft, DARK); y += 52
    # code / how to use
    code = (c.get("code") or "").strip()
    if code:
        center(d, 812, "USE O CÓDIGO", F("Bold", 34), GRAY)
        fc = 100
        while tw(d, code, F("ExtraBold", fc)) > box[2] - box[0] - 220: fc -= 8
        w = tw(d, code, F("ExtraBold", fc)) + 100
        d.rounded_rectangle((W / 2 - w / 2, 868, W / 2 + w / 2, 868 + fc + 60), radius=24, fill=LIGHT, outline=ORANGE, width=6)
        center(d, 868 + 26, code, F("ExtraBold", fc), DARK)
        yy = 868 + fc + 90
    else:
        center(d, 840, "CUPOM AUTOMÁTICO", F("ExtraBold", 54), DARK)
        center(d, 920, "Ative direto na página da loja", F("Medium", 38), GRAY)
        yy = 1010
    meta = []
    if c.get("min_purchase_brl"): meta.append("Compra mín. " + brl_int(float(c["min_purchase_brl"])))
    if c.get("expires_at"):
        dt = datetime.datetime.fromisoformat(c["expires_at"].replace("Z", "+00:00")) - datetime.timedelta(hours=3)
        meta.append("Válido até " + dt.strftime("%d/%m"))
    if meta: center(d, min(yy, 1050), "  •  ".join(meta), F("SemiBold", 36), GREEN)
    center(d, 1152, "Cupom grátis, é só usar!", F("Bold", 34), DARK)
    footer(img); save(img, out); return out

# ------------------------------------------------------------------ (c) promo
PROMOS = [
    ("Todo dia, novos", "cupons grátis", "Economize de graça, é só usar"),
    ("Achadinhos com", "desconto de verdade", "Selecionamos as melhores ofertas pra você"),
    ("Antes de comprar,", "confira os cupons", "Economize de graça em cupomzo.com.br"),
    ("Ofertas novas", "toda hora no site", "Salve esse post e volte sempre"),
]
def promo_card(variant, out, stats=None):
    a, b, c = PROMOS[variant % len(PROMOS)]
    img = Image.new("RGBA", (W, H), ORANGE); d = ImageDraw.Draw(img)
    # soft circles
    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0)); od = ImageDraw.Draw(ov)
    od.ellipse((-260, -260, 420, 420), fill=(255, 255, 255, 28)); od.ellipse((W - 420, H - 620, W + 280, H + 80), fill=(255, 255, 255, 24))
    img.alpha_composite(ov); d = ImageDraw.Draw(img)
    t = ticket(300); img.paste(t, ((W - t.width) // 2, 190), t)
    center(d, 470, "cupomzo", F("ExtraBold", 84), WHITE)
    fa, fb = F("ExtraBold", 84), F("ExtraBold", 96)
    center(d, 600, a, fa, WHITE)
    bw = tw(d, b, fb) + 80
    d.rounded_rectangle((W / 2 - bw / 2, 710, W / 2 + bw / 2, 710 + 140), radius=70, fill=WHITE)
    center(d, 710 + 16, b, fb, ORANGE)
    center(d, 905, c, F("SemiBold", 38), WHITE)
    # store chips
    x = M + 40; y = 1010
    chips = [("Amazon", STORE["amazon"][1], WHITE), ("Shopee", STORE["shopee"][1], WHITE), ("Mercado Livre", STORE["mercadolivre"][1], STORE_TXT["mercadolivre"])]
    f = F("Bold", 32); tot = sum(tw(d, n, f) + 56 for n, _, _ in chips) + 20 * 2; x = (W - tot) / 2
    for n, bg, fg in chips:
        w, _ = pill(d, int(x), y, n, WHITE, ORANGE, 32, 28, 10); x += w + 20
    if stats: center(d, 1100, stats, F("Bold", 36), WHITE)
    d.rounded_rectangle((M + 40, 1180, W - M - 40, 1180 + 100), radius=50, fill=DARK)
    center(d, 1180 + 24, CTA, F("ExtraBold", 42), WHITE)
    save(img, out); return out

def load(name):
    p = os.path.join(HERE, name)
    if not os.path.exists(p):
        import offers; offers.main_dump() if hasattr(offers, "main_dump") else None
    return json.load(open(p))

if __name__ == "__main__":
    a = sys.argv[1:]
    if not a: print(__doc__); sys.exit()
    sys.path.insert(0, HERE); import offers
    os.makedirs(os.path.join(HERE, "out"), exist_ok=True)
    if a[0] == "samples":
        P = offers.products(True); C = offers.coupons()
        disc = sorted([p for p in P if p["discount_pct"] and p["store"] != "shopee"], key=lambda p: -p["discount_pct"])
        p1 = next(p for p in disc if p["discount_pct"] < 80)
        p2 = next(p for p in P if not p["discount_pct"] and p["store"] == "amazon")
        c1 = next(c for c in C if c["code"] and c["expires_at"]); c2 = next(c for c in C if not c["code"] and c["store"] == "amazon")
        print(offer_card(p1, "out/sample_offer_discount.png")); print(offer_card(p2, "out/sample_offer_price_only.png"))
        print(coupon_card(c1, "out/sample_coupon_code.png")); print(coupon_card(c2, "out/sample_coupon_auto.png"))
        print(promo_card(0, "out/sample_promo.png", f"{len(P)} ofertas e {len(C)} cupons no site agora"))
    elif a[0] == "offer": offer_card(next(p for p in offers.products(True) if p["id"] == a[1]), a[2])
    elif a[0] == "coupon": coupon_card(next(c for c in offers.coupons() if c["id"] == a[1]), a[2])
    elif a[0] == "promo": promo_card(int(a[1]), a[2])


# ------------------------------------------------------------------ stories 9:16
SW, SH, SAFE = 1080, 1920, 250
def story_from(card_fn, item, out, top_text="OFERTA DO DIA", bottom_text=None):
    """9:16 Story: the 4:5 card scaled into the middle safe zone (nothing in the top/bottom 250 px except background)."""
    tmp = out + ".card.png"; card_fn(item, tmp)
    card = Image.open(tmp).convert("RGB"); os.remove(tmp)
    j = os.path.splitext(tmp)[0] + ".jpg"
    if os.path.exists(j): os.remove(j)
    img = Image.new("RGBA", (SW, SH), ORANGE); d = ImageDraw.Draw(img)
    avail_h = SH - 2 * SAFE - 150
    sc = min((SW - 2 * 60) / card.width, avail_h / card.height)
    cw, ch = int(card.width * sc), int(card.height * sc)
    card = card.resize((cw, ch), Image.LANCZOS)
    y0 = SAFE + 90
    center(d, SAFE + 10, top_text, F("ExtraBold", 54), WHITE, SW // 2)
    mask = Image.new("L", (cw, ch), 0); ImageDraw.Draw(mask).rounded_rectangle((0, 0, cw - 1, ch - 1), radius=36, fill=255)
    img.paste(card, ((SW - cw) // 2, y0), mask)
    if bottom_text:
        f = F("ExtraBold", 44); w = tw(d, bottom_text, f) + 80; y = y0 + ch + 40
        d.rounded_rectangle(((SW - w) / 2, y, (SW + w) / 2, y + 90), radius=45, fill=WHITE)
        center(d, y + 20, bottom_text, f, ORANGE, SW // 2)
    save(img, out); return out

def offer_story(p, out, top_text="OFERTA DO DIA", bottom_text=None): return story_from(offer_card, p, out, top_text, bottom_text)
def coupon_story(c, out): return story_from(coupon_card, c, out, "CUPOM DO DIA")
