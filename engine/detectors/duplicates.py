"""In-Workbook Copy-Paste, Shifted-Copy, and Affine-Clone Detector for Source Data.

Catches manual spreadsheet fabrication inside deposited Source Data (.xlsx/.csv)
workbooks — where two supposedly distinct experimental groups, replicates, or
figure panels share:
  1. Exact duplicate numeric vectors (`y == x`)
  2. Constant-offset shifted copies (`y == x + c`)
  3. Linearly rescaled / affine-cloned copies (`y == a + b * x`, R^2 >= 0.9999)

False-positive guards (strict):
  - Rejects monotonic/index/axis columns (e.g., Time = 0,1,2,3..., Wavelength, Age, ID)
  - Rejects low-cardinality / near-constant columns (`len(set(v)) < 6`)
  - Rejects identically named columns that are clearly shared axes (e.g. 'Time', 'Days', 'Dose')
  - Requires `len >= 8` and `R^2 >= 0.9999` (and `max_abs_err <= tol`)
  - Emits a self-contained executable Python Recipe for every flag.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any

import numpy as np

_AXIS_NAME_RE = re.compile(
    r"\b(?:time|day|days|hour|hours|min|minute|sec|week|month|year|date|age|id|index|row|"
    r"sample|patient|subject|dose|conc|concentration|wavelength|mz|m/z|retention|position|"
    r"bin|x|x-axis|xaxis|unnamed|col_\d+)\b",
    re.IGNORECASE,
)


@dataclass
class DuplicateMatch:
    col_a: str
    col_b: str
    relation: str  # exact | shifted | affine
    length: int
    intercept_a: float
    slope_b: float
    r2: float
    max_abs_error: float
    recipe: str


def _is_monotonic(arr: np.ndarray) -> bool:
    diffs = np.diff(arr)
    return bool(np.all(diffs >= -1e-12) or np.all(diffs <= 1e-12))


def _col_leaf(name: str) -> str:
    return name.split("::")[-1].strip()


def _is_axis_like(name: str, arr: np.ndarray) -> bool:
    leaf = _col_leaf(name)
    if _AXIS_NAME_RE.search(leaf):
        return True
    if _is_monotonic(arr):
        return True
    return False


def _infer_decimals(values: list[float]) -> int:
    max_d = 0
    for v in values:
        s = f"{v:.10f}".rstrip("0")
        if "." in s:
            max_d = max(max_d, len(s.split(".")[1]))
    return min(max_d, 6)


def scan_duplicate_series(
    source_data: dict[str, list[float]],
    min_length: int = 8,
    max_pairs: int = 15000,
) -> list[DuplicateMatch]:
    """Compare all non-axis numeric series in a workbook for exact, shifted, or affine clones."""
    eligible: list[tuple[str, list[float], np.ndarray]] = []
    for name, vals in source_data.items():
        if len(vals) < min_length or len(set(vals)) < 6:
            continue
        arr = np.asarray(vals, dtype=np.float64)
        if not np.all(np.isfinite(arr)) or float(np.std(arr)) < 1e-9:
            continue
        if _is_axis_like(name, arr):
            continue
        eligible.append((name, vals, arr))

    matches: list[DuplicateMatch] = []
    checked = 0

    for i in range(len(eligible)):
        name_a, vals_a, arr_a = eligible[i]
        for j in range(i + 1, len(eligible)):
            if checked >= max_pairs:
                return matches
            checked += 1
            name_b, vals_b, arr_b = eligible[j]

            # Skip same-sheet identically named columns (often intentional summary repeats)
            sheet_a = name_a.rsplit("::", 1)[0] if "::" in name_a else ""
            sheet_b = name_b.rsplit("::", 1)[0] if "::" in name_b else ""
            if sheet_a == sheet_b and _col_leaf(name_a).lower() == _col_leaf(name_b).lower():
                continue

            n = min(len(arr_a), len(arr_b))
            if n < min_length or abs(len(arr_a) - len(arr_b)) > 2:
                continue
            x = arr_a[:n]
            y = arr_b[:n]

            # Fit y ≈ a + b * x
            x_mean = float(np.mean(x))
            y_mean = float(np.mean(y))
            denom = float(np.sum((x - x_mean) ** 2))
            if denom < 1e-12:
                continue
            b = float(np.sum((x - x_mean) * (y - y_mean)) / denom)
            a = y_mean - b * x_mean
            pred = a + b * x
            ss_res = float(np.sum((y - pred) ** 2))
            ss_tot = float(np.sum((y - y_mean) ** 2))
            if ss_tot < 1e-12:
                continue
            r2 = 1.0 - (ss_res / ss_tot)
            if r2 < 0.9999:
                continue

            max_err = float(np.max(np.abs(y - pred)))
            dec = max(_infer_decimals(vals_a[:n]), _infer_decimals(vals_b[:n]))
            tol = 0.55 * (10.0 ** (-dec)) + 1e-6
            if max_err > tol:
                continue

            # Classify relation
            if abs(b - 1.0) < 1e-4 and abs(a) < tol:
                relation = "exact"
            elif abs(b - 1.0) < 1e-4:
                relation = "shifted"
            else:
                relation = "affine"

            # Ignore trivial unit conversions (e.g. exact *100 percentage or *1000 unit scale) on the SAME sheet
            if sheet_a == sheet_b and relation == "affine" and abs(a) < tol:
                if any(abs(abs(b) - f) < 1e-3 for f in (0.001, 0.01, 0.1, 10.0, 100.0, 1000.0)):
                    continue

            recipe = (
                "import numpy as np\n"
                f"x = np.array({vals_a[:n]!r}, dtype=float)\n"
                f"y = np.array({vals_b[:n]!r}, dtype=float)\n"
                f"a, b = {a:.10f}, {b:.10f}\n"
                "pred = a + b * x\n"
                "r2 = 1.0 - float(np.sum((y - pred)**2) / np.sum((y - np.mean(y))**2))\n"
                "max_err = float(np.max(np.abs(y - pred)))\n"
                f"assert r2 >= 0.9999 and max_err <= {tol + 1e-6:.10f}, f'r2={{r2}}, err={{max_err}}'\n"
                f"print(f'VERIFIED {relation} duplicate series (n={n}): r2={{r2:.8f}}, a={{a:.4f}}, b={{b:.4f}}, max_err={{max_err:.2e}}')\n"
            )
            matches.append(
                DuplicateMatch(
                    col_a=name_a,
                    col_b=name_b,
                    relation=relation,
                    length=n,
                    intercept_a=a,
                    slope_b=b,
                    r2=r2,
                    max_abs_error=max_err,
                    recipe=recipe,
                )
            )
    return matches


def duplicate_to_flag(m: DuplicateMatch, doi: str) -> dict[str, Any]:
    return {
        "kind": "synthetic-data",
        "claim": (
            f"Series '{m.col_a}' and '{m.col_b}' (n={m.length}) are {m.relation} duplicates "
            f"(y = {m.intercept_a:.4f} + {m.slope_b:.4f}*x, R²={m.r2:.6f}, max_err={m.max_abs_error:.2e})."
        ),
        "severity": "high",
        "source": f"{doi} :: Source Data '{m.col_a}' vs '{m.col_b}' (rows 0..{m.length - 1})",
        "detail": {
            "integrity": "conflicted",
            "impact": "high",
            "recomputed": {
                "statistic": f"In-workbook {m.relation} duplicate series check",
                "reported": f"Two distinct columns of length n={m.length}",
                "recomputed": f"y = {m.intercept_a:.4f} + {m.slope_b:.4f}*x, R²={m.r2:.6f}, max_err={m.max_abs_error:.2e}",
                "method": "Exact / shifted / affine OLS duplicate-block verification (monotonic & unit-scale filtered)",
                "recipe": m.recipe,
            },
        },
    }
