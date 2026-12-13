"""Render profile cards from GitHub's public repository data and contribution calendar."""

import json
import os
import sys
from collections import Counter
from datetime import date, timedelta
from html import escape
from pathlib import Path
from time import sleep
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen


CALENDAR_QUERY = """
query($login: String!) {
  user(login: $login) {
    contributionsCollection {
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""

CARD_STYLE = """
  svg { color: #202752; font-family: system-ui, -apple-system, sans-serif; }
  .panel { fill: #f6f7ff; stroke: #ccd0e9; }
  .rule { stroke: #cdd1e7; }
  .muted { fill: #4d5680; }
  .accent { fill: #5955bd; }
  .track { fill: #e4e6f4; }
  text { fill: currentColor; }
  @media (prefers-color-scheme: dark) {
    svg { color: #eef0ff; }
    .panel { fill: #171b32; stroke: #424973; }
    .rule { stroke: #414a72; }
    .muted { fill: #bdc4e5; }
    .accent { fill: #aaa3ff; }
    .track { fill: #303751; }
  }
"""


def github(path, payload=None):
    body = json.dumps(payload).encode() if payload is not None else None
    request = Request(
        f"https://api.github.com/{path}",
        data=body,
        headers={
            "Authorization": f"Bearer {os.environ['GH_TOKEN']}",
            "User-Agent": "iamhailam-profile",
            "Accept": "application/vnd.github+json",
            "Content-Type": "application/json",
            "X-GitHub-Api-Version": "2022-11-28",
        },
    )
    for attempt in range(3):
        try:
            with urlopen(request, timeout=20) as response:
                return json.load(response)
        except HTTPError as error:
            if error.code not in (429, 500, 502, 503, 504) or attempt == 2:
                raise
        except (URLError, TimeoutError):
            if attempt == 2:
                raise
        sleep(2 ** (attempt + 1))


def calendar_for(login):
    response = github("graphql", {"query": CALENDAR_QUERY, "variables": {"login": login}})
    if response.get("errors") or not response.get("data", {}).get("user"):
        raise RuntimeError("GitHub did not return the contribution calendar")
    calendar = response["data"]["user"]["contributionsCollection"]["contributionCalendar"]
    weeks = [
        [(date.fromisoformat(day["date"]), day["contributionCount"]) for day in week["contributionDays"]]
        for week in calendar["weeks"]
    ]
    days = [day for week in weeks for day in week]
    if (
        not days
        or any(count < 0 for _, count in days)
        or sum(count for _, count in days) != calendar["totalContributions"]
        or any(b - a != timedelta(days=1) for (a, _), (b, _) in zip(days, days[1:]))
    ):
        raise RuntimeError("GitHub returned an incomplete contribution calendar")
    return weeks


def public_repos(login):
    repositories = []
    page = 1
    while True:
        batch = github(f"users/{login}/repos?per_page=100&sort=full_name&page={page}")
        repositories.extend(repo for repo in batch if not repo["private"])
        if len(batch) < 100:
            return repositories
        page += 1


def public_search(endpoint, qualifiers):
    query = urlencode({"q": f"{qualifiers} is:public", "per_page": 1})
    result = github(f"search/{endpoint}?{query}")
    if result["incomplete_results"]:
        raise RuntimeError(f"GitHub returned an incomplete {endpoint} search")
    return result["total_count"]


def label(x, y, content, size=23, *, css="", weight=400, anchor="start"):
    return (
        f'<text x="{x}" y="{y}" font-size="{size}" font-weight="{weight}" '
        f'class="{css}" text-anchor="{anchor}">{escape(str(content))}</text>'
    )


def card(path, width, height, title, body):
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="title">\n'
        f'<title id="title">{escape(title)}</title>\n'
        f'<style>{CARD_STYLE}</style>\n'
        f'<rect class="panel" x="1" y="1" width="{width - 2}" height="{height - 2}" rx="16"/>\n'
        + "\n".join(body)
        + "\n</svg>\n"
    )
    path.write_text(svg, encoding="utf-8")


def activity_card(path, weeks):
    start, end = weeks[0][0][0], weeks[-1][-1][0]
    values = [sum(count for _, count in week) for week in weeks]
    maximum = max(1, *values)
    step = 650 / len(weeks)
    body = [
        label(34, 49, "Weekly contributions", 32, weight=700),
        label(34, 82, f"{start:%b %d, %Y} – {end:%b %d, %Y}", 23, css="muted"),
        '<path class="rule" d="M34 182h652"/>',
    ]
    for index, value in enumerate(values):
        if value:
            x = 34 + index * step
            height = max(2, 79 * value / maximum)
            body.append(
                f'<rect class="accent" x="{x:.1f}" y="{181 - height:.1f}" '
                f'width="{step - 3:.1f}" height="{height:.1f}" rx="2">'
                f'<title>Week of {weeks[index][0][0]}: {value:,}</title></rect>'
            )
    for index in range(4):
        week = round(index * (len(weeks) - 1) / 3)
        x = (34, 251, 468, 685)[index]
        anchor = ("start", "middle", "middle", "end")[index]
        body.append(label(x, 220, weeks[week][0][0].strftime("%b"), 24, css="muted", anchor=anchor))
    card(path, 720, 244, f"Weekly contributions from {start} to {end}", body)


def streaks(days):
    run = longest = 0
    for _, count in days:
        run = run + 1 if count else 0
        longest = max(longest, run)
    if days[-1][1] == 0:
        # The final day can still receive contributions.
        for _, count in reversed(days[:-1]):
            if not count:
                break
            run += 1
    return run, longest


def statistics_card(path, public, days):
    current, longest = streaks(days)
    total = sum(count for _, count in days)
    body = [
        label(30, 49, "Public GitHub activity", 32, weight=700),
        label(30, 82, "Commits indexed on default branches", 21, css="muted"),
        '<path class="rule" d="M30 235h500"/>',
        label(30, 275, "Contribution calendar", 30, weight=700),
        label(30, 306, "Last year · Streaks in days", 21, css="muted"),
    ]
    for index, (name, value) in enumerate(public):
        column = 32 + (index % 3) * 174
        row = 127 + (index // 3) * 67
        body += [label(column, row, f"{value:,}", 30, weight=700), label(column, row + 25, name, 20, css="muted")]
    for index, (name, value) in enumerate(
        (("Contributions", total), ("Current streak", current), ("Longest streak", longest))
    ):
        column = 32 + index * 174
        body += [label(column, 352, f"{value:,}", 30, weight=700), label(column, 377, name, 20, css="muted")]
    card(path, 560, 402, "Public GitHub statistics and last-year contribution streaks", body)


def trophies_card(path, stars, merged, active):
    milestones = [("Stars earned", stars), ("Merged PRs", merged), ("Active days", active)]
    body = [
        label(30, 49, "GitHub milestones", 32, weight=700),
        label(30, 80, "Public GitHub activity · Active days in the last year", 19, css="muted"),
    ]
    for index, (name, value) in enumerate(milestones):
        center = 102 + index * 178
        body += [
            f'<rect class="track" x="{center - 73}" y="104" width="146" height="80" rx="10"/>',
            label(center, 142, f"{value:,}", 31, css="accent", weight=750, anchor="middle"),
            label(center, 168, name, 18, anchor="middle"),
        ]
    card(path, 560, 208, "GitHub milestone counters", body)


def languages_card(path, languages):
    total = languages.total()
    body = [
        label(30, 46, "Most used languages", 32, weight=700),
        label(30, 76, "Code bytes in owned public, non-fork repositories", 20, css="muted"),
    ]
    ranked = languages.most_common(5)
    for index, (language, size) in enumerate(ranked):
        y = 114 + index * 44
        share = size / total
        body += [
            label(32, y, language, 21, weight=550),
            label(528, y, f"{share:.1%}", 21, css="muted", anchor="end"),
            f'<rect class="track" x="32" y="{y + 9}" width="496" height="6" rx="3"/>',
            f'<rect class="accent" x="32" y="{y + 9}" width="{496 * share:.1f}" height="6" rx="3"/>',
        ]
    if not ranked:
        body.append(label(32, 114, "No language data yet", 21, css="muted"))
    card(path, 560, 115 + 44 * max(1, len(ranked)), "Language distribution by bytes", body)


def main(login, output):
    weeks = calendar_for(login)
    days = [day for week in weeks for day in week]
    repos = public_repos(login)
    stars = sum(repo["stargazers_count"] for repo in repos)
    author = f"author:{login}"
    stats = [
        ("Public repos", len(repos)),
        ("Stars", stars),
        ("Commits", public_search("commits", author)),
        ("Pull requests", public_search("issues", f"{author} is:pr")),
        ("Issues", public_search("issues", f"{author} is:issue")),
    ]
    merged = public_search("issues", f"{author} is:pr is:merged")
    languages = Counter()
    for repo in repos:
        if not repo["fork"]:
            languages.update(github(f"repos/{repo['full_name']}/languages"))
    output.mkdir(parents=True, exist_ok=True)
    activity_card(output / "activity.svg", weeks)
    trophies_card(output / "trophies.svg", stars, merged, sum(count > 0 for _, count in days))
    statistics_card(output / "statistics.svg", stats, days)
    languages_card(output / "languages.svg", languages)


if __name__ == "__main__":
    main(sys.argv[1], Path(sys.argv[2]))
