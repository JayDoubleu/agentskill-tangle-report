# SPDX-License-Identifier: MIT
"""Regression tests for tangle_report.py. Run from the repository root:

    python3 -m unittest discover -s tests -v

Most tests build a small repo in a temporary folder, run the script on it, and check tangle.json. Some tests call
tangle_score directly, and one test checks that tangle-report.skill matches the skill folder.
"""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "skill", "tangle-report", "scripts", "tangle_report.py")
sys.path.insert(0, os.path.dirname(SCRIPT))
import tangle_report as T  # noqa: E402


def write(root, files):
    for rel, text in files.items():
        path = os.path.join(root, rel)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(text))


def run(root, *args):
    out = tempfile.mkdtemp(prefix="tangle-out-")
    try:
        res = subprocess.run([sys.executable, "-I", SCRIPT, root, "--out", out, *args], capture_output=True, text=True)
        if res.returncode != 0:
            raise AssertionError(res.stderr)
        with open(os.path.join(out, "tangle.json"), encoding="utf-8") as fh:
            data = json.load(fh)
        with open(os.path.join(out, "tangle-report.html"), encoding="utf-8") as fh:
            data["_html"] = fh.read()
        data["_stdout"] = res.stdout
        return data
    finally:
        shutil.rmtree(out, ignore_errors=True)


def edges(data):
    f = [x["p"] for x in data["files"]]
    return {(f[e[0]], f[e[1]]) for e in data["edges"]}


class Repo(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="tangle-repo-")

    def tearDown(self):
        shutil.rmtree(self.root, ignore_errors=True)


class PythonImports(Repo):
    def test_type_checking_and_main_are_left_out_and_deferred_counts(self):
        write(self.root, {
            "pkg/__init__.py": "",
            "pkg/a.py": """
                from typing import TYPE_CHECKING
                if TYPE_CHECKING:
                    from pkg import b
                if __name__ == "__main__":
                    from pkg import c
                def f():
                    from pkg import d
            """,
            "pkg/b.py": "", "pkg/c.py": "", "pkg/d.py": "",
        })
        data = run(self.root)
        self.assertEqual(edges(data), {("pkg/a.py", "pkg/d.py")})
        self.assertEqual(data["summary"]["deferred_deps"], 1)
        self.assertEqual(data["summary"]["left_out_deps"], {"type": 1, "main": 1})

    def test_stdlib_name_is_not_captured_by_a_deep_local_file(self):
        write(self.root, {
            "app/__init__.py": "",
            "app/routes/__init__.py": "",
            "app/routes/typing.py": "",
            "app/routes/requests.py": "",
            "app/main.py": "import typing\nimport requests\nfrom app.routes import typing as t2\n",
            "requirements.txt": "requests\n",
        })
        data = run(self.root)
        # only the explicit `from app.routes import typing` reaches a local file
        self.assertEqual(edges(data), {("app/main.py", "app/routes/typing.py")})

    def test_constant_dynamic_import_counts(self):
        write(self.root, {
            "pkg/__init__.py": "__import__('pkg.config')\n",
            "pkg/config.py": "",
            "pkg/loader.py": "import importlib\ndef load():\n    return importlib.import_module('pkg.config')\n",
        })
        data = run(self.root)
        self.assertIn(("pkg/__init__.py", "pkg/config.py"), edges(data))
        self.assertIn(("pkg/loader.py", "pkg/config.py"), edges(data))


class TypeScriptImports(Repo):
    def test_type_only_imports_are_left_out(self):
        write(self.root, {
            "src/types.ts": "export interface User { id: string }\nexport type Id = string\n",
            "src/values.ts": "export const limit = 3\nexport function make(): number { return 1 }\n",
            "src/mixed.ts": "export interface Shape { n: number }\nexport const SHAPE = 1\n",
            "src/a.ts": """
                import type { User } from './types'
                import { Id } from './types'
                import { Shape } from './mixed'
                import { limit } from './values'
                export function f(u: User, i: Id, s: Shape): number { return limit }
            """,
        })
        data = run(self.root)
        self.assertEqual(edges(data), {("src/a.ts", "src/values.ts")})

    def test_js_specifier_maps_to_ts_source(self):
        write(self.root, {
            "tsconfig.json": '{"compilerOptions": {"module": "nodenext"}}',
            "src/a.ts": "import { b } from './b.js'\nexport const a = b + 1\n",
            "src/b.ts": "export const b = 1\n",
        })
        self.assertEqual(edges(run(self.root)), {("src/a.ts", "src/b.ts")})

    def test_name_used_in_template_expression_is_a_value_use(self):
        write(self.root, {
            "src/helpers.ts": "export const CAMELIZE = Symbol('c')\n",
            "src/use.ts": "import { CAMELIZE } from './helpers'\nexport const s = `${String(CAMELIZE)}(x)`\n",
        })
        self.assertEqual(edges(run(self.root)), {("src/use.ts", "src/helpers.ts")})

    def test_name_used_in_return_type_only_is_type_only(self):
        write(self.root, {
            "src/model.ts": "export class Model { x = 1 }\n",
            "src/use.ts": "import { Model } from './model'\nexport function get(): Model | null { return null }\n",
        })
        self.assertEqual(edges(run(self.root)), set())


