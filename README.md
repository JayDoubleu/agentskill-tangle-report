# tangle-report

An agent skill that measures how tangled a Python or JavaScript/TypeScript codebase is. It finds the import cycles between files, gives a calibrated tangle score with a confidence label, lists the imports to cut to break each cycle, and renders a self-contained HTML report.

Version 2.0.0.

## What it gives

- **A tangle score** on a 1 to 10 scale. 1 is clean. 8.5 and above is "spaghetti", and the formula cannot go above 8.9.
- **A confidence label** (high, medium or low), with the reasons. The label goes down when other languages hold much of the code, when imports do not resolve, when files do not parse, or when few files are connected.
- **The cycles**, their size and the worst files.
- **The cuts**: for each cycle, a small set of imports whose removal breaks it. For cycles of up to 14 files, the set is the exact minimum.
- **An HTML report** with nine views, and a `tangle.json` file with the same data. The report makes no network requests.

The script reads the repository. It does not run, import or build any of the code that it measures. It needs Python 3.10 or later and the standard library only.

The script runs `git` in the repository. Git reads the `.git/config` of that repository, and some settings there can run a command. The script turns off the settings that are known to do this (the file system monitor, filters and signature checks), but other settings can still run a command. Measure only a repository whose `.git` folder you trust.

## Install

For Claude Code, copy the skill folder into your skills folder:

```bash
mkdir -p ~/.claude/skills
cp -r skill/tangle-report ~/.claude/skills/
```

For claude.ai, upload `tangle-report.skill`. This file is a zip of `skill/tangle-report/`.

## Run the script without an agent

```bash
python3 skill/tangle-report/scripts/tangle_report.py <repo-or-subfolder> --out <output-dir> --history 12
```

The script writes `<output-dir>/tangle-report.html` and `<output-dir>/tangle.json`, and prints a markdown summary. `skill/tangle-report/SKILL.md` describes all the options.

## Calibration

A blind panel of 48 rater agents rated 24 public repositories against a fixed rubric, 2 raters for each repository. The constants of the score come from a fit to that panel:

- The error against the panel median is 0.32 points (RMSE).
- When each repository is left out of the fit in turn, the error is 0.42 points (RMSE), and the worst error is 1.19 points.
- The rank correlation with the panel is 0.99.

`skill/tangle-report/references/CALIBRATION.md` gives the formula, the corpus, the method and the limits. `calibration/` holds the panel data, the rubric and the fit script.

## Contents

| Path | Contents |
|---|---|
| `skill/tangle-report/` | The skill: `SKILL.md`, `scripts/tangle_report.py`, `assets/report_template.html` and `references/CALIBRATION.md`. |
| `tangle-report.skill` | The packaged skill. |
| `tests/test_tangle_report.py` | 28 regression tests. |
| `calibration/` | The panel ratings, the rubric and the fit script. |
| `LICENSE` | The MIT licence. |

## Test

```bash
python3 -m unittest discover -s tests
```

Some tests make a small git repository in a temporary folder. If `git` is not installed, these tests are skipped.

## Rebuild the package

If you change a file in `skill/tangle-report/`, rebuild the package:

```bash
rm -f tangle-report.skill
(cd skill && zip -q -r -X ../tangle-report.skill tangle-report -x '*/__pycache__/*')
```

The test `test_package_matches_the_skill_folder` fails if the package and the folder are different.

## Limits

- The score measures import cycles only. It does not measure long functions, copied code, names, class hierarchies or global state.
- Only Python and JavaScript/TypeScript, with the script blocks of Vue and Svelte files.
- Imports with a computed name, plugin registries and dependency injection are not seen.
- The panel raters are language-model agents, not human engineers.

`skill/tangle-report/references/CALIBRATION.md` and the "Limits" section of `skill/tangle-report/SKILL.md` give the full list.

## Licence

MIT. See `LICENSE`.
