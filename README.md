# Dialfolio

An independent watch catalog for a free Render trial. Shoppers browse published watch offers at https://dialfolio-india.onrender.com/. The original web service hosts the Control Room and scheduler. Current prices and rewards appear after a signed-in hourly check confirms the exact listing, delivery stock and at least 45% SuperCoins at the returned price.

## Run

Install `requirements.txt`, configure `.env.example` values in the process environment, then run `uvicorn app:app --host 127.0.0.1 --port 8088 --workers 1`.

## Hosting

### Control room

Open `/admin` and sign in with `WATCH_ADMIN_ID` (default `admin`) and `WATCH_ADMIN_PASSWORD`.
Existing `WATCH_ADMIN_USER` settings work when `WATCH_ADMIN_ID` is blank.
The storefront displays the Control Room link after an admin signs in successfully.
Use a dedicated password for this site. Create a Redis database in the
[Upstash console](https://console.upstash.com/). In the database's REST API
panel, copy its HTTPS URL and its write-capable token into `WATCH_REDIS_URL`
and `WATCH_REDIS_TOKEN` in Render. Click **Generate** beside
`WATCH_SETTINGS_KEY` to create the encryption key. Choose
**Save, rebuild, and deploy**. Then sign in to the control room.
Keep the encryption key when changing the admin password. For local testing,
`WATCH_LOCAL_STATE_DIR` can replace the Redis settings.

Use Accounts to see saved account labels and schedule watch checks. Add new
Flipkart cookies and full Copy as cURL requests in the control room. Existing
environment accounts migrate to encrypted storage on the first settings save.
Cookies,
proxies and affiliate tokens are write-only. You can add, replace or remove
accounts, select a PIN and a scan interval of 5 to 1,440 minutes, pause
scheduled runs, or start a manual check. Watches and Home Essentials share
the same account pool. Scans cannot overlap. The awake service checks for due
scans every 30 seconds, and the external trigger runs every 15 minutes. Use Affiliate Setup to add your DealLoot API key, Sankmo session,
ExtraPe access token or EarnKaro API token. Choose a primary provider and optional
fallbacks. Convert pending links on a separate schedule, replace all links now,
or replace one from an existing Flipkart or affiliate URL. Conversion starts
with the clean, exact listing. Shoppers open the regular Flipkart URL until a
verified affiliate link is ready.

Use the free web service in `render.yaml`. Keep one worker because the catalog and hourly lock live in that process. Page visits read the saved snapshot. The service runs due checks while awake. An external scheduler can also wake it through `POST /api/refresh` with `Authorization: Bearer <REFRESH_SECRET>`.

Older deployments can still read existing dedicated Flipkart sessions from Render's environment settings.

| Key | Value |
| --- | --- |
| `FK_COOKIE_1` | The first account's complete Copy as cURL command or raw Cookie header |
| `FK_COOKIE_2` | The second account's complete Copy as cURL command or raw Cookie header |
| `FK_COOKIE_3` | The third account's complete Copy as cURL command or raw Cookie header |

Continue numbering for additional accounts. Use a signed-in Flipkart product request. The parser reads the cookie from the command as text. It supports Chrome Copy as cURL in Bash or Windows cmd format and never executes the pasted command. Use Render's dropdown beside **Save only** to choose **Save, rebuild, and deploy** after changing account settings. A matching `FK_PROXY_1` can supply an account's HTTP or HTTPS proxy, with `FK_PROXY` used as the default.

The alternative **FK_ACCOUNTS** setting accepts a JSON array.

```json
[
  {"label": "Account 1", "cookie": "COOKIE_FROM_FIRST_ACCOUNT"},
  {"label": "Account 2", "cookie": "COOKIE_FROM_SECOND_ACCOUNT"}
]
```

Escape any double quotes and backslashes as required by JSON. The legacy `FK_COOKIE` and optional `FK_PROXY` settings remain available for one account. A per-account optional `proxy` accepts an HTTP or HTTPS proxy URL. Nonempty `FK_ACCOUNTS` takes precedence, followed by numbered account rows, then `FK_COOKIE`.

The service shares each hourly pass across these accounts, makes at most two requests concurrently, limits each account to one active request and spaces all request starts by one second. An expired account is disabled for the pass and the candidate can use another configured account. All expired accounts or five upstream errors stop the pass. Sessions still need renewal after they expire. A fresh offer snapshot replaces the previous one after the pass finishes. Offer values expire after 75 minutes while the browsable watch models remain.

Configure repository Actions secrets `WATCH_SITE_URL` and `WATCH_REFRESH_SECRET`. In production, store the SHA-256 hex digest of the scheduler token in Render as `REFRESH_SECRET_SHA256`. This takes precedence over the legacy `REFRESH_SECRET` setting. The included workflow checks for due jobs every 15 minutes and supports a manual run. GitHub scheduled jobs can be delayed.

To keep the free Render service warm between hourly scans, configure an external HTTP monitor to send a GET every 10 minutes to `https://watch-edit-hourly.onrender.com/api/health`. It needs no authentication and does not start a watch check. Keep the GitHub workflow as the hourly scan trigger. Render counts warm runtime toward the workspace's free instance hours.

When persistent storage is configured, the service restores its last saved offer snapshot on startup and applies the same 75-minute offer expiry. The imported collection remains browsable even if offer data expires.

## Links and verification

Product IDs, exact listing IDs, names and photos were imported from the public reference collection on December 5, 2026. Imported candidates contain no current price or reward claims. Fresh signed-in checks calculate the displayed reward. Affiliate links must resolve to the exact Flipkart listing.

Offers can change between hourly checks and depend on account and delivery location. The checker uses `CHECK_PINCODE`, default `110001`. A qualifying check at that PIN is not a delivery guarantee for every buyer.

This project has its own source, runtime and session configuration. It contains no Telegram, FCM, Android feed, production database, or Oracle integration.

## Verification

Run `python -m unittest discover -s tests -v`. All upstream calls in tests use fixtures.