class CyclesAndScore(Repo):
    def cycle_repo(self, n):
        files = {"pkg/__init__.py": ""}
        for i in range(n):
            files[f"pkg/m{i}.py"] = f"from pkg import m{(i + 1) % n}\n"
        write(self.root, files)

    def test_ring_needs_one_exact_cut(self):
        self.cycle_repo(5)
        data = run(self.root)
        s = data["summary"]
        self.assertEqual((s["cycles"], s["cycle_files"], s["largest_cycle"], s["cut_edges"]), (1, 5, 5, 1))
        self.assertTrue(s["cuts_exact"])

    def test_no_cycles_scores_one(self):
        write(self.root, {"pkg/__init__.py": "", "pkg/a.py": "from pkg import b\n", "pkg/b.py": ""})
        data = run(self.root)
        self.assertEqual(data["summary"]["score"], 1.0)
        # three files is far too few to trust, and the verdict says so
        self.assertEqual(data["summary"]["verdict"], "clean (low confidence)")
        self.assertEqual(data["coverage"]["confidence"], "low")

    def test_score_ignores_empty_files_and_copies(self):
        # above the floor of 200 internal imports, so a copy must not change the score
        self.cycle_repo(12)
        write(self.root, {f"pkg/c{i}.py": f"from pkg import c{i + 1}\nfrom pkg import m{i % 12}\n" for i in range(100)})
        write(self.root, {"pkg/c100.py": ""})
        base = run(self.root)["summary"]["score"]
        for i in range(40):
            write(self.root, {f"pkg/empty{i}.py": ""})
        self.assertEqual(run(self.root)["summary"]["score"], base)
        twin = tempfile.mkdtemp(prefix="tangle-twin-")
        try:
            shutil.copytree(os.path.join(self.root, "pkg"), os.path.join(twin, "one", "pkg"))
            shutil.copytree(os.path.join(self.root, "pkg"), os.path.join(twin, "two", "pkg"))
            self.assertEqual(run(twin)["summary"]["score"], base)
        finally:
            shutil.rmtree(twin, ignore_errors=True)

    def test_score_does_not_depend_on_depth(self):
        self.cycle_repo(8)
        write(self.root, {"pkg/sub/__init__.py": "", "pkg/sub/deep/__init__.py": "", "pkg/sub/deep/x.py": "from pkg import m1\n"})
        scores = {run(self.root, "--depth", str(d))["summary"]["score"] for d in (1, 2, 3)}
        self.assertEqual(len(scores), 1)

    def test_score_function_rises_with_cycle_size(self):
        small = T.tangle_score([(2, 1)], 100, 300)["score"]
        self.assertLess(T.tangle_score([(2, 1)], 15, 8)["score"], 2.5)   # a pair in a tiny repo stays clean
        mid = T.tangle_score([(20, 5)], 100, 300)["score"]
        big = T.tangle_score([(80, 40)], 100, 300)["score"]
        self.assertLess(small, mid)
        self.assertLess(mid, big)
        self.assertLess(small, 2.5)


class Discovery(Repo):
    def test_generated_header_only_counts_near_the_top(self):
        body = "x = 1\n" * 20 + "# Do not edit this list by hand\n"
        write(self.root, {
            "pkg/__init__.py": "",
            "pkg/gen.py": "# This file is generated. Do not edit.\nfrom pkg import real\n",
            "pkg/real.py": body + "from pkg import other\n",
            "pkg/other.py": "",
        })
        data = run(self.root)
        paths = {f["p"] for f in data["files"]}
        self.assertNotIn("pkg/gen.py", paths)
        self.assertIn(("pkg/real.py", "pkg/other.py"), edges(data))

    def test_layers_report_unmatched_files(self):
        write(self.root, {
            "ui/__init__.py": "", "ui/view.py": "from core import model\n",
            "core/__init__.py": "", "core/model.py": "",
            "tools/__init__.py": "", "tools/x.py": "from core import model\n",
            "layers.txt": "ui/\ncore/\n",
        })
        data = run(self.root, "--layers", os.path.join(self.root, "layers.txt"))
        self.assertEqual(data["layers"]["violations"], 0)
        self.assertGreater(data["layers"]["unmatched_files"], 0)


