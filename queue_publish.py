#!/usr/bin/env python3
"""Scheduled Instagram publishing queue: state/ig_queue.json (runs at the end of replies.py, every ~20 min).
Item: {id, kind: reel|carousel|image|story, publish_at (ISO, -03:00), media: [urls], cover_url, caption, trial, product_ids,
       products: [{id, price, old_price, ...} snapshot used in the art], status: pending|published|skipped_price_changed|failed}
- Reels: media_type=REELS (+ trial_params for trial=true; retried once without it if the API rejects it), share_to_feed=true.
- Carousels: child containers (is_carousel_item=true) then media_type=CAROUSEL. Stories: media_type=STORIES. Image: plain image_url.
- Video processing is polled up to ~4 min; if still IN_PROGRESS the container id is stored and resumed on the next run.
- Product items are re-checked against the site DB before publishing: inactive or price/old price changed -> skipped_price_changed
  (the art shows the old price and cannot be re-rendered in CI).
- On success: ig_media_id, permalink, published_at; product ids recorded in state/posted.json (same format as pipeline.py).
Respects DRY_RUN (default true: only prints the plan). Never prints the token.
  python3 queue_publish.py [--queue state/ig_queue.json] [--now 2026-12-17T12:30:00-03:00]
"""
import os, sys, json, time, datetime, argparse, urllib.request, urllib.parse, urllib.error
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
API = os.environ.get("IG_API", "instagram")
G = "https://graph.instagram.com/v21.0" if API == "instagram" else "https://graph.facebook.com/v21.0"
TZ = datetime.timezone(datetime.timedelta(hours=-3))  # America/Fortaleza
QUEUE = os.path.join(HERE, "state", "ig_queue.json")
POSTED = os.path.join(HERE, "state", "posted.json")
VIDEO_WAIT, IMAGE_WAIT, RUN_BUDGET = 240, 90, 390   # seconds (replies job has a 10 min timeout)
CONTAINER_TTL_H = 20                                 # IG containers expire after 24 h: recreate older ones
MAX_ATTEMPTS = 4

def token(): return os.environ.get("IG_ACCESS_TOKEN") or os.environ.get("META_TOKEN") or ""
def scrub(s): t = token(); return s.replace(t, "***") if t else s

def call(method, path, **params):
    params["access_token"] = token()
    data = urllib.parse.urlencode(params).encode() if method == "POST" else None
    url = f"{G}/{path}" + ("" if method == "POST" else "?" + urllib.parse.urlencode(params))
    try:
        return json.load(urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=90))
    except urllib.error.HTTPError as e:
        raise RuntimeError(scrub(f"{path}: {e.code} {e.read().decode(errors='replace')[:400]}")) from None
    except Exception as e:
        raise RuntimeError(scrub(f"{path}: {type(e).__name__} {str(e)[:200]}")) from None

def now_iso(): return datetime.datetime.now(TZ).isoformat(timespec="seconds")
def is_video(u): return u.lower().split("?")[0].endswith((".mp4", ".mov"))

def reachable(u):
    try:
        req = urllib.request.Request(u, method="HEAD", headers={"User-Agent": "cupomzo-ig/1.0"})
        return urllib.request.urlopen(req, timeout=30).status == 200
    except Exception: return False

# ---------------------------------------------------------------- product re-check
_prod = None
def live_products():
    global _prod
    if _prod is None:
        import offers
        _prod = {p["id"]: p for p in offers.products(require_photo=False)}
    return _prod

def price_problem(item):
    """None if every product is still active with the same price/old price shown in the art, else a reason."""
    if not item.get("product_ids"): return None
    snap = {p["id"]: p for p in item.get("products", [])}
    live = live_products()
    for pid in item["product_ids"]:
        p = live.get(pid)
        if not p: return f"{pid} inactive/removed"
        s = snap.get(pid)
        if not s: continue
        for k in ("price", "old_price"):
            if s.get(k) is not None and (p.get(k) is None or abs(float(p[k]) - float(s[k])) >= 0.005):
                return f"{pid} {k} {s.get(k)} -> {p.get(k)}"
    return None

