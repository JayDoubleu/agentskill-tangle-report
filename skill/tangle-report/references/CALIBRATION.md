# Calibration of the tangle score

This file explains how the tangle score is calculated, how the constants were set, and where the score stops being reliable. The code that uses these constants is in `scripts/tangle_report.py` (`SCORE_MODEL`, `cycle_weight()` and `tangle_score()`).

## The formula

The score uses the file import graph in the default mode: imports that can run, at module level or inside functions. Type-only imports and imports in `__main__` blocks are left out. Tests are left out.

For each cycle (strongly connected component) of `n` files that needs `c` cuts to break, in a weakly connected component of `W` files:

```
weight(n, W) = 1 - exp(-(n - 1) / min(80, 2 * W))

cycles part  x1 = sum(n * weight) / connected files
cuts part    x2 = sum(c * weight) / max(internal dependencies, 200)

score = 1 + 9 * (0.55 * x1 / (x1 + 0.30) + 0.45 * x2 / (x2 + 0.0003))
```

A connected file is a file that imports, or is imported by, at least one other file in the repo. A component is a group of files that import each other directly or indirectly, in either direction. A cycle is a group of files that all reach each other through imports. A knot is a large cycle.

The weight makes small cycles count little in a big component. In a small component the same cycle counts more, because it holds more of the code around it:

| Cycle size | Weight in a component of 40 files or more | Weight in a 15-file component |
|---|---|---|
| 2 files | 0.01 | 0.03 |
| 5 files | 0.05 | 0.12 |
| 10 files | 0.11 | 0.26 |
| 15 files | 0.16 | 0.37 |
| 50 files | 0.46 | |
| 200 files | 0.92 | |

The two parts do different jobs:

- The cuts part rises fast. In a repo with a few thousand imports or fewer, one knot of 20 or more files gives most of the 4 points of this part. In a much bigger repo, the same knot gives less. A single pair of files in a cycle gives about 1.5 points in a 15-file component, and less in a bigger one. In a repo of only a few files, one pair can give 3 points, and the confidence label is then low.
- The cycles part rises slowly. It separates "tangled" from "badly tangled", because it grows with the share of the code that is inside big knots.

The floor of 200 dependencies in the cuts part is there for small repos. It reduces the cut density that one pair of files can give.

Bands: under 2.5 clean, under 4 mostly tidy, under 5.5 tangled in places, under 7 tangled, under 8.5 badly tangled, from 8.5 spaghetti.

**The real range is 1 to 8.9.** The cycles part approaches its limit only when every file is in one knot, and it cannot pass 0.77. The cuts part is already near its limit in a repo with a large knot. So a repo where every file sits in one large knot scores about 8.8. The panel gave no repo more than 8.5, so the fit had no reason to reach 10. Read 8.5 and above as the top band, not as "almost 9 out of 10".

Worked examples, from `tangle_score()`. In each example, all connected files are in one component:

| Shape | Score |
|---|---|
| One pair of files in a cycle, 14 connected files, 20 imports | 2.6 mostly tidy |
| One pair of files in a cycle, 300 connected files, 1,000 imports | 1.2 clean |
| A ring of 5 files, 10 connected files, 20 imports | 5.2 tangled in places |
| Every file in one knot: 15 connected files, 40 imports, 5 cuts | 7.7 badly tangled |
| A knot of 12 files with 4 cuts, 25 connected files, 40 imports | 6.0 tangled |
| A knot of 50 files with 20 cuts, 500 connected files, 2,000 imports | 5.5 tangled |
| A knot of 300 files with 250 cuts, 400 connected files, 3,000 imports | 8.5 spaghetti |
| Every file in one knot: 5,000 files, 30,000 imports, 3,000 cuts | 8.8 spaghetti |

## Why these parts and not others

An earlier version of the score, which this repository does not include, used files in cycles, blast radius and wrong-way dependencies between modules. It had three problems:

- The share of files in cycles and the blast radius were shares of all files, so they fell when files with no imports were added.
- The wrong-way part came from a module order that the script inferred from the folder layout. So a change to `--depth` alone could move the score.
- The curves saturated early, and the extractor counted type-only imports. So a repo with one small cycle and a repo that is mostly one knot got almost the same high score.

