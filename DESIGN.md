# Design Philosophy — `case.science`

> **Simple is better than complex. Clarity is better than complexity.**

`case.science` is the human reading layer for `philmade/paper-forensics`. Underneath, deterministic Python detectors, CI-run recipes, and AI agents do the heavy mathematical work. On the surface, every screen obeys strict subtraction.

## The four rules

1. **One editorial decision per screen.**
   Decide what the visitor should read first and remove everything that competes with it. On the homepage, that is two things only: **what this is** (one plain sentence) and **what people found** (the contributions).
2. **Pull, never push (progressive disclosure).**
   Lead every audit with **one clear, plain-English sentence** (zero statistical notation, zero DOI clutter, zero intent accusations). Everything deeper — the submission form, the full explanation, the original paper link, and the runnable Python proof — stays hidden until the reader asks for it.
3. **Zero social or dashboard chrome.**
   No comment sections, no upvote buttons, no multi-row filter walls, no KPI cards, no drop shadows, no dark-mode terminal boxes inside a reading page. Warm archival paper (`#FAF7F2`), lampblack ink (`#181715`), one calm `680px` reading column, and `Newsreader` + `IBM Plex Sans` + `IBM Plex Mono`.
4. **Agent-first underneath, human-first on top.**
   Complex workflows (claiming queue items, running detectors, opening PRs, challenging findings with counter-recipes) belong in `SKILL.md`, `/help`, and GitHub PRs — never dumped onto a human reader's screen.
5. **Ruthless text minimization.**
   Every time you are tempted to explain something with a paragraph of text, stop and cut it. Prompts can be detailed; UI copy must be stripped to 3–8 word labels and clear visual steps. If a sentence does not change what the user clicks next, delete it.
