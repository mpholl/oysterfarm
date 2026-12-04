#!/usr/bin/env python3
"""
One-time sanity check for the bounce-back predictor (see humidity_model.py and
main.py). Scans historical logs for "fan just turned off" moments and fits the
same relaxation model main.py uses live, to see whether the predicted
equilibrium humidity is a sane number and how often it would have let the
humidifier skip a run.

Usage: python3 fit_humidity_model.py [--days N] [--max-episode-min N] [--no-plot]
"""
import argparse
import json
import statistics
from datetime import datetime
from pathlib import Path

from config import load_config
from humidity_model import attempt_relaxation_fit

BASE_DIR = Path(__file__).resolve().parent
LOG_DIR = BASE_DIR / "logs"
PLOT_PATH = BASE_DIR / "humidity_fit_windows.png"

ON = 0
OFF = 1


def load_entries(days=None):
    files = sorted(LOG_DIR.glob("log-*.jsonl"))
    if days:
        files = files[-days:]
    entries = []
    for path in files:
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
                        "fan": int(obj["fan_status"]),
                        "humidifier": int(obj["humidifier_status"]),
                    })
                except (KeyError, ValueError, json.JSONDecodeError):
                    continue
    entries.sort(key=lambda e: e["t"])
    return entries


def find_recovery_episodes(entries, max_episode_s):
    """Yield [(t, humidity), ...] windows starting right after the fan turns off,
    cut short if the fan or humidifier turns on, or there's a timestamp gap."""
    episode = None
    prev_fan = None
    for e in entries:
        if episode is not None:
            gap = e["t"] - episode[-1][0]
            stop = (
                e["fan"] == ON
                or e["humidifier"] == ON
                or gap > 30          # missed readings / restart
                or e["t"] - episode[0][0] > max_episode_s
            )
            if stop:
                if len(episode) > 1:
                    yield episode
                episode = None
            else:
                episode.append((e["t"], e["humidity"]))

        if prev_fan == ON and e["fan"] == OFF:
            episode = [(e["t"], e["humidity"])]
        prev_fan = e["fan"]

    if episode is not None and len(episode) > 1:
        yield episode


def plot_windows(episodes, attempts, hum_low, out_path, n=6):
    """Plot the n most recent recovery windows, with the fitted relaxation
    curve overlaid - solid for a confident fit, hatched for an attempted but
    unconfident one, omitted where there wasn't even enough shape to try."""
    try:
        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        import math
    except ImportError:
        print("matplotlib not installed - skipping plots (pip install matplotlib)")
        return

    recent = list(zip(episodes, attempts))[-n:]
    if not recent:
        print("No windows to plot")
        return

    ncols = 3
    nrows = (len(recent) + ncols - 1) // ncols
    fig, axes = plt.subplots(nrows, ncols, figsize=(5 * ncols, 3.5 * nrows), squeeze=False)

    for i, (episode, fit) in enumerate(recent):
        ax = axes[i // ncols][i % ncols]
        t0 = episode[0][0]
        xs = [(t - t0) / 60 for t, h in episode]
        ys = [h for t, h in episode]
        start_time = datetime.fromtimestamp(t0).strftime("%Y-%m-%d %H:%M")

        ax.plot(xs, ys, ".", color="tab:blue", markersize=3, label="readings")
        ax.axhline(hum_low, color="gray", linestyle=":", linewidth=1, label="hum_low")

        if fit:
            # attempt_relaxation_fit trims to start at the minimum humidity
            # internally; mirror that here so the curve lines up with the fit
            min_idx = min(range(len(ys)), key=lambda i: ys[i])
            h0 = ys[min_idx]
            fit_xs = xs[min_idx:]
            fit_ys = [fit["h_eq"] - (fit["h_eq"] - h0) * math.exp(-((x - fit_xs[0]) * 60) / fit["tau"]) for x in fit_xs]

            if fit["confident"]:
                ax.plot(fit_xs, fit_ys, "-", color="tab:red", linewidth=1.5, label="fit")
            else:
                ax.plot(fit_xs, fit_ys, "--", color="tab:orange", linewidth=1.5, label="fit (unconfident)")
            title = f"h_eq={fit['h_eq']:.1f} tau={fit['tau']:.0f}s R²={fit['r2']:.2f}"
            if not fit["confident"]:
                title += " (unconfident)"
        else:
            title = "no fit possible"

        ax.set_title(f"{start_time}\n{title}", fontsize=9)
        ax.set_xlabel("minutes since fan off")
        ax.set_ylabel("humidity (%RH)")
        ax.legend(fontsize=7, loc="best")

    for j in range(len(recent), nrows * ncols):
        axes[j // ncols][j % ncols].axis("off")

    fig.tight_layout()
    fig.savefig(out_path, dpi=120)
    plt.close(fig)
    print(f"\nSaved plot of the last {len(recent)} recovery windows to {out_path}")


def main():
    # a recovery episode can legitimately run until the next scheduled vent kicks
    # in, so default the cap to the current fan_pause interval rather than an
    # arbitrary number
    default_max_episode_min = load_config()["fan_pause"] / 60

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--days", type=int, default=2, help="only use the last N days of logs (default: 2)")
    parser.add_argument("--max-episode-min", type=float, default=default_max_episode_min,
                         help="max length of a recovery window to consider (default: current fan_pause setting)")
    parser.add_argument("--no-plot", action="store_true", help="skip saving the window plot")
    parser.add_argument("--plot-path", type=Path, default=PLOT_PATH, help="where to save the window plot")
    parser.add_argument("--plot-count", type=int, default=6, help="how many of the most recent windows to plot")
    args = parser.parse_args()

    entries = load_entries(days=args.days)
    if not entries:
        print(f"No log entries found in {LOG_DIR}")
        return

    hum_low = load_config()["hum_low"]
    span_days = (entries[-1]["t"] - entries[0]["t"]) / 86400
    print(f"Loaded {len(entries)} entries spanning {span_days:.1f} days")
    print(f"Current hum_low setting: {hum_low}")

    episodes = list(find_recovery_episodes(entries, args.max_episode_min * 60))
    print(f"Found {len(episodes)} fan-off recovery episodes (humidifier stayed off throughout)")

    attempts = [attempt_relaxation_fit(ep) for ep in episodes]   # aligned with `episodes`; None where no fit possible
    confident_fits = [a for a in attempts if a is not None and a["confident"]]
    print(f"Model produced a confident fit for {len(confident_fits)}/{len(episodes)} episodes\n")

    if not args.no_plot:
        plot_windows(episodes, attempts, hum_low, args.plot_path, n=args.plot_count)

    if not confident_fits:
        print("No confident fits - not enough clean recovery episodes in this log range yet.")
        return

    h_eqs = [f["h_eq"] for f in confident_fits]
    taus = [f["tau"] for f in confident_fits]
    r2s = [f["r2"] for f in confident_fits]

    def summary(label, values):
        print(f"{label}: min={min(values):.1f} median={statistics.median(values):.1f} "
              f"mean={statistics.mean(values):.1f} max={max(values):.1f}")

    summary("h_eq (predicted settle humidity, %RH)", h_eqs)
    summary("tau  (time constant, s)", taus)
    summary("r2   (fit confidence)", r2s)

    would_skip = sum(1 for h in h_eqs if h >= hum_low)
    print(f"\nIn {would_skip}/{len(confident_fits)} fitted episodes ({100*would_skip/len(confident_fits):.0f}%), "
          f"humidity would have settled at or above hum_low={hum_low} on its own - "
          f"the predictor would have skipped starting the humidifier.")


if __name__ == "__main__":
    main()