The current score keeps only measures that do not depend on the folder layout. These changes leave the score the same:

- adding files that have no internal imports;
- changing `--depth` or adding `--layers`;
- from 200 internal imports up, adding a second copy of the code or more independent services of the same shape.

These changes do move the score, by design:

- **Growth.** Both parts are densities, so new connected code without cycles lowers the score while the cycles stay the same. Compare the files in cycles, the largest cycle and the cuts before you call a lower score an improvement. The markdown summary says so when the trend shows it.
- **Small repos.** Below 200 internal imports, the cuts part divides by 200. So a repo of twenty small services, each with 15 connected files, 30 imports and one pair of files in a cycle, scores higher (4.2) than one of those services alone (2.5). Measure a monorepo as a whole and also service by service, and report both.

Tested on the `src` folder of flask (24 connected files, 71 imports, score 5.6):

- 50 empty files: 5.6.
- A second copy: 5.9. The repo has fewer than 200 imports, so the floor applies.
- A separate chain of 61 new connected files with no cycles: 4.9, because there are now 3.5 times as many connected files for the same knot.

## How the constants were set

### Corpus

24 public repositories, chosen to cover codebases with no cycles, some cycles and large knots, Python and JavaScript/TypeScript, and sizes from 20 to 2,500 connected files.

| Repo | Commit | Languages | Raters | Panel median | Score | Connected | In cycles | Largest | Cuts | Confidence |
|---|---|---|---|---|---|---|---|---|---|---|
| axios | `ff6f6289` | JavaScript + TypeScript | 1, 1 | 1 | 1.0 | 79 | 0 | 0 | 0 | high |
| black | `c518f0f3` | Python | 3, 3 | 3 | 3.3 | 38 | 8 | 4 | 3 | high |
| celery | `372ea194` | Python | 5, 5 | 5 | 5.4 | 201 | 37 | 35 | 5 | high |
| click | `656c391b` | Python | 5, 5 | 5 | 4.2 | 29 | 9 | 5 | 4 | medium |
| date-fns | `a9739fb3` | JavaScript + TypeScript | 1, 1 | 1 | 1.0 | 1327 | 0 | 0 | 0 | high |
| dayjs | `eafca5bd` | JavaScript | 1, 1 | 1 | 1.0 | 160 | 0 | 0 | 0 | high |
| django | `75c35645` | JavaScript + Python | 7, 7 | 7 | 7.2 | 677 | 244 | 181 | 106 | high |
| eslint | `5fb4d469` | JavaScript | 1, 1 | 1 | 1.0 | 425 | 0 | 0 | 0 | high |
| express | `43fca52d` | JavaScript | 1, 1 | 1 | 1.0 | 47 | 0 | 0 | 0 | high |
| fastapi | `2d6a8849` | JavaScript + Python | 3.5, 4 | 3.75 | 3.5 | 430 | 14 | 9 | 4 | high |
| flask | `49943b5a` | Python | 5, 4.5 | 4.75 | 5.0 | 34 | 13 | 11 | 3 | high |
| frappe | `652806d3` | JavaScript + Python + TypeScript + Vue | 7, 7.5 | 7.25 | 6.9 | 2492 | 494 | 417 | 229 | high |
| httpx | `e347fb5e` | Python | 2, 1.5 | 1.75 | 2.1 | 23 | 2 | 2 | 1 | medium |
| ky | `1feef4d0` | TypeScript | 1, 1 | 1 | 1.0 | 21 | 0 | 0 | 0 | medium |
| moment | `c2a703a4` | JavaScript | 4.5, 4 | 4.25 | 4.3 | 249 | 22 | 15 | 6 | high |
| pandas | `4df45fc0` | Python | 8, 8.5 | 8.25 | 8.4 | 358 | 249 | 249 | 124 | high |
| pydantic | `779f9c03` | JavaScript + Python | 7, 7 | 7 | 6.8 | 60 | 34 | 32 | 15 | low |
| redux | `82edd722` | JavaScript + TypeScript | 1, 1 | 1 | 1.0 | 74 | 0 | 0 | 0 | high |
| requests | `76dfda3d` | Python | 1, 1 | 1 | 1.0 | 20 | 0 | 0 | 0 | medium |
| rich | `7d148339` | Python | 7, 7 | 7 | 6.7 | 120 | 46 | 46 | 15 | high |
| scrapy | `585bfeca` | Python | 4.5, 4.5 | 4.5 | 5.4 | 203 | 36 | 30 | 11 | high |
| sympy | `25840cae` | Python | 8.5, 8.5 | 8.5 | 8.4 | 843 | 602 | 531 | 628 | high |
| vue-core | `ea9e52ca` | JavaScript + TypeScript + Vue | 6.5, 6.5 | 6.5 | 6.4 | 274 | 93 | 59 | 54 | high |
| zod | `a68a1aee` | JavaScript + TypeScript | 2, 1.5 | 1.75 | 1.3 | 267 | 2 | 2 | 1 | high |

