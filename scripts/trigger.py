"""Poll Watch Edit for due jobs from GitHub Actions."""

import json
import os
import time
import urllib.error
import urllib.request

base = os.environ["WATCH_SITE_URL"].rstrip("/")
secret = os.environ["WATCH_REFRESH_SECRET"]
if not base.startswith("https://") or not secret:
    raise SystemExit("Configure WATCH_SITE_URL and WATCH_REFRESH_SECRET first")


def request(path, method="GET"):
    req = urllib.request.Request(base + path, method=method, headers={"Authorization": "Bearer " + secret})
    with urllib.request.urlopen(req, timeout=90) as response:
        return json.load(response)


# Free Render services can need time to wake. Retry transport/gateway failures only.
for attempt in range(4):
    try:
        health = request("/api/health")
        # Keep the trigger compatible with older revisions during a deployment.
        try:
            affiliate = request("/api/affiliate-refresh", "POST")
            print("Affiliate conversion:", affiliate["status"])
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
        if not health.get("configured"):
            print("Hourly checker is waiting for its dedicated Flipkart account settings.")
            raise SystemExit(0)
        schedule = request("/api/refresh")
        if "intervalMinutes" in schedule:
            print("Configured watch check interval (minutes):", schedule["intervalMinutes"])
        result = request("/api/refresh", "POST")
        break
    except urllib.error.HTTPError as exc:
        if exc.code not in (502, 503, 504) or attempt == 3:
            raise SystemExit(f"Refresh could not start (HTTP {exc.code})") from None
        time.sleep(15)
    except (urllib.error.URLError, TimeoutError):
        if attempt == 3:
            raise SystemExit("Could not reach the watch site") from None
        time.sleep(15)

print("Hourly refresh:", result["status"])
if result["status"] in ("paused", "waiting_for_schedule", "already_checked_this_hour"):
    raise SystemExit(0)
deadline = time.monotonic() + 840
while time.monotonic() < deadline:
    time.sleep(20)
    status = request("/api/refresh")
    if not status["running"]:
        report = status["lastRun"]
        print(json.dumps(report))
        if report.get("status") != "complete":
            raise SystemExit("Hourly pass needs attention. See the dedicated service logs.")
        break
else:
    raise SystemExit("Hourly pass exceeded its budget")
