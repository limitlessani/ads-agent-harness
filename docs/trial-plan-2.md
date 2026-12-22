# Trial plan: facts-only memory for ads (written before any of these runs)

**Question:** is memory better when it keeps results about ads but not conclusions?

**Change (`--arms facts`):** code records every ad's result for all three clients. The free-text lessons and playbook cover budgets and campaigns only. The current memory and the shared weekly data are unchanged.

**Smoke test:** three weeks on world 1, only to see that it runs and obeys the rules. No score from it counts.

**Trial:** worlds 34, 35 and 36, never used for anything. Current memory against facts-only memory, one run each, nine client pairs. No changes in between, and all three are reported.

**Measure:** profit added as a share of the truth-seeing buyer's, facts-only minus current. 90% interval from resampling worlds, then clients (same code as the first trial).

**Decision**
- interval above zero: adopt
- average above zero, interval includes zero: not adopted; reported as promising but unproven
- average at or below zero: rejected

**Why it should work, also checked:** replaying mixed decisions, the gain should come from ad choices, budget choices should be about level, and the worst client loss from ads should be smaller.
