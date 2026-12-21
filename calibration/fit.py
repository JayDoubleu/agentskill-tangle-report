#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Fit the tangle score constants to the blind panel.

Usage: python3 fit.py panel.json RUNS_DIR

RUNS_DIR holds one folder per repo (named as in panel.json) with the tangle.json of a default run at the panel commit.
Prints the error of the scores in the runs (made with the constants in tangle_report.py) against the panel median,
then a grid search with leave-one-out cross-validation, then the same search with a weight by absolute cycle size only.
Standard library only.
"""
import itertools, json, math, os, statistics, sys

panel_path, runs = sys.argv[1], sys.argv[2]
rows = []
for entry in json.load(open(panel_path)):
    d = json.load(open(os.path.join(runs, entry["repo"], "tangle.json")))
    s = d["summary"]
    rows.append({"repo": entry["repo"], "y": statistics.median(r["rating"] for r in entry["ratings"]),
                 "N": max(1, s["connected_files"]), "E": max(1, s["deps"]),
                 "cycles": [(len(c["files"]), len(c["cut"]), c["component_files"]) for c in d["cycles"]],
                 "now": s["score"]})


MIN_DEPS = 200   # the floor on internal dependencies in the cuts part


def score(r, w, s_cycles, s_cuts, size_scale, share):
    g = lambda n, comp: 1 - math.exp(-(n - 1) / min(size_scale, share * comp))
    x1 = sum(n * g(n, comp) for n, _, comp in r["cycles"]) / r["N"]
    x2 = sum(c * g(n, comp) for n, c, comp in r["cycles"]) / max(r["E"], MIN_DEPS)
    return 1 + 9 * (w * x1 / (x1 + s_cycles) + (1 - w) * x2 / (x2 + s_cuts))


def rmse(errors):
    return math.sqrt(sum(e * e for e in errors) / len(errors))


def ranks(v):
    order = sorted(range(len(v)), key=lambda i: v[i])
    out = [0.0] * len(v)
    i = 0
    while i < len(v):
        j = i
        while j + 1 < len(v) and v[order[j + 1]] == v[order[i]]:
            j += 1
        for k in range(i, j + 1):
            out[order[k]] = (i + j) / 2
        i = j + 1
    return out


def spearman(a, b):
    ra, rb = ranks(a), ranks(b)
    ma, mb = sum(ra) / len(ra), sum(rb) / len(rb)
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    return cov / math.sqrt(sum((x - ma) ** 2 for x in ra) * sum((y - mb) ** 2 for y in rb))


print("score in the runs against the panel median:")
for r in rows:
    print(f"  {r['repo']:10} panel {r['y']:5}  score {r['now']:4}")
errors = [r["now"] - r["y"] for r in rows]
worst_now = max(rows, key=lambda r: abs(r["now"] - r["y"]))
with_cycles = [r for r in rows if r["cycles"]]
print(f"RMSE {rmse(errors):.2f}, mean absolute error {sum(map(abs, errors)) / len(errors):.2f}, "
      f"worst {abs(worst_now['now'] - worst_now['y']):.2f} ({worst_now['repo']}), "
      f"Spearman {spearman([r['now'] for r in rows], [r['y'] for r in rows]):.3f} on all, "
      f"{spearman([r['now'] for r in with_cycles], [r['y'] for r in with_cycles]):.3f} on the "
      f"{len(with_cycles)} repos with cycles")

grid = list(itertools.product([0.5, 0.55, 0.6, 0.65], [0.2, 0.25, 0.3, 0.35, 0.4],
                              [0.00015, 0.0002, 0.0003, 0.0004], [60, 80, 100], [1, 2, 4]))
best = min(grid, key=lambda p: sum((score(r, *p) - r["y"]) ** 2 for r in rows))
print("best constants on the grid (cycles weight, cycles scale, cuts scale, cycle size scale, component share):", best,
      f"RMSE {rmse([score(r, *best) - r['y'] for r in rows]):.2f}")


def leave_one_out(grid):
    """Fit on all repos but one, predict that one, for each repo in turn."""
    errors = []
    for i in range(len(rows)):
        train = rows[:i] + rows[i + 1:]
        p = min(grid, key=lambda q: sum((score(r, *q) - r["y"]) ** 2 for r in train))
        errors.append(score(rows[i], *p) - rows[i]["y"])
    return errors


loo = leave_one_out(grid)
worst = max(range(len(rows)), key=lambda i: abs(loo[i]))
print(f"leave-one-out RMSE {rmse(loo):.2f}, worst {abs(loo[worst]):.2f} ({rows[worst]['repo']})")

# The same search with a weight that uses the absolute cycle size only (no component share).
absolute = [p[:4] + (math.inf,) for p in grid if p[4] == grid[0][4]]
print(f"leave-one-out RMSE with the weight by absolute cycle size only: {rmse(leave_one_out(absolute)):.2f}")
