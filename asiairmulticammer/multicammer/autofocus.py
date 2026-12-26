"""Autofocus for multicammer: star size (half-flux radius, HFR) and a V-curve fit.

The focuser steps through a row of positions around where it is now, one short
frame at each; the stars' median HFR traces a V. A second, finer row around the
best of the first one pins it down. A real V-curve is a hyperbola,
HFR = a * sqrt(1 + ((x - best) / c)^2), so HFR squared is exactly a parabola in
the focuser position x: fitting that gives the best focus, also between the
sampled positions.
"""
import time

import numpy as np


class AutofocusAbort(Exception):
    """The mount moved, the user pressed Stop, or the card went away."""


# ---------------------------------------------------------------------------
# Star size
# ---------------------------------------------------------------------------
def _bin2(a):
    h, w = a.shape[0] // 2 * 2, a.shape[1] // 2 * 2
    return a[0:h:2, 0:w:2] + a[1:h:2, 0:w:2] + a[0:h:2, 1:w:2] + a[1:h:2, 1:w:2]


def _box3(a):
    p = np.pad(a, 1, mode="edge")
    s = np.zeros_like(a)
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            s += p[dy:dy + a.shape[0], dx:dx + a.shape[1]]
    return s / 9.0


def measure_hfr(img, bayer=None, max_stars=80):
    """Median half-flux radius of the stars, in sensor pixels, and how many
    stars it used. (None, 0) if there aren't any."""
    a = np.asarray(img, dtype=np.float32)
    scale = 1.0
    if bayer:                          # colour camera: 2x2 superpixels
        a, scale = _bin2(a), 2.0
    while a.size > 3_000_000:          # big sensors: bin further, for speed
        a, scale = _bin2(a), scale * 2
    sample = a[::3, ::3]
    bg = float(np.median(sample))
    noise = max(1.4826 * float(np.median(np.abs(sample - bg))), 1e-3)
    s = _box3(a)
    p = np.pad(s, 1, mode="constant", constant_values=-np.inf)
    h, w = s.shape
    peak = s > bg + 4 * noise
    for dy in (0, 1, 2):
        for dx in (0, 1, 2):
            if dy == 1 and dx == 1:
                continue
            peak &= s >= p[dy:dy + h, dx:dx + w]
    ys, xs = np.nonzero(peak)
    if len(ys) == 0:
        return None, 0
    order = np.argsort(-s[ys, xs])
    ys, xs = ys[order][:2000], xs[order][:2000]
    top = float(a.max())

    def pass_(R):
        taken, hfrs = [], []
        yy, xx = np.mgrid[-R:R + 1, -R:R + 1]
        aperture = (yy ** 2 + xx ** 2) <= R * R
        for y, x in zip(ys, xs):
            if y < R or x < R or y >= h - R or x >= w - R:
                continue
            if any((y - ty) ** 2 + (x - tx) ** 2 < (2 * R) ** 2 for ty, tx in taken):
                continue
            box = a[y - R:y + R + 1, x - R:x + R + 1]
            if box.max() >= 0.98 * top and top > 30000 * scale * scale:
                continue                # saturated core: HFR would be wrong
            edge = np.concatenate([box[0], box[-1], box[1:-1, 0], box[1:-1, -1]])
            # Background-subtracted, negatives kept: clipping them would leave only
            # the positive noise in a wide box and make blurred stars look bigger.
            f = (box - float(np.median(edge))) * aperture
            total = float(f.sum())
            if total < 20 * noise:
                continue
            pos = np.clip(f, 0, None)
            ps = float(pos.sum())
            cy, cx = float((pos * yy).sum()) / ps, float((pos * xx).sum()) / ps
            r = np.hypot(yy - cy, xx - cx)
            hfr = float((r * f).sum()) / total
            if not 0 < hfr < R:
                continue
            taken.append((y, x))
            hfrs.append(hfr)
            if len(taken) >= max_stars:
                break
        return hfrs

    R = 10
    for _ in range(3):                 # widen the box for out-of-focus stars
        hfrs = pass_(R)
        if not hfrs:
            return None, 0
        med = float(np.median(hfrs))
        if med < 0.3 * R or R >= 60:
            break
        R = int(min(60, 3.5 * med))
    return round(med * scale, 3), len(hfrs)


