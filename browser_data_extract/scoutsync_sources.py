"""ScoutSync NBA data collection and regular-season appearance audit.

Run from the project folder with Python 3.10 or later.
    python scoutsync_sources.py
    python scoutsync_sources.py --help

Local mode reads the four original files from Downloads. Online mode uses
Chrome to resolve links on a downloads page and urllib to stream the CSV
bytes. Keeping the original bytes preserves encoding, delimiters and blanks.
Every successful run produces a new directory with raw inputs, a manifest,
regular-season appearances and a leaderboard.
"""

import argparse
import csv
import hashlib
import json
import math
import shutil
import tempfile
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import Request, urlopen

FILES = {
    "totals": "nba_2025-26-player-season-totals.csv",
    "shooting": "nba_player_shooting_stats.csv",
    "season": "nba_player_season_stats.csv",
    "games": "nba_player_game_stats_2025-26.csv",
}

# These are historical source descriptions. A local filename alone cannot
# establish which revision of a remote dataset was originally downloaded.
ORIGINS = {
    "totals": "BoxScore Lab downloads",
    "shooting": "GitHub raw shooting statistics",
    "season": "GitHub raw per-100 player statistics",
    "games": "GitHub raw player game logs",
}

REQUIRED = {
    "totals": {"season", "player_name", "team", "points"},
    "shooting": {"player_id", "player", "fg_percent"},
    "season": {"player_id", "player", "poss"},
    "games": {"game_id", "game_date", "season_type", "did_not_play",
              "player_id", "player", "team", "plus_minus"},
}


def resolve_link(driver, page, selector):
    """Return the absolute URL of a single matching download link."""
    from selenium.webdriver.common.by import By
    from selenium.webdriver.support.ui import WebDriverWait

    driver.get(page)

    def matching_link(browser):
        links = browser.find_elements(By.CSS_SELECTOR, selector)
        if len(links) > 1:
            raise ValueError(f"Selector matches multiple links on {page}: {selector}")
        return links[0].get_attribute("href") if links else False

    return WebDriverWait(driver, 30).until(matching_link)


def download(url, path):
    if urlparse(url).scheme != "https":
        raise ValueError(f"Expected an HTTPS CSV address for {path.name}")
    request = Request(url, headers={"User-Agent": "ScoutSync-Data-Collection/1.0"})
    with urlopen(request, timeout=60) as response, path.open("wb") as output:
        if response.headers.get_content_type() == "text/html":
            raise ValueError(f"{url} returned a web page. Select the raw CSV link.")
        shutil.copyfileobj(response, output)
        return response.geturl()


def collect(config, downloads, raw):
    """Use source entries when supplied and local originals for the other files."""
    unknown = set(config) - FILES.keys()
    if unknown:
        raise ValueError(f"Unknown source keys: {sorted(unknown)}")
    driver = None
    ledger = {}
    try:
        for key, filename in FILES.items():
            dest = raw / filename
            entry = config.get(key)
            record = {"historical_source": ORIGINS[key], "file": filename}
            if entry is None:
                source = downloads / filename
                shutil.copyfile(source, dest)
                record.update(method="local_copy", source_name=source.name)
            else:
                if "page" in entry:
                    if driver is None:
                        from selenium import webdriver
                        options = webdriver.ChromeOptions()
                        options.add_argument("--headless=new")
                        driver = webdriver.Chrome(options=options)
                        driver.set_page_load_timeout(45)
                    url = resolve_link(driver, entry["page"], entry["selector"])
                    record.update(method="selenium_link", page=entry["page"],
                                  selector=entry["selector"])
                else:
                    url = entry["url"]
                    record["method"] = "direct_csv"
                record.update(requested_url=url, final_url=download(url, dest))
            record["sha256"] = hashlib.sha256(dest.read_bytes()).hexdigest()
            ledger[key] = record
    finally:
        if driver is not None:
            driver.quit()
    return ledger


