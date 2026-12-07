"""
fetch_contributions.py

Fetches the contribution calendar through GitHub's GraphQL API -- the same
source the profile UI uses. Unlike the anonymous HTML fragment, this
includes restricted (private) contributions and GitHub's own quartile
tiers, so the generated card matches the graph the owner actually sees.

Requires a token with `read:user` scope, supplied via CONTRIB_TOKEN or
GH_TOKEN. Locally it falls back to an authenticated `gh` CLI.

Writes data/contributions.json with raw days plus derived stats
(current streak, longest streak, best day, monthly totals).

Usage:
    python scripts/fetch_contributions.py [username]
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timezone

import requests

USERNAME = "shendev27"
OUT_PATH = "data/contributions.json"
API_URL = "https://api.github.com/graphql"

# GraphQL returns quartile tiers; the renderer wants 0-4.
LEVELS = {
    "NONE": 0,
    "FIRST_QUARTILE": 1,
    "SECOND_QUARTILE": 2,
    "THIRD_QUARTILE": 3,
    "FOURTH_QUARTILE": 4,
}

QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      restrictedContributionsCount
      contributionCalendar {
        totalContributions
        weeks {
          contributionDays {
            date
            contributionCount
            contributionLevel
          }
        }
      }
    }
  }
}
"""


def get_token():
    # Deliberately ignore GITHUB_TOKEN: an App/installation token only sees
    # public contributions and returns the anonymous quartile thresholds.
    for var in ("CONTRIB_TOKEN", "GH_TOKEN"):
        token = os.environ.get(var)
        if token:
            return token
    try:
        out = subprocess.run(
            ["gh", "auth", "token"], capture_output=True, text=True, check=True
        )
        if out.stdout.strip():
            return out.stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        pass
    sys.exit(
        "error: no GitHub token found. Set CONTRIB_TOKEN (a PAT with "
        "`read:user`) or run `gh auth login`."
    )


def fetch_calendar(username, token):
    resp = requests.post(
        API_URL,
        json={"query": QUERY, "variables": {"login": username}},
        headers={
            "Authorization": f"bearer {token}",
            "User-Agent": "profile-readme-bot",
        },
        timeout=30,
    )
    if resp.status_code != 200:
        sys.exit(f"error: GraphQL HTTP {resp.status_code}: {resp.text[:300]}")

    payload = resp.json()
    if payload.get("errors"):
        messages = "; ".join(e.get("message", "") for e in payload["errors"])
        sys.exit(f"error: GraphQL: {messages}")

    user = (payload.get("data") or {}).get("user")
    if not user:
        sys.exit(f"error: no GitHub user named {username!r}")

    collection = user["contributionsCollection"]
    calendar = collection["contributionCalendar"]

    days = []
    for week in calendar["weeks"]:
        for day in week["contributionDays"]:
            days.append(
                {
                    "date": day["date"],
                    "level": LEVELS[day["contributionLevel"]],
                    "count": day["contributionCount"],
                }
            )
    days.sort(key=lambda x: x["date"])
    return days, calendar["totalContributions"], collection["restrictedContributionsCount"]


def derive_stats(days, total, restricted):
    # current streak: consecutive days with count > 0, walking back from
    # the most recent day that has data.
    current_streak = 0
    longest_streak = 0
    running = 0
    best_day = {"date": None, "count": -1}

    for d in days:
        c = d["count"] or 0
        if c > 0:
            running += 1
            longest_streak = max(longest_streak, running)
        else:
            running = 0
        if c > best_day["count"]:
            best_day = {"date": d["date"], "count": c}

    for d in reversed(days):
        c = d["count"] or 0
        if c > 0:
            current_streak += 1
        else:
            break

    monthly = {}
    for d in days:
        month = d["date"][:7]  # YYYY-MM
        monthly[month] = monthly.get(month, 0) + (d["count"] or 0)

    return {
        "total": total,
        "restricted": restricted,
        "current_streak": current_streak,
        "longest_streak": longest_streak,
        "best_day": best_day,
        "monthly": monthly,
        "generated_at": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
    }


def main():
    username = sys.argv[1] if len(sys.argv) > 1 else USERNAME
    token = get_token()
    days, total, restricted = fetch_calendar(username, token)

    if not days:
        print("Warning: GraphQL returned an empty calendar.", file=sys.stderr)

    stats = derive_stats(days, total, restricted)

    os.makedirs(os.path.dirname(OUT_PATH), exist_ok=True)
    with open(OUT_PATH, "w") as f:
        json.dump({"username": username, "days": days, "stats": stats}, f, indent=2)

    print(
        f"Wrote {OUT_PATH}: {len(days)} days, {total} total contributions "
        f"({restricted} restricted)"
    )


if __name__ == "__main__":
    main()
