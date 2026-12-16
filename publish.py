#!/usr/bin/env python3
"""Publish one generated post (out/<date>/<slot>_<type>.json) to Instagram. No-op unless DRY_RUN=false.
Default API: "Instagram API with Instagram Login" (graph.instagram.com, no Facebook Page).
Env: IG_USER_ID, IG_ACCESS_TOKEN (or META_TOKEN), IG_API=instagram|facebook (default instagram).
  python3 publish.py <post.json>     publish
  python3 publish.py --refresh       refresh the long-lived token (valid 60 days; refresh weekly). Never prints the token.
"""
import os, sys, json, time, subprocess, urllib.request, urllib.parse, urllib.error
API = os.environ.get("IG_API", "instagram")
G = "https://graph.instagram.com/v21.0" if API == "instagram" else "https://graph.facebook.com/v21.0"
def token(): return os.environ.get("IG_ACCESS_TOKEN") or os.environ["META_TOKEN"]

def call(method, path, base=G, **params):
    data = urllib.parse.urlencode(params).encode() if method == "POST" else None
    url = f"{base}/{path}" + ("" if method == "POST" else "?" + urllib.parse.urlencode(params))
    try: return json.load(urllib.request.urlopen(urllib.request.Request(url, data=data, method=method), timeout=60))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"{path}: {e.code} {e.read().decode()[:300]}") from None  # error body never contains the token

def refresh():
    if API != "instagram": print("refresh only implemented for Instagram Login tokens"); return
    d = call("GET", "refresh_access_token", base="https://graph.instagram.com", grant_type="ig_refresh_token", access_token=token())
    new, days = d["access_token"], int(d.get("expires_in", 0)) // 86400
    print(f"token refreshed, expires in ~{days} days")
    os.makedirs("status", exist_ok=True)
    json.dump({"refreshed_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "expires_in_days": days}, open("status/token.json", "w"))
    if new != token():
        if os.environ.get("GH_PAT") and os.environ.get("GITHUB_REPOSITORY"):
            subprocess.run(["gh", "secret", "set", "IG_ACCESS_TOKEN", "-R", os.environ["GITHUB_REPOSITORY"]], input=new.encode(),
                           env={**os.environ, "GH_TOKEN": os.environ["GH_PAT"]}, check=True, capture_output=True)
            print("secret IG_ACCESS_TOKEN updated")
        else:
            print("::warning::refresh returned a new token string but GH_PAT is not set; update secret IG_ACCESS_TOKEN manually"); sys.exit(1)

def publish(path):
    post = json.load(open(path))
    if os.environ.get("DRY_RUN", "true").lower() != "false": print("DRY_RUN: not publishing", path); return
    if post.get("status") == "published": print("already published"); return
    uid, tok = os.environ["IG_USER_ID"], token()
    for _ in range(12):  # wait until the pushed JPEG is publicly reachable
        try:
            if urllib.request.urlopen(post["image_url"], timeout=20).status == 200: break
        except Exception: pass
        time.sleep(10)
    if post.get("type") == "story":   # automatic Story: media_type=STORIES, no caption, no link sticker via API
        c = call("POST", f"{uid}/media", image_url=post["image_url"], media_type="STORIES", access_token=tok)["id"]
    else:
        c = call("POST", f"{uid}/media", image_url=post["image_url"], caption=post["caption"], access_token=tok)["id"]
    for _ in range(24):
        st = call("GET", c, fields="status_code", access_token=tok).get("status_code")
        if st == "FINISHED": break
        if st == "ERROR": raise RuntimeError("container ERROR")
        time.sleep(5)
    m = call("POST", f"{uid}/media_publish", creation_id=c, access_token=tok)["id"]
    post.update(status="published", ig_media_id=m, published_at=time.strftime("%Y-%m-%dT%H:%M:%S%z"))
    json.dump(post, open(path, "w"), ensure_ascii=False, indent=1); print("published", m)

if __name__ == "__main__":
    refresh() if sys.argv[1:] == ["--refresh"] else publish(sys.argv[1])
