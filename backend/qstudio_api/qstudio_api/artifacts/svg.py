"""Plots as standalone SVG, from real run data (no plotting library).

Each plot is saved next to the data it draws, so the picture can always be
checked against the numbers. The charts are deliberately plain: one hue for
magnitude (bars, lines, a light-to-dark sequential heatmap), thin marks, a
recessive grid, labelled axes and a title. They are drawn on white so they
read the same in any viewer they are downloaded to.
"""

from __future__ import annotations

import math
from typing import Any
from xml.sax.saxutils import escape

INK = "#1f2329"
MUTED = "#6b7280"
GRID = "#e5e7eb"
MARK = "#2563eb"
FONT = "font-family='Inter, system-ui, sans-serif'"


def _svg(width: int, height: int, body: str, title: str) -> str:
    return (
        f"<svg xmlns='http://www.w3.org/2000/svg' width='{width}' height='{height}' viewBox='0 0 {width} {height}' role='img' aria-label='{escape(title)}'>"
        f"<rect width='{width}' height='{height}' fill='#ffffff'/>"
        f"<text x='16' y='24' {FONT} font-size='14' font-weight='600' fill='{INK}'>{escape(title)}</text>"
        f"{body}</svg>"
    )


def _num(v: float) -> str:
    if v == 0:
        return "0"
    a = abs(v)
    if a >= 1e4 or a < 1e-3:
        return f"{v:.2e}"
    if float(v).is_integer():
        return str(int(v))
    return f"{v:.3g}"


def _ticks(lo: float, hi: float, n: int = 5) -> list[float]:
    if hi <= lo:
        return [lo]
    step = 10 ** math.floor(math.log10((hi - lo) / n))
    for m in (1, 2, 2.5, 5, 10):
        if (hi - lo) / (step * m) <= n:
            step *= m
            break
    start = math.ceil(lo / step) * step
    out = []
    v = start
    while v <= hi + step * 1e-9:
        out.append(round(v, 12))
        v += step
    return out


def bars(labels: list[str], values: list[float], title: str, y_label: str = "count", limit: int = 32) -> str:
    """A bar chart (e.g. measurement counts), largest first, at most ``limit`` bars."""
    pairs = sorted(zip(labels, values, strict=True), key=lambda p: -p[1])[:limit]
    width, height = 720, 360
    left, right, top, bottom = 56, 16, 44, 64
    w, h = width - left - right, height - top - bottom
    peak = max([v for _, v in pairs] + [1e-12])
    ticks = _ticks(0, peak)
    body = []
    for t in ticks:
        y = top + h - (t / peak) * h if peak else top + h
        body.append(f"<line x1='{left}' x2='{left + w}' y1='{y:.1f}' y2='{y:.1f}' stroke='{GRID}'/>")
        body.append(f"<text x='{left - 6}' y='{y + 4:.1f}' {FONT} font-size='11' fill='{MUTED}' text-anchor='end'>{_num(t)}</text>")
    n = max(1, len(pairs))
    slot = w / n
    bw = max(1.0, min(36.0, slot - 2))
    for i, (label, v) in enumerate(pairs):
        x = left + i * slot + (slot - bw) / 2
        bh = (v / peak) * h if peak else 0
        body.append(f"<rect x='{x:.1f}' y='{top + h - bh:.1f}' width='{bw:.1f}' height='{bh:.1f}' rx='2' fill='{MARK}'><title>{escape(label)}: {_num(v)}</title></rect>")
        if n <= 32:
            lx, ly = x + bw / 2, top + h + 12
            body.append(f"<text x='{lx:.1f}' y='{ly:.1f}' {FONT} font-size='10' fill='{MUTED}' text-anchor='end' transform='rotate(-45 {lx:.1f} {ly:.1f})'>{escape(label)}</text>")
    body.append(f"<text x='14' y='{top + h / 2:.1f}' {FONT} font-size='11' fill='{MUTED}' transform='rotate(-90 14 {top + h / 2:.1f})' text-anchor='middle'>{escape(y_label)}</text>")
    return _svg(width, height, "".join(body), title)


