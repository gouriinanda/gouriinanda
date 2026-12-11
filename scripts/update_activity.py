#!/usr/bin/env python3
"""Generate assets/readme-activity.svg with live GitHub activity metrics."""

from __future__ import annotations

import html
import json
import os
import re
import urllib.request
from datetime import datetime
from pathlib import Path

USERNAME = os.environ.get("GITHUB_USERNAME", "gouriinanda")
OUTPUT_PATH = Path(__file__).resolve().parent.parent / "assets" / "readme-activity.svg"

EXCLUDED_LANGUAGES = {"typescript"}
BAR_PALETTE = ["#1f4fff", "#5276ff", "#e8e8e8", "#8a8a8a", "#444444", "#262626"]


def _http_request(url: str, data: dict | None = None, headers: dict[str, str] | None = None) -> str:
    req_headers = {"User-Agent": "gouriinanda-profile-updater"}
    if headers:
        req_headers.update(headers)
    body = json.dumps(data).encode("utf-8") if data is not None else None
    req = urllib.request.Request(url, data=body, headers=req_headers)
    with urllib.request.urlopen(req, timeout=20) as resp:
        return resp.read().decode("utf-8")


def fetch_via_graphql(username: str, token: str) -> dict:
    query = """
    query($login: String!) {
      user(login: $login) {
        contributionsCollection {
          contributionCalendar {
            totalContributions
            weeks {
              contributionDays {
                contributionCount
                date
              }
            }
          }
        }
        repositories(first: 100, ownerAffiliations: OWNER, isFork: false, privacy: PUBLIC) {
          totalCount
          nodes {
            stargazerCount
            languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
              edges {
                size
                node {
                  name
                }
              }
            }
          }
        }
        allPublicRepos: repositories(ownerAffiliations: OWNER, privacy: PUBLIC) {
          totalCount
        }
      }
    }
    """
    raw = _http_request(
        "https://api.github.com/graphql",
        data={"query": query, "variables": {"login": username}},
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
        },
    )
    payload = json.loads(raw)
    if "errors" in payload:
        raise RuntimeError(f"GraphQL error: {payload['errors']}")

    user = payload["data"]["user"]
    calendar = user["contributionsCollection"]["contributionCalendar"]
    day_counts: dict[str, int] = {}
    for week in calendar["weeks"]:
        for day in week["contributionDays"]:
            day_counts[day["date"]] = int(day["contributionCount"])

    repos_data = user["repositories"]
    stars = sum(int(node["stargazerCount"]) for node in repos_data["nodes"])
    lang_bytes: dict[str, int] = {}
    for node in repos_data["nodes"]:
        for edge in node["languages"]["edges"]:
            name = edge["node"]["name"]
            if name.lower() in EXCLUDED_LANGUAGES:
                continue
            lang_bytes[name] = lang_bytes.get(name, 0) + int(edge["size"])

    return {
        "total_contributions": int(calendar["totalContributions"]),
        "public_repos": int(user["allPublicRepos"]["totalCount"]),
        "stars": stars,
        "day_counts": day_counts,
        "lang_bytes": lang_bytes,
    }


def fetch_via_public(username: str) -> dict:
    user = json.loads(_http_request(f"https://api.github.com/users/{username}"))
    repos = json.loads(
        _http_request(f"https://api.github.com/users/{username}/repos?per_page=100&type=owner")
    )

    stars = 0
    lang_bytes: dict[str, int] = {}
    for repo in repos:
        if repo.get("fork"):
            continue
        stars += int(repo.get("stargazers_count", 0))
        langs_url = repo.get("languages_url")
        if langs_url:
            langs = json.loads(_http_request(langs_url))
            for name, size in langs.items():
                if name.lower() in EXCLUDED_LANGUAGES:
                    continue
                lang_bytes[name] = lang_bytes.get(name, 0) + int(size)

    contrib_html = _http_request(f"https://github.com/users/{username}/contributions")
    cells = re.findall(
        r'<td[^>]*data-date="(\d{4}-\d{2}-\d{2})"[^>]*id="([^"]+)"[^>]*data-level="(\d+)"',
        contrib_html,
    )
    if not cells:
        raw_cells = re.findall(
            r'<td[^>]*id="([^"]+)"[^>]*data-date="(\d{4}-\d{2}-\d{2})"[^>]*data-level="(\d+)"',
            contrib_html,
        )
        cells = [(d, i, l) for i, d, l in raw_cells]

    tooltips = dict(re.findall(r'for="([^"]+)"[^>]*>([^<]+)<', contrib_html))
    day_counts: dict[str, int] = {}
    for date_str, cell_id, level in cells:
        tip = tooltips.get(cell_id, "")
        match = re.match(r"(\d+)\s+contribution", tip)
        day_counts[date_str] = int(match.group(1)) if match else (1 if int(level) > 0 else 0)

    total_match = re.search(r"([\d,]+)\s+contributions\s+in\s+the\s+last\s+year", contrib_html)
    total_contributions = (
        int(total_match.group(1).replace(",", "")) if total_match else sum(day_counts.values())
    )

    return {
        "total_contributions": total_contributions,
        "public_repos": int(user.get("public_repos", len(repos))),
        "stars": stars,
        "day_counts": day_counts,
        "lang_bytes": lang_bytes,
    }


