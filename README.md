# The Watch Edit

An independent watch catalog for a free Render trial. It contains 285 candidate watch listings and a dedicated hourly Flipkart checker. Candidates appear only after a signed-in check confirms their exact listing, delivery stock and at least 45% SuperCoins at the returned price.

## Run

Install `requirements.txt`, configure `.env.example` values in the process environment, then run `uvicorn app:app --host 127.0.0.1 --port 8088 --workers 1`.

## Hosting

Use the free web service in `render.yaml`. Keep one worker because the catalog and hourly lock live in that process. Page visits read the saved snapshot. The service accepts checks only through `POST /api/refresh` with `Authorization: Bearer <REFRESH_SECRET>`.

Set `FK_COOKIE` to a dedicated signed-in Flipkart session, with optional `FK_PROXY` when the hosting network needs it. Supply these through Render's secret environment settings. The service accepts one scan per hour, makes at most two requests concurrently and spaces request starts by one second. A failed login or five upstream errors stops the pass. A new snapshot replaces the old collection after the pass finishes. Each offer expires after 75 minutes.

Configure repository Actions secrets `WATCH_SITE_URL` and `WATCH_REFRESH_SECRET`. The included workflow calls the service hourly at minute 17 and supports a manual run. GitHub scheduled jobs can be delayed. Inactive public repositories can have their schedule disabled by GitHub after 60 days.

Free Render services sleep when idle. The hourly trigger wakes the service. The first visitor after sleep may wait for startup. The trial snapshot is held in memory and clears on service restart, so the collection can be empty until the next successful hourly pass. This keeps the trial free of a database dependency.

## Links and verification

Product IDs, exact listing IDs, names and photos were imported from the public reference collection on December 5, 2026. Imported candidates contain no current price or reward claims. Fresh signed-in checks calculate the displayed reward. Product links go directly to the exact Flipkart listing. An owned affiliate converter can be configured in a future change.

Offers can change between hourly checks and depend on account and delivery location. The checker uses `CHECK_PINCODE`, default `110001`. A qualifying check at that PIN is not a delivery guarantee for every buyer.

This project has its own source, runtime and session configuration. It contains no Telegram, FCM, Android feed, production database, or Oracle integration.

## Verification

Run `python -m unittest discover -s tests -v`. All upstream calls in tests use fixtures.
