#!/usr/bin/env python3
"""Cupomzo IG pipeline: one run = one post for the current slot.
python3 pipeline.py [--slot HH:MM] [--date YYYY-MM-DD] [--state state/posted.json] [--outdir out]
Env: SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, ANTHROPIC_API_KEY, CLAUDE_MODEL, DRY_RUN (default true), IG_USER_ID, IG_HANDLE, META_TOKEN
"""
import os, sys, json, re, argparse, datetime, unicodedata, urllib.request, urllib.error, random
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import offers, render, captions, trends

TZ = datetime.timezone(datetime.timedelta(hours=-3))  # America/Fortaleza, no DST
# America/Fortaleza. Janela permitida para qualquer postagem: 08:00 ate 00:00.
# 9 posts no feed por dia, cada rodada tambem publica 1 Story automatico (9 Stories/dia).
SCHEDULE = [("08:00", "offer"), ("09:30", "coupon"), ("11:00", "offer"), ("12:30", "offer"), ("14:00", "promo"),
            ("15:30", "coupon"), ("17:30", "offer"), ("19:30", "offer"), ("21:30", "offer")]
WINDOW_START, WINDOW_END = "08:00", "23:59"
STORY_SLOTS = {s for s, _ in SCHEDULE}             # 1 Story automatico (API, media_type=STORIES) por rodada = 9/dia
LINK_STORY_SLOT, LINK_STORY_TIMES = "08:00", ["11:00", "16:00", "20:30"]  # lote diario para Stories com link (manual)
MODEL = os.environ.get("CLAUDE_MODEL") or "claude-haiku-4-5-20251001"
IG_HANDLE = os.environ.get("IG_HANDLE") or "cupomzo"
ALLOWED_HOSTS = ("amazon.com.br", "amzn.to", "mercadolivre.com.br", "mercadolibre.com", "meli.la", "shopee.com.br", "s.shopee.com.br", "shope.ee")
FORBIDDEN = ["luanawandecy", "afiliad", "comiss", "ganhamos", "recebemos", "patrocin", "whatsapp"]
BANNED_TAGS = {"#follow", "#followforfollow", "#f4f", "#like4like", "#l4l", "#likeforlike", "#instagood", "#tbt", "#seguidores",
               "#sigoevolto", "#curtir", "#instadaily", "#photooftheday", "#explore", "#explorepage", "#viral", "#fyp", "#foryou"}
SAME_TITLE_JACCARD = 0.55
log = []
def L(*a): s = " ".join(str(x) for x in a); log.append(s); print(s, file=sys.stderr)

# ---------------------------------------------------------------- dedupe
STOP = set("de da do das dos e com para por em a o as os um uma kit unidades unidade pecas peca cm ml mm g kg".split())
def toks(title):
    t = unicodedata.normalize("NFD", title or "").encode("ascii", "ignore").decode().lower()
    return sorted({w for w in re.findall(r"[a-z0-9]+", t) if w not in STOP and len(w) > 1})[:40]
def jacc(a, b):
    a, b = set(a), set(b); return len(a & b) / max(1, len(a | b))

PRODUCT_TYPES = {"offer", "story", "story_link"}
def is_repeat(item, kind, hist, today, days=7):
    """Hard rule: never the same product on the same day, across feed + auto Stories + link Stories
    (site id / store item id / coupon code / similar normalized title, any store). Default: no repeat within 'days' days."""
    tk = toks(item.get("title")); ext = item.get("external_id"); code = (item.get("code") or "").strip().upper()
    for h in hist:
        age = (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(h["date"])).days
        if age < 0 or age >= max(days, 1): continue
        if (kind in PRODUCT_TYPES) != (h["type"] in PRODUCT_TYPES) or h["type"] == "promo": continue
        same = h.get("id") == item.get("id") or (ext and h.get("external_id") == ext) or \
               (code and h.get("code") == code) or (tk and jacc(tk, h.get("tokens", [])) >= SAME_TITLE_JACCARD)
        if same: return f"repeat ({'same day' if age == 0 else f'{age}d ago'}): {h.get('title','')[:50]}"
    return None