def compute_streaks(day_counts: dict[str, int]) -> dict:
    if not day_counts:
        return {
            "current": 0,
            "current_range": "",
            "longest": 0,
            "longest_range": "",
            "active_days": 0,
        }

    dates = sorted(day_counts.keys())
    longest = 0
    longest_start = longest_end = None
    run = 0
    run_start = None

    for d in dates:
        if day_counts[d] > 0:
            if run == 0:
                run_start = d
            run += 1
            if run > longest:
                longest = run
                longest_start = run_start
                longest_end = d
        else:
            run = 0

    # Current streak allows today to still be 0 if yesterday had contributions.
    idx = len(dates) - 1
    if day_counts[dates[idx]] == 0 and idx > 0 and day_counts[dates[idx - 1]] > 0:
        idx -= 1

    current = 0
    current_start = current_end = None
    while idx >= 0 and day_counts[dates[idx]] > 0:
        if current_end is None:
            current_end = dates[idx]
        current_start = dates[idx]
        current += 1
        idx -= 1

    return {
        "current": current,
        "current_range": format_date_range(current_start, current_end),
        "longest": longest,
        "longest_range": format_date_range(longest_start, longest_end),
        "active_days": sum(1 for v in day_counts.values() if v > 0),
    }


def format_date_range(start: str | None, end: str | None) -> str:
    if not start or not end:
        return ""
    s = datetime.strptime(start, "%Y-%m-%d")
    e = datetime.strptime(end, "%Y-%m-%d")
    if s == e:
        return s.strftime("%b %d, %Y").replace(" 0", " ")
    if s.year == e.year:
        s_str = s.strftime("%b %d").replace(" 0", " ")
        e_str = e.strftime("%b %d, %Y").replace(" 0", " ")
        return f"{s_str} – {e_str}"
    return f"{s.strftime('%b %d, %Y').replace(' 0', ' ')} – {e.strftime('%b %d, %Y').replace(' 0', ' ')}"


def day_label(n: int) -> str:
    return f"{n} day" if n == 1 else f"{n} days"


