"""Tests for Cynical Study Design & Statistical Tricks + Counterfactual Recipes."""

from __future__ import annotations

from engine.detectors.design_tricks import audit_design_tricks
from engine.store import verify_recipe


def test_case_counting_window_reclassified_as_unvaccinated() -> None:
    text = (
        "Participants who tested positive were classified as unvaccinated within 14 days "
        "after the first vaccine dose. Vaccine effectiveness was 62%."
    )
    assumptions, flags = audit_design_tricks(text)
    assert any(a["category"] == "window-definition" for a in assumptions)
    assert len(flags) == 1
    assert flags[0]["kind"] == "design-trick"
    ok, out = verify_recipe(flags[0]["detail"]["recomputed"]["recipe"])
    assert ok, out
    assert "VERIFIED reclassified_as_unvaccinated" in out


def test_case_counting_window_symmetric_control_is_clean() -> None:
    text = (
        "Cases occurring within 14 days after injection were excluded in both arms using a "
        "matched index date in the placebo control group."
    )
    _, flags = audit_design_tricks(text)
    assert len(flags) == 0


def test_run_in_washout_and_composite_padding() -> None:
    text = (
        "After a 4-week active run-in period during which intolerant and non-adherent patients "
        "were excluded prior to randomization, subjects were assigned to drug or placebo. "
        "The composite primary endpoint combined asymptomatic PCR-positive infection and hospitalization."
    )
    _, flags = audit_design_tricks(text)
    assert len(flags) == 2
    assert all(f["kind"] == "design-trick" for f in flags)
