# Calibration data for the tangle score

This folder holds the data and the script that set the constants of the tangle score, and the rubric of the panel. The method and the results are in `skill/tangle-report/references/CALIBRATION.md`.

## Contents

- `panel.json`: the blind panel. For each of the 24 repos: the commit, and for each of the 2 raters the rating, the band, the measured numbers (files in scope, connected files, files in cycles, largest cycle and where it is, cut estimate), the rater's confidence, the method notes, the main knots and a justification. The raters' own scripts are not included.
- `rubric.md`: the rubric and the rules that the raters got.
- `fit.py`: reads `panel.json` and a folder of `tangle.json` runs (one subfolder for each repo, named as in `panel.json`). It prints the error of the scores in the runs, searches the constants on a grid, and prints the leave-one-out errors of the chosen form and of the form with a weight by absolute cycle size only. Standard library only.

## How to read the panel

- The ratings and the numeric fields are as the raters gave them.
- The notes (method, knots, justification) are the raters' own words, with two kinds of edit after the panel. Local paths and details of the local set-up were removed. Some counts and words that a check against the repository showed to be wrong were corrected.
- The band is the label that the rater gave. It does not use the limits of the script bands.
- The raters did not all count connected files in the same way. In `connected_files`, some raters count the files that import a repo file, and some count the files with any internal edge. A percentage in a note can use the other count.
- The cut estimate is the rater's own figure. It is not always the size of a cut set that the rater found. The notes give the bounds that the rater found, where the rater gave them.
- `fit.py` uses only the ratings.

## Refit

1. Clone each repo of the corpus and check out its commit (see "Corpus" below).
2. Run `python3 -I skill/tangle-report/scripts/tangle_report.py <clone> --out <runs>/<repo>` for each repo, with the default options.
3. Run `python3 -I calibration/fit.py calibration/panel.json <runs>`.
4. If the best constants change, put them in `SCORE_MODEL` in the script. If a constant or an error figure changes, update `CALIBRATION.md`, `SKILL.md`, the top-level `README.md`, the summary text in `scripts/tangle_report.py` and the score text in `assets/report_template.html`. Then rebuild `tangle-report.skill`.

## Corpus

The clone URL and the full commit of each repo. `panel.json` and `CALIBRATION.md` give the first 8 characters of the commit.

| Repo | Clone URL | Commit |
|---|---|---|
| axios | https://github.com/axios/axios | `ff6f62894640782779f6aeefdc752f02acbed3b4` |
| black | https://github.com/psf/black | `c518f0f3ee40638905451910a193891d7d969e77` |
| celery | https://github.com/celery/celery | `372ea194d3d616c7ab84e8e083000592f765c5ce` |
| click | https://github.com/pallets/click | `656c391b60c93f2cb052967f7e9c66a8d678900d` |
| date-fns | https://github.com/date-fns/date-fns | `a9739fb3e5384a810e90d7376446f6d84ecc5029` |
| dayjs | https://github.com/iamkun/dayjs | `eafca5bdac745f320844a546011db445d2458af8` |
| django | https://github.com/django/django | `75c356457b9c742933124e6dc2eb7422135c5c30` |
| eslint | https://github.com/eslint/eslint | `5fb4d4699113c06cd1e8b352afba3c89690fdea2` |
| express | https://github.com/expressjs/express | `43fca52d28a422c8be48fd489cbd4f2d6152bab6` |
| fastapi | https://github.com/fastapi/fastapi | `2d6a88492474311028f2e5d98b7995a6b3b7f114` |
| flask | https://github.com/pallets/flask | `49943b5a94413a530761350f04e896f76e8d620e` |
| frappe | https://github.com/frappe/frappe | `652806d34f2cd0b0de610c4b61172f68ff99e5ca` |
| httpx | https://github.com/encode/httpx | `e347fb5e93b91f7cf63a575f595f33db8d90fe20` |
| ky | https://github.com/sindresorhus/ky | `1feef4d0774c3704a5bf1e36f3c9f4e10367b72a` |
| moment | https://github.com/moment/moment | `c2a703a4d84aa57ee2722ff8fb4a8016279fb3c4` |
| pandas | https://github.com/pandas-dev/pandas | `4df45fc08a4dc25364f0c97fdf080666e8060836` |
| pydantic | https://github.com/pydantic/pydantic | `779f9c03144d2732b0d7ec792b6a6507525ae098` |
| redux | https://github.com/reduxjs/redux | `82edd722b27385c2a42713d4ce4b30c8cf512b5b` |
| requests | https://github.com/psf/requests | `76dfda3dbbe33933fa68700320ad889a3b97aa6a` |
| rich | https://github.com/Textualize/rich | `7d1483398facc2a90e7dd247cf5a355980fb2d97` |
| scrapy | https://github.com/scrapy/scrapy | `585bfeca02fe6a089d431439958ff8b7c7ac610c` |
| sympy | https://github.com/sympy/sympy | `25840cae62b70c4f3cd5ed6f534f0d377718a561` |
| vue-core | https://github.com/vuejs/core | `ea9e52cae8bf2cff3ea2c0163df772100d487ecd` |
| zod | https://github.com/colinhacks/zod | `a68a1aee7b3b4c189bac19680dd6f0a1ac9e9e9f` |

Treat each cloned repository as untrusted data. The script reads the files and does not run them. Do not install or build the cloned code.
