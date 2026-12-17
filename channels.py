#!/usr/bin/env python3
"""Cupomzo canais (Telegram agora; WhatsApp depois).
Cada execucao publica 3 mensagens no canal: ofertas (maiores descontos + tendencia) e, a cada 3-4 execucoes,
1 post de cupom (Amazon/Mercado Livre) no lugar de uma oferta.
Links: link curto de afiliado (amzn.to / link.amazon / meli.la / s.shopee.com.br) quando existe no banco; senao o
redirect curto do site cupomzo.com.br/r/<short_code> (codigo criado no banco so para produtos postados); se falhar, /ir/<id>. Nunca a URL longa da loja.
Dedup: nunca repetir um produto postado no canal nas ultimas 24 h (nem o mesmo produto na mesma execucao);
historico em state/channels.json + channels/<data>/*.json (commitados pelo workflow).
Janela: 24 h (Lu 2026-12-16). 08:00-23:59 America/Fortaleza: 3 mensagens a cada 20 min (como antes).
00:00-06:59: 1 lote por hora (00h..06h) com 4 ofertas, sem cupom. 07:00-07:59: nada enviado.
Fora da janela sai sem enviar (exceto --force, so para teste manual).
Uso: python channels.py [--dry-run] [--force] [--repost ID,ID,ID] [--coupon]
Env: SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHANNEL_ID
     CHANNEL_DRY_RUN=true tambem ativa o dry-run (monta e mostra, nao envia, nao grava estado)."""
import os, sys, json, time, html, io, re, glob, argparse, datetime, urllib.request, urllib.error, urllib.parse, uuid
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import offers, trends, pipeline as pl

TZ = pl.TZ
N_POSTS = 3
N_OFFERS_NIGHT = 4        # Lu 2026-12-16: madrugada (00:00-06:59) = 1 lote por hora com 4 ofertas
NIGHT_LAST_HOUR = 6       # horas 00..06 sao madrugada
DAY_START_HOUR = 8        # 07h fica sem envio (cadastro diurno comeca as 08:00)
MAX_TRIES = 120
PAUSE_S = 4
DEDUP_HOURS = 24
COUPON_EVERY = 3          # a coupon post replaces one offer when >= 3 runs happened since the last coupon
COUPON_STORES = ("amazon", "mercadolivre")
STORES = {"amazon": "Amazon", "mercadolivre": "Mercado Livre", "shopee": "Shopee"}
SHORT_HOSTS = ("amzn.to", "link.amazon", "meli.la", "s.shopee.com.br", "shope.ee")
FORBIDDEN = ["luanawandecy", "afiliad", "comiss", "ganhamos", "recebemos"]
ASSIGN_SHORT_CODES = True    # False in dry-run: never writes short codes to the DB
STATE_P = os.path.join(HERE, "state", "channels.json")
META_P = os.path.join(HERE, "state", "channels_meta.json")

def night_batch_done(hist, now):
    """True se ja houve um lote da madrugada nesta mesma hora (evita lote duplo na mesma hora)."""
    for h in hist:
        t = when(h)
        if t and t.date() == now.date() and t.hour == now.hour:
            return True
    return False

def brl(v):
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

def esc(s):
    return html.escape(str(s), quote=False)   # Telegram HTML text: only & < > need escaping; quotes stay readable

# ---------------------------------------------------------------- links
def has_short_affiliate(item):
    aff = (item.get("affiliate_url") or "").strip()
    host = (urllib.parse.urlparse(aff).hostname or "").lower()
    return aff.startswith("https://") and host in SHORT_HOSTS

def post_link(item):
    """Short affiliate link if the DB has one, else the short Cupomzo redirect cupomzo.com.br/r/<short_code>
    (assigned in the DB on first use, only for products posted on Telegram). Falls back to /ir/<id> if the
    short code cannot be obtained. Never a long marketplace URL."""
    aff = (item.get("affiliate_url") or "").strip()
    host = (urllib.parse.urlparse(aff).hostname or "").lower()
    if aff.startswith("https://") and host in SHORT_HOSTS:
        return aff
    code = (item.get("short_code") or "").strip()
    if not code and item.get("id") and ASSIGN_SHORT_CODES:
        code = offers.ensure_short_code(item["id"]) or ""
        if code: item["short_code"] = code
    if re.fullmatch(r"[A-Za-z0-9]{4,6}", code):
        return f"https://cupomzo.com.br/r/{code}"
    return item["site_link"]

