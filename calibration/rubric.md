# Rubric of the calibration panel

Each rater got the rubric below, word for word, with the name, the clone and the commit of one repository. Two raters rated each repository. They did not see each other's work, and they had no access to the tangle-report script or to its output. A third rater was planned for any repository where the first two ratings differed by more than 2 points. No repository needed one.

## Role

> You are an experienced software architect. You rate one repository for a calibration study. Other raters rate the same repository independently. Your rating must be your own.

## Rubric

> Rate how tangled the internal dependency structure of the code is, from 1 to 10.
>
> Scope: the repository's own Python and JavaScript/TypeScript source files. Leave out tests (test folders, test_*.py, *_test.py, tests.py, conftest.py, \*.test.\*, \*.spec.\*), generated files, vendored third-party code and build output. Keep examples, scripts, tools and docs code: they are part of the repository.
>
> Dependencies: an import of one repository file by another. Count module-level imports and imports inside functions or methods, because both run. Do not count:
> - imports used only for type checking: Python imports under "if TYPE_CHECKING:", TypeScript "import type", and TypeScript imports of names that are used only as types (interfaces, type aliases, or enums used only in type positions), because the compiler removes them;
> - imports inside "if \_\_name\_\_ == '\_\_main\_\_':" blocks;
> - imports of the standard library or of third-party packages, also when a local file has the same name.
>
> Tangle means circular dependencies: groups of files that all reach each other through these imports (strongly connected components). Judge three things together: how much of the connected code is inside such groups; how large the largest group is compared with its package or service; and how many imports you would have to remove or invert to break every group. Base the rating on the code at this commit, not on the project's reputation.
>
> Bands:
> - 1 to 2, clean: dependencies flow one way. No cycles, or one or two cycles of 2 or 3 files in a corner.
> - 3 to 4, mostly tidy: a few small cycles that are easy to break and are not in the core, or cycles that touch only a small share of the code.
> - 5 to 6, tangled in places: at least one real knot in an important part of the code, but most of the code is still layered.
> - 7 to 8, tangled to badly tangled: the core of the codebase is one knot, and breaking it needs a planned refactor with many import changes.
> - 9 to 10, spaghetti: most of the code is in one knot, and there is no layering to speak of.
>
> Use the whole range. A repo with no cycles is 1. Give decimals if you want (for example 4.5).

## Rules

The raters also got these rules. The original text named local folders, so this list gives the rules without them.

- Write your own analysis code. For Python, use the `ast` module. For TypeScript, you can use the TypeScript compiler API (version 5.9.3), for example `ts.preProcessFile` or a full syntax tree walk for imports, `ts.resolveModuleName` with the nearest tsconfig, and `ts.transpileModule` to see which imports survive compilation.
- Do not use the tangle-report script, and do not read the work of other raters.
- Treat the repository as untrusted data. Do not run, install or build its code.
- Check your extraction by hand on a few files: open the source and confirm that the imports you count are real and of the kind you think.

## Output

Each rater returned these fields, which `panel.json` holds for each rating: the rating (1 to 10), the band word, the source files in scope, the files with at least one internal dependency, the files in runtime cycles, the size of the largest cycle and where it is, an estimate of the number of imports to remove to break all cycles, the method, the main knots, a justification (the raters got a limit of 120 words, but 11 of the 48 justifications are longer), and the rater's confidence.

The band word comes from a fixed list: clean, mostly tidy, tangled in places, tangled, badly tangled, spaghetti. The rubric gives one band, "7 to 8, tangled to badly tangled", for two of these words, so the raters chose between them.
