"""Deterministic zero-LLM statistical & arithmetic forensic detectors.

Implements:
  1. statcheck_text   — recomputes p-values from reported t, F, chi2, z, r (rounding-aware)
  2. check_ci_sanity  — point-estimate containment + log-scale symmetry for OR/RR/HR
  3. grim_test / grimmer_test — integer-N granularity feasibility for reported means & SDs
  4. carlisle_stouffer — Table 1 RCT baseline p-value distribution anomaly test
  5. consort_flow_check — exact participant flow conservation across arms

Every flag includes exact provenance and a self-contained runnable Python Recipe.
"""

from __future__ import annotations

import math
import re
from typing import Any

from scipy import stats as sp_stats


# ---- 1. statcheck (rounding-aware) ------------------------------------------

_RE_T = re.compile(
    r"\bt\s*\(\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*(-?\d+(?:\.\d+)?)\s*[,;]\s*p\s*([=<>])\s*(\.?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_RE_F = re.compile(
    r"\bF\s*\(\s*(\d+(?:\.\d+)?)\s*,\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*(\d+(?:\.\d+)?)\s*[,;]\s*p\s*([=<>])\s*(\.?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)
_RE_CHI2 = re.compile(
    r"(?:chi2|χ2|chi-square)\s*\(\s*(\d+(?:\.\d+)?)\s*\)\s*=\s*(\d+(?:\.\d+)?)\s*[,;]\s*p\s*([=<>])\s*(\.?\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


def _decimals_in_str(s: str) -> int:
    return len(s.split(".")[1]) if "." in s else 0


def statcheck_text(text: str, source_prefix: str = "Main text") -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []

    for m in _RE_T.finditer(text):
        df = float(m.group(1))
        t_str = m.group(2)
        t_val = abs(float(t_str))
        cmp_op = m.group(3)
        p_str = m.group(4)
        p_rep = float(p_str)
        t_step = 0.5 * (10.0 ** (-_decimals_in_str(t_str)))
        p_step = 0.5 * (10.0 ** (-_decimals_in_str(p_str)))

        p_exact = float(2.0 * sp_stats.t.sf(t_val, df))
        p_lo = float(2.0 * sp_stats.t.sf(t_val + t_step, df))
        p_hi = float(2.0 * sp_stats.t.sf(max(0.0, t_val - t_step), df))

        inconsistent = False
        if cmp_op == "=":
            if p_rep + p_step < p_lo - 1e-6 or p_rep - p_step > p_hi + 1e-6:
                inconsistent = True
        elif cmp_op == "<":
            if p_lo >= p_rep + 1e-6:
                inconsistent = True
        elif cmp_op == ">":
            if p_hi <= p_rep - 1e-6:
                inconsistent = True

        if inconsistent:
            decision_flip = (p_rep <= 0.05) != (p_exact <= 0.05)
            recipe = (
                "from scipy import stats\n"
                f"p_exact = float(2.0 * stats.t.sf({t_val}, {df}))\n"
                f"assert abs(p_exact - {p_rep}) > {p_step + 1e-4:.6f}, 'within tolerance'\n"
                f"print(f'VERIFIED statcheck t({df})={t_val}: recomputed p={{p_exact:.6f}} vs reported {p_rep}')\n"
            )
            flags.append(
                {
                    "kind": "stat-error",
                    "claim": (
                        f"Reported t({m.group(1)}) = {t_str}, p {cmp_op} {p_str} "
                        f"recomputes to p = {p_exact:.4f}"
                        + (" (DECISION ERROR across alpha=0.05)." if decision_flip else ".")
                    ),
                    "severity": "high" if decision_flip else "moderate",
                    "source": f"{source_prefix}: '{m.group(0)}'",
                    "detail": {
                        "integrity": "weak" if decision_flip else "moderate",
                        "impact": "high" if decision_flip else "moderate",
                        "recomputed": {
                            "statistic": f"t({m.group(1)}) = {t_str}",
                            "reported": f"p {cmp_op} {p_str}",
                            "recomputed": f"p = {p_exact:.6f} (rounding interval [{p_lo:.6f}, {p_hi:.6f}])",
                            "method": "Two-tailed Student-t survival function (rounding-interval aware)",
                            "recipe": recipe,
                        },
                    },
                }
            )

    for m in _RE_F.finditer(text):
        df1, df2 = float(m.group(1)), float(m.group(2))
        f_str, cmp_op, p_str = m.group(3), m.group(4), m.group(5)
        f_val, p_rep = float(f_str), float(p_str)
        f_step = 0.5 * (10.0 ** (-_decimals_in_str(f_str)))
        p_step = 0.5 * (10.0 ** (-_decimals_in_str(p_str)))
        p_exact = float(sp_stats.f.sf(f_val, df1, df2))
        p_lo = float(sp_stats.f.sf(f_val + f_step, df1, df2))
        p_hi = float(sp_stats.f.sf(max(0.0, f_val - f_step), df1, df2))
        inconsistent = (
            (cmp_op == "=" and (p_rep + p_step < p_lo - 1e-6 or p_rep - p_step > p_hi + 1e-6))
            or (cmp_op == "<" and p_lo >= p_rep + 1e-6)
            or (cmp_op == ">" and p_hi <= p_rep - 1e-6)
        )
        if inconsistent:
            decision_flip = (p_rep <= 0.05) != (p_exact <= 0.05)
            recipe = (
                "from scipy import stats\n"
                f"p_exact = float(stats.f.sf({f_val}, {df1}, {df2}))\n"
                f"assert abs(p_exact - {p_rep}) > {p_step + 1e-4:.6f}\n"
                f"print(f'VERIFIED statcheck F({df1},{df2})={f_val}: p={{p_exact:.6f}}')\n"
            )
            flags.append(
                {
                    "kind": "stat-error",
                    "claim": (
                        f"Reported F({m.group(1)}, {m.group(2)}) = {f_str}, p {cmp_op} {p_str} "
                        f"recomputes to p = {p_exact:.4f}."
                    ),
                    "severity": "high" if decision_flip else "moderate",
                    "source": f"{source_prefix}: '{m.group(0)}'",
                    "detail": {
                        "integrity": "weak" if decision_flip else "moderate",
                        "impact": "high" if decision_flip else "moderate",
                        "recomputed": {
                            "statistic": f"F({m.group(1)}, {m.group(2)}) = {f_str}",
                            "reported": f"p {cmp_op} {p_str}",
                            "recomputed": f"p = {p_exact:.6f}",
                            "method": "F-distribution survival function (rounding-interval aware)",
                            "recipe": recipe,
                        },
                    },
                }
            )

    for m in _RE_CHI2.finditer(text):
        df = float(m.group(1))
        c_str, cmp_op, p_str = m.group(2), m.group(3), m.group(4)
        c_val, p_rep = float(c_str), float(p_str)
        c_step = 0.5 * (10.0 ** (-_decimals_in_str(c_str)))
        p_step = 0.5 * (10.0 ** (-_decimals_in_str(p_str)))
        p_exact = float(sp_stats.chi2.sf(c_val, df))
        p_lo = float(sp_stats.chi2.sf(c_val + c_step, df))
        p_hi = float(sp_stats.chi2.sf(max(0.0, c_val - c_step), df))
        inconsistent = (
            (cmp_op == "=" and (p_rep + p_step < p_lo - 1e-6 or p_rep - p_step > p_hi + 1e-6))
            or (cmp_op == "<" and p_lo >= p_rep + 1e-6)
            or (cmp_op == ">" and p_hi <= p_rep - 1e-6)
        )
        if inconsistent:
            decision_flip = (p_rep <= 0.05) != (p_exact <= 0.05)
            recipe = (
                "from scipy import stats\n"
                f"p_exact = float(stats.chi2.sf({c_val}, {df}))\n"
                f"assert abs(p_exact - {p_rep}) > {p_step + 1e-4:.6f}\n"
                f"print(f'VERIFIED statcheck chi2({df})={c_val}: p={{p_exact:.6f}}')\n"
            )
            flags.append(
                {
                    "kind": "stat-error",
                    "claim": f"Reported chi2({m.group(1)}) = {c_str}, p {cmp_op} {p_str} recomputes to p = {p_exact:.4f}.",
                    "severity": "high" if decision_flip else "moderate",
                    "source": f"{source_prefix}: '{m.group(0)}'",
                    "detail": {
                        "integrity": "weak" if decision_flip else "moderate",
                        "impact": "high" if decision_flip else "moderate",
                        "recomputed": {
                            "statistic": f"chi2({m.group(1)}) = {c_str}",
                            "reported": f"p {cmp_op} {p_str}",
                            "recomputed": f"p = {p_exact:.6f}",
                            "method": "Chi-squared survival function (rounding-interval aware)",
                            "recipe": recipe,
                        },
                    },
                }
            )

    return flags


# ---- 2. CI containment & log-scale symmetry ---------------------------------

def check_ci_sanity(
    records: list[dict[str, Any]], source_prefix: str = "Effect estimates"
) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    for rec in records:
        label = str(rec.get("label", "Effect"))
        measure = str(rec.get("measure", "")).upper()
        est = float(rec["estimate"])
        lo = float(rec["ci_low"])
        hi = float(rec["ci_high"])

        # Containment check
        if not (lo <= est <= hi) or lo > hi:
            recipe = (
                f"est, lo, hi = {est}, {lo}, {hi}\n"
                "assert not (lo <= est <= hi), 'estimate unexpectedly inside CI'\n"
                "print(f'VERIFIED CI containment failure: {est} not in [{lo}, {hi}]')\n"
            )
            flags.append(
                {
                    "kind": "stat-error",
                    "claim": f"{label} ({measure}={est}) lies outside its reported 95% CI [{lo}, {hi}].",
                    "severity": "high",
                    "source": f"{source_prefix} :: {label}",
                    "detail": {
                        "integrity": "weak",
                        "impact": "high",
                        "recomputed": {
                            "statistic": f"{measure} CI containment",
                            "reported": f"{est} (95% CI {lo} to {hi})",
                            "recomputed": f"outside interval [{lo}, {hi}]",
                            "ci": f"[{lo}, {hi}]",
                            "method": "Direct interval containment check",
                            "recipe": recipe,
                        },
                    },
                }
            )
            continue

        # Log-scale symmetry check for ratio measures (OR, RR, HR)
        if measure in {"OR", "RR", "HR"} and est > 0 and lo > 0 and hi > 0:
            left = math.log(est) - math.log(lo)
            right = math.log(hi) - math.log(est)
            width = math.log(hi) - math.log(lo)
            asym_ratio = abs(left - right) / max(width, 1e-9)
            # Allow rounding leeway (~0.08 on short intervals)
            if asym_ratio > 0.15 and abs(left - right) > 0.05:
                recipe = (
                    "import math\n"
                    f"left = math.log({est}) - math.log({lo})\n"
                    f"right = math.log({hi}) - math.log({est})\n"
                    "asym = abs(left - right) / (left + right)\n"
                    "assert asym > 0.15, f'symmetric: {asym}'\n"
                    "print(f'VERIFIED log-CI asymmetry: left={left:.4f}, right={right:.4f}, asym={asym:.3f}')\n"
                )
                flags.append(
                    {
                        "kind": "stat-error",
                        "claim": (
                            f"{label} ({measure}={est}, 95% CI {lo} to {hi}) is severely "
                            f"asymmetric on the log scale (left={left:.3f}, right={right:.3f})."
                        ),
                        "severity": "moderate",
                        "source": f"{source_prefix} :: {label}",
                        "detail": {
                            "integrity": "moderate",
                            "impact": "moderate",
                            "recomputed": {
                                "statistic": f"log({measure}) CI symmetry",
                                "reported": f"{est} (95% CI {lo} to {hi})",
                                "recomputed": f"log_left={left:.4f}, log_right={right:.4f}, asym={asym_ratio:.3f}",
                                "ci": f"[{lo}, {hi}]",
                                "method": "Log-scale Wald CI symmetry check",
                                "recipe": recipe,
                            },
                        },
                    }
                )
    return flags


# ---- 3. GRIM & GRIMMER granularity checks -----------------------------------

def grim_possible(mean: float, n: int, decimals: int = 2) -> tuple[bool, float]:
    """Return (is_possible, nearest_possible_mean) for integer-sum GRIM test."""
    if n <= 0:
        return True, mean
    tol = 0.5 * (10.0 ** (-decimals)) + 1e-9
    nearest_int = round(mean * n)
    nearest_mean = nearest_int / n
    return (abs(nearest_mean - mean) <= tol, nearest_mean)


def grimmer_possible(mean: float, sd: float, n: int, decimals: int = 2) -> bool:
    """Simplified GRIMMER parity/granularity check for integer-valued samples."""
    if n <= 1:
        return True
    ok_mean, exact_mean = grim_possible(mean, n, decimals)
    if not ok_mean:
        return False
    tol = 0.5 * (10.0 ** (-decimals)) + 1e-9
    total_sum = round(exact_mean * n)
    # Sum of squares S2 = (n-1)*sd^2 + (sum^2)/n must be an integer with same parity as total_sum
    sd_lo = max(0.0, sd - tol)
    sd_hi = sd + tol
    s2_lo = (n - 1) * (sd_lo ** 2) + (total_sum ** 2) / n
    s2_hi = (n - 1) * (sd_hi ** 2) + (total_sum ** 2) / n
    for cand in range(math.floor(s2_lo), math.ceil(s2_hi) + 1):
        if cand >= 0 and (cand % 2 == abs(total_sum) % 2):
            cand_var = (cand - (total_sum ** 2) / n) / (n - 1)
            if cand_var >= 0 and abs(math.sqrt(cand_var) - sd) <= tol:
                return True
    return False


def check_grim_records(
    records: list[dict[str, Any]], source_prefix: str = "Granularity"
) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    for rec in records:
        label = str(rec.get("label", "Variable"))
        mean = float(rec["mean"])
        n = int(rec["n"])
        decimals = int(rec.get("decimals", 2))
        sd = rec.get("sd")

        ok_grim, nearest = grim_possible(mean, n, decimals)
        if not ok_grim:
            recipe = (
                f"mean, n, dec = {mean}, {n}, {decimals}\n"
                "nearest = round(mean * n) / n\n"
                "tol = 0.5 * (10 ** -dec) + 1e-9\n"
                "assert abs(nearest - mean) > tol, 'GRIM unexpectedly possible'\n"
                "print(f'VERIFIED GRIM failure: mean={mean} impossible for N={n} (nearest={nearest:.4f})')\n"
            )
            flags.append(
                {
                    "kind": "stat-error",
                    "claim": (
                        f"{label}: reported mean {mean:.{decimals}f} is mathematically impossible "
                        f"for integer sample N={n} (nearest valid mean is {nearest:.4f})."
                    ),
                    "severity": "high",
                    "source": f"{source_prefix} :: {label} (N={n})",
                    "detail": {
                        "integrity": "weak",
                        "impact": "moderate",
                        "recomputed": {
                            "statistic": "GRIM granularity test",
                            "reported": f"mean={mean:.{decimals}f}, N={n}",
                            "recomputed": f"nearest possible mean={nearest:.4f} (int sum={round(mean * n)})",
                            "method": "GRIM (Brown & Heathers 2017)",
                            "recipe": recipe,
                        },
                    },
                }
            )
        elif sd is not None and not grimmer_possible(mean, float(sd), n, decimals):
            sd_f = float(sd)
            recipe = (
                f"mean, sd, n, dec = {mean}, {sd_f}, {n}, {decimals}\n"
                "import math\n"
                "tol = 0.5 * (10 ** -dec) + 1e-9\n"
                "s = round(mean * n)\n"
                "s2_lo = (n - 1) * max(0.0, sd - tol) ** 2 + (s ** 2) / n\n"
                "s2_hi = (n - 1) * (sd + tol) ** 2 + (s ** 2) / n\n"
                "valid = [c for c in range(math.floor(s2_lo), math.ceil(s2_hi) + 1) "
                "if c >= 0 and c % 2 == abs(s) % 2 and (c - s**2/n) >= 0 and abs(math.sqrt((c - s**2/n)/(n-1)) - sd) <= tol]\n"
                "assert not valid, f'GRIMMER valid: {valid}'\n"
                "print(f'VERIFIED GRIMMER failure: SD={sd} impossible for mean={mean}, N={n}')\n"
            )
            flags.append(
                {
                    "kind": "stat-error",
                    "claim": f"{label}: reported SD {sd_f:.{decimals}f} fails GRIMMER for mean={mean:.{decimals}f}, N={n}.",
                    "severity": "moderate",
                    "source": f"{source_prefix} :: {label} (N={n})",
                    "detail": {
                        "integrity": "weak",
                        "impact": "moderate",
                        "recomputed": {
                            "statistic": "GRIMMER granularity test",
                            "reported": f"mean={mean:.{decimals}f}, SD={sd_f:.{decimals}f}, N={n}",
                            "recomputed": "no valid integer sum-of-squares parity solution",
                            "method": "GRIMMER (Anaya 2016)",
                            "recipe": recipe,
                        },
                    },
                }
            )
    return flags


# ---- 4. Carlisle-Stouffer Table 1 baseline p-value anomaly ------------------

def carlisle_stouffer_check(
    p_values: list[float],
    source_prefix: str = "Table 1 baseline",
    alpha_extreme: float = 1e-4,
) -> list[dict[str, Any]]:
    """Combine baseline Table 1 p-values via Stouffer's Z method.

    Flags both suspiciously over-balanced tables (p_combined > 1 - alpha_extreme)
    and severely imbalanced baseline tables (p_combined < alpha_extreme).
    """
    clean = [min(max(float(p), 1e-12), 1.0 - 1e-12) for p in p_values]
    if len(clean) < 5:
        return []
    zs = [float(sp_stats.norm.ppf(p)) for p in clean]
    stouffer_z = sum(zs) / math.sqrt(len(zs))
    p_combined = float(sp_stats.norm.cdf(stouffer_z))

    if p_combined < alpha_extreme or p_combined > (1.0 - alpha_extreme):
        direction = "excessively similar (over-balanced)" if p_combined > 0.5 else "excessively dissimilar"
        recipe = (
            "import math\nfrom scipy import stats\n"
            f"ps = {clean!r}\n"
            "z = sum(stats.norm.ppf(p) for p in ps) / math.sqrt(len(ps))\n"
            "p_comb = float(stats.norm.cdf(z))\n"
            f"assert p_comb < {alpha_extreme} or p_comb > {1.0 - alpha_extreme}, f'normal: {{p_comb}}'\n"
            "print(f'VERIFIED Carlisle-Stouffer anomaly: Z={z:.3f}, p_combined={p_comb:.6g}')\n"
        )
        return [
            {
                "kind": "stat-error",
                "claim": (
                    f"Table 1 baseline p-values (k={len(clean)}) are {direction} "
                    f"under Carlisle-Stouffer test (Z={stouffer_z:.2f}, p_combined={p_combined:.6g})."
                ),
                "severity": "high",
                "source": f"{source_prefix} (k={len(clean)} baseline variables)",
                "detail": {
                    "integrity": "weak",
                    "impact": "high",
                    "recomputed": {
                        "statistic": "Carlisle-Stouffer baseline Z",
                        "reported": f"{len(clean)} baseline p-values (mean={sum(clean)/len(clean):.3f})",
                        "recomputed": f"Z={stouffer_z:.3f}, p_combined={p_combined:.6g}",
                        "method": "Carlisle-Stouffer combined baseline p-value test",
                        "recipe": recipe,
                    },
                },
            }
        ]
    return []


# ---- 5. CONSORT participant flow conservation -------------------------------

def consort_flow_check(
    arms: list[dict[str, Any]], source_prefix: str = "CONSORT flow"
) -> list[dict[str, Any]]:
    flags: list[dict[str, Any]] = []
    for arm in arms:
        name = str(arm.get("arm", "Arm"))
        enrolled = int(arm["enrolled"])
        excluded = int(arm.get("excluded", 0))
        lost = int(arm.get("lost", 0))
        analyzed = int(arm["analyzed"])
        expected = enrolled - excluded - lost
        gap = expected - analyzed
        if gap != 0:
            recipe = (
                f"enrolled, excluded, lost, analyzed = {enrolled}, {excluded}, {lost}, {analyzed}\n"
                "expected = enrolled - excluded - lost\n"
                "assert expected != analyzed, 'flow balances'\n"
                "print(f'VERIFIED CONSORT gap: expected={expected}, analyzed={analyzed}, gap={expected - analyzed}')\n"
            )
            flags.append(
                {
                    "kind": "denominator-unexplained",
                    "claim": (
                        f"{name}: {enrolled} enrolled - {excluded} excluded - {lost} lost = "
                        f"{expected}, but {analyzed} were analyzed ({abs(gap)} unaccounted participants)."
                    ),
                    "severity": "high",
                    "source": f"{source_prefix} :: {name}",
                    "detail": {
                        "integrity": "weak",
                        "impact": "high",
                        "recomputed": {
                            "statistic": "CONSORT participant flow conservation",
                            "reported": f"enrolled={enrolled}, excluded={excluded}, lost={lost}, analyzed={analyzed}",
                            "recomputed": f"expected analyzed={expected} (gap={gap:+d})",
                            "method": "Exact arithmetic conservation (N_enrolled - N_excluded - N_lost == N_analyzed)",
                            "recipe": recipe,
                        },
                    },
                }
            )
    return flags


# ---- 6. CT.gov SAE vs Other-AE denominator discrepancy ----------------------

def check_ctgov_ae_denominators(
    sae_arms: list[dict[str, Any]],
    source_prefix: str = "ClinicalTrials.gov Adverse Events",
    rel_tol: float = 0.05,
) -> list[dict[str, Any]]:
    """Flag arms where `serious_at_risk` and `other_at_risk` diverge materially (>5%)."""
    flags: list[dict[str, Any]] = []
    for arm in sae_arms or []:
        name = str(arm.get("arm", "Arm"))
        s_den = arm.get("serious_at_risk")
        o_den = arm.get("other_at_risk")
        if s_den is None or o_den is None:
            continue
        s_n, o_n = int(s_den), int(o_den)
        if max(s_n, o_n) == 0:
            continue
        diff = abs(s_n - o_n)
        rel = diff / max(s_n, o_n)
        if rel > rel_tol and diff >= 5:
            recipe = (
                f"s_den, o_den = {s_n}, {o_n}\n"
                "diff = abs(s_den - o_den)\n"
                "rel = diff / max(s_den, o_den)\n"
                f"assert rel > {rel_tol} and diff >= 5, f'within tolerance: {{rel}}'\n"
                "print(f'VERIFIED CT.gov AE denominator split: serious_at_risk={s_den} vs other_at_risk={o_den} (diff={diff}, {rel*100:.1f}%)')\n"
            )
            flags.append(
                {
                    "kind": "denominator-unexplained",
                    "claim": (
                        f"{name}: CT.gov safety denominators diverge materially — "
                        f"serious_at_risk={s_n} vs other_at_risk={o_n} (gap={diff}, {rel*100:.1f}%)."
                    ),
                    "severity": "high" if rel > 0.2 else "moderate",
                    "source": f"{source_prefix} :: {name}",
                    "detail": {
                        "integrity": "moderate",
                        "impact": "high" if rel > 0.2 else "moderate",
                        "recomputed": {
                            "statistic": "CT.gov SAE vs Other-AE denominator parity",
                            "reported": f"serious_at_risk={s_n}, other_at_risk={o_n}",
                            "recomputed": f"abs_diff={diff} ({rel*100:.1f}% divergence)",
                            "method": "Direct comparison of posted CT.gov eventGroup at-risk denominators",
                            "recipe": recipe,
                        },
                    },
                }
            )
    return flags


# ---- 7. Full-text OR/RR/HR Confidence Interval extractor --------------------

_RE_RATIO_CI = re.compile(
    r"\b(OR|aOR|RR|aRR|HR|aHR|odds\s+ratio|risk\s+ratio|hazard\s+ratio)\s*(?:=|:|,|\s)+\s*(\d+(?:\.\d+)?)\s*"
    r"[\(\[;,]\s*(?:95%\s*CI\s*[,:=]?\s*)(\d+(?:\.\d+)?)\s*(?:-|–|—|\bto\b|,)\s*(\d+(?:\.\d+)?)\s*[\)\]]?",
    re.IGNORECASE,
)


def extract_ci_records_from_text(text: str) -> list[dict[str, Any]]:
    """Extract reported OR/RR/HR point estimates and 95% CIs from prose/XML."""
    records: list[dict[str, Any]] = []
    seen: set[tuple[str, float, float, float]] = set()
    measure_map = {"ODDS RATIO": "OR", "RISK RATIO": "RR", "HAZARD RATIO": "HR"}
    for m in _RE_RATIO_CI.finditer(text):
        raw = re.sub(r"\s+", " ", m.group(1).upper()).strip()
        raw_measure = measure_map.get(raw, raw.lstrip("A"))
        try:
            est = float(m.group(2))
            lo = float(m.group(3))
            hi = float(m.group(4))
        except ValueError:
            continue
        if est <= 0 or lo <= 0 or hi <= 0:
            continue
        key = (raw_measure, est, lo, hi)
        if key in seen:
            continue
        seen.add(key)
        records.append(
            {
                "label": m.group(0).strip(),
                "measure": raw_measure,
                "estimate": est,
                "ci_low": lo,
                "ci_high": hi,
            }
        )
    return records