# ---------------------------------------------------------------- posted.json (same format as pipeline.record)
def record_posted(item, dry):
    hist = json.load(open(POSTED)) if os.path.exists(POSTED) else []
    try:
        from pipeline import toks
    except Exception:
        toks = lambda t: sorted(set((t or "").lower().split()))[:40]
    today = datetime.datetime.now(TZ).date().isoformat()
    slot = f"queue-{item['kind']}-{datetime.datetime.now(TZ):%H:%M}"
    snap = {p["id"]: p for p in item.get("products", [])}
    for pid in item.get("product_ids", []):
        p = snap.get(pid) or live_products().get(pid) or {"id": pid}
        mine = [h for h in hist if h.get("id") == pid and h.get("queue_id") == item["id"]]
        if mine:  # reservation written when the queue was built
            for h in mine: h.update(date=today, slot=slot, reserved=False, dry_run=dry)
        else:
            hist.append({"date": today, "slot": slot, "type": "offer", "id": pid, "store": p.get("store"), "external_id": p.get("external_id"),
                         "code": None, "title": p.get("title"), "tokens": toks(p.get("title")), "dry_run": dry, "queue_id": item["id"]})
    json.dump(hist, open(POSTED, "w"), ensure_ascii=False, indent=1)

def drop_reservations(item):
    if not os.path.exists(POSTED): return
    hist = json.load(open(POSTED))
    keep = [h for h in hist if not (h.get("queue_id") == item["id"] and h.get("reserved"))]
    if len(keep) != len(hist): json.dump(keep, open(POSTED, "w"), ensure_ascii=False, indent=1)

# ---------------------------------------------------------------- containers
def create_container(item, uid):
    kind, media = item["kind"], item["media"]
    if kind == "reel":
        p = dict(media_type="REELS", video_url=media[0], caption=item.get("caption", ""), share_to_feed="true")
        if item.get("cover_url"): p["cover_url"] = item["cover_url"]
        if item.get("trial"):
            try:
                return call("POST", f"{uid}/media", trial_params=json.dumps({"graduation_strategy": "SS_PERFORMANCE"}), **p)["id"]
            except RuntimeError as e:
                item["trial_note"] = f"trial_params rejected, published as a normal Reel: {str(e)[:200]}"
                print("queue:", item["id"], "trial_params rejected, retrying without it")
        return call("POST", f"{uid}/media", **p)["id"]
    if kind == "carousel":
        kids = item.get("children_ids") or []
        if len(kids) != len(media):
            kids = []
            for u in media:
                cp = dict(is_carousel_item="true")
                if is_video(u): cp.update(media_type="VIDEO", video_url=u)
                else: cp["image_url"] = u
                kids.append(call("POST", f"{uid}/media", **cp)["id"])
            item["children_ids"] = kids
        for k in kids: wait_finished(k, IMAGE_WAIT, raise_on_timeout=True)
        return call("POST", f"{uid}/media", media_type="CAROUSEL", children=",".join(kids), caption=item.get("caption", ""))["id"]
    if kind == "story":
        u = media[0]
        return call("POST", f"{uid}/media", media_type="STORIES", **({"video_url": u} if is_video(u) else {"image_url": u}))["id"]
    return call("POST", f"{uid}/media", image_url=media[0], caption=item.get("caption", ""))["id"]

def wait_finished(cid, max_s, raise_on_timeout=False):
    """FINISHED -> True; still processing after max_s -> False; ERROR -> RuntimeError."""
    t0 = time.time()
    while True:
        d = call("GET", cid, fields="status_code,status")
        st = d.get("status_code")
        if st in ("FINISHED", "PUBLISHED"): return True
        if st in ("ERROR", "EXPIRED"): raise RuntimeError(f"container {st}: {str(d.get('status'))[:200]}")
        if time.time() - t0 > max_s:
            if raise_on_timeout: raise RuntimeError(f"container {cid} still {st} after {max_s}s")
            return False
        time.sleep(8 if max_s > 100 else 4)