def render_svg(stats: dict) -> str:
    streaks = compute_streaks(stats["day_counts"])
    total_contrib = stats["total_contributions"]
    repos = stats["public_repos"]
    stars = stats["stars"]
    active_days = streaks["active_days"]

    lang_bytes: dict[str, int] = stats["lang_bytes"]
    total_bytes = sum(lang_bytes.values())
    sorted_langs = sorted(lang_bytes.items(), key=lambda x: -x[1])[:5]

    dot = '<tspan fill="#1f4fff">·</tspan>'

    stats_line = (
        f'<tspan fill="#ffffff" font-weight="600">{total_contrib}</tspan> '
        f'<tspan fill="#8a8a8a" font-size="14">Contributions</tspan> {dot} '
        f'<tspan fill="#ffffff" font-weight="600">{repos}</tspan> '
        f'<tspan fill="#8a8a8a" font-size="14">Repositories</tspan> {dot} '
        f'<tspan fill="#ffffff" font-weight="600">{stars}</tspan> '
        f'<tspan fill="#8a8a8a" font-size="14">Stars</tspan> {dot} '
        f'<tspan fill="#ffffff" font-weight="600">{active_days}</tspan> '
        f'<tspan fill="#8a8a8a" font-size="14">Active Days</tspan>'
    )

    longest_detail = (
        f' <tspan fill="#8a8a8a" font-size="14">({html.escape(streaks["longest_range"])})</tspan>'
        if streaks["longest_range"]
        else ""
    )
    streak_line = (
        f'<tspan fill="#8a8a8a" font-size="14">Current</tspan> '
        f'<tspan fill="#ffffff" font-weight="600">{day_label(streaks["current"])}</tspan> {dot} '
        f'<tspan fill="#8a8a8a" font-size="14">Longest</tspan> '
        f'<tspan fill="#ffffff" font-weight="600">{day_label(streaks["longest"])}</tspan>'
        f"{longest_detail} {dot} "
        f'<tspan fill="#ffffff" font-weight="600">{total_contrib}</tspan> '
        f'<tspan fill="#8a8a8a" font-size="14">Last Year</tspan>'
    )

    if total_bytes > 0 and sorted_langs:
        lang_parts = []
        bar_rects = []
        cursor_x = 260.0
        bar_width = 880.0
        used_width = 0.0
        for idx, (name, size) in enumerate(sorted_langs):
            pct = (size / total_bytes) * 100.0
            lang_parts.append(
                f'{html.escape(name)} <tspan fill="#8a8a8a" font-size="13">{pct:.1f}%</tspan>'
            )
            seg_w = round((size / total_bytes) * bar_width, 2)
            if seg_w > 0:
                color = BAR_PALETTE[idx % len(BAR_PALETTE)]
                bar_rects.append(
                    f'      <rect x="{cursor_x:.2f}" y="238" width="{seg_w:.2f}" height="4" fill="{color}"/>'
                )
                cursor_x += seg_w
                used_width += seg_w
        remaining = round(bar_width - used_width, 2)
        if remaining > 0.5:
            bar_rects.append(
                f'      <rect x="{cursor_x:.2f}" y="238" width="{remaining:.2f}" height="4" fill="{BAR_PALETTE[-1]}"/>'
            )
        lang_line = f" {dot} ".join(lang_parts)
        bar_markup = "\n".join(bar_rects)
    else:
        lang_line = '<tspan fill="#8a8a8a">No language data yet</tspan>'
        bar_markup = '      <rect x="260" y="238" width="880" height="4" fill="#1a1a1a"/>'

    desc = (
        f"GitHub activity summary for @{USERNAME}: "
        f"{total_contrib} contributions, {repos} repositories, {stars} stars, "
        f"longest streak {day_label(streaks['longest'])}."
    )

    return f"""<?xml version="1.0" encoding="UTF-8"?>
<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1200 340" width="1200" role="img" aria-labelledby="title desc">
  <title id="title">Gouri's GitHub activity</title>
  <desc id="desc">{html.escape(desc)}</desc>
  <defs>
    <clipPath id="lang-bar">
      <rect x="260" y="238" width="880" height="4" rx="2"/>
    </clipPath>
  </defs>
  <rect width="1200" height="340" fill="#000"/>
  <g fill="none" stroke="#1a1a1a" stroke-width="1">
    <path d="M40 40H1160"/>
    <path d="M40 300H1160"/>
    <rect x="40" y="40" width="9" height="9" stroke="#555" stroke-width=".8"/>
    <rect x="1151" y="291" width="9" height="9" stroke="#555" stroke-width=".8"/>
  </g>
  <g font-family="ui-monospace, SFMono-Regular, Menlo, Consolas, monospace">
    <text x="60" y="75" font-size="11" letter-spacing="2.4" fill="#666">ACTIVITY / 02</text>
    <text x="1140" y="75" text-anchor="end" font-size="11" letter-spacing="2" fill="#666">GITHUB · @{html.escape(USERNAME.upper())}</text>

    <text x="60" y="125" font-size="13" letter-spacing="1.6" fill="#666">STATS</text>
    <text x="260" y="125" font-size="17" fill="#e8e8e8">{stats_line}</text>

    <text x="60" y="173" font-size="13" letter-spacing="1.6" fill="#666">STREAK</text>
    <text x="260" y="173" font-size="17" fill="#e8e8e8">{streak_line}</text>

    <text x="60" y="221" font-size="13" letter-spacing="1.6" fill="#666">TOP LANGS</text>
    <text x="260" y="221" font-size="16" fill="#e8e8e8">{lang_line}</text>

    <g clip-path="url(#lang-bar)">
{bar_markup}
    </g>

    <text x="60" y="277" font-size="10" letter-spacing="1.7" fill="#555">ROLLING 365-DAY WINDOW</text>
    <text x="1140" y="277" text-anchor="end" font-size="10" letter-spacing="1.7" fill="#555">GOURI / CSE (AI)</text>
  </g>
</svg>
"""


def main() -> None:
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        stats = fetch_via_graphql(USERNAME, token)
    else:
        stats = fetch_via_public(USERNAME)

    OUTPUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_PATH.write_text(render_svg(stats), encoding="utf-8")
    print(f"Wrote {OUTPUT_PATH}")


if __name__ == "__main__":
    main()
