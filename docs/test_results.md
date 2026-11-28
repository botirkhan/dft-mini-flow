# Test results (xsim)

20/20 cases passed. Runtime 916.6 s.

## ATPG

- 2164 gates, 112 scan flops (1 chain), 4624 stuck-at faults
- 48 patterns, 5537 test cycles
- Fault coverage 99.98%, test coverage 100.00% (1 proven untestable, 0 aborted)

Full table: [atpg_report.md](atpg_report.md)

## flow

| Case | Result | Time (s) | Details |
|---|---|---:|---|
| synth_scan_atpg | PASS | 8.9 | fault_coverage=99.98, test_coverage=100.0, patterns=48 |

## equiv

| Case | Result | Time (s) | Details |
|---|---|---:|---|
| seed1 | PASS | 5.2 | seed=1, cycles=20000, results=14840, checks=839598, mismatches=0 |
| seed2 | PASS | 4.2 | seed=2, cycles=20000, results=14780, checks=839758, mismatches=0 |
| seed3 | PASS | 4.2 | seed=3, cycles=20000, results=14777, checks=839758, mismatches=0 |
| seed4 | PASS | 4.5 | seed=4, cycles=20000, results=14733, checks=839718, mismatches=0 |

## scan

| Case | Result | Time (s) | Details |
|---|---|---:|---|
| pattern_replay | PASS | 5.3 | patterns=48, chain=112, checks=7408, mismatches=0 |
| fault_injection | PASS | 757.0 | injected=4624, detected=4623, predicted=4623, agree=4624, disagree=0 |

## tap

| Case | Result | Time (s) | Details |
|---|---|---:|---|
| seed1 | PASS | 3.6 | seed=1, checks=5920, errors=0, arcs=32 |
| seed2 | PASS | 2.5 | seed=2, checks=5797, errors=0, arcs=32 |
| seed3 | PASS | 2.5 | seed=3, checks=5629, errors=0, arcs=32 |
| seed4 | PASS | 2.5 | seed=4, checks=5535, errors=0, arcs=32 |

## mbist

| Case | Result | Time (s) | Details |
|---|---|---:|---|
| march_c_campaign | PASS | 19.1 | seed=1, cycles=3202, ff_fail=0, injected=5196, escapes=0 |

| Memory fault class | Injected | Detected |
|---|---:|---:|
| SAF | 2048 | 2048 |
| TF | 2048 | 2048 |
| CF | 600 | 600 |
| CFW | 300 | 300 |
| AF | 200 | 200 |

