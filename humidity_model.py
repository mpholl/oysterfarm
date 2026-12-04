"""
Predicts where humidity will settle after a vent/purge, so the humidifier isn't
started if it would have recovered above hum_low on its own.

Near saturation, logistic growth dH/dt = r*H*(1-H/K) reduces to the linear
relaxation dH/dt = -(H - H_eq)/tau. That's linear in H, so instead of a
nonlinear curve fit, a plain least-squares regression of the (numerically
differentiated) rate of change against the humidity level recovers tau and
H_eq directly: dH/dt = -(1/tau)*H + H_eq/tau.
"""

BIN_S = 30        # average raw readings into bins before differentiating, to beat sensor noise
MIN_BINS = 5
MIN_SPAN_S = 60
MIN_R2 = 0.5
MIN_TAU_S = 10
MAX_TAU_S = 3600


def _bucket(history, bin_s=BIN_S):
    """Average readings into fixed-width time bins to smooth sensor noise before differentiating."""
    if not history:
        return []
    t0 = history[0][0]
    buckets = {}
    for t, h in history:
        idx = int((t - t0) // bin_s)
        buckets.setdefault(idx, []).append(h)
    return [
        (t0 + idx * bin_s + bin_s / 2, sum(hs) / len(hs))
        for idx, hs in sorted(buckets.items())
    ]


def linear_regression(xs, ys):
    n = len(xs)
    if n < 2:
        return None
    mean_x = sum(xs) / n
    mean_y = sum(ys) / n
    sxx = sum((x - mean_x) ** 2 for x in xs)
    if sxx == 0:
        return None
    sxy = sum((x - mean_x) * (y - mean_y) for x, y in zip(xs, ys))
    slope = sxy / sxx
    intercept = mean_y - slope * mean_x

    ss_tot = sum((y - mean_y) ** 2 for y in ys)
    if ss_tot == 0:
        r2 = 1.0
    else:
        ss_res = sum((y - (slope * x + intercept)) ** 2 for x, y in zip(xs, ys))
        r2 = 1 - ss_res / ss_tot

    return slope, intercept, r2


def attempt_relaxation_fit(history):
    """
    history: [(timestamp_s, humidity_pct), ...] sorted by time, one recovery episode.
    Always attempts a fit (trimming to start at the humidity minimum - see
    fit_relaxation) and returns {"h_eq", "tau", "r2", "n", "confident"}, or None
    if there isn't even enough shape to the data to attempt a regression (too
    short, or not decaying toward any equilibrium at all).

    `confident` reflects whether the result clears fit_relaxation()'s sanity
    gates (R², tau/h_eq range). Callers that only want trustworthy results
    should use fit_relaxation() instead; this is for diagnostics/plotting that
    want to see rejected attempts too.
    """
    if not history:
        return None

    # recovery only really starts once humidity bottoms out - a window can start
    # mid-dip (e.g. a secondary disturbance right after the fan turns off), which
    # would otherwise corrupt the fit with non-monotonic data before the turn
    min_idx = min(range(len(history)), key=lambda i: history[i][1])
    history = history[min_idx:]

    if history[-1][0] - history[0][0] < MIN_SPAN_S:
        return None

    binned = _bucket(history)
    if len(binned) < MIN_BINS:
        return None

    xs, ys = [], []
    for (t0, h0), (t1, h1) in zip(binned, binned[1:]):
        dt = t1 - t0
        if dt <= 0:
            continue
        xs.append((h0 + h1) / 2)
        ys.append((h1 - h0) / dt)

    fit = linear_regression(xs, ys)
    if fit is None:
        return None
    slope, intercept, r2 = fit

    if slope >= -1e-6:   # not decaying toward any equilibrium - tau/h_eq would be meaningless
        return None

    tau = -1.0 / slope
    h_eq = -intercept / slope
    confident = (
        r2 >= MIN_R2
        and MIN_TAU_S <= tau <= MAX_TAU_S
        and 0.0 <= h_eq <= 100.0
    )
    return {"h_eq": h_eq, "tau": tau, "r2": r2, "n": len(xs), "confident": confident}


def fit_relaxation(history):
    """
    Returns {"h_eq", "tau", "r2", "n"}, or None if the data doesn't support a
    confident fit (too short, not actually decaying toward an equilibrium, or
    the result is out of a physically sane range).
    """
    result = attempt_relaxation_fit(history)
    if result is None or not result["confident"]:
        return None
    return {k: v for k, v in result.items() if k != "confident"}