# ---------------------------------------------------------------- titles
TAIL_STOP = set("""para de da do das dos com e a o as os em no na nos nas por sem ao aos à às um uma uns umas que ou
até pra pro pelo pela seu sua seus suas mais tipo + - – | , & /""".split())
SEG_RE = re.compile(r"\s+(?:para|com|p/)\s+|\s*[-–|,]\s*|\s*[|/]\s*", re.I)

def short_title(t, n=70):
    t = " ".join((t or "").replace("…", " ").split()).strip(" .!-–|,")
    if len(t) > n:
        cut = t[:n + 1]
        # prefer the end of a segment (" para ", " com ", "-", "|", ",") if it leaves a useful title
        segs = [m.start() for m in SEG_RE.finditer(t) if 25 <= m.start() <= n]
        if segs:
            cut = t[:segs[-1]]
        else:
            cut = cut[:n].rsplit(" ", 1)[0] if " " in cut[:n] else cut[:n]
        words = cut.split()
        while words and words[-1].lower().strip(".,;:!") in TAIL_STOP:
            words.pop()
        t = " ".join(words)
    t = t.rstrip(" .,:;-–|!")
    words = t.split()
    while len(words) > 2 and words[-1].lower().strip(".,;:") in TAIL_STOP:
        words.pop()
    return " ".join(words).rstrip(" .,:;-–|!") + "!"

# ---------------------------------------------------------------- captions
def store_tag(store):
    name = STORES.get(store or "", store or "LOJA")
    return f"🏷️ <b>{esc(name.upper())}</b>"

def caption(p, lightning=None):
    title = esc(short_title(p.get("title")))
    lines = [store_tag(p.get("store"))]
    if lightning:
        lines += ["", "<b>⚡ PROMOÇÃO RELÂMPAGO</b>", "", f"<b>{title}</b>", ""]
    else:
        lines += ["", f"⚡ <b>{title}</b>", ""]
    if p.get("old_price") and p["old_price"] > p["price"]:
        price = f"💰 De <s>{brl(p['old_price'])}</s> por <b>{brl(p['price'])}</b>"
    else:
        price = f"💰 Por <b>{brl(p['price'])}</b>"
    lines += [price]
    if lightning:
        lines.append(f"⏰ Termina em {lightning}")
    lines += ["", f"🔗 {esc(post_link(p))}", "", "📣 Anúncio", "", "⚠️ Oferta por tempo limitado."]
    cap = "\n".join(lines)
    check_caption(cap)
    return cap

def check_caption(cap):
    low = cap.lower()
    if any(w in low for w in FORBIDDEN): raise ValueError("caption contains forbidden text")
    for u in re.findall(r"https://[^\s<]+", cap):
        h = (urllib.parse.urlparse(u).hostname or "").lower()
        if not (h in SHORT_HOSTS or h in ("cupomzo.com.br", "www.cupomzo.com.br")):
            raise ValueError(f"long marketplace link not allowed: {h}")

def coupon_scope(c):
    t = c.get("title") or ""
    m = re.search(r"\b(?:em|no|na)\s+(.+)$", t, flags=re.I)
    s = m.group(1) if m else ""
    s = re.split(r"\s+(?:com cupom|acima de|a partir de)\b|\s*\|\s*|\s*\(", s, flags=re.I)[0]
    s = s.replace("só no app", "").strip(" .!,")
    if not s or "site todo" in s.lower() or s.lower() in ("compras", "mercado livre", "produtos", "selecionados"): return "produtos selecionados"
    return s

def coupon_caption(c):
    store = STORES.get(c["store"], c["store"])
    disc = (c.get("discount_text") or "").strip()
    lines = [store_tag(c.get("store")), "", f"🔥 <b>Cupom {esc(store)} em {esc(coupon_scope(c))}</b>", "", f"🏷️ <b>{esc(disc)}</b>"]
    if c.get("min_purchase_brl"):
        try: lines.append(f"🛒 Compra mínima: {brl(float(c['min_purchase_brl']))}")
        except Exception: pass
    if c.get("code"):
        lines += ["", f"Cupom: <code>{esc(c['code'].strip())}</code>"]
    else:
        lines += ["", "Cupom aplicado na página da loja (ative antes de comprar)."]
    lines += ["", f"Resgate aqui: {esc(c['site_link'])}", "", "📣 Anúncio", "", "⚠️ Oferta por tempo limitado."]
    cap = "\n".join(lines)
    check_caption(cap)
    return cap

