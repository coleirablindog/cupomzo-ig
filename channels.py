#!/usr/bin/env python3
"""Cupomzo canais (Telegram/WhatsApp) - PREPARADO, NAO ENVIA.
Cada execucao escolhe 3 ofertas (maiores descontos + tendencia, sem repetir produto no mesmo dia,
incluindo o que ja saiu no Instagram) e grava channels/<data>/<HHMM>.json com o texto pronto.
Envio real so quando os canais existirem e CHANNEL_SEND=true com os tokens configurados.
Janela: 08:00-23:59 America/Fortaleza. Fora dela nao gera nada."""
import os, sys, json, datetime
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import offers, trends, pipeline as pl

TZ = pl.TZ
def main():
    now = datetime.datetime.now(TZ)
    today = now.date().isoformat()
    hm = now.strftime("%H:%M")
    if not ("08:00" <= hm <= "23:59"):
        print("fora da janela 08:00-00:00; nada gerado", hm); return
    cdir = os.path.join(HERE, "channels", today); os.makedirs(cdir, exist_ok=True)
    state_p = os.path.join(HERE, "state", "channels.json")
    chist = json.load(open(state_p)) if os.path.exists(state_p) else []
    ig = json.load(open(os.path.join(HERE, "state", "posted.json"))) if os.path.exists(os.path.join(HERE, "state", "posted.json")) else []
    # historico combinado para o dedupe do dia (e 7 dias) usado por eligible_offers
    hist = ig + [dict(h, type="channel") for h in chist]
    sig, _ = trends.collect(seed=today + hm)
    P = offers.products(True)
    picks = []
    for _ in range(3):
        c = pl.eligible_offers(P, sig, hist, today, 1, picks[-1]["store"] if picks else None)
        if not c: break
        p = c[0]; picks.append(p)
        hist.append({"date": today, "slot": hm, "type": "channel", "id": p.get("id"), "store": p.get("store"),
                     "external_id": p.get("external_id"), "title": p.get("title", ""), "tokens": pl.toks(p.get("title", ""))})
    out = []
    for p in picks:
        price = f"R$ {p['price']:.2f}".replace(".", ",")
        old = f" (de R$ {p['old_price']:.2f})".replace(".", ",") if p.get("old_price") and p.get("discount_pct") else ""
        disc = f" -{p['discount_pct']}%" if p.get("discount_pct") else ""
        text = f"🔥 {p['title'][:120]}\n{price}{old}{disc}\n👉 {p.get('site_link') or 'https://cupomzo.com.br'}\nPreços podem mudar a qualquer momento."
        out.append({"store": p["store"], "external_id": p.get("external_id"), "title": p["title"], "text": text})
    slot = hm.replace(":", "")
    json.dump({"date": today, "time": hm, "sent": False, "offers": out}, open(os.path.join(cdir, f"{slot}.json"), "w"), ensure_ascii=False, indent=1)
    chist = [h for h in chist + [{"date": today, "slot": hm, "id": p.get("id"), "store": p.get("store"), "external_id": p.get("external_id"),
              "title": p.get("title", ""), "tokens": pl.toks(p.get("title", ""))} for p in picks]
             if (now.date() - datetime.date.fromisoformat(h["date"])).days < 30]
    json.dump(chist, open(state_p, "w"), ensure_ascii=False, indent=1)
    if os.environ.get("CHANNEL_SEND", "false").lower() == "true":
        print("CHANNEL_SEND pedido, mas os canais ainda nao existem; nada enviado")
    print(f"channels {today} {hm}: {len(out)} ofertas preparadas (nao enviadas)")

if __name__ == "__main__":
    main()
