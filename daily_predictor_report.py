#!/usr/bin/env python3
"""
Meant to run once a day (cron/systemd timer) right after midnight, to report
how well the bounce-back predictor (humidity_model.py, used live in main.py)
did the day before: how many times humidity dipped below hum_low and the
humidifier never had to run because it recovered on its own, vs. how many
times the humidifier ran anyway.

This is read directly off the day's log - a "humidifier never ran during this
dip, and it recovered" is exactly the observable signature of the predictor
successfully holding off, no separate prediction log needed.

Usage: python3 daily_predictor_report.py [--date YYYY-MM-DD] [--no-history]
"""
import argparse
import json
import statistics
from datetime import date, datetime, timedelta
from pathlib import Path

from config import load_config

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
HISTORY_PATH = BASE_DIR / "predictor_history.jsonl"

ON = 0
OFF = 1
MIN_EPISODE_S = 30   # ignore sub-30s blips (sensor noise right at the hum_low line)


def load_day(day):
    path = LOG_DIR / f"log-{day.isoformat()}.jsonl"
    if not path.exists():
        return []
    entries = []
    with path.open("r") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
                ts = datetime.strptime(obj["timestamp"], "%Y-%m-%d %H:%M:%S").timestamp()
                entries.append({
                    "t": ts,
                    "humidity": float(obj["humidity_%"]),
                    "humidifier": int(obj["humidifier_status"]),
                })
            except (KeyError, ValueError, json.JSONDecodeError):
                continue
    entries.sort(key=lambda e: e["t"])
    return entries


def find_low_episodes(entries, hum_low):
    """Yield one dict per continuous dip below hum_low:
    {start, end, duration_s, humidifier_ran, recovered}.
    `recovered` is False if the day's log ends while still low (outcome unknown)."""
    episode = None
    for e in entries:
        if e["humidity"] < hum_low:
            if episode is None:
                episode = {"start": e["t"], "end": e["t"], "humidifier_ran": False}
            episode["end"] = e["t"]
            if e["humidifier"] == ON:
                episode["humidifier_ran"] = True
        else:
            if episode is not None:
                episode["recovered"] = True
                yield episode
                episode = None
    if episode is not None:
        episode["recovered"] = False
        yield episode


def main():
    yesterday = date.today() - timedelta(days=1)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--date", type=str, default=yesterday.isoformat(),
                         help="which day to analyze, YYYY-MM-DD (default: yesterday)")
    parser.add_argument("--history-path", type=Path, default=HISTORY_PATH,
                         help="where to append this day's summary")
    parser.add_argument("--no-history", action="store_true", help="skip appending to the history file")
    args = parser.parse_args()

    day = date.fromisoformat(args.date)
    entries = load_day(day)
    if not entries:
        print(f"No log entries found for {day.isoformat()} in {LOG_DIR}")
        return

    hum_low = load_config()["hum_low"]
    print(f"Analyzing {day.isoformat()} ({len(entries)} entries), current hum_low={hum_low}")
    print("(uses the *current* hum_low setting - results may be off if it changed since this day)\n")

    episodes = [
        ep for ep in find_low_episodes(entries, hum_low)
        if ep["end"] - ep["start"] >= MIN_EPISODE_S
    ]
    for ep in episodes:
        ep["duration_s"] = ep["end"] - ep["start"]

    avoided = [ep for ep in episodes if not ep["humidifier_ran"] and ep["recovered"]]
    ran = [ep for ep in episodes if ep["humidifier_ran"]]
    pending = [ep for ep in episodes if not ep["humidifier_ran"] and not ep["recovered"]]

    print(f"Low-humidity episodes (humidity < {hum_low}): {len(episodes)}")
    print(f"  avoided (humidifier never ran, recovered on its own): {len(avoided)}")
    print(f"  required the humidifier:                             {len(ran)}")
    if pending:
        print(f"  still low at end of day (outcome unknown):           {len(pending)}")

    if avoided:
        durations = [ep["duration_s"] / 60 for ep in avoided]
        print(f"\nAvoided-episode duration (min): total={sum(durations):.1f} "
              f"min={min(durations):.1f} median={statistics.median(durations):.1f} max={max(durations):.1f}")

    total_decided = len(avoided) + len(ran)
    if total_decided:
        rate = 100 * len(avoided) / total_decided
        print(f"\nAvoided {len(avoided)}/{total_decided} humidifier runs that would otherwise have "
              f"triggered on a low reading ({rate:.0f}%).")
    else:
        print("\nNo conclusive low episodes today.")

    if not args.no_history:
        record = {
            "date": day.isoformat(),
            "hum_low": hum_low,
            "episodes": len(episodes),
            "avoided": len(avoided),
            "ran": len(ran),
            "pending": len(pending),
            "avoided_minutes": round(sum(ep["duration_s"] for ep in avoided) / 60, 1),
        }
        with args.history_path.open("a") as f:
            f.write(json.dumps(record) + "\n")
        print(f"\nAppended summary to {args.history_path}")


if __name__ == "__main__":
    main()