# ---------------------------------------------------------------------------
# The focus run
# ---------------------------------------------------------------------------
def fit_vcurve(points):
    """points: [(position, hfr)]. Returns (best, hfr_at_best, quality) or raises ValueError."""
    x = np.array([p for p, _ in points], dtype=float)
    y = np.array([h for _, h in points], dtype=float)
    if len(x) < 5:
        raise ValueError(f"only {len(x)} usable focus points (need 5)")
    x0, sx = x.mean(), max(x.std(), 1.0)
    u = (x - x0) / sx
    A, B, C = np.polyfit(u, y ** 2, 2)
    if A <= 0:
        raise ValueError("the stars don't get smaller and then bigger again (no V-curve)")
    ub = -B / (2 * A)
    best = x0 + ub * sx
    pred = A * u ** 2 + B * u + C
    ss_res = float(((y ** 2 - pred) ** 2).sum())
    ss_tot = float(((y ** 2 - (y ** 2).mean()) ** 2).sum()) or 1.0
    quality = 1 - ss_res / ss_tot
    hfr_best = float(np.sqrt(max(C - B * B / (4 * A), 1e-6)))
    return best, hfr_best, quality


def usable_points(pts, min_stars=5):
    """The trustworthy part of a row: [(position, hfr)] sorted by position.

    Far from focus, stars turn into big faint rings and only bits of them are
    found: fewer stars, and a falsely small HFR. So points that lost more than
    half their stars are dropped, and of the rest only the stretch that keeps
    rising on both sides of the minimum is kept."""
    pts = [(p, h, c) for p, h, c in pts if h and c >= min_stars]
    if not pts:
        return []
    top = max(c for _, _, c in pts)
    pts = sorted((p, h) for p, h, c in pts if c >= 0.5 * top)
    i = min(range(len(pts)), key=lambda j: pts[j][1])
    lo = i
    while lo > 0 and pts[lo - 1][1] > pts[lo][1]:
        lo -= 1
    hi = i
    while hi < len(pts) - 1 and pts[hi + 1][1] > pts[hi][1]:
        hi += 1
    return pts[lo:hi + 1]


def best_from_points(pts, st, min_stars=5):
    """(position, hfr, how) from one row of (position, hfr, stars)."""
    g = usable_points(pts, min_stars)
    if not g:
        raise ValueError("no usable stars in any frame (clouds, or far out of focus?)")
    lo, hi = g[0][0], g[-1][0]
    try:
        best, hfr_best, quality = fit_vcurve(g)
        if quality >= 0.5 and lo - st <= best <= hi + st:
            return best, hfr_best, f"V-curve fit (quality {quality:.2f})"
    except ValueError:
        pass
    i = min(range(len(g)), key=lambda j: g[j][1])
    if 0 < i < len(g) - 1:               # parabola through the lowest point and its neighbours
        xs = np.array([g[i - 1][0], g[i][0], g[i + 1][0]], float)
        ys = np.array([g[i - 1][1], g[i][1], g[i + 1][1]], float)
        a, b, _c = np.polyfit(xs, ys, 2)
        if a > 0:
            return float(min(max(-b / (2 * a), xs[0]), xs[2])), g[i][1], "lowest point, refined"
    return g[i][0], g[i][1], "lowest point measured"