def read_table(path, key):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        header = stream.readline()
        delimiter = csv.Sniffer().sniff(header, delimiters=",;\t").delimiter
        stream.seek(0)
        reader = csv.DictReader(stream, delimiter=delimiter)
        fields = [name.strip() for name in reader.fieldnames or []]
        if len(fields) != len(set(fields)) or not REQUIRED[key].issubset(fields):
            raise ValueError(f"Unexpected {key} header: {fields}")
        reader.fieldnames = fields
        rows = []
        for row in reader:
            if None in row or None in row.values():
                raise ValueError(f"{path.name}, line {reader.line_num}: incorrect field count")
            rows.append({name: value.strip() for name, value in row.items()})
        if not rows:
            raise ValueError(f"Empty dataset: {path.name}")
        return fields, rows, delimiter


def write_csv(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def appearances(rows):
    kept = []
    counts = Counter()
    seen = set()
    for row in rows:
        if row["season_type"].casefold() != "regular season":
            counts["other_competition"] += 1
            continue
        day = date.fromisoformat(row["game_date"].replace("/", "-"))
        if not date(2025, 7, 1) <= day < date(2026, 7, 1):
            counts["outside_season"] += 1
            continue
        flag = row["did_not_play"].casefold()
        if flag in {"true", "1"}:
            counts["did_not_play"] += 1
            continue
        if flag not in {"false", "0"}:
            raise ValueError(f"Unrecognized did_not_play value: {flag!r}")
        if not row["player_id"] or not row["player"]:
            counts["missing_player_identity"] += 1
            continue
        key = row["game_id"], row["player_id"]
        if not key[0] or key in seen:
            raise ValueError(f"Missing game ID or duplicate appearance: {key}")
        seen.add(key)
        try:
            int(row["plus_minus"])
        except ValueError as exc:
            raise ValueError(f"Invalid plus_minus for {key}: {row['plus_minus']!r}") from exc
        kept.append(row)
    if not kept:
        raise ValueError("No qualifying regular-season appearances found.")
    counts["included"] = len(kept)
    return kept, dict(counts)


def leaderboard(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["player_id"]].append(row)
    result = []
    for player_id, games in groups.items():
        if len(games) < 50:
            continue
        margin = sum(int(game["plus_minus"]) for game in games)
        result.append({
            "player_id": player_id, "player": games[0]["player"],
            "teams": ", ".join(sorted({game["team"] for game in games})),
            "games": len(games), "total_plus_minus": margin,
            "plus_minus_per_game": round(margin / len(games), 3),
        })
    return sorted(result, key=lambda item: (-item["total_plus_minus"], item["player_id"]))


def validate_config(config):
    """Validate the entire collection plan before opening Chrome."""
    if not isinstance(config, dict):
        raise ValueError("The source configuration must be a JSON object.")
    for key, entry in config.items():
        if key not in FILES:
            raise ValueError(f"Unknown dataset {key!r}. Expected {list(FILES)}")
        if not isinstance(entry, dict):
            raise ValueError(f"{key}: expected a source object")
        direct = set(entry) == {"url"}
        landing = set(entry) == {"page", "selector"}
        if not (direct or landing):
            raise ValueError(f"{key}: supply either url or both page and selector")
        address = entry.get("page") or entry.get("url")
        if not isinstance(address, str) or not urlparse(address).hostname:
            raise ValueError(f"{key}: the source address requires a hostname")
        if urlparse(address).scheme != "https":
            raise ValueError(f"{key}: use an HTTPS source address")
        if landing and not str(entry["selector"] or "").strip():
            raise ValueError(f"{key}: missing download link selector")


def profile_table(rows, fields):
    """Count empty fields without replacing undefined statistics with zeros."""
    missing = Counter()
    for row in rows:
        for name in fields:
            if not row[name]:
                missing[name] += 1
    return [
        {"column": name, "rows": len(rows), "missing": missing[name],
         "populated": len(rows) - missing[name]}
        for name in fields
    ]


def count_by_player(rows):
    counts = Counter()
    for row in rows:
        if row["player_id"]:
            counts[row["player_id"]] += 1
    return counts


def coverage(tables, played):
    """Compare ID coverage without joining different table grains."""
    game_counts = count_by_player(played)
    season_counts = count_by_player(tables["season"])
    shooting_counts = count_by_player(tables["shooting"])
    players = sorted(game_counts.keys() | season_counts.keys() | shooting_counts.keys())
    for player_id in players:
        yield {
            "player_id": player_id,
            "appearances": game_counts[player_id],
            "season_rows": season_counts[player_id],
            "shooting_rows": shooting_counts[player_id],
            "qualifies_50": int(game_counts[player_id] >= 50),
        }


def parse_minutes(value):
    """Support decimal minutes and minutes:seconds. Empty means unrecorded."""
    if not value:
        return None
    if ":" in value:
        minutes, seconds = value.split(":")
        if not seconds.isdigit() or not 0 <= int(seconds) < 60:
            raise ValueError(f"Invalid seconds in {value!r}")
        if not minutes.isdigit():
            raise ValueError(f"Invalid minutes in {value!r}")
        return int(minutes) + int(seconds) / 60
    minutes = float(value)
    if not math.isfinite(minutes) or minutes < 0:
        raise ValueError(f"Invalid minutes: {value!r}")
    return minutes


def season_metrics(games):
    """Match the SQL denominators for consistency and per-36 comparisons."""
    positive = even = double_digits = 0
    timed_margin = timed_games = 0
    recorded_minutes = 0.0
    for game in games:
        margin = int(game["plus_minus"])
        positive += margin > 0
        even += margin == 0
        double_digits += margin >= 10
        minutes = parse_minutes(game.get("minutes", ""))
        if minutes is not None:
            timed_margin += margin
            timed_games += 1
            recorded_minutes += minutes
    return {
        "positive_games": positive,
        "even_games": even,
        "negative_games": len(games) - positive - even,
        "positive_pct": round(100 * positive / len(games), 2),
        "games_plus_10": double_digits,
        "games_with_minutes": timed_games,
        "minutes": round(recorded_minutes, 3),
        "pm_in_timed_games": timed_margin,
        "pm_per_36": round(36 * timed_margin / recorded_minutes, 3)
        if recorded_minutes else None,
        "qualifies_1000_minutes": int(recorded_minutes >= 1000),
    }


def team_contributions(games):
    """Aggregate stints by franchise so multiple teams reconcile to the season."""
    by_team = defaultdict(list)
    for game in games:
        by_team[game["team"]].append(int(game["plus_minus"]))
    for team, margins in sorted(by_team.items()):
        yield {
            "team": team,
            "team_games": len(margins),
            "team_pm": sum(margins),
            "team_pm_per_game": round(sum(margins) / len(margins), 3),
        }


def leader_timeline(games):
    """Order appearances by date before calculating running plus-minus."""
    def game_order(game):
        return date.fromisoformat(game["game_date"].replace("/", "-")), game["game_id"]

    cumulative = 0
    for appearance, game in enumerate(sorted(games, key=game_order), start=1):
        margin = int(game["plus_minus"])
        cumulative += margin
        yield {
            "appearance": appearance,
            "game_id": game["game_id"],
            "game_date": game["game_date"],
            "team": game["team"],
            "opponent": game.get("opponent", ""),
            "game_pm": margin,
            "cumulative_pm": cumulative,
        }


def write_report(path, rows, fields):
    """Always write the header, including when no players qualified."""
    write_csv(path, fields.split(), rows)


def export_impact(root, played, leaders):
    groups = defaultdict(list)
    for row in played:
        groups[row["player_id"]].append(row)
    metrics = []
    stints = []
    timeline = []
    for leader in leaders:
        identity = {"player_id": leader["player_id"], "player": leader["player"]}
        games = groups[leader["player_id"]]
        metrics.append({**identity, **season_metrics(games)})
        teams = list(team_contributions(games))
        if sum(team["team_pm"] for team in teams) != leader["total_plus_minus"]:
            raise ValueError(f"Team margins do not reconcile for {identity}")
        stints.extend({**identity, **team} for team in teams)
        if leader["total_plus_minus"] == leaders[0]["total_plus_minus"]:
            history = list(leader_timeline(games))
            if history[-1]["cumulative_pm"] != leader["total_plus_minus"]:
                raise ValueError(f"Running margin does not reconcile for {identity}")
            timeline.extend({**identity, **game} for game in history)

    write_report(root / "player_consistency.csv", metrics,
                 "player_id player positive_games even_games negative_games positive_pct "
                 "games_plus_10 games_with_minutes minutes pm_in_timed_games pm_per_36 "
                 "qualifies_1000_minutes")
    write_report(root / "player_team_contributions.csv", stints,
                 "player_id player team team_games team_pm team_pm_per_game")
    write_report(root / "leader_game_history.csv", timeline,
                 "player_id player appearance game_id game_date team opponent game_pm cumulative_pm")


def reconcile_totals(rows, played):
    """Check team-level points using unambiguous name/team matches.

    The totals extract uses player_name. The game log uses player_id.
    Skip differences in spelling and flag ambiguous matches for review.
    Never allocate a combined multiple-team total to an individual team.
    """
    def key(name, team):
        return " ".join(name.casefold().split()), team.strip().upper()

    by_name = defaultdict(list)
    for game in played:
        by_name[key(game["player"], game["team"])].append(game)
    season_rows = [
        row for row in rows
        if row["season"].strip().replace("–", "-") in {"2025-26", "2025-2026"}
    ]
    frequencies = Counter(key(row["player_name"], row["team"]) for row in season_rows)
    for row in season_rows:
        match_key = key(row["player_name"], row["team"])
        games = by_name.get(match_key, [])
        ids = {game["player_id"] for game in games}
        record = {
            "player_name": row["player_name"], "team": row["team"],
            "source_points": row["points"], "game_log_points": None, "difference": None,
        }
        if not games:
            status = "no matching player/team"
        elif len(ids) != 1 or frequencies[match_key] != 1:
            status = "ambiguous player/team"
        elif not row["points"] or any(not game.get("pts") for game in games):
            status = "missing points"
        else:
            observed = sum(int(game["pts"]) for game in games)
            difference = observed - int(row["points"])
            record.update(game_log_points=observed, difference=difference)
            status = "matches" if difference == 0 else "review difference"
        yield {**record, "status": status}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--downloads", type=Path, default=Path.home() / "Downloads")
    parser.add_argument("--sources", type=Path, help="Optional JSON source mapping")
    parser.add_argument("--output", type=Path, default=Path("scoutsync_runs"))
    args = parser.parse_args()
    config = json.loads(args.sources.read_text(encoding="utf-8-sig")) if args.sources else {}
    validate_config(config)
    args.output.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory(dir=args.output) as staging:
        root = Path(staging) / "run"
        raw = root / "raw"
        raw.mkdir(parents=True)
        ledger = collect(config, args.downloads, raw)
        tables = {}
        profiles = []
        for key, filename in FILES.items():
            fields, rows, delimiter = read_table(raw / filename, key)
            tables[key] = rows
            profiles.extend({"dataset": key, **item} for item in profile_table(rows, fields))
            ledger[key].update(rows=len(rows), delimiter=delimiter, columns=fields)
            if key == "games":
                played, audit = appearances(rows)
                write_csv(root / "regular_season_appearances.csv", fields, played)
                leaders = leaderboard(played)
                write_csv(root / "plus_minus_leaderboard.csv",
                          ["player_id", "player", "teams", "games", "total_plus_minus",
                           "plus_minus_per_game"], leaders)
                ledger[key].update(filter_counts=audit, minimum_games=50,
                                   eligible_players=len(leaders))
        export_impact(root, played, leaders)
        write_report(root / "source_column_profile.csv", profiles,
                     "dataset column rows missing populated")
        write_report(root / "source_player_coverage.csv", coverage(tables, played),
                     "player_id appearances season_rows shooting_rows qualifies_50")
        write_report(root / "season_points_reconciliation.csv",
                     reconcile_totals(tables["totals"], played),
                     "player_name team source_points game_log_points difference status")
        manifest = {"collected_utc": now.isoformat(), "datasets": ledger}
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        destination = args.output / now.strftime("%Y%m%dT%H%M%S%fZ")
        root.rename(destination)
    print(f"Completed ScoutSync collection: {destination.resolve()}")


if __name__ == "__main__":
    main()