pydantic has low confidence because about half of its code is Rust (pydantic-core), which the script does not read. The runs used Python 3.14.

### Panel

- 48 rater agents (Claude), 2 for each repo. A third rater was planned for any repo where the first two differed by more than 2 points. No repo needed one.
- The raters were blind. They had no access to this script or to its output.
- Each rater wrote its own extractor. For Python, all raters used the `ast` module. For JavaScript and TypeScript, the 22 raters of the 11 repos with internal JavaScript or TypeScript imports used the TypeScript compiler API (version 5.9.3 for 20 of them). For TypeScript code, they used `ts.transpileModule` or a full program emit to find the imports that survive compilation. Each rater checked its extraction by hand on some files.
- Each rater gave a rating from 1 to 10 against a fixed rubric. `calibration/rubric.md` gives the rubric and the rules for the raters. The rubric defines a dependency in the same way as the default mode of the script, and defines tangle as import cycles. The rubric asks the rater to judge three things together: how much of the connected code is in cycles, how large the largest cycle is compared with its package, and how many imports must go to break every cycle.
- The two raters for a repo differed by 0.15 points on average, and by 0.5 at most.

### Fit

Forms of the score were compared with leave-one-out cross-validation: fit on all repos but one, predict that one, and repeat for each repo.

Exploratory fits, on an earlier version of the extractor and of the panel, tried simpler forms:

- three parts on exponential curves;
- a weighted share of files in cycles only;
- the cycles part plus a cut density with no weight;
- the cycles part plus the size of the largest cycle.

These forms had larger leave-one-out errors than the two final forms below. `calibration/fit.py` does not reproduce those fits, and this repository does not hold their data.

`calibration/fit.py` compares the two final forms on the final extractor:

| Form | Leave-one-out error (RMSE) |
|---|---|
| Cycles part plus weighted cut density, floor of 200, weight by absolute cycle size only | 0.43 |
| Chosen form: as above, with a weight that also uses the component size | 0.42 |

The two forms fit the panel equally well. The chosen form is better for small repos where every file is in one knot: 15 such files score 7.7 "badly tangled" instead of 6.5 "tangled". In exploratory fits that `calibration/fit.py` does not reproduce, a curve that reaches 10 when every file is in one knot fitted worse, because the panel's top score was 8.5.

Results for the chosen form, with the constants above (the best point of the `fit.py` grid) and with the score rounded to one decimal, as the script reports it:

- Error against the panel median: 0.32 points (RMSE, 0.31 before rounding), 0.21 points on average (mean absolute error), 0.9 points at worst (scrapy: 5.4 against 4.5).
- Leave-one-out error: 0.42 points (RMSE), 1.19 points at worst (click).
- Rank correlation (Spearman) with the panel: 0.99 on all 24 repos, 0.96 on the 16 repos that have cycles.

### Check of the extraction

The score depends on the graph. The raters' edge lists and the scripts that made the comparisons in this section are not in this repository, so you cannot repeat these checks from it.

Where the raters saved their edge lists, the script found almost every edge in them. The first number is the count of the rater's edges that the script also found. The second number is the size of the rater's list:

- flask 90 of 90, httpx 81 of 81, rich 442 of 442 (the script finds 445 edges), frappe Python 4,493 of 4,493, django 3,087 of 3,088, pandas 2,492 of 2,493 (the script finds 2,609 edges).
- click 68 of 72: the 4 other edges are imports under `if TYPE_CHECKING:`, which the rubric says to leave out.

