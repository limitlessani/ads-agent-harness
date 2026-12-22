"""Run every rule-based arm over many seeds in parallel: python3 -m harness.baselines 1 2 3"""

import sys
from concurrent.futures import ProcessPoolExecutor
from . import loop, policies


def job(a):
    return a, loop.run(*a)


def run_all(seeds, arms=None):
    jobs = [(arm, s) for s in seeds for arm in (arms or policies.RULES)]
    with ProcessPoolExecutor(6) as ex:
        return dict(ex.map(job, jobs))


if __name__ == "__main__":
    seeds = [int(x) for x in sys.argv[1:]] or [1]
    out = run_all(seeds)
    for s in seeds:
        print(
            s,
            {
                arm: {k[:3]: round(v["expected"] / 1000) for k, v in loop.totals(out[arm, s]).items()}
                | {"ALL": round(sum(v["expected"] for v in loop.totals(out[arm, s]).values()) / 1000)}
                for arm in policies.RULES
            },
        )