class Report(Repo):
    @unittest.skipIf(os.name == "nt", "Windows does not allow < and > in file names")
    def test_hostile_file_names_are_escaped(self):
        write(self.root, {
            "pkg/__init__.py": "",
            "pkg/<img src=x onerror=alert(1)>.py": "from pkg import b\n",
            "pkg/b.py": "",
        })
        data = run(self.root, "--name", "<b>x</b>")
        html = data["_html"]
        self.assertNotIn("<img src=x", html)
        self.assertIn("<title>Tangle report: &lt;b&gt;x&lt;/b&gt;</title>", html)
        self.assertNotIn("http://", html.split("<script>")[1].split("</script>")[0].replace("http://www.w3.org", ""))


def git_commit(root):
    if not shutil.which("git"):
        raise unittest.SkipTest("git is not installed")
    env = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@example.invalid", "GIT_COMMITTER_NAME": "t",
           "GIT_COMMITTER_EMAIL": "t@example.invalid", "GIT_CONFIG_GLOBAL": os.devnull, "GIT_CONFIG_SYSTEM": os.devnull}
    for cmd in (["init", "-q", "."], ["add", "-A"], ["commit", "-q", "-m", "fixture"]):
        subprocess.run(["git", "-C", root, *cmd], check=True, capture_output=True, env=env)


