#!/usr/bin/env python3
"""Auto-replies for @cupomzo comments and Directs (polling, graph.instagram.com). Claude writes short friendly pt-BR replies.
Env: IG_USER_ID, IG_ACCESS_TOKEN, ANTHROPIC_API_KEY, CLAUDE_MODEL, DRY_RUN (default true: drafts only, logged to state/replies.json).
Never promises anything about money, refunds, orders or deliveries; points to the link in bio / cupomzo.com.br.
"""
import os, sys, json, re, datetime, urllib.request, urllib.parse, urllib.error
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
from pipeline import claude, safe
G = "https://graph.instagram.com/v21.0"
STATE = os.path.join(HERE, "state", "replies.json")
DRY = os.environ.get("DRY_RUN", "true").lower() != "false"
UID = os.environ.get("IG_USER_ID", ""); HANDLE = os.environ.get("IG_HANDLE") or "cupomzo"

def tok(): return os.environ["IG_ACCESS_TOKEN"]
def get(path, **p):
    p["access_token"] = tok()
    try: return json.load(urllib.request.urlopen(f"{G}/{path}?{urllib.parse.urlencode(p)}", timeout=40))
    except urllib.error.HTTPError as e: raise RuntimeError(f"GET {path}: {e.code} {e.read().decode()[:200]}") from None
def post(path, body=None, **p):
    p["access_token"] = tok()
    data = json.dumps(body).encode() if body else urllib.parse.urlencode(p).encode()
    url = f"{G}/{path}" + (f"?access_token={urllib.parse.quote(tok())}" if body else "")
    req = urllib.request.Request(url, data=data, method="POST", headers={"Content-Type": "application/json"} if body else {})
    try: return json.load(urllib.request.urlopen(req, timeout=40))
    except urllib.error.HTTPError as e: raise RuntimeError(f"POST {path}: {e.code} {e.read().decode()[:200]}") from None

SYSTEM = f"""Você responde comentários e mensagens do Instagram @{HANDLE} (cupomzo.com.br), perfil que garimpa cupons e promoções e mostra de graça.
Responda em pt-BR, simpático, curto (1 a 2 frases, no máximo 1 emoji). Regras:
- Aponte para o link na bio / cupomzo.com.br, onde estão o link da oferta e os cupons. Se souber o produto do post, cite-o.
- NUNCA prometa nada sobre dinheiro, preço garantido, reembolso, pedido, entrega, troca ou estoque: quem vende é a loja (Amazon, Shopee, Mercado Livre);
  dúvidas de pedido/entrega/pagamento devem ser tratadas direto com a loja. Preços podem mudar.
- Nunca mencione comissão, afiliados ou que ganhamos dinheiro. Não peça dados pessoais. Contato: contato@cupomzo.com.br.
- Se for spam, ofensa, propaganda de terceiros ou não precisar de resposta (só emoji, marcação de amigo), responda "skip": true.
Responda SOMENTE JSON: {{"skip": false, "reply": "..."}}"""

def ai_reply(kind, text, context):
    j, _ = claude(SYSTEM, f"Tipo: {kind}\nContexto do post: {context}\nMensagem do seguidor: {text}", max_tokens=200)
    if j.get("skip"): return None
    r = (j.get("reply") or "").strip()
    if not r or not safe(r.replace("cupomzo.com.br", "")) or re.search(r"(?i)reembols|garant|devolu", r): return None
    return r[:900]

def main():
    st = json.load(open(STATE)) if os.path.exists(STATE) else {"done": [], "log": []}
    done = set(st["done"]); n = 0
    # ---- comments on recent posts
    for m in get(f"{UID}/media", fields="id,caption,timestamp", limit=15).get("data", []):
        ctx = (m.get("caption") or "").split("\n\n#")[0][:300]
        for c in get(f"{m['id']}/comments", fields="id,text,username,timestamp", limit=50).get("data", []):
            if c["id"] in done or (c.get("username") or "").lower() == HANDLE: continue
            r = ai_reply("comentário", c.get("text", ""), ctx)
            if r and not DRY: post(f"{c['id']}/replies", message=r)
            st["log"].append({"at": datetime.datetime.utcnow().isoformat() + "Z", "type": "comment", "id": c["id"], "in": c.get("text", "")[:200],
                              "out": r, "sent": bool(r and not DRY)}); done.add(c["id"]); n += 1
    # ---- Directs (24 h window)
    for cv in get(f"{UID}/conversations", platform="instagram", fields="id,updated_time", limit=20).get("data", []):
        msgs = get(cv["id"], fields="messages.limit(5){id,message,from,created_time}").get("messages", {}).get("data", [])
        if not msgs: continue
        last = msgs[0]; frm = last.get("from", {})
        if last["id"] in done or frm.get("id") == UID or (frm.get("username") or "").lower() == HANDLE: continue
        r = ai_reply("mensagem direta", last.get("message", ""), "conversa no Direct")
        if r and not DRY: post(f"{UID}/messages", body={"recipient": {"id": frm.get("id")}, "message": {"text": r}})
        st["log"].append({"at": datetime.datetime.utcnow().isoformat() + "Z", "type": "dm", "id": last["id"], "in": "(private)",
                          "out": "(private)" if r else None, "sent": bool(r and not DRY)}); done.add(last["id"]); n += 1
    st["done"] = sorted(done)[-3000:]; st["log"] = st["log"][-300:]
    os.makedirs(os.path.dirname(STATE), exist_ok=True); json.dump(st, open(STATE, "w"), ensure_ascii=False, indent=1)
    print(f"replies: {n} new items processed, dry_run={DRY}")

if __name__ == "__main__": main()