# ---------------------------------------------------------------- main
def process(item, uid, deadline):
    pp = price_problem(item)
    if pp is not None:
        item.update(status="skipped_price_changed", skipped_at=now_iso(), note=pp); drop_reservations(item)
        print("queue:", item["id"], "skipped:", item["note"]); return
    urls = item["media"] + ([item["cover_url"]] if item.get("cover_url") else [])
    bad = [u for u in urls if not reachable(u)]
    if bad: item["last_error"] = f"media not reachable yet: {len(bad)} url(s)"; print("queue:", item["id"], item["last_error"]); return
    cid, made = item.get("container_id"), item.get("container_created_at")
    if cid and made and (datetime.datetime.now(TZ) - datetime.datetime.fromisoformat(made)).total_seconds() > CONTAINER_TTL_H * 3600:
        cid = None
    if not cid:
        cid = create_container(item, uid)
        item.update(container_id=cid, container_created_at=now_iso())
    wait = min(VIDEO_WAIT if item["kind"] == "reel" or any(is_video(u) for u in item["media"]) else IMAGE_WAIT, max(20, deadline - time.time()))
    if not wait_finished(cid, wait):
        item["last_error"] = "still processing; will resume this container on the next run"; print("queue:", item["id"], item["last_error"]); return
    mid = call("POST", f"{uid}/media_publish", creation_id=cid)["id"]
    item.update(status="published", ig_media_id=mid, published_at=now_iso())
    try: item["permalink"] = call("GET", mid, fields="permalink").get("permalink")
    except Exception as e: item["permalink_error"] = str(e)[:200]
    item.pop("last_error", None)
    record_posted(item, False)
    print("queue: published", item["id"], item["kind"], mid)

def run(queue_path=QUEUE, now=None):
    if not os.path.exists(queue_path): print("queue: no", os.path.relpath(queue_path, HERE)); return
    q = json.load(open(queue_path))
    items = q["items"] if isinstance(q, dict) else q
    now = now or datetime.datetime.now(TZ)
    due = [i for i in items if i.get("status", "pending") == "pending" and datetime.datetime.fromisoformat(i["publish_at"]) <= now]
    due.sort(key=lambda i: i["publish_at"])
    nxt = min((i["publish_at"] for i in items if i.get("status", "pending") == "pending" and i not in due), default=None)
    print(f"queue: {len(items)} items, {len(due)} due now, next: {nxt}")
    dry = os.environ.get("DRY_RUN", "true").lower() != "false"
    if dry:
        for i in due:
            try: pp = price_problem(i)
            except Exception as e: pp = f"(price check failed: {str(e)[:80]})"
            print(f"DRY_RUN: would publish {i['id']} kind={i['kind']} media={len(i['media'])} trial={bool(i.get('trial'))} "
                  f"products={len(i.get('product_ids', []))} price_check={'ok' if pp is None else pp}")
        return
    uid = os.environ.get("IG_USER_ID")
    if not uid or not token(): print("queue: IG_USER_ID/IG_ACCESS_TOKEN missing"); return
    deadline = time.time() + RUN_BUDGET
    for item in due:
        if time.time() > deadline - 20: print("queue: time budget used, rest on next run"); break
        try:
            process(item, uid, deadline)
        except Exception as e:
            item["attempts"] = item.get("attempts", 0) + 1; item["last_error"] = scrub(str(e))[:400]
            if "container" in str(e) and ("ERROR" in str(e) or "EXPIRED" in str(e)): item.pop("container_id", None); item.pop("children_ids", None)
            if item["attempts"] >= MAX_ATTEMPTS: item["status"] = "failed"; drop_reservations(item)
            print("queue: error", item["id"], item["last_error"][:200])
        tmp = queue_path + ".tmp"; json.dump(q, open(tmp, "w"), ensure_ascii=False, indent=1); os.replace(tmp, queue_path)

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("--queue", default=QUEUE); ap.add_argument("--now")
    a = ap.parse_args()
    run(a.queue, datetime.datetime.fromisoformat(a.now) if a.now else None)
