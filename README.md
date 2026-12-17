# cupomzo-ig

Automated Instagram feed posts for cupomzo.com.br (9/day). Runs on GitHub Actions; no assistant in the loop.

Each run (.github/workflows/post.yml, cron in UTC = 07:30 09:00 10:30 12:00 13:30 15:00 17:00 19:00 21:00 America/Fortaleza):
1. trends.py: live signals from Amazon Brasil Mais Vendidos + Em Alta (main page + random categories; best effort, Amazon sometimes answers with a captcha). Mercado Livre API/pages (403) and Shopee (JS-only) need login, so they are logged as unavailable.
2. offers.py: active products/coupons straight from the site's database (public read-only API). Only items on the site are posted; trending Amazon items not on the site go to suggestions/<date>.json.
3. pipeline.py: filters, score, Claude pick and caption:
   - only items with a photo, a working cupomzo.com.br/ir/<id> redirect to the store and /img/<id> photo; Amazon price refreshed from the live best-seller page when available;
   - sanity: discount > 80% or old price > 6x price is skipped; coupons expiring in < 3 h are skipped;
   - never the same product twice on the same day (by site id, store item id/ASIN, coupon code, or similar normalized title across stores) and no repeat within 7 days (state/posted.json);
   - score weighted heavily toward deal size (4 pts per % off + 0.5 per R$ saved, capped), plus best-seller/em-alta rank; store rotation vs the previous post;
   - Claude (CLAUDE_MODEL, default claude-haiku-4-5) picks among the top 8 and writes the pt-BR caption + 8-15 Portuguese search hashtags. A safety filter blocks any mention of affiliate/commission, personal names/e-mails and URLs. Template fallback if the API fails.
4. render.py: 1080x1350 JPEG (offer / coupon / promo templates) in out/<date>/<HHMM>_<type>.jpg + .json (caption, item, log). Its public raw URL is the Instagram image_url.
5. publish.py: Instagram API with Instagram Login (graph.instagram.com): media container, then media_publish. Disabled unless repo variable DRY_RUN=false. refresh-token.yml refreshes the 60-day token weekly.

Slots: 07:30 offer, 09:00 coupon, 10:30 offer, 12:00 offer, 13:30 promo, 15:00 coupon, 17:00 offer, 19:00 offer, 21:00 offer.

Secrets: SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, ANTHROPIC_API_KEY, IG_USER_ID, IG_ACCESS_TOKEN, optional GH_PAT (lets the refresh job rewrite IG_ACCESS_TOKEN).
Variables: DRY_RUN (true), CLAUDE_MODEL, IG_HANDLE, IG_API (instagram | facebook).

Local test: python3 pipeline.py --slot 09:00 [--date YYYY-MM-DD --state /tmp/s.json --outdir /tmp/out]

## Stories
- Automatic Stories (API, media_type=STORIES, 1080x1920, content kept inside the safe zone) at 10:30, 15:00 and 19:00, always a different product from that day's feed.
- Link Stories: the 07:30 run writes stories_link/<date>/{1_1100,2_1600,3_2030}.jpg + manifest.json (image, link cupomzo.com.br/ir/<id>, suggested_time) for a separate job that schedules them with the link sticker in Meta Business Suite.
- The same-day no-repeat rule covers feed + both kinds of Stories.

## Replies
replies.py (replies.yml, every 20 min): Claude replies to new comments and Directs in pt-BR, pointing to the link in bio. No promises about money/orders. Only sends when DRY_RUN=false; otherwise logs drafts to state/replies.json (DM content never logged).

## Health
status/status.json (public, no secrets): last run per job (post, replies, refresh_token), ok/fail, consecutive failures, outputs. A failure opens or updates a GitHub issue labelled "health". status/token.json: last token refresh + days left.

## Install workflows
The box's GitHub token has no "workflow" scope, so the files are in ci-workflows/. Move them to .github/workflows/ (web UI or a token with workflow scope).

## Scheduled queue (Reels, carousels, Stories)
queue_publish.py runs at the end of replies.py (every 20 min, inside try/except so it never breaks replies) and publishes the due items of state/ig_queue.json: Reels (media_type=REELS, share_to_feed, cover_url, optional trial_params SS_PERFORMANCE with automatic retry without it), carousels (child containers + CAROUSEL), Stories and single images. Video processing is polled up to ~4 min; unfinished containers are resumed on the next run. Product items are re-checked in the site DB right before publishing: inactive or price changed -> skipped_price_changed (the art can't be re-rendered in CI). Published product ids go to state/posted.json (items reserve their products for the publish day, so pipeline.py won't post them first). Media lives in out/content/<date>/. Respects DRY_RUN. Local check: DRY_RUN=true python3 queue_publish.py [--now ISO].
