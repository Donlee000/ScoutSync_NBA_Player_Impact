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


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--downloads", type=Path, default=Path.home() / "Downloads")
    parser.add_argument("--sources", type=Path, help="Optional JSON source mapping")
    parser.add_argument("--output", type=Path, default=Path("scoutsync_runs"))
    args = parser.parse_args()
    config = json.loads(args.sources.read_text(encoding="utf-8-sig")) if args.sources else {}
    args.output.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc)
    with tempfile.TemporaryDirectory(dir=args.output) as staging:
        root = Path(staging) / "run"
        raw = root / "raw"
        raw.mkdir(parents=True)
        ledger = collect(config, args.downloads, raw)
        for key, filename in FILES.items():
            fields, rows, delimiter = read_table(raw / filename, key)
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
        manifest = {"collected_utc": now.isoformat(), "datasets": ledger}
        (root / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
        destination = args.output / now.strftime("%Y%m%dT%H%M%S%fZ")
        root.rename(destination)
    print(f"Completed ScoutSync collection: {destination.resolve()}")


if __name__ == "__main__":
    main()
