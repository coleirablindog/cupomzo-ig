#!/usr/bin/env python3
"""Cupomzo canais (Telegram agora; WhatsApp depois).
Cada execucao escolhe 3 ofertas (maiores descontos + tendencia, sem repetir produto nos ultimos dias,
incluindo o que saiu no Instagram) e envia ao canal do Telegram como foto + legenda (HTML).
Janela: 08:00-23:59 America/Fortaleza. Fora dela sai sem enviar (exceto --force, so para teste manual).
Uso: python channels.py [--dry-run] [--force]
Env: SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, TELEGRAM_BOT_TOKEN, TELEGRAM_CHANNEL_ID
     CHANNEL_DRY_RUN=true tambem ativa o dry-run (monta e mostra, nao envia, nao grava estado)."""
import os, sys, json, time, html, io, argparse, datetime, urllib.request, urllib.error, uuid
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import offers, trends, pipeline as pl

TZ = pl.TZ
N_OFFERS = 3
PAUSE_S = 4
STORES = {"amazon": "Amazon", "mercadolivre": "Mercado Livre", "shopee": "Shopee"}
FORBIDDEN = ["luanawandecy", "afiliad", "comiss", "ganhamos", "recebemos"]

def brl(v):
    return f"R$ {v:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")

def caption(p):
    title = html.escape((p.get("title") or "").strip()[:140])
    store = STORES.get(p.get("store"), (p.get("store") or "").title())
    lines = [f"🔥 <b>{title}</b>", ""]
    price = f"💰 <b>{brl(p['price'])}</b>"
    if p.get("old_price") and p.get("discount_pct") and p["old_price"] > p["price"]:
        price += f"  <s>{brl(p['old_price'])}</s>  (-{int(p['discount_pct'])}%)"
    lines += [price, f"🏬 {html.escape(store)}", "", f'👉 <a href="{html.escape(p["site_link"])}">Ver oferta</a>', "",
              "<i>Preços podem mudar a qualquer momento.</i>"]
    cap = "\n".join(lines)
    if any(w in cap.lower() for w in FORBIDDEN): raise ValueError("caption contains forbidden text")
    return cap

def photo_jpeg(p):
    """Download the product photo and convert to JPEG (ML/Shopee photos are WEBP, which Telegram rejects as photo)."""
    from PIL import Image
    try:
        b = urllib.request.urlopen(urllib.request.Request(p["image_url"], headers={"User-Agent": trends.UA}), timeout=25).read()
        im = Image.open(io.BytesIO(b)).convert("RGB")
        if min(im.size) < 100: return None
        im.thumbnail((1280, 1280))
        out = io.BytesIO(); im.save(out, "JPEG", quality=88); return out.getvalue()
    except Exception as e:
        print("foto falhou", p.get("id"), str(e)[:80], file=sys.stderr); return None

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

# ---------------------------------------------------------------- main
def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--force", action="store_true")
    a = ap.parse_args()
    dry = a.dry_run or os.environ.get("CHANNEL_DRY_RUN", "").lower() == "true"
    now = datetime.datetime.now(TZ); today = now.date().isoformat(); hm = now.strftime("%H:%M")
    in_window = "08:00" <= hm <= "23:59"
    if not in_window and not (a.force or dry):
        print("fora da janela 08:00-00:00; nada enviado", hm); return 0
    state_p = os.path.join(HERE, "state", "channels.json")
    chist = json.load(open(state_p)) if os.path.exists(state_p) else []
    igp = os.path.join(HERE, "state", "posted.json")
    ig = json.load(open(igp)) if os.path.exists(igp) else []
    hist = ig + [dict(h, type="channel") for h in chist]
    sig, _ = trends.collect(seed=today + hm)
    P = [p for p in offers.products(True) if p.get("price") and (p.get("image_url") or "").startswith("https://")]
    snd = senders(dry)
    sent, picks, tried = [], [], set()
    while len(sent) < N_OFFERS and len(tried) < 25:
        c = pl.eligible_offers(P, sig, hist, today, 1, picks[-1]["store"] if picks else None, exclude=tried)
        if not c: break
        p = c[0]; tried.add(p["id"])
        photo = photo_jpeg(p)
        if not photo: continue
        try: cap = caption(p)
        except ValueError as e: print("skip", e); continue
        results = {s.name: s.send_offer(photo, cap) for s in snd}
        ok = dry or results.get("telegram", {}).get("ok")
        print(f"--- oferta {len(sent)+1} [{p['store']}] foto {len(photo)//1024} KB -> {json.dumps(results, ensure_ascii=False)}")
        print(cap)
        if not ok: print("envio falhou, tentando outra oferta"); continue
        picks.append(p); sent.append({"p": p, "cap": cap, "results": results})
        hist.append({"date": today, "slot": hm, "type": "channel", "id": p.get("id"), "store": p.get("store"),
                     "external_id": p.get("external_id"), "title": p.get("title", ""), "tokens": pl.toks(p.get("title", ""))})
        if len(sent) < N_OFFERS and not dry: time.sleep(PAUSE_S)
    if not dry and picks:
        cdir = os.path.join(HERE, "channels", today); os.makedirs(cdir, exist_ok=True)
        json.dump({"date": today, "time": hm, "forced": a.force, "offers": [
            {"store": x["p"]["store"], "id": x["p"]["id"], "title": x["p"]["title"], "caption": x["cap"], "results": x["results"]} for x in sent]},
            open(os.path.join(cdir, f"{hm.replace(':', '')}.json"), "w"), ensure_ascii=False, indent=1)
        chist = [h for h in chist + [{"date": today, "slot": hm, "id": p.get("id"), "store": p.get("store"), "external_id": p.get("external_id"),
                  "title": p.get("title", ""), "tokens": pl.toks(p.get("title", "")),
                  "telegram_message_id": x["results"].get("telegram", {}).get("message_id")} for p, x in zip(picks, sent)]
                 if (now.date() - datetime.date.fromisoformat(h["date"])).days < 30]
        json.dump(chist, open(state_p, "w"), ensure_ascii=False, indent=1)
    print(f"channels {today} {hm}: {len(sent)} ofertas {'montadas (dry-run, nada enviado)' if dry else 'enviadas'}")
    return 0 if (dry or len(sent) == N_OFFERS) else 1

if __name__ == "__main__":
    sys.exit(main())
