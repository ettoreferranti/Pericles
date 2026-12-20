# Milestones

The traceability check (REQ-NFR-007) treats every requirement in a milestone marked **done** as one that must have linked tests.

| Milestone | Title | Done |
|-----------|-------|------|
| M0 | Foundations | yes |
| M1 | Headless sim | yes |
| M2 | LLM minds | yes |
| M3 | Society | no |
| M4 | Experiments | no |
| M5 | Viewer | no |

Notes:
- M3e (intention minds: REQ-AGT-013, REQ-AGT-014, REQ-EXP-013, ADR-0026) is part of M3 and is done when those requirements have passing tests.
  After the second live check (ADR-0026) REQ-AGT-014 and REQ-EXP-013 are Implemented; REQ-AGT-013 stays Accepted until the menu leaves out meeting proposals the engine refuses and gather jobs out of reach, so M3e is not yet done.
  After the third live check (ADR-0026) the meeting, gather and `give` gaps are closed; REQ-AGT-013 stays Accepted until `take`'s store and item values are filtered too, so M3e is not yet done.
  After Task 15d (take's store and item values filtered, `681873a`) and the final-review fix wave, all M3e requirements (REQ-AGT-013, REQ-AGT-014, REQ-EXP-013) are Implemented, so M3e is done. M3 itself is not done: M3f remains.
- M3f is the remaining society work (ban and exile, tax and quota hooks, the LLM judge, the full society prompt), moved from the old M3e.
  M3f was narrowed to the tax and quota hooks (REQ-SOC-008, REQ-EXP-014, ADR-0027); both are Implemented, so M3f is done. In its live check no tax was proposed, so the spec's pass rule was not met; on 2026-12-18 the user chose to record that and close M3f, carrying the behaviour goal (villagers setting a tax) to M3g; that behaviour, ban and exile, the LLM judge and the full society prompt move to M3g. M3 is not done.
