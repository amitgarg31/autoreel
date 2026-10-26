# instagram

Publishes Reels through the **Instagram API with Instagram Login** (`graph.instagram.com`) and
its Content Publishing flow. No Facebook Page is needed.

**Status:** ✅ working.

## How a reel is published

1. `autoreel publish` picks the due reels. Dry-run previews are always skipped.
2. If a reel isn't in storage yet, it's uploaded to S3. Instagram then gets a presigned URL that
   is valid for one hour, which it uses to fetch the video.
3. Read `content_publishing_limit` and skip the reel if the 24-hour quota is used up.
4. `POST /{IG_USER_ID}/media` with `media_type=REELS`, `video_url`, `caption`,
   `share_to_feed=true`, and the hook slide as `cover_url` when one was uploaded. This creates a
   container.
5. Check the container's `status_code` once a minute for up to five minutes, as Meta
   recommends:
   - `FINISHED`: go on to publish;
   - `ERROR`: fail, with Meta's error subcode;
   - `EXPIRED`: fail; the container was left unpublished for 24 hours;
   - still `IN_PROGRESS` after five minutes: fail this run; the next run tries again.
6. `POST /{IG_USER_ID}/media_publish` with `creation_id`, then read the new post's `permalink`.
7. The media id and permalink are written to `data/history.json`, and the reel leaves the queue.

A reel that fails three runs in a row is marked `failed`, so one bad video can't block the queue.

## One-time setup

1. **Make the account professional.** In the Instagram app go to Settings → Account type, and
   switch to a Creator or Business account.
2. **Create a Meta app.** At https://developers.facebook.com/apps, create an app, add the
   **Instagram** product, and choose **API setup with Instagram login**.
3. **Add yourself as a tester.** Under *App roles → Roles*, add the Instagram account as an
   *Instagram Tester*. Then accept the invite in the Instagram app (Settings → Website
   permissions → Apps and websites).
4. **Generate a token.** Under *Instagram → API setup with Instagram login → Generate access
   tokens*, add the account and generate a token with:
   - `instagram_business_basic`
   - `instagram_business_content_publish`

   The dashboard gives you a long-lived (60-day) token. If you have a short-lived one from your
   own login flow, exchange it on a server with:

   ```bash
   curl -G https://graph.instagram.com/access_token \
     -d grant_type=ig_exchange_token -d client_secret="$META_APP_SECRET" -d access_token="$SHORT_TOKEN"
   ```
5. **Fill in `.env`.** Set `IG_ACCESS_TOKEN` and `META_APP_ID`, and run
   `autoreel instagram check`. It prints your account's `user_id`: copy that into `IG_USER_ID`,
   then run the check again until it says `OK: ready to publish`.

An app in development mode can publish only to accounts that have an app role, which is all a
personal page needs.

## Keeping the token alive

Long-lived tokens last 60 days. `autoreel instagram refresh-token` extends the token by another
60 days and rewrites `IG_ACCESS_TOKEN` in `.env`. Meta allows a refresh once the token is at
least 24 hours old. A token that expires can't be refreshed, so you would have to generate a new
one in the dashboard.

In GitHub Actions the command only works with `--write-to FILE`, which never prints the token.
`.github/workflows/refresh-token.yml` uses that mode to renew the token monthly and write it
straight into the `IG_ACCESS_TOKEN` secret (see the README, "Keeping the Instagram token
alive").

## When access is blocked

If every call, even `GET /me`, fails with **error 200 "API access blocked"** (or 190 for an
invalid token), Meta is refusing the app or the account, and retrying won't help. The publish
run stops and leaves every reel queued without using up their attempts. Then, as a person:

1. Open the app at https://developers.facebook.com/apps and read any banner, and the **Alerts**
   inbox. Look for a pending confirmation of your developer account, a data-use checkup, a
   policy restriction, or a two-factor authentication requirement. Complete whatever it asks.
2. Check whether the app was switched from **Development** to **Live** mode. A personal page
   only needs Development mode, and the switch can block every call.
3. In the Instagram app, look for a security prompt, and check *Settings → Account status*.
4. Generate a new token (*Instagram → API setup with Instagram login → Generate token*), put it
   in `.env` and the `IG_ACCESS_TOKEN` secret, and run `autoreel instagram check`.

Once `check` says OK, run the **Publish reels** workflow by hand to catch up on any due reel.

## Configuration

| Key | Default | Notes |
| --- | --- | --- |
| `IG_ACCESS_TOKEN` | — | Long-lived Instagram user access token |
| `IG_USER_ID` | — | The account's `user_id` from `GET /me`, which `instagram check` prints |
| `META_GRAPH_API_VERSION` | `v26.0` | Graph API version in request paths |
| `META_APP_ID`, `META_APP_SECRET` | — | Only needed for the short-lived → long-lived exchange above |

## Secrets in logs

The docs send the access token as a request parameter, so this connector:
- puts it in the POST body rather than the URL wherever the request allows;
- scrubs it from every error message;
- relies on the CLI to keep HTTP-client loggers, which print request URLs, at WARNING.

## Docs this is built from

- Content publishing: https://developers.facebook.com/docs/instagram-platform/content-publishing
- Media container parameters and Reels specs: https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/media
- Container status fields: https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-container
- Publishing quota: https://developers.facebook.com/docs/instagram-platform/instagram-graph-api/reference/ig-user/content_publishing_limit
- Tokens and permissions (Business Login for Instagram): https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/business-login
- Getting the user id (`/me`): https://developers.facebook.com/docs/instagram-platform/instagram-api-with-instagram-login/get-started