def line(values: list[float], title: str, x_label: str = "iteration", y_label: str = "value") -> str:
    """A line over iterations (a loss curve), with the best point marked."""
    width, height = 720, 340
    left, right, top, bottom = 64, 20, 44, 44
    w, h = width - left - right, height - top - bottom
    finite = [v for v in values if math.isfinite(v)] or [0.0]
    lo, hi = min(finite), max(finite)
    if hi == lo:
        hi, lo = hi + 1, lo - 1
    n = max(1, len(values) - 1)

    def xy(i: int, v: float) -> tuple[float, float]:
        return left + (i / n) * w, top + h - ((v - lo) / (hi - lo)) * h

    body = []
    for t in _ticks(lo, hi):
        _, y = xy(0, t)
        body.append(f"<line x1='{left}' x2='{left + w}' y1='{y:.1f}' y2='{y:.1f}' stroke='{GRID}'/>")
        body.append(f"<text x='{left - 6}' y='{y + 4:.1f}' {FONT} font-size='11' fill='{MUTED}' text-anchor='end'>{_num(t)}</text>")
    for t in _ticks(0, n):
        x, _ = xy(int(t), lo)
        body.append(f"<text x='{x:.1f}' y='{top + h + 16}' {FONT} font-size='11' fill='{MUTED}' text-anchor='middle'>{int(t)}</text>")
    pts = " ".join(f"{x:.1f},{y:.1f}" for x, y in (xy(i, v) for i, v in enumerate(values) if math.isfinite(v)))
    body.append(f"<polyline points='{pts}' fill='none' stroke='{MARK}' stroke-width='2' stroke-linejoin='round'/>")
    if values:
        best = min(range(len(values)), key=lambda i: values[i] if math.isfinite(values[i]) else math.inf)
        bx, by = xy(best, values[best])
        body.append(f"<circle cx='{bx:.1f}' cy='{by:.1f}' r='4' fill='{MARK}' stroke='#ffffff' stroke-width='2'><title>best {_num(values[best])} at {best}</title></circle>")
        body.append(f"<text x='{left + w}' y='36' {FONT} font-size='11' fill='{MUTED}' text-anchor='end'>best {_num(values[best])} at {x_label} {best}</text>")
    body.append(f"<text x='{left + w / 2:.1f}' y='{height - 8}' {FONT} font-size='11' fill='{MUTED}' text-anchor='middle'>{escape(x_label)}</text>")
    body.append(f"<text x='14' y='{top + h / 2:.1f}' {FONT} font-size='11' fill='{MUTED}' transform='rotate(-90 14 {top + h / 2:.1f})' text-anchor='middle'>{escape(y_label)}</text>")
    return _svg(width, height, "".join(body), title)


def _blue(t: float) -> str:
    """Sequential single hue: light (low) to dark (high)."""
    t = min(1.0, max(0.0, t))
    lo, hi = (239, 246, 255), (30, 64, 175)
    r, g, b = (round(a + (c - a) * t) for a, c in zip(lo, hi, strict=True))
    return f"#{r:02x}{g:02x}{b:02x}"


