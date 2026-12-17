#!/usr/bin/env python3
"""
find_leads.py - find local businesses with no real website, using the
official Google Places API (New). No scraping, no third-party services.

Usage:
  export GOOGLE_PLACES_API_KEY=your_key_here
  python3 find_leads.py --area "Columbus, OH" --categories categories.txt
  python3 find_leads.py --area "Columbus, OH" --category "landscaper" --category "barber shop"

Output: leads.csv (new leads only, best first). Every place ID it has seen is
stored in seen_places.txt so later runs only show you NEW businesses.

Cost: requesting websiteUri/phone/rating bills each request as
"Text Search Enterprise" ($35 per 1,000 requests, first 1,000 requests per
month free as of Dec 2026). One request returns up to 20 businesses, and each
category uses at most 3 requests (Google caps a query at 60 results).
So 30 categories in one city = ~90 requests = free.
"""

import argparse
import csv
import json
import os
import sys
import time
import urllib.error
import urllib.request

API_URL = "https://places.googleapis.com/v1/places:searchText"

FIELDS = ",".join([
    "places.id",
    "places.displayName",
    "places.formattedAddress",
    "places.nationalPhoneNumber",
    "places.websiteUri",
    "places.rating",
    "places.userRatingCount",
    "places.businessStatus",
    "places.primaryTypeDisplayName",
    "places.googleMapsUri",
    "nextPageToken",
])

# A "website" on one of these domains is really just a social page or a
# directory listing, which means the business still needs a real site.
SOCIAL_OR_DIRECTORY = (
    "facebook.com", "fb.com", "instagram.com", "yelp.com", "linktr.ee",
    "nextdoor.com", "tiktok.com", "x.com", "twitter.com", "business.site",
    "google.com", "sites.google.com", "angi.com", "homeadvisor.com",
    "thumbtack.com", "squareup.com", "square.site", "booksy.com",
    "vagaro.com", "styleseat.com", "linkedin.com",
)


def search(api_key, query, page_token=None):
    body = {"textQuery": query, "pageSize": 20}
    if page_token:
        body["pageToken"] = page_token
    req = urllib.request.Request(
        API_URL,
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Goog-Api-Key": api_key,
            "X-Goog-FieldMask": FIELDS,
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        sys.exit(f"Places API error {e.code}: {e.read().decode(errors='replace')}")


def website_status(url):
    if not url:
        return "none"
    low = url.lower()
    if any(d in low for d in SOCIAL_OR_DIRECTORY):
        return "social_only"
    return "has_site"


def score(place, web):
    """Higher = better lead. Established, well-reviewed, no real site."""
    reviews = place.get("userRatingCount", 0) or 0
    rating = place.get("rating", 0) or 0
    s = 0
    s += 40 if web == "none" else 30            # social-only still needs a site
    s += min(reviews, 100) * 0.3                # proof they're real and busy (max 30)
    s += 15 if rating >= 4.3 else (8 if rating >= 4.0 else 0)
    s += 15 if place.get("nationalPhoneNumber") else 0  # reachable
    return round(s)


def load_lines(path):
    if not path or not os.path.exists(path):
        return []
    with open(path) as f:
        return [l.strip() for l in f if l.strip() and not l.startswith("#")]


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--area", required=True, help='e.g. "Columbus, OH" or "Dublin, OH 43017"')
    ap.add_argument("--category", action="append", default=[], help="repeatable")
    ap.add_argument("--categories", help="file with one category per line")
    ap.add_argument("--min-reviews", type=int, default=5,
                    help="skip businesses with fewer reviews (default 5)")
    ap.add_argument("--out", default="leads.csv")
    ap.add_argument("--seen", default="seen_places.txt")
    ap.add_argument("--include-seen", action="store_true",
                    help="also output businesses found in earlier runs")
    args = ap.parse_args()

    api_key = os.environ.get("GOOGLE_PLACES_API_KEY")
    if not api_key:
        sys.exit("Set GOOGLE_PLACES_API_KEY first.")

    cats = args.category + load_lines(args.categories)
    if not cats:
        sys.exit("Give at least one --category or a --categories file.")

    seen = set(load_lines(args.seen))
    leads, requests_made, scanned = {}, 0, 0

    for cat in cats:
        query = f"{cat} in {args.area}"
        token = None
        for _ in range(3):  # Google returns at most 60 results per query
            data = search(api_key, query, token)
            requests_made += 1
            for p in data.get("places", []):
                scanned += 1
                pid = p["id"]
                if pid in leads or (pid in seen and not args.include_seen):
                    continue
                if p.get("businessStatus", "OPERATIONAL") != "OPERATIONAL":
                    continue
                web = website_status(p.get("websiteUri"))
                if web == "has_site":
                    continue
                if (p.get("userRatingCount") or 0) < args.min_reviews:
                    continue
                leads[pid] = {
                    "score": score(p, web),
                    "name": p.get("displayName", {}).get("text", ""),
                    "category": p.get("primaryTypeDisplayName", {}).get("text", cat),
                    "searched_as": cat,
                    "website_status": web,
                    "current_link": p.get("websiteUri", ""),
                    "phone": p.get("nationalPhoneNumber", ""),
                    "rating": p.get("rating", ""),
                    "reviews": p.get("userRatingCount", 0),
                    "address": p.get("formattedAddress", ""),
                    "maps_link": p.get("googleMapsUri", ""),
                    "place_id": pid,
                    # columns for you to fill in while reviewing:
                    "approve (y/n)": "",
                    "notes": "",
                    "status": "new",
                }
            token = data.get("nextPageToken")
            if not token:
                break
            time.sleep(2)  # page tokens need a moment to become valid

    rows = sorted(leads.values(), key=lambda r: r["score"], reverse=True)
    if rows:
        with open(args.out, "w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
            w.writeheader()
            w.writerows(rows)
        with open(args.seen, "a") as f:
            for r in rows:
                if r["place_id"] not in seen:
                    f.write(r["place_id"] + "\n")

    print(f"Scanned {scanned} businesses across {len(cats)} categories "
          f"using {requests_made} API requests.")
    print(f"Found {len(rows)} new leads with no real website -> {args.out}")


if __name__ == "__main__":
    main()