For JavaScript and TypeScript, the split between imports that run and type-only imports was compared with `ts.transpileModule`. The numbers below count the edges that both tools found and that at least one of them calls an import that runs. The second number is that count, the first is how many of them both tools agree on:

- vue-core 1,007 of 1,007, zod 421 of 422, redux 97 of 97, frappe 842 of 842, ky 53 of 53, date-fns 2,167 of 2,167.

For cycles of more than 14 files, the cuts come from a heuristic search. The table compares them with the cut sets that the raters found, from the notes in `calibration/panel.json`. A number in brackets is a lower bound that a rater proved. The graphs of the raters are not always the same as the graph of the script:

| Knot | Script | Raters |
|---|---|---|
| rich, 46 files | 15 | 15 and 15, both proved minimal |
| vue-core, 59 files | 40 | 40 and 41 (39 and 40) |
| scrapy, whole repo (largest knot 30 files) | 11 | 11, proved minimal, and 11 |
| pydantic, 32 files | 14 | 13 and 13, both proved minimal |
| django, whole repo | 106 | 119 and 115 (102 and 102) |
| frappe, 417 files | 217 | 217 and 221 (201 and 202) |
| pandas, 249 files | 124 | 136 and 125 (103) |
| sympy, whole repo (largest knot 531 files) | 628 (579 in the largest knot) | about 600 and about 600 (550 and 401) |

When two cut sets have the same size, the script prefers the one with more imports inside functions and fewer imports in package `__init__` or `index` files. For cycles of more than 14 files, the count can change by one or two when files are renamed, because the search starts from the order of the file names.

## Sensitivity to options

The calibration applies to the default options. Other options measure a different graph, so their scores are not on the calibrated scale.

| Repo | Default | `--depth 1` | `--depth 3` | `--include-tests` | `--edges import-time` | `--edges all` |
|---|---|---|---|---|---|---|
| flask | 5.0 | 5.0 | 5.0 | 4.5 | 1.8 | 6.6 |
| django | 7.2 | 7.2 | 7.2 | 5.9 | 4.8 | 7.2 |
| vue-core | 6.4 | 6.4 | 6.4 | 5.9 | 6.4 | 6.7 |
| celery | 5.4 | 5.4 | 5.4 | 4.6 | 1.0 | 6.1 |
| scrapy | 5.4 | 5.4 | 5.4 | 4.5 | 4.6 | 6.9 |

- `--depth` and `--layers` change only the views and the context numbers. They do not change the score.
- `--include-tests` lowered the score on 16 of the 24 corpus repos, by up to 2.6 points (pydantic: 6.8 to 4.2), because test files import the code but rarely form cycles. It left 8 repos the same.
- `--edges import-time` shows how much of the tangle exists when the modules load. For celery, all of the tangle closes through imports inside functions.

## Limits

- The raters are language-model agents that follow a rubric. They are not a panel of human engineers. The calibration shows that the score agrees with a careful reading of the import graph against that rubric. It does not show that the rubric is the only valid idea of a messy codebase.
- The score measures import cycles only. It does not measure long functions, copied code, unclear names, deep class hierarchies or global state.
- 24 repos is a small corpus. Only 16 have cycles, and none scored above 8.5.
- Only Python and JavaScript/TypeScript (with Vue and Svelte script blocks). The confidence label goes down when other languages hold much of the code.
- Repos with fewer than 30 connected files get medium confidence, and repos with fewer than 10 get low confidence, because one cycle moves the score a lot. The worst leave-one-out error in the corpus (click, 29 connected files) is one of them.
- Many small cycles count lightly. A repo where every file has a circular partner in a pair can still be "tangled in places". Say so when it happens.

## How to refit

The panel data and the fit script are in the `calibration/` folder of the source repository of this skill, not in the skill package:

- `calibration/panel.json`: the ratings, the measured numbers and the method notes of each rater.
- `calibration/rubric.md`: the rubric and the rules that the raters got.
- `calibration/fit.py`: reads the panel and a folder of `tangle.json` runs, searches the constants, and prints the errors. Standard library only.

To refit after a change to the extractor, run the script on every repo of the corpus at the commit in the table, then run `python3 -I calibration/fit.py calibration/panel.json <runs-folder>`.