def heatmap(matrix: list[list[float]], title: str, row_labels: list[str], col_labels: list[str], x_label: str = "", y_label: str = "", annotate: bool | None = None) -> str:
    """A matrix as cells (sweep tables, confusion and kernel matrices), with a scale."""
    rows, cols = len(matrix), len(matrix[0]) if matrix else 0
    cell = max(10, min(48, int(560 / max(rows, cols, 1))))
    left, top = 90, 52
    # Wide enough for the title too (≈ 7.5 px per character at 14 px).
    width = max(left + cols * cell + 110, int(len(title) * 7.5) + 40)
    height = top + rows * cell + 56
    flat = [v for r in matrix for v in r if math.isfinite(v)] or [0.0]
    lo, hi = min(flat), max(flat)
    span = hi - lo or 1.0
    annotate = annotate if annotate is not None else rows * cols <= 144
    body = []
    for i, r in enumerate(matrix):
        for j, v in enumerate(r):
            t = (v - lo) / span if math.isfinite(v) else 0
            x, y = left + j * cell, top + i * cell
            body.append(f"<rect x='{x}' y='{y}' width='{cell - 1}' height='{cell - 1}' fill='{_blue(t)}'><title>{escape(row_labels[i] if i < len(row_labels) else str(i))}, {escape(col_labels[j] if j < len(col_labels) else str(j))}: {_num(v)}</title></rect>")
            if annotate and cell >= 22:
                body.append(f"<text x='{x + cell / 2 - 0.5:.1f}' y='{y + cell / 2 + 4:.1f}' {FONT} font-size='10' fill='{'#ffffff' if t > 0.55 else INK}' text-anchor='middle'>{_num(v)}</text>")
    step_r = max(1, rows // 16)
    for i in range(0, rows, step_r):
        body.append(f"<text x='{left - 6}' y='{top + i * cell + cell / 2 + 4:.1f}' {FONT} font-size='10' fill='{MUTED}' text-anchor='end'>{escape((row_labels[i] if i < len(row_labels) else str(i))[:14])}</text>")
    step_c = max(1, cols // 16)
    for j in range(0, cols, step_c):
        x, y = left + j * cell + cell / 2, top + rows * cell + 12
        body.append(f"<text x='{x:.1f}' y='{y:.1f}' {FONT} font-size='10' fill='{MUTED}' text-anchor='end' transform='rotate(-45 {x:.1f} {y:.1f})'>{escape((col_labels[j] if j < len(col_labels) else str(j))[:14])}</text>")
    sx = left + cols * cell + 24
    for k in range(10):
        body.append(f"<rect x='{sx}' y='{top + (9 - k) * 12}' width='14' height='12' fill='{_blue(k / 9)}'/>")
    body.append(f"<text x='{sx + 20}' y='{top + 10}' {FONT} font-size='10' fill='{MUTED}'>{_num(hi)}</text>")
    body.append(f"<text x='{sx + 20}' y='{top + 120}' {FONT} font-size='10' fill='{MUTED}'>{_num(lo)}</text>")
    if x_label:
        body.append(f"<text x='{left + cols * cell / 2:.1f}' y='{height - 6}' {FONT} font-size='11' fill='{MUTED}' text-anchor='middle'>{escape(x_label)}</text>")
    if y_label:
        body.append(f"<text x='14' y='{top + rows * cell / 2:.1f}' {FONT} font-size='11' fill='{MUTED}' transform='rotate(-90 14 {top + rows * cell / 2:.1f})' text-anchor='middle'>{escape(y_label)}</text>")
    return _svg(width, height, "".join(body), title)


#: Categorical marks for up to 8 series/classes, in a fixed order (never cycled).
SERIES = ["#2563eb", "#d97706", "#059669", "#db2777", "#7c3aed", "#0891b2", "#65a30d", "#dc2626"]


def xy(series: list[dict[str, Any]], title: str, x_label: str, y_label: str, square: bool = False, diagonal: bool = False, points: bool = False) -> str:
    """Lines (or points) in data coordinates: ROC curves, predicted vs true."""
    width, height = (520, 520) if square else (720, 360)
    left, right, top, bottom = 64, 150 if len(series) > 1 else 24, 44, 48
    w, h = width - left - right, height - top - bottom
    xs = [v for s in series for v in s["x"]] or [0.0, 1.0]
    ys = [v for s in series for v in s["y"]] or [0.0, 1.0]
    x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
    if square:
        x0, y0 = min(x0, y0), min(x0, y0)
        x1, y1 = max(x1, y1), max(x1, y1)
    x1, y1 = (x1 if x1 > x0 else x0 + 1), (y1 if y1 > y0 else y0 + 1)

    def pt(a: float, b: float) -> tuple[float, float]:
        return left + (a - x0) / (x1 - x0) * w, top + h - (b - y0) / (y1 - y0) * h

    body = []
    for t in _ticks(y0, y1):
        _, y = pt(x0, t)
        body.append(f"<line x1='{left}' x2='{left + w}' y1='{y:.1f}' y2='{y:.1f}' stroke='{GRID}'/><text x='{left - 6}' y='{y + 4:.1f}' {FONT} font-size='11' fill='{MUTED}' text-anchor='end'>{_num(t)}</text>")
    for t in _ticks(x0, x1):
        x, _ = pt(t, y0)
        body.append(f"<text x='{x:.1f}' y='{top + h + 16}' {FONT} font-size='11' fill='{MUTED}' text-anchor='middle'>{_num(t)}</text>")
    if diagonal:
        (ax, ay), (bx, by) = pt(x0, y0), pt(x1, y1)
        body.append(f"<line x1='{ax:.1f}' y1='{ay:.1f}' x2='{bx:.1f}' y2='{by:.1f}' stroke='{MUTED}' stroke-dasharray='4 4'/>")
    for k, s in enumerate(series):
        color = SERIES[k % len(SERIES)]
        coords = [pt(a, b) for a, b in zip(s["x"], s["y"], strict=False)]
        if points:
            body += [f"<circle cx='{cx:.1f}' cy='{cy:.1f}' r='3' fill='{color}' fill-opacity='0.7'/>" for cx, cy in coords]
        else:
            body.append(f"<polyline points='{' '.join(f'{cx:.1f},{cy:.1f}' for cx, cy in coords)}' fill='none' stroke='{color}' stroke-width='2'/>")
        if len(series) > 1 or s.get("label"):
            ly = top + 8 + k * 18
            body.append(f"<rect x='{left + w + 16}' y='{ly - 8}' width='10' height='10' rx='2' fill='{color}'/><text x='{left + w + 32}' y='{ly + 1}' {FONT} font-size='11' fill='{INK}'>{escape(str(s.get('label', '')))[:22]}</text>")
    body.append(f"<text x='{left + w / 2:.1f}' y='{height - 10}' {FONT} font-size='11' fill='{MUTED}' text-anchor='middle'>{escape(x_label)}</text>")
    body.append(f"<text x='14' y='{top + h / 2:.1f}' {FONT} font-size='11' fill='{MUTED}' transform='rotate(-90 14 {top + h / 2:.1f})' text-anchor='middle'>{escape(y_label)}</text>")
    return _svg(width, height, "".join(body), title)


def boundary(data: dict[str, Any], title: str) -> str:
    """A classifier's predicted class over a grid (tinted cells), with the rows it was evaluated on (dots)."""
    xs, ys, z = data["x"], data["y"], data["z"]
    classes = data.get("classes") or []
    size = 440
    left, top = 56, 44
    width, height = left + size + 150, top + size + 48
    x0, x1, y0, y1 = xs[0], xs[-1], ys[0], ys[-1]
    cw, ch = size / len(xs), size / len(ys)
    body = []
    for j, row in enumerate(z):
        for i, v in enumerate(row):
            color = SERIES[int(v) % len(SERIES)] if classes else _blue((v - min(map(min, z))) / ((max(map(max, z)) - min(map(min, z))) or 1))
            body.append(f"<rect x='{left + i * cw:.1f}' y='{top + size - (j + 1) * ch:.1f}' width='{cw + 0.5:.1f}' height='{ch + 0.5:.1f}' fill='{color}' fill-opacity='{0.22 if classes else 0.9}'/>")
    index = {c: k for k, c in enumerate(classes)}
    for (px, py), lab in zip(data.get("points") or [], data.get("labels") or [], strict=False):
        cx = left + (px - x0) / ((x1 - x0) or 1) * size
        cy = top + size - (py - y0) / ((y1 - y0) or 1) * size
        body.append(f"<circle cx='{cx:.1f}' cy='{cy:.1f}' r='4' fill='{SERIES[index.get(lab, 0) % len(SERIES)]}' stroke='#ffffff' stroke-width='1.5'><title>{escape(str(lab))}</title></circle>")
    for k, c in enumerate(classes[:8]):
        ly = top + 8 + k * 18
        body.append(f"<rect x='{left + size + 16}' y='{ly - 8}' width='10' height='10' rx='2' fill='{SERIES[k]}'/><text x='{left + size + 32}' y='{ly + 1}' {FONT} font-size='11' fill='{INK}'>{escape(str(c))[:20]}</text>")
    names = data.get("features") or ["feature 1", "feature 2"]
    body.append(f"<text x='{left}' y='{top + size + 16}' {FONT} font-size='10' fill='{MUTED}'>{_num(x0)}</text><text x='{left + size}' y='{top + size + 16}' {FONT} font-size='10' fill='{MUTED}' text-anchor='end'>{_num(x1)}</text>")
    body.append(f"<text x='{left - 6}' y='{top + size}' {FONT} font-size='10' fill='{MUTED}' text-anchor='end'>{_num(y0)}</text><text x='{left - 6}' y='{top + 10}' {FONT} font-size='10' fill='{MUTED}' text-anchor='end'>{_num(y1)}</text>")
    body.append(f"<text x='{left + size / 2:.1f}' y='{top + size + 30}' {FONT} font-size='11' fill='{MUTED}' text-anchor='middle'>{escape(str(names[0]))}</text>")
    body.append(f"<text x='16' y='{top + size / 2:.1f}' {FONT} font-size='11' fill='{MUTED}' transform='rotate(-90 16 {top + size / 2:.1f})' text-anchor='middle'>{escape(str(names[1]))}</text>")
    body.append(f"<text x='{left + size + 16}' y='{top + size - 4}' {FONT} font-size='10' fill='{MUTED}'>tint: prediction</text><text x='{left + size + 16}' y='{top + size + 10}' {FONT} font-size='10' fill='{MUTED}'>dots: rows (true class)</text>")
    return _svg(width, height, "".join(body), title)


def plot_spec(kind: str, data: dict[str, Any], title: str) -> str:
    """Draw a plot from its saved data (the recorder stores both)."""
    if kind == "histogram":
        return bars(list(data["labels"]), [float(v) for v in data["values"]], title, data.get("y_label", "count"))
    if kind == "curve":
        return line([float(v) for v in data["values"]], title, data.get("x_label", "iteration"), data.get("y_label", "value"))
    if kind == "heatmap":
        return heatmap(data["matrix"], title, [str(v) for v in data["rows"]], [str(v) for v in data["cols"]], data.get("x_label", ""), data.get("y_label", ""))
    if kind == "xy":
        return xy(data["series"], title, data.get("x_label", ""), data.get("y_label", ""), bool(data.get("square")), bool(data.get("diagonal")), bool(data.get("points")))
    if kind == "boundary":
        return boundary(data, title)
    raise ValueError(f"unknown plot kind {kind!r}")