# ---------------------------------------------------------------- images
def photo_jpeg(p):
    """Download the product photo and convert to JPEG (ML/Shopee photos are WEBP, which Telegram rejects as photo)."""
    from PIL import Image
    try:
        b = None
        for attempt in range(3):
            try:
                with urllib.request.urlopen(urllib.request.Request(p["image_url"], headers={"User-Agent": trends.UA}), timeout=25) as r:
                    b = r.read()
                break
            except Exception:
                if attempt == 2: raise
                time.sleep(2)
        im = Image.open(io.BytesIO(b)).convert("RGB")
        if min(im.size) < 100: return None
        im.thumbnail((1280, 1280))
        out = io.BytesIO(); im.save(out, "JPEG", quality=88); return out.getvalue()
    except Exception as e:
        print("foto falhou", p.get("id"), str(e)[:80], file=sys.stderr); return None

BANNER_STYLE = {  # own simple design (colors only), no copied store art
    "amazon": {"bg": (19, 25, 33), "accent": (255, 153, 0), "fg": (255, 255, 255), "label": "amazon"},
    "mercadolivre": {"bg": (255, 230, 0), "accent": (52, 131, 250), "fg": (51, 51, 51), "label": "mercado livre"},
}

def coupon_banner(c):
    from PIL import Image, ImageDraw, ImageFont
    st = BANNER_STYLE[c["store"]]
    W, H = 1200, 630
    im = Image.new("RGB", (W, H), st["bg"]); d = ImageDraw.Draw(im)
    F = lambda name, size: ImageFont.truetype(os.path.join(HERE, "fonts", name), size)
    d.rectangle([0, 0, W, 18], fill=st["accent"]); d.rectangle([0, H - 18, W, H], fill=st["accent"])
    d.text((W // 2, 150), st["label"], font=F("Montserrat-ExtraBold.ttf", 96), fill=st["fg"], anchor="mm")
    # ticket shape
    tw, th = 760, 190; x0, y0 = (W - tw) // 2, 250
    ticket_bg = (255, 255, 255) if c["store"] == "amazon" else (255, 255, 255)
    d.rounded_rectangle([x0, y0, x0 + tw, y0 + th], radius=28, fill=ticket_bg, outline=st["accent"], width=8)
    for cy in (y0, y0 + th):
        d.ellipse([x0 + 150 - 26, cy - 26, x0 + 150 + 26, cy + 26], fill=st["bg"])
    d.line([x0 + 150, y0 + 30, x0 + 150, y0 + th - 30], fill=st["accent"], width=5)
    d.text((x0 + 75, y0 + th // 2), "%", font=F("Montserrat-ExtraBold.ttf", 90), fill=st["accent"] if c["store"] == "amazon" else (52, 131, 250), anchor="mm")
    disc = (c.get("discount_text") or "CUPOM").split(" acima")[0].strip().upper()
    d.text((x0 + 150 + (tw - 150) // 2, y0 + th // 2 - 22), disc, font=F("Montserrat-ExtraBold.ttf", 72), fill=(30, 30, 30), anchor="mm")
    d.text((x0 + 150 + (tw - 150) // 2, y0 + th // 2 + 52), "CUPOM DE DESCONTO", font=F("Montserrat-SemiBold.ttf", 34), fill=(90, 90, 90), anchor="mm")
    d.text((W // 2, 540), "cupomzo.com.br", font=F("Montserrat-SemiBold.ttf", 40), fill=st["fg"], anchor="mm")
    out = io.BytesIO(); im.save(out, "JPEG", quality=90)
    adir = os.path.join(HERE, "channels", "banners"); os.makedirs(adir, exist_ok=True)
    path = os.path.join(adir, f"cupom_{c['store']}.jpg")
    if not os.path.exists(path):
        im.save(path, "JPEG", quality=90)   # sample asset committed to the repo
    return out.getvalue()

# ---------------------------------------------------------------- senders
class Sender:
    name = "base"
    def send_offer(self, photo, cap): raise NotImplementedError

class TelegramSender(Sender):
    name = "telegram"
    def __init__(self):
        self.token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
        self.chat = os.environ.get("TELEGRAM_CHANNEL_ID", "").strip()
        if not self.token or not self.chat: raise SystemExit("TELEGRAM_BOT_TOKEN / TELEGRAM_CHANNEL_ID ausentes")
    def _redact(self, s): return str(s).replace(self.token, "***")
    def send_offer(self, photo, cap):
        boundary = uuid.uuid4().hex
        fields = {"chat_id": self.chat, "caption": cap, "parse_mode": "HTML"}
        body = io.BytesIO()
        for k, v in fields.items():
            body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode())
        body.write(f'--{boundary}\r\nContent-Disposition: form-data; name="photo"; filename="oferta.jpg"\r\nContent-Type: image/jpeg\r\n\r\n'.encode())
        body.write(photo); body.write(f"\r\n--{boundary}--\r\n".encode())
        for attempt in range(3):
            req = urllib.request.Request(f"https://api.telegram.org/bot{self.token}/sendPhoto", data=body.getvalue(),
                                         headers={"Content-Type": f"multipart/form-data; boundary={boundary}"})
            try:
                r = json.load(urllib.request.urlopen(req, timeout=40))
                if r.get("ok"): return {"ok": True, "message_id": r["result"]["message_id"]}
                return {"ok": False, "error": self._redact(r.get("description"))}
            except urllib.error.HTTPError as e:
                try: d = json.load(e)
                except Exception: d = {}
                if e.code == 429 and attempt < 2:
                    time.sleep(int((d.get("parameters") or {}).get("retry_after", 5)) + 1); continue
                return {"ok": False, "error": self._redact(f"{e.code} {d.get('description', '')}")}
            except Exception as e:
                return {"ok": False, "error": self._redact(str(e)[:120])}
        return {"ok": False, "error": "rate limited"}

class DryRunSender(Sender):
    name = "dry-run"
    def send_offer(self, photo, cap): return {"ok": True, "message_id": None, "dry_run": True}

def senders(dry):
    if dry: return [DryRunSender()]
    s = [TelegramSender()]
    # WhatsApp channel sender goes here later.
    return s

# ---------------------------------------------------------------- history / dedup
def load_channel_history():
    hist = json.load(open(STATE_P)) if os.path.exists(STATE_P) else []
    seen = {(h.get("date"), h.get("slot"), h.get("id"), h.get("telegram_message_id")) for h in hist}
    for f in sorted(glob.glob(os.path.join(HERE, "channels", "*", "*.json"))):
        try: b = json.load(open(f))
        except Exception: continue
        for o in b.get("offers", []):
            mid = ((o.get("results") or {}).get("telegram") or {}).get("message_id")
            if mid is None and not o.get("results"): continue
            key = (b.get("date"), b.get("time"), o.get("id"), mid)
            if key in seen: continue
            seen.add(key)
            hist.append({"date": b.get("date"), "slot": b.get("time"), "id": o.get("id"), "store": o.get("store"),
                         "external_id": o.get("external_id"), "title": o.get("title", ""), "kind": o.get("kind", "offer"),
                         "code": o.get("code"), "telegram_message_id": mid})
    return hist

def when(h):
    try:
        return datetime.datetime.fromisoformat(f"{h['date']}T{h.get('slot') or '00:00'}").replace(tzinfo=TZ)
    except Exception:
        return None

def posted_recently(p, hist, now, hours=DEDUP_HOURS):
    tk = set(pl.toks(p.get("title", "")))
    for h in hist:
        if h.get("kind") == "coupon": continue
        t = when(h)
        if not t or (now - t).total_seconds() > hours * 3600 or t > now + datetime.timedelta(minutes=5): continue
        if h.get("id") == p.get("id") or (p.get("external_id") and h.get("external_id") == p.get("external_id")):
            return True
        ht = set(h.get("tokens") or pl.toks(h.get("title", "")))
        if tk and ht and pl.jacc(sorted(tk), sorted(ht)) >= pl.SAME_TITLE_JACCARD:
            return True
    return False

def posted_ig_today(p, ig, today):
    return bool(pl.is_repeat(p, "offer", [h for h in ig if h.get("date") == today], today, 1))

# ---------------------------------------------------------------- coupons
def coupon_expired(c, now):
    if not c.get("expires_at"): return False
    try: return datetime.datetime.fromisoformat(c["expires_at"].replace("Z", "+00:00")) < now + datetime.timedelta(hours=2)
    except Exception: return False

def pick_coupon(hist, now, today):
    used_today = {h.get("id") for h in hist if h.get("kind") == "coupon" and h.get("date") == today}
    used_today |= {(h.get("code") or "").upper() for h in hist if h.get("kind") == "coupon" and h.get("date") == today and h.get("code")}
    last_store = next((h.get("store") for h in reversed(hist) if h.get("kind") == "coupon"), None)
    C = [c for c in offers.coupons() if c.get("store") in COUPON_STORES and not coupon_expired(c, now)
         and c["id"] not in used_today and (c.get("code") or "").upper() not in used_today]
    C = [c for c in C if (c.get("discount_text") or "").strip()]
    if not C: return None
    alt = [c for c in C if c["store"] != last_store] or C
    # prefer bigger discounts, stable per day order
    def pct(c):
        m = re.search(r"(\d+)\s*%", c.get("discount_text") or ""); return int(m.group(1)) if m else 0
    alt.sort(key=lambda c: (-pct(c), c["id"]))
    top = alt[:8]
    idx = sum(ord(ch) for ch in now.strftime("%Y%m%d%H%M")) % len(top)
    return top[idx]

# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--force", action="store_true")
    ap.add_argument("--repost", default="", help="manual test: comma-separated product ids to post, bypassing dedup")
    ap.add_argument("--coupon", action="store_true", help="force a coupon post in this run")
    a = ap.parse_args()
    dry = a.dry_run or os.environ.get("CHANNEL_DRY_RUN", "").lower() == "true"
    global ASSIGN_SHORT_CODES
    ASSIGN_SHORT_CODES = not dry
    now = datetime.datetime.now(TZ); today = now.date().isoformat(); hm = now.strftime("%H:%M")
    night = now.hour <= NIGHT_LAST_HOUR
    in_window = night or now.hour >= DAY_START_HOUR
    if not in_window and not (a.force or dry):
        print("fora da janela (07:00-07:59 sem envio); nada enviado", hm); return 0
    chist = load_channel_history()
    if night and not a.repost and night_batch_done(chist, now):
        print(f"madrugada: lote das {now.hour:02d}h ja enviado; nada enviado", hm); return 0
    igp = os.path.join(HERE, "state", "posted.json")
    ig = json.load(open(igp)) if os.path.exists(igp) else []
    meta = json.load(open(META_P)) if os.path.exists(META_P) else {"runs_since_coupon": 0}
    P_all = offers.products(True)
    P = [p for p in P_all if p.get("price") and (p.get("image_url") or "").startswith("https://")]
    # 2026-12-16 fix: drop offers already posted in the last 24 h (channel) / today (IG) and ML offers without
    # a meli.la link BEFORE ranking, so the MAX_TRIES cap below is spent on offers that can actually be posted.
    # Previously the top ~40 ranked offers were all repeats by the evening and runs sent only 1-2 of 3.
    _chist = load_channel_history()
    _igp = os.path.join(HERE, "state", "posted.json")
    _ig = json.load(open(_igp)) if os.path.exists(_igp) else []
    P = [p for p in P if not (p.get("store") == "mercadolivre" and not has_short_affiliate(p))
         and not posted_recently(p, _chist, now) and not posted_ig_today(p, _ig, today)]
    snd = senders(dry)
    sent = []   # dicts: kind, item, cap, results

    def deliver(kind, item, photo, cap):
        results = {s.name: s.send_offer(photo, cap) for s in snd}
        ok = dry or results.get("telegram", {}).get("ok")
        print(f"--- {kind} {len(sent)+1} [{item['store']}] link={post_link(item) if kind == 'offer' else item['site_link']} -> {json.dumps(results, ensure_ascii=False)}")
        print(cap)
        if ok:
            sent.append({"kind": kind, "item": item, "cap": cap, "results": results})
            if not dry: time.sleep(PAUSE_S)
        return ok

    if a.repost:
        ids = [x.strip() for x in a.repost.split(",") if x.strip()]
        byid = {p["id"]: p for p in P_all}
        for i in ids:
            p = byid.get(i)
            if not p: print("id nao encontrado", i); continue
            photo = photo_jpeg(p)
            if not photo: print("sem foto", i); continue
            deliver("offer", p, photo, caption(p))
        target = len(ids)
    else:
        batch = N_OFFERS_NIGHT if night else N_POSTS
        want_coupon = (not night) and (a.coupon or meta.get("runs_since_coupon", 0) >= COUPON_EVERY)
        n_offers = batch
        coupon = pick_coupon(chist, now, today) if want_coupon else None
        if coupon: n_offers -= 1
        sig, _ = trends.collect(seed=today + hm)
        picks, tried = [], set()
        run_hist = []
        while len(picks) < n_offers and len(tried) < MAX_TRIES:
            c = pl.eligible_offers(P, sig, [], today, 1, picks[-1]["store"] if picks else None, exclude=tried)
            if not c: break
            p = c[0]; tried.add(p["id"])
            # Lu 2026-12-16: Mercado Livre posts must use the product's meli.la short link; skip ML products without one
            if p.get("store") == "mercadolivre" and not has_short_affiliate(p):
                print("skip ML sem meli.la", p["id"], p["title"][:50]); continue
            if posted_recently(p, chist + run_hist, now) or posted_ig_today(p, ig, today) or \
               any(pl.jacc(pl.toks(p["title"]), pl.toks(q["title"])) >= pl.SAME_TITLE_JACCARD for q in picks):
                continue
            photo = photo_jpeg(p)
            if not photo: continue
            try: cap = caption(p)
            except ValueError as e: print("skip", p["id"], e); continue
            if deliver("offer", p, photo, cap):
                picks.append(p)
                run_hist.append({"date": today, "slot": hm, "id": p["id"], "external_id": p.get("external_id"), "title": p["title"]})
        if coupon:
            try: deliver("coupon", coupon, coupon_banner(coupon), coupon_caption(coupon))
            except ValueError as e: print("cupom pulado", e)
        target = batch
        if night: print(f"madrugada: lote de ate {batch} ofertas")

    coupon_sent = any(x["kind"] == "coupon" for x in sent)
    if not dry and sent:
        cdir = os.path.join(HERE, "channels", today); os.makedirs(cdir, exist_ok=True)
        slot = hm.replace(":", "")
        fn = os.path.join(cdir, f"{slot}.json"); k = 2
        while os.path.exists(fn): fn = os.path.join(cdir, f"{slot}_{k}.json"); k += 1
        json.dump({"date": today, "time": hm, "forced": a.force, "repost": bool(a.repost), "offers": [
            {"kind": x["kind"], "store": x["item"]["store"], "id": x["item"]["id"], "external_id": x["item"].get("external_id"),
             "code": x["item"].get("code"), "title": x["item"].get("title"), "caption": x["cap"], "results": x["results"]} for x in sent]},
            open(fn, "w"), ensure_ascii=False, indent=1)
        new = [{"date": today, "slot": hm, "kind": x["kind"], "id": x["item"].get("id"), "store": x["item"].get("store"),
                "external_id": x["item"].get("external_id"), "code": x["item"].get("code"), "title": x["item"].get("title", ""),
                "tokens": pl.toks(x["item"].get("title", "")),
                "telegram_message_id": x["results"].get("telegram", {}).get("message_id")} for x in sent]
        base = json.load(open(STATE_P)) if os.path.exists(STATE_P) else []
        base = [h for h in base + new if (now.date() - datetime.date.fromisoformat(h["date"])).days < 30]
        json.dump(base, open(STATE_P, "w"), ensure_ascii=False, indent=1)
        if not a.repost and not night:
            meta["runs_since_coupon"] = 0 if coupon_sent else meta.get("runs_since_coupon", 0) + 1
            json.dump(meta, open(META_P, "w"), ensure_ascii=False, indent=1)
    print(f"channels {today} {hm}: {len(sent)} mensagens {'montadas (dry-run, nada enviado)' if dry else 'enviadas'}")
    if not dry and len(sent) < target:
        # pool de ofertas novas acabou (ou algum envio falhou): envia menos, nunca repete; sai sem erro.
        print(f"aviso: {len(sent)} de {target} mensagens enviadas (sem ofertas novas suficientes ou falha de envio); nada repetido")
    return 0

if __name__ == "__main__":
    sys.exit(main())
