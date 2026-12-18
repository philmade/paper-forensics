"""Blacklight-style PRNG / Synthetic-Data Fingerprinting Detector.

Precomputes streams for common PRNGs (NumPy PCG64, NumPy MT19937, Python
random) across common seeds (0, 1, 42, 123, 1234, 2020..2026) and indexes
affine-invariant consecutive-difference ratios:

    r[i] = (x[i+2] - x[i+1]) / (x[i+1] - x[i])

Because r[i] cancels both shift `a` and scale `b` in `y = a + b * z`, a
rounded or sliced stream (`z[offset : offset + n]`) still produces matching
ratios. Candidate offsets are then verified by ordinary least-squares fit of
(a, b), exact decimal-rounding agreement, and chance-match probability.
"""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from typing import Any

import numpy as np

DEFAULT_SEEDS = (0, 1, 42, 123, 1234, 2020, 2021, 2022, 2023, 2024, 2025, 2026)
DEFAULT_STREAM_LEN = 2000


@dataclass
class PRNGMatch:
    column: str
    generator: str
    distribution: str
    seed: int
    offset: int
    length: int
    intercept_a: float
    slope_b: float
    max_abs_error: float
    inferred_decimals: int
    chance_match_p: float
    recipe: str


def _infer_decimals(values: list[float]) -> int:
    max_d = 0
    for v in values:
        s = f"{v:.10f}".rstrip("0")
        if "." in s:
            max_d = max(max_d, len(s.split(".")[1]))
    return min(max_d, 6)


def _generate_stream(generator: str, distribution: str, seed: int, length: int) -> np.ndarray:
    if generator == "numpy_pcg64":
        rng = np.random.default_rng(seed)
        if distribution == "normal":
            return rng.standard_normal(length)
        return rng.random(length)
    if generator == "numpy_mt19937":
        rs = np.random.RandomState(seed)
        if distribution == "normal":
            return rs.standard_normal(length)
        return rs.random_sample(length)
    if generator == "python_random":
        pr = random.Random(seed)
        if distribution == "normal":
            return np.array([pr.gauss(0.0, 1.0) for _ in range(length)], dtype=np.float64)
        return np.array([pr.random() for _ in range(length)], dtype=np.float64)
    raise ValueError(f"Unknown generator: {generator}")


def _ratio_bucket(arr: np.ndarray, idx: int, quant: float = 20.0) -> int | None:
    d1 = float(arr[idx + 1] - arr[idx])
    d2 = float(arr[idx + 2] - arr[idx + 1])
    if abs(d1) < 1e-6:
        return None
    r = d2 / d1
    if not math.isfinite(r) or abs(r) > 50.0:
        return None
    return int(round(r * quant))


class PRNGIndex:
    """In-memory affine-invariant PRNG ratio index."""

    def __init__(
        self,
        seeds: tuple[int, ...] = DEFAULT_SEEDS,
        stream_len: int = DEFAULT_STREAM_LEN,
        generators: tuple[tuple[str, str], ...] = (
            ("numpy_pcg64", "normal"),
            ("numpy_pcg64", "uniform"),
            ("numpy_mt19937", "normal"),
            ("numpy_mt19937", "uniform"),
            ("python_random", "normal"),
        ),
    ) -> None:
        self.stream_len = stream_len
        self.streams: dict[tuple[str, str, int], np.ndarray] = {}
        # Map (bucket_i, bucket_i+1) -> list[(gen, dist, seed, offset)]
        self.index: dict[tuple[int, int], list[tuple[str, str, int, int]]] = {}
        for gen, dist in generators:
            for seed in seeds:
                arr = _generate_stream(gen, dist, seed, stream_len)
                self.streams[(gen, dist, seed)] = arr
                for i in range(0, stream_len - 4):
                    b0 = _ratio_bucket(arr, i)
                    b1 = _ratio_bucket(arr, i + 1)
                    if b0 is not None and b1 is not None:
                        self.index.setdefault((b0, b1), []).append((gen, dist, seed, i))

    def scan_series(
        self,
        column: str,
        values: list[float],
        min_length: int = 8,
    ) -> PRNGMatch | None:
        if len(values) < min_length or len(set(values)) < 6:
            return None
        y = np.asarray(values, dtype=np.float64)
        if not np.all(np.isfinite(y)) or float(np.std(y)) < 1e-9:
            return None

        decimals = _infer_decimals(values)
        tol = 0.55 * (10.0 ** (-decimals)) + 1e-9

        # Probe the first valid consecutive pair of ratios (and nearby bucket ±1 for rounding)
        candidates: set[tuple[str, str, int, int]] = set()
        for start in range(0, min(6, len(y) - 4)):
            b0 = _ratio_bucket(y, start)
            b1 = _ratio_bucket(y, start + 1)
            if b0 is None or b1 is None:
                continue
            for db0 in (-1, 0, 1):
                for db1 in (-1, 0, 1):
                    hits = self.index.get((b0 + db0, b1 + db1))
                    if hits:
                        for gen, dist, seed, idx in hits:
                            off = idx - start
                            if 0 <= off and off + len(y) <= self.stream_len:
                                candidates.add((gen, dist, seed, off))
            if candidates:
                break

        best: PRNGMatch | None = None
        for gen, dist, seed, off in candidates:
            z = self.streams[(gen, dist, seed)][off : off + len(y)]
            # Ordinary least-squares fit: y ≈ a + b * z
            z_mean = float(np.mean(z))
            y_mean = float(np.mean(y))
            denom = float(np.sum((z - z_mean) ** 2))
            if denom < 1e-12:
                continue
            b = float(np.sum((z - z_mean) * (y - y_mean)) / denom)
            a = y_mean - b * z_mean
            # Signal-to-rounding-noise guard: reject tiny slopes that collapse inside ±tol
            if abs(b) < 4.0 * tol:
                continue
            pred = a + b * z
            ss_res = float(np.sum((y - pred) ** 2))
            ss_tot = float(np.sum((y - y_mean) ** 2))
            r2 = 1.0 - (ss_res / max(ss_tot, 1e-12))
            if r2 < 0.999:
                continue
            max_err = float(np.max(np.abs(pred - y)))
            if max_err <= tol:
                # Conservative chance-match probability:
                # each independent point beyond the 2 fitted parameters must fall inside ±tol
                span = max(float(np.max(y) - np.min(y)), 1e-6)
                p_single = min(0.5, (2.0 * tol) / span)
                chance_p = float(p_single ** max(1, len(y) - 2))
                recipe = _build_recipe(gen, dist, seed, off, len(y), a, b, decimals, values[:10])
                match = PRNGMatch(
                    column=column,
                    generator=gen,
                    distribution=dist,
                    seed=seed,
                    offset=off,
                    length=len(y),
                    intercept_a=a,
                    slope_b=b,
                    max_abs_error=max_err,
                    inferred_decimals=decimals,
                    chance_match_p=chance_p,
                    recipe=recipe,
                )
                if best is None or match.max_abs_error < best.max_abs_error:
                    best = match
        return best


