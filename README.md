# The Watch Edit

An independent watch catalog for a free Render trial. Its 285 watch models are always browsable with names, photos and exact product links. Current prices and rewards appear after a signed-in hourly check confirms the exact listing, delivery stock and at least 45% SuperCoins at the returned price.

## Run

Install `requirements.txt`, configure `.env.example` values in the process environment, then run `uvicorn app:app --host 127.0.0.1 --port 8088 --workers 1`.

## Hosting

Use the free web service in `render.yaml`. Keep one worker because the catalog and hourly lock live in that process. Page visits read the saved snapshot. The service accepts checks only through `POST /api/refresh` with `Authorization: Bearer <REFRESH_SECRET>`.

Add dedicated Flipkart sessions through Render's secret environment settings. Open the `watch-edit-hourly` service, choose **Environment**, click **Add variable**, and create one row per account.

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

Configure repository Actions secrets `WATCH_SITE_URL` and `WATCH_REFRESH_SECRET`. The included workflow calls the service hourly at minute 17 and supports a manual run. GitHub scheduled jobs can be delayed. Inactive public repositories can have their schedule disabled by GitHub after 60 days.

Free Render services sleep when idle. The hourly trigger wakes the service. The first visitor after sleep may wait for startup. The trial offer snapshot is held in memory and clears on service restart, so prices and rewards await the next successful hourly pass. The imported collection remains browsable. This keeps the trial free of a database dependency.

## Links and verification

Product IDs, exact listing IDs, names and photos were imported from the public reference collection on December 5, 2026. Imported candidates contain no current price or reward claims. Fresh signed-in checks calculate the displayed reward. Product links go directly to the exact Flipkart listing. An owned affiliate converter can be configured in a future change.

Offers can change between hourly checks and depend on account and delivery location. The checker uses `CHECK_PINCODE`, default `110001`. A qualifying check at that PIN is not a delivery guarantee for every buyer.

This project has its own source, runtime and session configuration. It contains no Telegram, FCM, Android feed, production database, or Oracle integration.

## Verification

Run `python -m unittest discover -s tests -v`. All upstream calls in tests use fixtures.
