#!/usr/bin/env python3

import json
import os
import sqlite3
import sys
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ElementTree
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path


DEFAULT_ASSETS = ("bitcoin", "ethereum", "solana", "raydium")
DEFAULT_REAL_ESTATE_FEED = (
    "https://news.google.com/rss/search?"
    + urllib.parse.urlencode(
        {
            "q": '("international property for sale" OR "overseas property listings" OR '
            '"global real estate investment") when:1d',
            "hl": "en-US",
            "gl": "US",
            "ceid": "US:en",
        }
    )
)


def float_setting(name, default):
    raw_value = os.getenv(name)
    if raw_value is None or not raw_value.strip():
        return float(default)
    return float(raw_value)


MARKET_CHANGE_THRESHOLD = float_setting("MARKET_CHANGE_THRESHOLD", "5")
LOOKBACK_HOURS = float_setting("OPPORTUNITY_LOOKBACK_HOURS", "24")


def http_json(url):
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "RaydiumOpportunityMonitor/1.0"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return json.loads(response.read().decode("utf-8"))


def http_text(url):
    request = urllib.request.Request(
        url,
        headers={"Accept": "application/rss+xml, application/xml, text/xml", "User-Agent": "RaydiumOpportunityMonitor/1.0"},
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read()


def init_database(path):
    connection = sqlite3.connect(path)
    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS seen (
            source TEXT NOT NULL,
            item_id TEXT NOT NULL,
            seen_at TEXT NOT NULL,
            PRIMARY KEY (source, item_id)
        )
        """
    )
    connection.commit()
    return connection


def was_seen(connection, source, item_id):
    row = connection.execute(
        "SELECT 1 FROM seen WHERE source = ? AND item_id = ?", (source, item_id)
    ).fetchone()
    return row is not None


def mark_seen(connection, source, item_id):
    connection.execute(
        "INSERT OR IGNORE INTO seen(source, item_id, seen_at) VALUES (?, ?, ?)",
        (source, item_id, datetime.now(timezone.utc).isoformat()),
    )
    connection.commit()


def real_estate_feed_urls():
    raw_feeds = os.getenv("REAL_ESTATE_RSS_FEEDS", "")
    feeds = tuple(feed.strip() for feed in raw_feeds.split(",") if feed.strip())
    return feeds or (DEFAULT_REAL_ESTATE_FEED,)


def market_alerts():
    assets = os.getenv("MARKET_ASSETS")
    ids = tuple(asset.strip() for asset in assets.split(",")) if assets else DEFAULT_ASSETS
    query = urllib.parse.urlencode(
        {
            "ids": ",".join(ids),
            "vs_currencies": "usd",
            "include_24hr_change": "true",
            "include_24hr_vol": "true",
            "include_last_updated_at": "true",
        }
    )
    data = http_json("https://api.coingecko.com/api/v3/simple/price?" + query)
    alerts = []

    for asset in ids:
        item = data.get(asset)
        if not item:
            continue
        change = item.get("usd_24h_change")
        if change is None or abs(change) < MARKET_CHANGE_THRESHOLD:
            continue
        alerts.append(
            {
                "category": "market",
                "id": f"{asset}:{datetime.now(timezone.utc).strftime('%Y%m%d%H')}",
                "title": f"{asset} moved {change:+.2f}% in 24 hours",
                "detail": {
                    "asset": asset,
                    "price_usd": item.get("usd"),
                    "change_24h_percent": round(change, 4),
                    "volume_24h_usd": item.get("usd_24h_vol"),
                },
            }
        )
    return alerts


def parse_feed(feed_url):
    root = ElementTree.fromstring(http_text(feed_url))
    cutoff = datetime.now(timezone.utc) - timedelta(hours=LOOKBACK_HOURS)

    for item in root.findall(".//item"):
        title = (item.findtext("title") or "").strip()
        link = (item.findtext("link") or "").strip()
        pub_date = (item.findtext("pubDate") or "").strip()
        if pub_date:
            try:
                published = parsedate_to_datetime(pub_date)
                if published.tzinfo is None:
                    published = published.replace(tzinfo=timezone.utc)
                if published.astimezone(timezone.utc) < cutoff:
                    continue
            except (TypeError, ValueError, OverflowError):
                pass
        if title:
            yield {
                "category": "real_estate",
                "id": link or title,
                "title": title,
                "detail": {"link": link, "published": pub_date},
            }


def real_estate_alerts():
    alerts = []
    for feed_url in real_estate_feed_urls():
        try:
            for item in parse_feed(feed_url):
                item["detail"]["feed"] = feed_url
                alerts.append(item)
        except Exception as error:
            alerts.append(
                {
                    "category": "monitor_error",
                    "id": f"feed-error:{feed_url}:{datetime.now(timezone.utc).date()}",
                    "title": f"Real-estate feed unavailable: {feed_url}",
                    "detail": {"feed": feed_url, "error": str(error)},
                }
            )
    return alerts


def post_webhook(url, alert):
    payload = {
        "text": f"[{alert['category']}] {alert['title']}",
        "embeds": [{"title": alert["title"], "description": json.dumps(alert["detail"], indent=2)}],
    }
    body = json.dumps(payload).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "User-Agent": "RaydiumOpportunityMonitor/1.0"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=20) as response:
        return 200 <= response.status < 300


def append_step_summary(result):
    summary_path = os.getenv("GITHUB_STEP_SUMMARY")
    if not summary_path:
        return

    lines = [
        "## Opportunity monitor",
        "",
        f"Checked: {result['checked_at']}",
        "",
        "Real-estate results are public news discovery items, not verified property listings or investment recommendations.",
        "",
    ]
    if not result["alerts"]:
        lines.append("No new alerts.")
    else:
        for alert in result["alerts"]:
            title = alert["title"].replace("\\", "\\\\")
            for character in "`*_{}[]()#+-.!|>":
                title = title.replace(character, f"\\{character}")
            lines.extend((f"- **{alert['category']}** — {title}",))

    with Path(summary_path).open("a", encoding="utf-8") as summary:
        summary.write("\n".join(lines) + "\n")


def main():
    state_path = Path(os.getenv("OPPORTUNITY_STATE_DB", "opportunity-monitor.sqlite3"))
    state_path.parent.mkdir(parents=True, exist_ok=True)
    alerts = []

    try:
        alerts.extend(market_alerts())
    except Exception as error:
        alerts.append(
            {
                "category": "monitor_error",
                "id": f"market-error:{datetime.now(timezone.utc).date()}",
                "title": "Market data unavailable",
                "detail": {"source": "CoinGecko", "error": str(error)},
            }
        )

    alerts.extend(real_estate_alerts())

    webhook = os.getenv("OPPORTUNITY_WEBHOOK_URL")
    new_alerts = []
    connection = init_database(state_path)
    try:
        for alert in alerts:
            source = alert["category"]
            if was_seen(connection, source, alert["id"]):
                continue
            mark_seen(connection, source, alert["id"])
            new_alerts.append(alert)
            if webhook:
                post_webhook(webhook, alert)
    finally:
        connection.close()

    result = {"checked_at": datetime.now(timezone.utc).isoformat(), "alerts": new_alerts}
    print(json.dumps(result, indent=2))
    append_step_summary(result)
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps({"error": str(error)}), file=sys.stderr)
        raise