def run_autofocus(focuser, take_frame, bayer, settings, say, check, on_point=None):
    """Find best focus in two passes and move there.

    Coarse pass: `points` frames `step` apart around where the focuser is now.
    Fine pass: 7 frames a third of that apart, around the coarse result.
    Each pass is extended at an end if the minimum sits there. The result of a
    pass is the V-curve fit when it's good, otherwise the lowest point measured
    (refined by a parabola through it and its neighbours).

    take_frame(exposure_s) -> image, or None if the frame was disturbed (a dither)
    check() raises AutofocusAbort when the run must stop.
    settings: step, points, exposure_s, backlash, min_stars.
    Returns a result dict; on failure the focuser goes back where it started."""
    step = max(3, int(settings["step"]))
    n = max(5, int(settings["points"]) | 1)            # odd, so the middle is "now"
    exposure = float(settings["exposure_s"])
    backlash = max(0, int(settings.get("backlash", 0)))
    min_stars = max(1, int(settings.get("min_stars", 5)))
    per_point = max(1, int(settings.get("frames", 1)))   # median of several frames: wind, seeing
    start = focuser.position()
    temp = focuser.temperature()
    t0 = time.time()
    points = []                    # (position, hfr, stars, pass: 0 coarse / 1 fine)

    def goto(pos, checking=True):
        pos = int(round(max(0, min(focuser.max_step, pos))))
        now = focuser.position()
        if backlash and now is not None and pos < now:     # always arrive moving outward
            _move(pos - backlash, checking)
        _move(pos, checking)
        return pos

    def _move(pos, checking=True):
        focuser.move_to(max(0, min(focuser.max_step, int(pos))))
        end = time.monotonic() + 120
        time.sleep(0.2)
        while focuser.moving():
            if checking:
                check()
            if time.monotonic() > end:
                raise AutofocusAbort("focuser didn't finish moving in 2 minutes")
            time.sleep(0.2)

    def frame_hfr():
        for _attempt in range(3):
            check()
            img = take_frame(exposure)
            if img is not None:
                return measure_hfr(img, bayer)
        raise AutofocusAbort("three frames in a row were disturbed by dithers")

    def sample(pos, which):
        pos = goto(pos)
        got = [frame_hfr() for _ in range(per_point)]
        ok = [(h, c) for h, c in got if h]
        hfr = float(np.median([h for h, _ in ok])) if ok else None
        count = int(np.median([c for _, c in ok])) if ok else 0
        points.append((pos, hfr, count, which))
        say(f"autofocus {'coarse' if which == 0 else 'fine'} {sum(1 for p in points if p[3] == which)}: "
            f"position {pos}, " + (f"HFR {hfr:.2f} px from {count} stars" if hfr else "no stars found"))
        if on_point:
            on_point(points)

    def row(which):
        return [(p, h, c) for p, h, c, w in points if w == which]

    def good(which):
        return usable_points(row(which), min_stars)

    def sweep(center, st, count, which):
        for k in range(count):
            sample(center + (k - count // 2) * st, which)
        for _extra in range(4):              # minimum at an end: go further that way
            g = good(which)
            if len(g) < 3:
                return
            i = min(range(len(g)), key=lambda j: g[j][1])
            if 0 < i < len(g) - 1:
                return
            edge = g[0][0] - st if i == 0 else g[-1][0] + st
            if not 0 <= edge <= focuser.max_step:
                return
            say("autofocus: the minimum is at the end of the row; one more point that way")
            sample(edge, which)

    def estimate(which, st):
        return best_from_points(row(which), st, min_stars)

    try:
        say(f"autofocus: coarse pass, {n} points {step} steps apart, then a fine pass; "
            f"{exposure:g} s frames" + (f", median of {per_point} per point" if per_point > 1 else "")
            + f", from {start}" + (f" ({temp} C)" if temp is not None else ""))
        sweep(start, step, n, 0)
        coarse, _h, how = estimate(0, step)
        coarse = int(round(coarse))
        fine_step = max(1, step // 3)
        say(f"autofocus: coarse result {coarse} ({how}); fine pass, 7 points {fine_step} steps apart")
        sweep(coarse, fine_step, 7, 1)
        try:
            best, hfr_best, how = estimate(1, fine_step)
        except ValueError:                   # fine pass lost the stars: trust the coarse one
            best, hfr_best, how = coarse, _h, "coarse pass (no stars in the fine pass)"
        best = goto(best)
        hfr_check, stars = frame_hfr()
        measured_min = min(h for _p, h in good(1) + good(0))
        say(f"autofocus done: focuser at {best} ({how}); check frame HFR "
            + (f"{hfr_check:.2f} px from {stars} stars" if hfr_check else "- (no stars)")
            + f", smallest measured {measured_min:.2f} px; was {start}")
        warn = None
        if hfr_check and hfr_check > 1.4 * measured_min:
            warn = "check frame worse than the best point: seeing, clouds, or focuser backlash?"
            say("autofocus: " + warn)
        return {"ok": True, "best": best, "start": start, "coarse": coarse,
                "hfr": round(hfr_check or hfr_best, 2), "how": how, "warning": warn,
                "temp": temp, "time": t0, "points": points}
    except (ValueError, AutofocusAbort) as e:
        reason = str(e)
        say(f"autofocus failed: {reason}; back to {start}")
        try:
            goto(start, checking=False)
        except Exception:
            pass
        return {"ok": False, "reason": reason, "start": start, "temp": temp, "time": t0,
                "points": points, "aborted": isinstance(e, AutofocusAbort)}