def record(hist, today, slot, kind, item, dry):
    hist.append({"date": today, "slot": slot, "type": kind, "id": item.get("id"), "store": item.get("store"), "external_id": item.get("external_id"),
                 "code": (item.get("code") or "").strip().upper() or None, "title": item.get("title"), "tokens": toks(item.get("title")), "dry_run": dry})

# ---------------------------------------------------------------- live checks
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k): return None
_op = urllib.request.build_opener(NoRedirect)
def check_ir(url):
    try:
        r = _op.open(urllib.request.Request(url, headers={"User-Agent": "cupomzo-linkcheck-bot/1.0"}), timeout=15)  # bot UA: site marks ua_bot, so link checks are not counted as clicks; return False, f"no redirect {r.status}"
    except urllib.error.HTTPError as e:
        loc = e.headers.get("Location") or ""
        host = urllib.parse.urlparse(loc).hostname or ""
        ok = e.code in (301, 302, 303, 307, 308) and any(host == h or host.endswith("." + h) for h in ALLOWED_HOSTS)
        return ok, f"{e.code} {host}"
    except Exception as e: return False, str(e)[:60]
def check_img(url):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": trends.UA}), timeout=20)
        return r.status == 200 and (r.headers.get("Content-Type") or "").startswith("image/")
    except Exception: return False
import urllib.parse

# ---------------------------------------------------------------- scoring (weighted heavily toward deal size)
def score_product(p, sig):
    s = sig.get(p.get("external_id") or "") if p["store"] == "amazon" else None
    price, old = p.get("price"), p.get("old_price")
    if s and s.get("live_price"):
        lp = s["live_price"]
        if price and abs(lp - price) / price > 0.02: p["price_note"] = f"live {lp} vs site {price}"
        price = p["price"] = lp
    pct = round((1 - price / old) * 100) if price and old and old > price else 0
    p["discount_pct"] = pct or None; p["savings"] = round(old - price, 2) if pct else 0
    if pct > 80 or (old and price and old > price * 6): return None, "absurd discount"
    if not price or price < 5: return None, "no/low price"
    if pct and pct < 5: p["discount_pct"] = None; p["savings"] = 0; pct = 0
    sc = 4.0 * pct + 0.5 * min(p["savings"], 400)              # deal size dominates (up to 320 + 200)
    if s:
        p["trend"] = f"Amazon {s['kind'].replace('_',' ')} #{s['rank']} ({s['category']})"
        sc += max(0, 51 - (s["rank"] or 50)) * 1.2 + (20 if s["kind"] == "em_alta" else 0)  # up to ~80
    return sc, None

def coupon_pct(c):
    m = re.search(r"(\d{1,2})\s*%", c.get("discount_text") or c.get("title") or ""); return int(m.group(1)) if m else 0
def coupon_value(c):
    m = re.search(r"R\$\s?(\d+)", c.get("discount_text") or ""); return int(m.group(1)) if m else 0
