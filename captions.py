"""pt-BR caption templates for Cupomzo posts. Never mention earnings/affiliate links. Links are not clickable in IG captions -> always 'link na bio'."""
import random, datetime
from render import brl

TAGS_BASE = ["#cupomzo", "#cupom", "#cupomdedesconto", "#promocao", "#ofertas", "#achadinhos", "#desconto", "#economia"]
TAGS_STORE = {"amazon": ["#amazon", "#amazonbrasil"], "shopee": ["#shopee", "#shopeebrasil"], "mercadolivre": ["#mercadolivre", "#mercadolivrebrasil"]}
TAGS_CAT = {"casa-e-cozinha": ["#casaecozinha", "#decoracao"], "beleza": ["#beleza"], "eletronicos": ["#eletronicos", "#tecnologia"], "informatica": ["#informatica"],
            "brinquedos": ["#brinquedos"], "bebes": ["#bebe", "#maternidade"], "moda": ["#moda"], "pet": ["#pet", "#petshop"], "esporte": ["#esporte", "#fitness"],
            "games": ["#games", "#gamer"], "ferramentas": ["#ferramentas", "#bricolagem"], "livros": ["#livros"], "saude": ["#saude"]}
DISCLAIMER = "Preços e disponibilidade podem mudar a qualquer momento."

def tags(store=None, category=None, n=12):
    t = TAGS_BASE[:6] + TAGS_STORE.get(store, []) + TAGS_CAT.get(category or "", [])
    return " ".join(dict.fromkeys(t))[: 2000] if n >= len(t) else " ".join(t[:n])

def offer_caption(p, rnd=random):
    hook = rnd.choice(["🔥 Achado do dia!", "👀 Olha esse preço!", "🛒 Oferta boa chegando!", "💸 Dá pra economizar nessa!"])
    lines = [hook, "", p["title"].strip()[:110]]
    if p.get("old_price") and p.get("discount_pct"):
        lines += [f"De {brl(p['old_price'])} por {brl(p['price'])} ({p['discount_pct']}% OFF)"]
    elif p.get("price"):
        lines += [f"Por {brl(p['price'])}"]
    lines += ["", f"👉 Link na bio (cupomzo.com.br) pra ver essa e outras ofertas grátis", "💾 Salva o post pra não perder", "", DISCLAIMER, "", tags(p["store"], p.get("category"))]
    return "\n".join(lines)

def coupon_caption(c, rnd=random):
    from render import STORE
    loja = STORE.get(c["store"], (c["store"],))[0]
    lines = [rnd.choice(["🎟️ Cupom liberado!", "🚨 Cupom no ar!", "💥 Aproveita esse cupom!"]), "", f"{c.get('discount_text') or 'Desconto'} {'na' if c['store'] in ('amazon','shopee') else 'no'} {loja}"]
    if c.get("code"): lines.append(f"Código: {c['code']}")
    else: lines.append("Cupom automático: é só ativar na página da loja")
    if c.get("expires_at"):
        dt = datetime.datetime.fromisoformat(c["expires_at"].replace("Z", "+00:00")) - datetime.timedelta(hours=3)
        lines.append(f"Válido até {dt:%d/%m}")
    lines += ["", "👉 Link na bio (cupomzo.com.br) com todos os cupons, de graça", "", "Regras e validade podem mudar na loja.", "", tags(c["store"])]
    return "\n".join(lines)

def promo_caption(variant=0, rnd=random):
    body = ["Todo dia tem cupom novo e achadinho com desconto no cupomzo.com.br 🧡", "Amazon, Shopee e Mercado Livre num lugar só, 100% grátis pra você economizar.",
            "Antes de comprar, passa no cupomzo.com.br e confere se tem cupom 🎟️"][variant % 3]
    return "\n".join([body, "", "👉 Link na bio: cupomzo.com.br", "🔔 Segue @cupomzo pra não perder nenhuma oferta", "", " ".join(TAGS_BASE + ["#amazon", "#shopee", "#mercadolivre"])])

if __name__ == "__main__":
    import offers
    P = offers.products(True); C = offers.coupons()
    print(offer_caption(next(p for p in P if p["discount_pct"]))); print("\n---\n"); print(coupon_caption(next(c for c in C if c["code"]))); print("\n---\n"); print(promo_caption(0))