class EdgeCases(Repo):
    def test_tsx_text_with_a_colon_keeps_the_import(self):
        write(self.root, {
            "src/Badge.tsx": "import { TITLE } from './Page'\nexport function Badge() { return <b title={TITLE}>x</b> }\n",
            "src/Page.tsx": "import { Badge } from './Badge'\nexport const TITLE = 'p'\n"
                            "export function Page() { return (<p>Status: <Badge /></p>) }\n",
        })
        self.assertEqual(edges(run(self.root)), {("src/Badge.tsx", "src/Page.tsx"), ("src/Page.tsx", "src/Badge.tsx")})

    def test_require_inside_a_function_is_deferred(self):
        write(self.root, {"lib/a.js": "const b = require('./b')\n",
                          "lib/b.js": "module.exports = { get: () => require('./a'), f() { return require('./a') } }\n"})
        data = run(self.root, "--edges", "import-time")
        self.assertEqual(edges(data), {("lib/a.js", "lib/b.js")})
        self.assertEqual(run(self.root)["summary"]["deferred_deps"], 1)

    def test_package_folder_run_matches_the_root_run(self):
        write(self.root, {"pkg/__init__.py": "from pkg.a import A\n", "pkg/a.py": "from pkg import b\nimport types\nA = 1\n",
                          "pkg/b.py": "import pkg\n", "pkg/types.py": ""})
        whole = run(self.root)["summary"]
        part = run(os.path.join(self.root, "pkg"))
        self.assertEqual((whole["cycle_files"], whole["deps"]), (3, 3))
        self.assertEqual((part["summary"]["cycle_files"], part["summary"]["deps"]), (3, 3))
        self.assertNotIn(("a.py", "types.py"), edges(part))

    def test_rev_sees_extended_tsconfig_and_export_ignored_files(self):
        write(self.root, {
            "tsconfig.json": '{"extends": "./tsconfig.base.json"}',
            "tsconfig.base.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"@app/*": ["src/*"]}}}',
            ".gitattributes": "src/hidden export-ignore\n",
            "src/a.ts": "import { b } from '@app/b'\nexport const a = b\n",
            "src/b.ts": "import { c } from '@app/hidden/c'\nexport const b = () => c\n",
            "src/hidden/c.ts": "import { a } from '@app/a'\nexport const c = a\n",
        })
        git_commit(self.root)
        head = run(self.root)["summary"]
        rev = run(self.root, "--rev", "HEAD")["summary"]
        self.assertEqual(head["cycle_files"], 3)
        self.assertEqual((rev["cycle_files"], rev["deps"], rev["score"]), (head["cycle_files"], head["deps"], head["score"]))

    def test_history_measures_past_commits(self):
        write(self.root, {"pkg/__init__.py": "", "pkg/a.py": "from pkg import b\n", "pkg/b.py": ""})
        git_commit(self.root)
        write(self.root, {"pkg/b.py": "from pkg import a\n"})
        git_commit(self.root)
        self.assertEqual([r["cycle_files"] for r in run(self.root, "--history", "2")["history"]], [0, 2])

    def test_subfolder_run_reads_a_tsconfig_above_it(self):
        write(self.root, {
            "tsconfig.base.json": '{"compilerOptions": {"baseUrl": ".", "paths": {"@web/*": ["apps/web/src/*"]}}}',
            "apps/web/tsconfig.json": '{"extends": "../../tsconfig.base.json"}',
            "apps/web/src/a.ts": "import { b } from '@web/b'\nexport const a = () => b\n",
            "apps/web/src/b.ts": "import { a } from '@web/a'\nexport const b = a\n",
        })
        git_commit(self.root)
        self.assertEqual(run(os.path.join(self.root, "apps", "web"))["summary"]["cycle_files"], 2)

    def test_vite_project_references(self):
        write(self.root, {
            "tsconfig.json": '{"files": [], "references": [{"path": "./tsconfig.app.json"}]}',
            "tsconfig.app.json": '{"include": ["src"], "compilerOptions": {"baseUrl": ".", "paths": {"@/*": ["src/*"]}}}',
            "src/store/index.ts": "import { Button } from '@/ui/Button'\nexport const store = Button\n",
            "src/ui/Button.ts": "import { store } from '@/store/index'\nexport const Button = store\n",
        })
        self.assertEqual(run(self.root)["summary"]["cycle_files"], 2)

    def test_baseurl_folder_named_like_a_node_builtin(self):
        write(self.root, {
            "tsconfig.json": '{"compilerOptions": {"baseUrl": "src"}}',
            "src/constants/api.ts": "import { bus } from 'events/bus'\nexport const api = bus\n",
            "src/events/bus.ts": "import { api } from 'constants/api'\nexport const bus = api\n",
        })
        self.assertEqual(run(self.root)["summary"]["cycle_files"], 2)

    def test_stdlib_name_in_a_src_package_or_a_plain_folder_stays_stdlib(self):
        write(self.root, {
            "src/__init__.py": "", "src/models.py": "from types import SimpleNamespace\n", "src/types.py": "from src import models\n",
            "app/core/config.py": "import logging\n", "app/core/logging.py": "from app.core import config\n",
        })
        self.assertEqual(run(self.root)["summary"]["cycle_files"], 0)

    def test_skip_lists(self):
        write(self.root, {
            "pkg/__init__.py": "", "pkg/a.py": "from pkg import b\n", "pkg/b.py": "",
            "pkg/_vendor/lib/__init__.py": "", "pkg/_vendor/lib/x.py": "from pkg._vendor.lib import y\n",
            "pkg/_vendor/lib/y.py": "from pkg._vendor.lib import x\n",
            "types/index.d.mts": "export * from '../src/x'\n",
            "pkg/keys.py": '"""Helpers for auto-generated primary keys."""\nfrom pkg import b\n',
        })
        data = run(self.root)
        paths = {f["p"] for f in data["files"]}
        self.assertIn("pkg/keys.py", paths)
        self.assertFalse(any("_vendor" in p or p.endswith(".d.mts") for p in paths))

    def test_layers_do_not_call_unmatched_files_backward(self):
        write(self.root, {"ui/__init__.py": "", "ui/view.py": "from core import model\n",
                          "core/__init__.py": "", "core/model.py": "",
                          "zz/__init__.py": "", "zz/tool.py": "from ui import view\nfrom core import model\n",
                          "layers.txt": "ui/\ncore/\n"})
        data = run(self.root, "--layers", os.path.join(self.root, "layers.txt"))
        self.assertEqual(data["summary"]["module_wrong_way"], 0)

    def test_small_full_knot_and_the_ceiling(self):
        ring = [(15, 5, 15)]
        self.assertGreaterEqual(T.tangle_score(ring, 15, 40)["score"], 7.0)
        self.assertLess(T.tangle_score([(5000, 3000, 5000)], 5000, 30000)["score"], 9.0)


class Package(unittest.TestCase):
    def test_package_matches_the_skill_folder(self):
        import zipfile
        pkg = os.path.join(HERE, "..", "tangle-report.skill")
        folder = os.path.join(HERE, "..", "skill")
        if not os.path.isfile(pkg):
            self.skipTest("no package")
        with zipfile.ZipFile(pkg) as z:
            for info in z.infolist():
                if info.is_dir():
                    continue
                with open(os.path.join(folder, info.filename), "rb") as fh:
                    self.assertEqual(z.read(info), fh.read(), info.filename + " differs; rebuild the package")
        listed = {i.filename for i in zipfile.ZipFile(pkg).infolist() if not i.is_dir()}
        for d, _, files in os.walk(os.path.join(folder, "tangle-report")):
            for f in files:
                rel = os.path.relpath(os.path.join(d, f), folder).replace(os.sep, "/")
                if "__pycache__" not in rel:
                    self.assertIn(rel, listed, rel + " is missing from the package")


if __name__ == "__main__":
    unittest.main()