def _build_recipe(
    gen: str,
    dist: str,
    seed: int,
    offset: int,
    length: int,
    a: float,
    b: float,
    decimals: int,
    sample_values: list[float],
) -> str:
    if gen == "numpy_pcg64":
        gen_line = (
            f"rng = np.random.default_rng({seed})\n"
            f"z = rng.{'standard_normal' if dist == 'normal' else 'random'}({offset + length})[{offset}:{offset + length}]"
        )
    elif gen == "numpy_mt19937":
        gen_line = (
            f"rs = np.random.RandomState({seed})\n"
            f"z = rs.{'standard_normal' if dist == 'normal' else 'random_sample'}({offset + length})[{offset}:{offset + length}]"
        )
    else:
        fn = "pr.gauss(0.0, 1.0)" if dist == "normal" else "pr.random()"
        gen_line = (
            f"import random\npr = random.Random({seed})\n"
            f"z = np.array([{fn} for _ in range({offset + length})])[{offset}:{offset + length}]"
        )
    return (
        "import numpy as np\n"
        f"{gen_line}\n"
        f"a, b = {a:.10f}, {b:.10f}\n"
        f"pred = np.round(a + b * z, {decimals})\n"
        f"observed_head = np.array({sample_values!r})\n"
        f"max_err = float(np.max(np.abs(pred[:len(observed_head)] - observed_head)))\n"
        f"assert max_err <= {0.55 * (10.0 ** (-decimals)) + 1e-6:.10f}, f'mismatch: {{max_err}}'\n"
        "print(f'VERIFIED PRNG match: max_err={max_err:.6g}')\n"
    )


def match_to_flag(match: PRNGMatch, doi: str) -> dict[str, Any]:
    return {
        "kind": "synthetic-data",
        "claim": (
            f"Column '{match.column}' matches {match.generator} ({match.distribution}, "
            f"seed={match.seed}, offset={match.offset}) under affine transform "
            f"{match.intercept_a:.4f} + {match.slope_b:.4f}*z (max error {match.max_abs_error:.2e}, "
            f"chance p≈{match.chance_match_p:.2e})."
        ),
        "severity": "high",
        "source": f"{doi} :: Source Data column '{match.column}' rows 0..{match.length - 1}",
        "detail": {
            "integrity": "conflicted",
            "impact": "high",
            "recomputed": {
                "statistic": f"PRNG affine match ({match.generator}/{match.distribution})",
                "reported": f"n={match.length} experimental values (decimals={match.inferred_decimals})",
                "recomputed": (
                    f"seed={match.seed}, offset={match.offset}, "
                    f"y={match.intercept_a:.4f}+{match.slope_b:.4f}*z, max_err={match.max_abs_error:.2e}"
                ),
                "ci": f"chance_match_p={match.chance_match_p:.2e}",
                "method": "Blacklight affine-invariant ratio index + OLS fit + rounding verification",
                "recipe": match.recipe,
            },
        },
    }
