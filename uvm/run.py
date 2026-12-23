#!/usr/bin/env python3
"""Run the testbench on the unchanged generated block and print the coverage.

Exit 0 only if no check fails and every coverage bin is hit.
"""
import argparse
import sys

from sim import simulate


def main():
    args = argparse.ArgumentParser(description=__doc__)
    args.add_argument("maps", nargs="*", default=["timer", "gpio"], help="regforge maps")
    args.add_argument("--seed", type=int, default=1)
    args.add_argument("--transfers", type=int, default=2000)
    opts = args.parse_args()
    good = True
    for name in opts.maps:
        report = simulate(name, f"run_{name}", seed=opts.seed, transfers=opts.transfers)
        cov = report["coverage"]
        print(f"{name}: {report['transfers']} transfers, {len(report['checks'])} checks failed, "
              f"coverage {cov['hit']} of {cov['total']} bins, "
              f"last new bin at transfer {cov['first_hit'][-1]}")
        for group, (hit, total) in cov["groups"].items():
            print(f"    {group:<14} {hit:>3} of {total}")
        for missed in cov["missed"]:
            print(f"    MISSED {missed}")
        for check, info in report["checks"].items():
            print(f"    FAIL {check}: {info['message']} (transfer {info['transfer']})")
        good &= not report["checks"] and cov["hit"] == cov["total"]
    return 0 if good else 1


if __name__ == "__main__":
    sys.exit(main())