def score_coupon(c, now):
    if c.get("expires_at"):
        exp = datetime.datetime.fromisoformat(c["expires_at"].replace("Z", "+00:00"))
        if exp < now + datetime.timedelta(hours=3): return None, "expires in <3h"
        c["hours_left"] = int((exp - now).total_seconds() // 3600)
    pct, val = coupon_pct(c), coupon_value(c)
    if pct > 90: return None, "absurd discount"
    sc = 4.0 * pct + 0.8 * min(val, 200) + (25 if c.get("code") else 0)
    if c.get("hours_left") is not None and c["hours_left"] < 48: sc += 15
    return sc, None

def eligible_offers(P, sig, hist, today, n=8, last_store=None, exclude=()):
    pool = []
    for p in P:
        if p["id"] in exclude: continue
        sc, why = score_product(p, sig)
        if sc is None or is_repeat(p, "offer", hist, today): continue
        p["score"] = round(sc, 1); pool.append(p)
    pool.sort(key=lambda p: -p["score"])
    # top deals only (Lu 2026-12-16): drop weak offers (<15% off and not a top-10 best-seller) unless that would starve the run
    strong = [p for p in pool if (p.get("discount_pct") or 0) >= 15 or (sig.get(p.get("external_id") or "") or {}).get("rank", 99) <= 10]
    if len(strong) >= max(n, 3): pool = strong
    # soft store rotation: only when another store has a deal at least 70% as strong (deal size wins)
    if last_store and pool and pool[0]["store"] == last_store:
        alt = next((p for p in pool if p["store"] != last_store), None)
        if alt and alt["score"] >= 0.7 * pool[0]["score"]: pool.remove(alt); pool.insert(0, alt)
    cands = []
    for p in pool:
        if len(cands) >= n: break
        ok, why = check_ir(p["site_link"])
        if not ok or not check_img(p["site_image"]): L("skip (link/photo)", p["title"][:40], why); continue
        cands.append(p)
    return cands

# ---------------------------------------------------------------- Claude
def claude(system, user, max_tokens=900):
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key: raise RuntimeError("no ANTHROPIC_API_KEY")
    body = json.dumps({"model": MODEL, "max_tokens": max_tokens, "system": system, "messages": [{"role": "user", "content": user}]}).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST",
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01", "content-type": "application/json"})
    d = json.load(urllib.request.urlopen(req, timeout=60))
    u = d.get("usage", {}); L("claude usage", MODEL, u.get("input_tokens"), "in", u.get("output_tokens"), "out")
    txt = "".join(b.get("text", "") for b in d.get("content", []))
    m = re.search(r"\{.*\}", txt, re.S)
    return json.loads(m.group(0)), u

SYSTEM = f"""Você é o editor do Instagram @{IG_HANDLE} (site cupomzo.com.br), perfil brasileiro de cupons e achadinhos.
Posicionamento: a gente garimpa cupons e promoções de verdade e mostra de graça pra quem quer economizar.
Regras obrigatórias da legenda (pt-BR, tom animado e direto, frases curtas, 2 a 4 emojis no máximo):
- NUNCA mencionar que ganhamos dinheiro, comissão, links de afiliado, parceria ou patrocínio.
- Links não são clicáveis: sempre "link na bio" / "cupomzo.com.br". Não colocar nenhuma outra URL.
- Incluir o aviso: "Preços e disponibilidade podem mudar a qualquer momento." (ou para cupom: "Regras e validade podem mudar na loja.")
- Contato, se citar: contato@cupomzo.com.br. Nunca citar nomes de pessoas nem outros e-mails.
- Não inventar preço, desconto, código ou validade: use só os dados fornecidos.
- Legenda sem hashtags no corpo (até ~600 caracteres).
Hashtags: gere de 8 a 15 hashtags fortes e relevantes, em português, que pessoas realmente buscam para ESSE produto/categoria:
mistura de alto volume (#promocao #achadinhos #cupom #ofertas) e nicho (tipo do produto, marca, uso, categoria, loja).
Sem acentos, minúsculas, sem espaços. Evite hashtags genéricas de engajamento ou spam (#follow #like4like #instagood #viral #fyp etc.).
Regras das hashtags: SOMENTE termos em português do Brasil que brasileiros digitam na busca (nada em inglês como #deal, #sale, #couchcover),
palavras reais e comuns (nada inventado como #textilcasamento), nome da marca do produto se for conhecida, o tipo do produto
(ex.: #colcha #jogodecama #fonedeouvido), a categoria (#casaedecoracao #cozinha #beleza), a loja (#mercadolivre #amazon #shopee)
e 3 a 4 de alto volume (#promocao #achadinhos #cupomdedesconto #ofertas). Sempre inclua #cupomzo.
Responda SOMENTE um JSON."""

def ai_pick(kind, cands, recent):
    if kind == "promo":
        user = ("Escreva a legenda de um post institucional que divulga o site cupomzo.com.br (cupons e achadinhos grátis de Amazon, Shopee e "
                f"Mercado Livre, atualizados todo dia). Destaques do momento para citar sem preço: {json.dumps(cands, ensure_ascii=False)}\n"
                'JSON: {"caption": "...", "hashtags": ["#..."]}')
    else:
        user = (f"Tipo do post: {'oferta de produto' if kind == 'offer' else 'cupom de desconto'}.\n"
                "Escolha o MELHOR item para postar agora. Prioridade máxima: as maiores ofertas (maior % de desconto e maior economia em R$), "
                "depois o que está em alta/mais vendido agora (campo trend). Varie a loja em relação aos últimos posts.\n"
                f"Últimos posts de hoje: {json.dumps(recent, ensure_ascii=False)}\nCandidatos (já ordenados por score): {json.dumps(cands, ensure_ascii=False)}\n"
                'JSON: {"id": "<id escolhido>", "reason": "curta", "caption": "...", "hashtags": ["#..."]}')
    return claude(SYSTEM, user)

def clean_tags(tags, store=None, category=None):
    out = []
    for t in tags or []:
        t = "#" + re.sub(r"[^a-z0-9_]", "", unicodedata.normalize("NFD", t.lower()).encode("ascii", "ignore").decode())
        if len(t) > 2 and t not in BANNED_TAGS and t not in out: out.append(t)
    if "#cupomzo" not in out: out.insert(0, "#cupomzo")
    if len(out) < 8:
        for t in captions.tags(store, category).split():
            if t not in out: out.append(t)
    return out[:15]

def safe(text):
    low = text.lower(); return not any(w in low for w in FORBIDDEN) and "http" not in low and "www." not in low

def finish_caption(cap, tags, kind):
    disc = "Regras e validade podem mudar na loja." if kind == "coupon" else "Preços e disponibilidade podem mudar a qualquer momento."
    if "podem mudar" not in cap: cap = cap.rstrip() + "\n\n" + disc
    return (cap.strip() + "\n\n" + " ".join(tags))[:2200]

# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--slot"); ap.add_argument("--date")
    ap.add_argument("--state", default=os.path.join(HERE, "state", "posted.json")); ap.add_argument("--outdir", default=os.path.join(HERE, "out"))
    a = ap.parse_args()
    now = datetime.datetime.now(TZ)
    for _d in ("status", "stories_link", "suggestions", "out", "state"): os.makedirs(os.path.join(HERE, _d), exist_ok=True)  # ensure output dirs exist
    today = a.date or now.date().isoformat()
    if a.slot: slot = a.slot
    else:  # latest slot at or before now (cron may be delayed)
        hm = now.strftime("%H:%M"); past = [s for s, _ in SCHEDULE if s <= hm]; slot = past[-1] if past else SCHEDULE[0][0]
    hm_now = now.strftime("%H:%M")
    if not a.date and not (WINDOW_START <= hm_now <= WINDOW_END):
        L("outside posting window 08:00-00:00 Fortaleza; nothing posted", hm_now); return
    if slot not in dict(SCHEDULE):
        L("slot not in schedule (old cron time?); nothing posted", slot); return
    kind = dict(SCHEDULE)[slot]
    dry = (os.environ.get("DRY_RUN", "true").lower() != "false")
    hist = json.load(open(a.state)) if os.path.exists(a.state) else []
    if any(h["date"] == today and h["slot"] == slot and h["type"] not in ("story", "story_link") for h in hist): L("slot already done", today, slot); return
    recent = [{"slot": h["slot"], "type": h["type"], "store": h.get("store"), "title": h.get("title", "")[:60]} for h in hist if h["date"] == today]
    L(f"run {today} {slot} kind={kind} dry_run={dry} model={MODEL}")

    sig, tlog = trends.collect(seed=today + slot); log.extend(tlog)
    P = offers.products(True); C = offers.coupons()
    L(f"site: {len(P)} products with photo, {len(C)} active coupons; amazon trending asins: {len(sig)}")
    on_site = {p.get("external_id") for p in P}
    sugg = [dict(v, url=f"https://www.amazon.com.br/dp/{k}") for k, v in sig.items() if k not in on_site and v.get("title")]
    os.makedirs(os.path.join(HERE, "suggestions"), exist_ok=True)
    sp = os.path.join(HERE, "suggestions", f"{today}.json"); old = json.load(open(sp)) if os.path.exists(sp) else {}
    for s in sugg: old.setdefault(s["external_id"], s)
    json.dump(old, open(sp, "w"), ensure_ascii=False, indent=1)

    last_store = next((h.get("store") for h in reversed(hist) if h["date"] == today and h.get("store")), None)
    item = None; caption = None; tags = []; meta = {}
    if kind == "offer":
        cands = eligible_offers(P, sig, hist, today, 8, last_store)
        if not cands: raise SystemExit("no eligible offer")
        brief = [{"id": p["id"], "loja": render.STORE[p["store"]][0], "titulo": p["title"][:120], "preco": p["price"], "preco_antigo": p.get("old_price") if p.get("discount_pct") else None,
                  "desconto_pct": p.get("discount_pct"), "economia_brl": p.get("savings"), "categoria": p.get("category"), "trend": p.get("trend"), "score": p["score"]} for p in cands]
        try:
            j, meta = ai_pick("offer", brief, recent); item = next((p for p in cands if p["id"] == j.get("id")), cands[0]); caption, tags = j.get("caption", ""), j.get("hashtags", [])
        except Exception as e:
            L("claude failed, fallback:", str(e)[:100]); item = cands[0]
        if not caption or not safe(caption): caption = captions.offer_caption(item).split("\n\n#")[0]
        tags = clean_tags(tags, item["store"], item.get("category"))
    elif kind == "coupon":
        pool = []
        for c in C:
            sc, why = score_coupon(c, now)
            if sc is None or is_repeat(c, "coupon", hist, today): continue
            c["score"] = round(sc, 1); pool.append(c)
        pool.sort(key=lambda c: -c["score"])
        if last_store and pool and pool[0]["store"] == last_store:
            alt = next((c for c in pool if c["store"] != last_store), None)
            if alt and alt["score"] >= 0.7 * pool[0]["score"]: pool.remove(alt); pool.insert(0, alt)
        cands = [c for c in pool[:12] if check_ir(c["site_link"])[0]][:8]
        if not cands: raise SystemExit("no eligible coupon")
        brief = [{"id": c["id"], "loja": render.STORE[c["store"]][0], "titulo": c["title"], "desconto": c.get("discount_text"), "codigo": c.get("code") or "automático (ativar na loja)",
                  "compra_minima": c.get("min_purchase_brl"), "horas_ate_vencer": c.get("hours_left"), "score": c["score"]} for c in cands]
        try:
            j, meta = ai_pick("coupon", brief, recent); item = next((c for c in cands if c["id"] == j.get("id")), cands[0]); caption, tags = j.get("caption", ""), j.get("hashtags", [])
        except Exception as e:
            L("claude failed, fallback:", str(e)[:100]); item = cands[0]
        if not caption or not safe(caption): caption = captions.coupon_caption(item).split("\n\n#")[0]
        if item.get("code") and item["code"] not in caption: caption += f"\nCódigo: {item['code']}"
        tags = clean_tags(tags, item["store"])
    else:
        top = sorted([p for p in P if p.get("old_price") and p.get("price") and p["old_price"] > p["price"]], key=lambda p: p["price"] / p["old_price"])[:3]
        item = {"id": f"promo-{today}", "title": "promo site", "variant": len([h for h in hist if h["type"] == "promo"]) % len(render.PROMOS)}
        try:
            j, meta = ai_pick("promo", [p["title"][:60] for p in top], recent); caption, tags = j.get("caption", ""), j.get("hashtags", [])
        except Exception as e: L("claude failed, fallback:", str(e)[:100])
        if not caption or not safe(caption): caption = captions.promo_caption(item["variant"]).split("\n\n#")[0]
        tags = clean_tags(tags or ["#promocao", "#achadinhos", "#cupomdedesconto", "#amazon", "#shopee", "#mercadolivre", "#economia", "#ofertasdodia"])

    final = finish_caption(caption, tags, kind)
    if not safe(final.replace("cupomzo.com.br", "")): raise SystemExit("caption failed safety check")
    d = os.path.join(a.outdir, today); os.makedirs(d, exist_ok=True)
    base = os.path.join(d, f"{slot.replace(':','')}_{kind}")
    if kind == "offer": render.offer_card(item, base + ".png")
    elif kind == "coupon": render.coupon_card(item, base + ".png")
    else: render.promo_card(item["variant"], base + ".png", f"{len(P)} ofertas e {len(C)} cupons no site agora")
    os.remove(base + ".png")  # keep only the JPEG (what Instagram gets)
    rel = os.path.relpath(base + ".jpg", HERE)
    repo = os.environ.get("GITHUB_REPOSITORY", "coleirablindog/cupomzo-ig")
    image_url = f"https://raw.githubusercontent.com/{repo}/main/{rel}"
    post = {"date": today, "slot": slot, "type": kind, "dry_run": dry, "image": rel, "image_url": image_url, "caption": final,
            "item": {k: item.get(k) for k in ("id", "store", "external_id", "title", "price", "old_price", "discount_pct", "savings", "trend", "score", "code", "discount_text", "expires_at")},
            "claude_usage": meta, "log": log[-40:], "status": "dry_run" if dry else "pending_publish"}
    json.dump(post, open(base + ".json", "w"), ensure_ascii=False, indent=1)
    record(hist, today, slot, kind, item, dry); outputs = [os.path.relpath(base + ".json", HERE)]

    # ---- automatic Story (different product than anything posted today)
    if slot in STORY_SLOTS:
        sc = eligible_offers(P, sig, hist, today, 1, item.get("store"))
        if sc:
            st = sc[0]; sb = os.path.join(d, f"{slot.replace(':','')}_story")
            render.offer_story(st, sb + ".png", "OFERTA DO DIA"); os.remove(sb + ".png")
            srel = os.path.relpath(sb + ".jpg", HERE)
            json.dump({"date": today, "slot": slot, "type": "story", "media_type": "STORIES", "dry_run": dry, "image": srel,
                       "image_url": f"https://raw.githubusercontent.com/{repo}/main/{srel}", "caption": "",
                       "item": {k: st.get(k) for k in ("id", "store", "external_id", "title", "price", "old_price", "discount_pct", "savings", "trend", "score")},
                       "status": "dry_run" if dry else "pending_publish"}, open(sb + ".json", "w"), ensure_ascii=False, indent=1)
            record(hist, today, slot, "story", st, dry); outputs.append(os.path.relpath(sb + ".json", HERE))
        else: L("no eligible product for story")

    # ---- daily link-sticker Stories batch (scheduled with the link sticker in Meta Business Suite by a separate job)
    if slot == LINK_STORY_SLOT:
        ld = os.path.join(os.environ.get("LINK_STORIES_DIR") or os.path.join(HERE, "stories_link"), today); os.makedirs(ld, exist_ok=True)
        man = []
        for i, t in enumerate(LINK_STORY_TIMES):
            sc = eligible_offers(P, sig, hist, today, 1, man[-1]["store"] if man else item.get("store"))
            if not sc: break
            st = sc[0]; fb = os.path.join(ld, f"{i+1}_{t.replace(':','')}")
            render.offer_story(st, fb + ".png", "OFERTA RELÂMPAGO", "Toque no link e aproveite"); os.remove(fb + ".png")
            man.append({"image": os.path.basename(fb + ".jpg"), "link": st["site_link"], "suggested_time": f"{today}T{t}:00-03:00",
                        "store": st["store"], "title": st["title"], "price": st.get("price"), "old_price": st.get("old_price") if st.get("discount_pct") else None,
                        "discount_pct": st.get("discount_pct"), "link_sticker_text": "Ver oferta"})
            record(hist, today, slot, "story_link", st, dry)
        json.dump({"date": today, "note": "link = cupomzo.com.br/ir/<id> (redirects to the store)", "stories": man},
                  open(os.path.join(ld, "manifest.json"), "w"), ensure_ascii=False, indent=1)

    hist = [h for h in hist if (datetime.date.fromisoformat(today) - datetime.date.fromisoformat(h["date"])).days < 30]
    os.makedirs(os.path.dirname(a.state), exist_ok=True); json.dump(hist, open(a.state, "w"), ensure_ascii=False, indent=1)
    for o in outputs: print(o)

if __name__ == "__main__": main()
