#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""tangle-report: measure how tangled the imports of a Python or JavaScript/TypeScript codebase are.

Builds the file import graph from the imports that can run (module-level and deferred imports; type-only imports and
`__main__` demo imports are left out by default), finds the cycles and a small set of imports to cut, and gives one
tangle score on a 1 to 10 scale. 1 is clean, 8.5 and above is spaghetti, and the formula cannot go above 8.9. Both
parts of the score are ratios. Files with no internal imports do not change the score, and the folder layout does not
change it. From 200 internal imports up, a copy of the code or more independent services of the same shape do not
change it either. The constants come from a blind panel of language-model raters on 24 public repos
(references/CALIBRATION.md). Writes:

  <out>/tangle-report.html   self-contained visual report
  <out>/tangle.json          the same data for agents and CI
  stdout                     a short markdown summary

Standard library only (Python 3.10 or later; 3.11 or later also reads pyproject.toml dependencies). Usage:

  python3 tangle_report.py REPO --out DIR [--history N] [--rev COMMIT] [--edges runtime|import-time|all]
                                [--depth N] [--layers FILE] [--include-tests] [--exclude PATTERN ...] [--name NAME]
"""
import argparse, ast, datetime, fnmatch, heapq, html as htmllib, json, math, os, re, subprocess, sys
import random, tempfile, warnings

VERSION = "2.0.0"

# ------------------------------------------------------------------ languages
PY_EXT = {".py"}
TS_EXT = {".ts", ".tsx", ".mts", ".cts"}
JS_EXT = {".js", ".jsx", ".mjs", ".cjs"}
SFC_EXT = {".vue", ".svelte"}
WEB_EXT = TS_EXT | JS_EXT | SFC_EXT
SRC_EXT = PY_EXT | WEB_EXT
LANG = {".py": "Python", ".ts": "TypeScript", ".tsx": "TypeScript", ".mts": "TypeScript", ".cts": "TypeScript",
        ".js": "JavaScript", ".jsx": "JavaScript", ".mjs": "JavaScript", ".cjs": "JavaScript", ".vue": "Vue",
        ".svelte": "Svelte"}
# code the script knows about but does not measure; it lowers the coverage figure
OTHER_CODE = {".go": "Go", ".java": "Java", ".kt": "Kotlin", ".kts": "Kotlin", ".scala": "Scala", ".groovy": "Groovy",
              ".cs": "C#", ".fs": "F#", ".vb": "Visual Basic", ".rb": "Ruby", ".php": "PHP", ".rs": "Rust", ".c": "C",
              ".h": "C/C++", ".cc": "C++", ".cpp": "C++", ".cxx": "C++", ".hpp": "C++", ".hh": "C++", ".m": "Objective-C",
              ".mm": "Objective-C", ".swift": "Swift", ".dart": "Dart", ".lua": "Lua", ".ex": "Elixir", ".exs": "Elixir",
              ".erl": "Erlang", ".clj": "Clojure", ".hs": "Haskell", ".ml": "OCaml", ".jl": "Julia", ".pl": "Perl",
              ".pm": "Perl", ".r": "R", ".tf": "Terraform", ".sh": "Shell", ".bash": "Shell", ".ps1": "PowerShell",
              ".pyx": "Cython", ".pxd": "Cython", ".f": "Fortran", ".for": "Fortran", ".f77": "Fortran",
              ".f90": "Fortran", ".f95": "Fortran", ".f03": "Fortran", ".f08": "Fortran", ".cu": "CUDA", ".cuh": "CUDA",
              ".coffee": "CoffeeScript", ".zig": "Zig", ".sol": "Solidity", ".elm": "Elm", ".cljs": "Clojure",
              ".cljc": "Clojure", ".gradle": "Gradle", ".hcl": "HCL", ".bicep": "Bicep", ".astro": "Astro",
              ".nim": "Nim", ".pas": "Pascal", ".vhd": "VHDL", ".vhdl": "VHDL", ".sv": "SystemVerilog", ".v": "Verilog",
              ".cr": "Crystal", ".d": "D", ".ada": "Ada", ".adb": "Ada", ".ads": "Ada", ".cob": "COBOL", ".cbl": "COBOL",
              ".rkt": "Racket", ".scm": "Scheme", ".lisp": "Lisp", ".el": "Emacs Lisp", ".purs": "PureScript",
              ".re": "Reason", ".res": "ReScript", ".mojo": "Mojo", ".sql": "SQL", ".psm1": "PowerShell",
              ".zsh": "Shell", ".fish": "Shell", ".bat": "Batch", ".cmd": "Batch", ".tcl": "Tcl", ".hx": "Haxe",
              ".gd": "GDScript", ".vala": "Vala", ".ipynb": "Jupyter"}
CONFIG_NAMES = {"tsconfig.json", "jsconfig.json", "package.json", "pyproject.toml", "setup.py", "setup.cfg"}
TSCONFIG_NAME = re.compile(r"^[tj]sconfig(\.[\w.-]+)?\.json$")   # tsconfig.json, tsconfig.base.json, tsconfig.app.json


def is_config(name):
    return name in CONFIG_NAMES or bool(TSCONFIG_NAME.match(name))
ALWAYS_SKIP = {"node_modules", "bower_components", "jspm_packages", "vendor", "vendors", "third_party", "third-party",
               "thirdparty", "site-packages", "venv", "__pycache__", "_vendor", "_vendored", "vendored"}
BUILD_SKIP = {"dist", "build", "out", "target", "coverage", "htmlcov", "lib-cov", "env", "_build", "storybook-static"}
# For files that git tracks, these names are build output wherever they are; "build", "out" and "target" only when
# the folder that holds them also holds a package.json or pyproject.toml. A folder with an __init__.py is a package
# and is never skipped. A tracked "env" folder is source.
BUILD_SKIP_TRACKED = {"dist", "coverage", "htmlcov", "lib-cov", "_build", "storybook-static"}
BUILD_SKIP_AT_PACKAGE = {"build", "out", "target"}
TEST_DIR = re.compile(r"^(tests?|__tests__|__mocks__|__snapshots__|__fixtures__|e2e|cypress|playwright|specs?|testdata|"
                      r"test[-_]data|fixtures|(tests?|e2e)[-_].+|.+[-_]tests|(unit|integration|functional|acceptance|"
                      r"system|smoke|regression|perf|performance|load|ui|api)[-_]tests?)$", re.I)
TEST_FILE = re.compile(r"(^test_.+\.py$)|(^.+_test\.py$)|(^tests?\.py$)|(^conftest\.py$)|"
                       r"(\.(test|tests|spec|e2e-spec|e2e|cy|stories|test-d)\.[cm]?[jt]sx?$)|(_test\.[cm]?[jt]sx?$)|"
                       r"(^(setupTests|jest\.setup|vitest\.setup)\.)",
                       re.I)
# Markers of generated files, matched on the first 6 lines only. Prose such as "helpers for auto-generated keys" in a
# docstring must not match, so each marker is anchored at the start of a comment or docstring line.
_LEAD = r"^[ \t]*(?:#|//|/\*+|\*|\"\"\"|'''|--|;)?[ \t]*!?[ \t]*"
GENERATED = re.compile(r"@generated\b|code generated by .* do not edit|generated by the protocol buffer compiler|" + _LEAD +
                       r"(?:this (?:file|code|module) (?:was|is|has been) (?:automatically |auto-?)?generated|"
                       r"auto[- ]?generated (?:file|code|by)|(?:file )?generated (?:by|from|with) |do not (?:edit|modify)"
                       r"(?: this file)?\b[ \t]*[.!:]?[ \t]*(?:\*/)?[ \t]*$)", re.I | re.M)
UMD = re.compile(r"typeof exports ?=== ?['\"]object['\"] ?&& ?typeof module|typeof define ?=== ?['\"]function['\"] ?&& ?"
                 r"define\.amd|\(function ?\((?:root|global), ?factory\)")
NODE_BUILTINS = set("""assert async_hooks buffer child_process cluster console constants crypto dgram diagnostics_channel
dns domain events fs http http2 https inspector module net os path perf_hooks process punycode querystring readline repl
stream string_decoder sys timers tls trace_events tty url util v8 vm wasi worker_threads zlib test""".split())
STDLIB = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}

# import kinds, strongest (most real) first
KIND_RANK = {"runtime": 0, "deferred": 1, "main": 2, "type": 3}
EDGE_MODES = {"runtime": 1, "import-time": 0, "all": 3}


def _parent(d):
    return d.rsplit("/", 1)[0] if "/" in d else ""


def _join(a, b):
    return (a + "/" + b) if a else b


def _nonblank(text):
    return sum(1 for line in text.splitlines() if line.strip())


# ------------------------------------------------------------------ discovery
def _list_paths(root, use_git):
    """All file paths under root, relative. With git: the files that git tracks, plus the untracked files that git does
    not ignore. The list does not include ignored files (often build output) or the contents of submodules. Without
    git: all files, except the files in .git and ALWAYS_SKIP folders."""
    if use_git:
        try:
            res = subprocess.run(_git_cmd(root, "ls-files", "-z", "--cached", "--others", "--exclude-standard",
                                          "--", "."), capture_output=True, stdin=subprocess.DEVNULL)
            if res.returncode == 0:
                return sorted({p for p in res.stdout.decode("utf-8", "replace").split("\0") if p}), True
        except OSError:
            pass
    out = []
    for dirpath, dirnames, filenames in os.walk(root):
        rel_dir = os.path.relpath(dirpath, root).replace(os.sep, "/")
        rel_dir = "" if rel_dir == "." else rel_dir
        dirnames[:] = sorted(d for d in dirnames if d != ".git" and d not in ALWAYS_SKIP)
        out.extend(_join(rel_dir, f) for f in filenames)
    return sorted(out), False


def _excluded_by(rel, patterns):
    """--exclude: the first pattern that matches rel, or None. A pattern with wildcards is a glob from the root. A
    plain path with a "/" is a file or folder path from the root. A plain name matches a whole path part anywhere."""
    wrapped = "/" + rel + "/"
    for p in patterns:
        q = p[2:] if p.startswith("./") else p
        q = q.strip("/")
        if not q:
            continue
        if any(ch in q for ch in "*?["):
            if fnmatch.fnmatch(rel, q) or fnmatch.fnmatch(rel, q + "/*"):
                return p
        elif "/" in q:
            if rel == q or rel.startswith(q + "/"):
                return p
        elif "/" + q + "/" in wrapped:
            return p
    return None


def discover(root, include_tests=False, excludes=(), use_git=True, tracked=None, top=None):
    """Return (sources, info). sources maps relative path to text. info holds what was left out and why, the
    config files that resolution needs, and line counts of code in languages that are not measured."""
    paths, via_git = _list_paths(root, use_git)
    tracked = via_git if tracked is None else tracked   # an exported commit is tracked code, read without git
    info = {"via_git": via_git, "skipped": {"tests": 0, "generated": 0, "vendored_or_build": 0, "excluded": 0,
                                            "too_large": 0, "symlinks": 0, "hidden": 0},
            "other_code": {}, "configs": [], "requirements": [], "generated_files": [], "top": top}
    if via_git and top is None:
        try:
            info["top"] = git(root, "rev-parse", "--show-toplevel")
        except (RuntimeError, OSError):
            pass
    sources = {}
    init_cache = {}
    package_dirs = {_parent(p) for p in paths if p.rsplit("/", 1)[-1] in ("package.json", "pyproject.toml")}
    used_excludes = set()
    # file names that exist under a src folder: a UMD-wrapped copy of one of them elsewhere is build output
    src_names = {p.rsplit("/", 1)[-1] for p in paths if p.startswith("src/") or "/src/" in p}

    def build_dir(dirs, i):
        d = dirs[i]
        if not tracked:
            return d in BUILD_SKIP and not has_init("/".join(dirs[:i + 1]))
        if d in BUILD_SKIP_TRACKED:
            return not has_init("/".join(dirs[:i + 1]))
        return d in BUILD_SKIP_AT_PACKAGE and "/".join(dirs[:i]) in package_dirs and not has_init("/".join(dirs[:i + 1]))

    def has_init(d):
        if d not in init_cache:
            init_cache[d] = os.path.isfile(os.path.join(root, d, "__init__.py"))
        return init_cache[d]

    for rel in paths:
        parts = rel.split("/")
        name, dirs = parts[-1], parts[:-1]
        hit = _excluded_by(rel, excludes)
        if hit:
            used_excludes.add(hit)
            info["skipped"]["excluded"] += 1
            continue
        if any(d.startswith(".") for d in dirs):
            info["skipped"]["hidden"] += 1
            continue
        if any(d in ALWAYS_SKIP for d in dirs):
            info["skipped"]["vendored_or_build"] += 1
            continue
        if any(build_dir(dirs, i) for i in range(len(dirs))):
            info["skipped"]["vendored_or_build"] += 1
            continue
        if is_config(name):
            info["configs"].append(rel)
            continue
        if re.match(r"requirements.*\.txt$", name):
            info["requirements"].append(rel)
            continue
        ext = os.path.splitext(name)[1].lower()
        is_src = ext in SRC_EXT and not re.search(r"\.d\.([cm]?ts|\w+\.ts)$|[.-]min\.js$|\.bundle\.js$", name)
        if not is_src and ext not in OTHER_CODE:
            continue
        if not include_tests and (any(TEST_DIR.match(d) for d in dirs) or TEST_FILE.search(name)):
            info["skipped"]["tests"] += 1
            continue

        full = os.path.join(root, rel)
        if os.path.islink(full):
            info["skipped"]["symlinks"] += 1
            continue
        try:
            if not os.path.isfile(full):
                continue
            if os.path.getsize(full) > 1_500_000:
                info["skipped"]["too_large"] += 1
                continue
            with open(full, encoding="utf-8-sig", errors="replace") as fh:
                text = fh.read()
        except OSError:
            continue
        if not is_src:
            lang = OTHER_CODE[ext]
            info["other_code"][lang] = info["other_code"].get(lang, 0) + _nonblank(text)
            continue
        head = "\n".join(text[:2000].split("\n", 6)[:6])
        lines = text.count("\n")
        if GENERATED.search(head) or (len(text) > 20000 and lines * 400 < len(text)) or (
                (lines > 1000 or ("/src/" not in "/" + rel and name in src_names)) and UMD.search(text[:4000])):
            info["skipped"]["generated"] += 1
            if len(info["generated_files"]) < 10:
                info["generated_files"].append(rel)
            continue
        sources[rel] = text
    info["excludes_unused"] = [p for p in excludes if p and p not in used_excludes]
    return sources, info


def _read(root, rel):
    """The text of a config file, or "" if it cannot be read. A path that goes through a symlink is not read, because
    a symlink can point outside the repo."""
    path = os.path.join(root, rel)
    if os.path.realpath(path) != os.path.normpath(os.path.join(os.path.realpath(root), rel)):
        return ""
    try:
        with open(path, encoding="utf-8-sig", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


def _jsonc(text):
    text = re.sub(r'("(?:\\.|[^"\\])*")|//[^\n]*|/\*.*?\*/', lambda m: m.group(1) or "", text, flags=re.S)
    text = re.sub(r",(\s*[}\]])", r"\1", text)
    try:
        return json.loads(text)
    except ValueError:
        return None


def declared_dependencies(root, info):
    """Third-party package names that the repo declares (Python and npm). The resolvers use them to stop these names
    from resolving to local files, except in the cases that PyResolver and WebResolver describe."""
    py, js = set(), set()
    norm = lambda n: re.split(r"[\s\[<>=!~;@(]", n.strip(), maxsplit=1)[0].lower().replace("-", "_").replace(".", "_")
    for rel in info["requirements"]:
        for line in _read(root, rel).splitlines():
            line = line.split("#", 1)[0].strip()
            if line and not line.startswith(("-", "git+", "http")):
                py.add(norm(line))
    for rel in info["configs"]:
        name = rel.rsplit("/", 1)[-1]
        if name == "pyproject.toml":
            try:
                import tomllib
                data = tomllib.loads(_read(root, rel))
            except Exception:
                continue
            proj = data.get("project", {})
            for dep in proj.get("dependencies", []) + sum(proj.get("optional-dependencies", {}).values(), []):
                py.add(norm(dep))
            for dep in data.get("tool", {}).get("poetry", {}).get("dependencies", {}):
                py.add(norm(dep))
        elif name == "package.json":
            data = _jsonc(_read(root, rel)) or {}
            for key in ("dependencies", "devDependencies", "peerDependencies", "optionalDependencies"):
                if isinstance(data.get(key), dict):
                    js.update(data[key])
    py.discard("")
    return py, js


# ------------------------------------------------------------------ Python
def _is_type_checking(test):
    if isinstance(test, ast.Name) and test.id == "TYPE_CHECKING":
        return "tc"
    if isinstance(test, ast.Attribute) and test.attr == "TYPE_CHECKING":
        return "tc"
    if isinstance(test, ast.UnaryOp) and isinstance(test.op, ast.Not) and _is_type_checking(test.operand) == "tc":
        return "not_tc"
    return None


def _is_main_guard(test):
    if not (isinstance(test, ast.Compare) and len(test.ops) == 1 and isinstance(test.ops[0], ast.Eq)):
        return False
    sides = [test.left, test.comparators[0]]
    names = [s for s in sides if isinstance(s, ast.Name) and s.id == "__name__"]
    consts = [s for s in sides if isinstance(s, ast.Constant) and s.value == "__main__"]
    return bool(names and consts)


def _dynamic_import_name(call):
    """The module name of `__import__("a.b")` or `importlib.import_module("a.b")` with a constant name, else None."""
    f = call.func
    named = (isinstance(f, ast.Name) and f.id in ("__import__", "import_module")) or (
        isinstance(f, ast.Attribute) and f.attr == "import_module")
    if named and call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, str):
        name = call.args[0].value
        if name and not name.startswith(".") and re.fullmatch(r"[A-Za-z_][\w.]*", name):
            return name
    return None


def _worse(a, b):
    return a if KIND_RANK[a] >= KIND_RANK[b] else b


def python_import_nodes(tree):
    """Yield (node, kind) for every import, where kind says when it runs: runtime (module level), deferred (inside a
    function), main (under `if __name__ == "__main__":`) or type (under `if TYPE_CHECKING:`)."""
    stack = [(list(ast.iter_child_nodes(tree)), "runtime")]
    while stack:
        nodes, kind = stack.pop()
        for child in nodes:
            if isinstance(child, (ast.Import, ast.ImportFrom)):
                yield child, kind
            elif isinstance(child, ast.Call) and _dynamic_import_name(child):
                yield child, kind
                stack.append((list(ast.iter_child_nodes(child)), kind))
            elif isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda)):
                stack.append((list(ast.iter_child_nodes(child)), _worse(kind, "deferred")))
            elif isinstance(child, ast.If):
                tc = _is_type_checking(child.test)
                body_kind = else_kind = kind
                if tc == "tc":
                    body_kind = _worse(kind, "type")
                elif tc == "not_tc":
                    else_kind = _worse(kind, "type")
                elif _is_main_guard(child.test):
                    body_kind = _worse(kind, "main")
                stack.append((child.body, body_kind))
                stack.append((child.orelse, else_kind))
            else:
                stack.append((list(ast.iter_child_nodes(child)), kind))


class PyResolver:
    """Resolves Python imports to files the way the interpreter would find them, with a few guarded guesses.

    Absolute imports are tried against real roots first: the first folder above the importer's package chain, the
    scanned root, project roots (folders with pyproject.toml, setup.py or setup.cfg) and their src/ folders. A standard-library
    or declared third-party name reaches a local folder package at any of these roots, but a single local module file
    only at the scanned root."""

    def __init__(self, sources, info, prefix, py_deps):
        self.index = {p for p in sources if p.endswith(".py")}
        self.pkg_dirs = {_parent(p) for p in self.index if p.rsplit("/", 1)[-1] == "__init__.py"}
        self.dirs = set()
        for p in self.index:
            d = _parent(p)
            while d and d not in self.dirs:
                self.dirs.add(d)
                d = _parent(d)
        proj = sorted({_parent(c) for c in info["configs"]
                       if c.rsplit("/", 1)[-1] in ("pyproject.toml", "setup.py", "setup.cfg")}, key=len, reverse=True)
        self.project_roots = proj
        self.prefix = prefix
        self.deps = py_deps
        self.local_names = {d.rsplit("/", 1)[-1] for d in self.dirs}
        self.tails = {}
        for p in self.index:
            parts = p.split("/")
            for i in range(1, len(parts)):
                self.tails.setdefault("/".join(parts[i:]), []).append(p)
        self._roots = {}
        self.unresolved_relative = 0
        self.relative_total = 0

    def pkg_root(self, d):
        while d in self.pkg_dirs and d:
            d = _parent(d)
        return d

    def roots(self, d):
        if d not in self._roots:
            first = [self.pkg_root(d), ""]
            for pr in self.project_roots:
                if pr == "" or d == pr or d.startswith(pr + "/"):
                    first += [pr, _join(pr, "src")]
            first.append("src")
            # a src folder that is itself a package is not a root
            first = [r for r in first if not (r.rsplit("/", 1)[-1] == "src" and _join(r, "__init__.py") in self.index)]
            seen, tier_a = set(), []
            for r in first:
                if r not in seen and (r == "" or r in self.dirs):
                    seen.add(r)
                    tier_a.append(r)
            tier_b, a = [], self.pkg_root(d)
            while a:
                a = _parent(a)
                if a and a not in seen and a not in self.pkg_dirs:
                    tier_b.append(a)
            self._roots[d] = (tier_a, tier_b[::-1])
        return self._roots[d]

    def lookup(self, base, parts):
        stem = _join(base, "/".join(parts))
        for cand in (stem + ".py", _join(stem, "__init__.py")):
            if cand in self.index:
                return cand
        return None

    def from_base(self, base, parts, names):
        if parts:
            mod = self.lookup(base, parts)
        else:
            init = _join(base, "__init__.py")
            mod = init if init in self.index else None
        subs = [s for s in (self.lookup(base, parts + [n]) for n in names) if s]
        found_all = names and len(subs) == len(names)
        return subs + ([mod] if mod and not found_all else [])

    def resolve(self, path, parts, level, names):
        here = _parent(path)
        if level:
            self.relative_total += 1
            base_parts = here.split("/") if here else []
            if level - 1 > len(base_parts):
                self.unresolved_relative += 1
                return []
            base = "/".join(base_parts[:len(base_parts) - (level - 1)])
            # a relative import cannot leave the top-level package of a regular package; count it, so that the
            # confidence label shows it
            if here in self.pkg_dirs and base not in self.pkg_dirs and not (base == "" and self.prefix):
                self.unresolved_relative += 1
                return []
            hits = [h for h in self.from_base(base, parts, names) if h != path]
            if not hits:
                self.unresolved_relative += 1
            return hits
        if not parts:
            return []
        top = parts[0]
        guarded = top in STDLIB or top.lower() in self.deps
        if self.prefix and parts[:len(self.prefix)] == self.prefix:
            # the scanned folder is a package: `import pkg`, `from pkg import sub` and `pkg.x` point inside it
            hits = [h for h in self.from_base("", parts[len(self.prefix):], names) if h != path]
            if hits:
                return hits
        tier_a, tier_b = self.roots(here)
        for base in tier_a:
            if guarded and (base != "" or self.prefix):
                # A standard-library or declared third-party name reaches a local folder package at any root (a
                # project often declares its own package, and examples declare the library they show). A single
                # module file with such a name counts only at the scanned root: elsewhere it is a shadow.
                pkg_init = _join(_join(base, top), "__init__.py")
                if pkg_init not in self.index:
                    continue
            hits = [h for h in self.from_base(base, parts, names) if h != path]
            if hits:
                return hits
        if guarded:
            return []
        for base in tier_b:
            hits = [h for h in self.from_base(base, parts, names) if h != path]
            if hits:
                return hits
        if len(parts) >= 2 and top in self.local_names:
            stem = "/".join(parts)
            for tail in (stem + ".py", stem + "/__init__.py"):
                cands = [c for c in self.tails.get(tail, []) if c != path]
                if len(cands) == 1:
                    return cands
        return []


def py_imports(path, src, resolver, problems):
    """Return {target: kind} for one Python file."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(src, filename=path)
    except (SyntaxError, ValueError, RecursionError, MemoryError) as exc:
        problems.append((path, type(exc).__name__))
        return {}
    out = {}
    for node, kind in python_import_nodes(tree):
        if isinstance(node, ast.Import):
            targets = []
            for a in node.names:
                targets += resolver.resolve(path, a.name.split("."), 0, [])
        elif isinstance(node, ast.Call):
            targets = resolver.resolve(path, _dynamic_import_name(node).split("."), 0, [])
        else:
            parts = node.module.split(".") if node.module else []
            targets = resolver.resolve(path, parts, node.level or 0, [a.name for a in node.names if a.name != "*"])
        for t in targets:
            if t != path and (t not in out or KIND_RANK[kind] < KIND_RANK[out[t]]):
                out[t] = kind
    return out


# ------------------------------------------------------------------ JavaScript / TypeScript lexer
_TOK = re.compile(r"""
 (?P<ws>[ \t\r\f\v\u00a0\u2028\u2029\ufeff]+)
|(?P<nl>\n)
|(?P<lc>//[^\n]*)
|(?P<bc>/\*.*?\*/)
|(?P<id>[A-Za-z_$\u0080-\uffff][\w$\u0080-\uffff]*)
|(?P<num>\.?\d[\w.]*)
|(?P<str>'(?:[^'\\\n]|\\.)*'|"(?:[^"\\\n]|\\.)*")
|(?P<tick>`)
|(?P<p>=>|\+\+|--|\.\.\.|\?\?=?|\?\.(?!\d)|===|!==|==|!=|<=|>=|&&=?|\|\|=?|\*\*=?|<<=?|>>>=?|>>=?|>>>|>>|[-+*/%&|^]=|[-+*/%&|^!~<>=?:;,.()\[\]{}@\#])
|(?P<other>.)
""", re.X | re.S)
_REGEX_AFTER_ID = {"return", "typeof", "instanceof", "in", "of", "new", "delete", "void", "throw", "case", "do", "else",
                   "yield", "await"}


def _scan_regex(text, i):
    """i is at a '/'; return the index after a regex literal, or None if this is not one."""
    n, j, cls = len(text), i + 1, False
    while j < n:
        ch = text[j]
        if ch == "\n":
            return None
        if ch == "\\":
            j += 2
            continue
        if cls:
            if ch == "]":
                cls = False
        elif ch == "[":
            cls = True
        elif ch == "/":
            j += 1
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            return j
        j += 1
    return None


def js_tokens(text):
    """Tokens as three lists: kinds ('id', 'str', 'num', 'p', 'tmpl', 're'), values, and newline-before flags.
    Comments are dropped, so imports in comments never count. The code inside `${...}` in a template literal is
    tokenised too (wrapped in parentheses), because names used there are real uses."""
    kinds, vals, nls = [], [], []
    n = len(text)
    match = _TOK.match
    state = {"nl": False}

    def template(pos):
        """pos is just after an opening backtick; emit the template and its expressions, return the end."""
        kinds.append("tmpl"); vals.append(""); nls.append(state["nl"])
        state["nl"] = False
        while pos < n:
            ch = text[pos]
            if ch == "\\":
                pos += 2
                continue
            if ch == "`":
                return pos + 1
            if ch == "$" and pos + 1 < n and text[pos + 1] == "{":
                kinds.append("p"); vals.append("("); nls.append(False)
                pos = run(pos + 2, True)
                kinds.append("p"); vals.append(")"); nls.append(False)
                continue
            pos += 1
        return n

    def run(pos, in_expr):
        depth = 0
        while pos < n:
            m = match(text, pos)
            g = m.lastgroup
            end = m.end()
            if g == "ws" or g == "lc":
                pos = end
                continue
            if g == "nl":
                state["nl"] = True
                pos = end
                continue
            if g == "bc":
                if "\n" in m.group():
                    state["nl"] = True
                pos = end
                continue
            nl = state["nl"]
            if g == "tick":
                pos = template(end)
                continue
            if in_expr and g == "p" and m.group() == "{":
                depth += 1
            elif in_expr and g == "p" and m.group() == "}":
                if depth == 0:
                    return end
                depth -= 1
            emit(g, m, nl, pos)
            pos = state.pop("end", end)
            state["nl"] = False
        return pos

    def emit(g, m, nl, pos):
        if g == "p" and m.group() in ("/", "/="):
            prev_k = kinds[-1] if kinds else None
            prev_v = vals[-1] if vals else None
            allowed = prev_k is None or (prev_k == "p" and prev_v not in (")", "]", "++", "--", "<")) or (
                prev_k == "id" and prev_v in _REGEX_AFTER_ID)
            r_end = _scan_regex(text, pos) if allowed else None
            if r_end:
                state["end"] = r_end
                kinds.append("re"); vals.append(""); nls.append(nl)
            else:
                kinds.append("p"); vals.append(m.group()); nls.append(nl)
        elif g == "str":
            kinds.append("str"); vals.append(m.group()[1:-1]); nls.append(nl)
        elif g == "other":
            kinds.append("p"); vals.append(m.group()); nls.append(nl)
        else:
            kinds.append(g); vals.append(m.group()); nls.append(nl)

    run(0, False)
    return kinds, vals, nls


# ------------------------------------------------------------------ JavaScript / TypeScript scanning
class WebFile:
    """What one JS/TS file imports and exports."""
    __slots__ = ("imports", "exports", "stars", "local_types", "local_values", "imported", "is_ts", "sfc", "type_use",
                 "has_value_export", "exported_locals")

    def __init__(self):
        self.imports = []        # [spec, form, bindings, explicit_type]; form: static, side, dynamic, require, reexport
        self.exports = {}        # name -> "type" | "value" | ("re", spec, orig) | ("local", name, explicit_type)
        self.stars = []          # specs of `export * from`
        self.local_types, self.local_values = set(), set()
        self.imported = {}       # local name -> (spec, imported name, explicit_type)
        self.is_ts = False
        self.sfc = False
        self.type_use = {}       # local name -> True when every use is in a type position
        self.has_value_export = False
        self.exported_locals = set()   # local names listed in `export { ... }` (a runtime use of the binding)


def _set_export(wf, name, kind):
    """Record an export. A name exported both as a value and as a type (a common TypeScript pattern) is a value."""
    if kind == "type" and wf.exports.get(name) not in (None, "type"):
        return
    wf.exports[name] = kind


_DECL_VALUE = {"const", "let", "var", "function", "class", "enum", "namespace", "module", "async", "abstract", "declare"}


def _parse_braces(K, V, j):
    """Parse `{ a, b as c, type d }` starting at the '{' at index j. Return (list of (imported, local, is_type), next)."""
    out, j, n = [], j + 1, len(V)
    while j < n and V[j] != "}":
        is_type = False
        if V[j] == "type" and j + 1 < n and (K[j + 1] in ("id", "str")) and V[j + 1] not in (",", "}", "as"):
            is_type = True
            j += 1
        elif V[j] == "type" and j + 2 < n and V[j + 1] == "as" and V[j + 2] == "as":
            is_type = True
            j += 1
        if j < n and K[j] in ("id", "str"):
            imported = V[j]
            local = imported
            j += 1
            if j < n and V[j] == "as" and j + 1 < n and K[j + 1] in ("id", "str"):
                local = V[j + 1]
                j += 2
            out.append((imported, local, is_type))
        while j < n and V[j] not in (",", "}"):
            j += 1
        if j < n and V[j] == ",":
            j += 1
    return out, j + 1


_BLOCK_HEADS = {"if", "for", "while", "switch", "catch", "with"}


def _function_mask(V, NL):
    """mask[i] is 1 when token i runs only when a function is called: inside a function, method or arrow body,
    including an arrow body without braces."""
    n = len(V)
    match, stack = {}, []
    for i, v in enumerate(V):
        if v == "(":
            stack.append(i)
        elif v == ")" and stack:
            match[i] = stack.pop()

    def head_is_function(close):
        o = match.get(close)
        return o is not None and (V[o - 1] if o else None) not in _BLOCK_HEADS

    mask = bytearray(n)
    frames, depth = [], 0
    for i, v in enumerate(V):
        if v == "{":
            prev = V[i - 1] if i else None
            fn = prev == "=>" or (prev == ")" and head_is_function(i - 1))
            if not fn and prev not in (None, ")", "=>", "=", "(", ",", ":", "[", ";", "{", "}", "return"):
                # a return type between the parameters and the body: `f(): T {` or `get x(): T {`
                k = i - 1
                while k > 0 and i - k < 40 and V[k] not in (";", "{", "}", "=", "=>"):
                    if V[k] == ":" and V[k - 1] == ")" and head_is_function(k - 1):
                        fn = True
                        break
                    k -= 1
            frames.append(fn)
            depth += fn
        elif v == "}" and frames:
            depth -= frames.pop()
        if depth:
            mask[i] = 1
        if v == "=>" and i + 1 < n and V[i + 1] != "{":
            level, j = 0, i + 1
            while j < n:
                w = V[j]
                if w in ("(", "[", "{"):
                    level += 1
                elif w in (")", "]", "}"):
                    if level == 0:
                        break
                    level -= 1
                elif level == 0 and (w in (";", ",") or (NL[j] and j > i + 1 and V[j - 1] not in (".", "?.", "(", ",")
                                                         and w not in (".", "?.", "("))):
                    break
                mask[j] = 1
                j += 1
    return mask


def scan_web(text, path):
    """Find imports, exports and type-only uses in one JS/TS (or Vue/Svelte) file."""
    wf = WebFile()
    ext = os.path.splitext(path)[1]
    if ext in SFC_EXT:
        wf.sfc = True
        blocks = re.findall(r"<script\b([^>]*)>(.*?)</script>", text, flags=re.S | re.I)
        wf.is_ts = any(re.search(r"lang\s*=\s*[\"']ts", attrs) for attrs, _ in blocks)
        text = "\n".join(body for _, body in blocks)
    else:
        wf.is_ts = ext in TS_EXT
    K, V, NL = js_tokens(text)
    n = len(V)
    in_fn = _function_mask(V, NL)
    skip = bytearray(n)   # tokens inside import or export-from statements: not uses
    i = 0
    while i < n:
        k, v = K[i], V[i]
        prev = V[i - 1] if i and K[i - 1] != "str" else None
        if k != "id" or prev in (".", "?."):
            i += 1
            continue
        if v == "import":
            j = i + 1
            if j < n and V[j] == "(":
                if j + 2 < n and K[j + 1] == "str" and V[j + 2] == ")":
                    form = "dynamic"
                    after = V[j + 3] if j + 3 < n else None
                    # `typeof import("x")` and `import("x").Name` (a member of the promise) are types
                    if prev == "typeof" or (after == "." and j + 4 < n and V[j + 4] not in ("then", "catch", "finally")):
                        form = "typeimport"
                    wf.imports.append([V[j + 1], form, [], form == "typeimport"])
                i = j + 1
                continue
            if j < n and K[j] == "str":
                wf.imports.append([V[j], "side", [], False])
                skip[i:j + 1] = b"\1" * (j + 1 - i)
                i = j + 1
                continue
            if j < n and V[j] == ".":
                i = j
                continue
            stmt_type = False
            if j < n and V[j] == "type" and j + 1 < n and V[j + 1] not in ("from", ",", "="):
                stmt_type = True
                j += 1
            bindings, start = [], i
            while j < n and V[j] not in ("from", ";", "="):
                if V[j] == "{":
                    b, j = _parse_braces(K, V, j)
                    bindings += b
                    continue
                if V[j] == "*" and j + 2 < n and V[j + 1] == "as":
                    bindings.append(("*", V[j + 2], False))
                    j += 3
                    continue
                if K[j] == "id" and V[j] not in ("type",):
                    bindings.append(("default", V[j], False))
                elif K[j] == "str":
                    break
                j += 1
            if j < n and V[j] == "from" and j + 1 < n and K[j + 1] == "str":
                wf.imports.append([V[j + 1], "static", bindings, stmt_type])
                for imported, local, is_t in bindings:
                    wf.imported[local] = (V[j + 1], imported, is_t or stmt_type)
                skip[start:j + 2] = b"\1" * (j + 2 - start)
                i = j + 2
                continue
            if j < n and V[j] == "=" and j + 4 < n and V[j + 1] == "require" and V[j + 2] == "(" and K[j + 3] == "str":
                wf.imports.append([V[j + 3], "require", bindings, stmt_type])
                skip[start:j + 5] = b"\1" * (j + 5 - start)
                i = j + 5
                continue
            i = j + 1
            continue
        if v == "export":
            j = i + 1
            if j >= n:
                break
            nv = V[j]
            explicit = False
            if nv == "type" and j + 1 < n and V[j + 1] in ("{", "*"):
                explicit = True
                j += 1
                nv = V[j]
            if nv == "*":
                as_name = V[j + 2] if j + 2 < n and V[j + 1] == "as" else None
                f = j + (3 if as_name else 1)
                if f + 1 < n and V[f] == "from" and K[f + 1] == "str":
                    spec = V[f + 1]
                    wf.imports.append([spec, "reexport", [("*", as_name or "*", explicit)], explicit])
                    if as_name:
                        _set_export(wf, as_name, "type" if explicit else ("re", spec, "*"))
                    elif not explicit:
                        wf.stars.append(spec)
                    skip[i:f + 2] = b"\1" * (f + 2 - i)
                    i = f + 2
                    continue
            if nv == "{":
                specs, after = _parse_braces(K, V, j)
                if after + 1 < n and V[after] == "from" and K[after + 1] == "str":
                    spec = V[after + 1]
                    wf.imports.append([spec, "reexport", specs, explicit])
                    for imported, local, is_t in specs:
                        _set_export(wf, local, "type" if (is_t or explicit) else ("re", spec, imported))
                    skip[i:after + 2] = b"\1" * (after + 2 - i)
                    i = after + 2
                    continue
                for imported, local, is_t in specs:
                    _set_export(wf, local, "type" if (is_t or explicit) else ("local", imported, False))
                    if not (is_t or explicit):
                        wf.exported_locals.add(imported)
                skip[i:after] = b"\1" * (after - i)
                i = after
                continue
            if nv == "default":
                is_type = j + 1 < n and V[j + 1] == "interface"
                _set_export(wf, "default", "type" if is_type else "value")
                if not is_type:
                    wf.has_value_export = True
                i = j + 1
                continue
            if nv in ("interface", "type") and j + 1 < n and K[j + 1] == "id":
                _set_export(wf, V[j + 1], "type")
                wf.local_types.add(V[j + 1])
                i = j + 2
                continue
            if nv == "=":
                wf.exports["="] = "value"
                wf.has_value_export = True
                i = j + 1
                continue
            if nv in _DECL_VALUE:
                q = j
                while q < n and V[q] in _DECL_VALUE:
                    q += 1
                if q < n and V[q] in ("interface", "type") and V[j] == "declare":
                    if q + 1 < n and K[q + 1] == "id":
                        _set_export(wf, V[q + 1], "type")
                    i = q + 2
                    continue
                if q < n and V[q] == "function" or (q < n and V[q] == "*"):
                    q += 1
                    while q < n and V[q] == "*":
                        q += 1
                if q < n and K[q] == "id":
                    _set_export(wf, V[q], "value")
                    wf.local_values.add(V[q])
                    wf.has_value_export = True
                i = q + 1
                continue
            i = j
            continue
        if v == "require" and i + 3 < n and V[i + 1] == "(" and K[i + 2] == "str" and V[i + 3] == ")":
            wf.imports.append([V[i + 2], "lazyrequire" if in_fn[i] else "require", [], False])
            i += 4
            continue
        # local declarations (for `export { x }` lists)
        if v in ("interface",) and i + 1 < n and K[i + 1] == "id" and (i == 0 or NL[i] or V[i - 1] in (";", "}", "{", "declare")):
            wf.local_types.add(V[i + 1])
        elif v == "type" and i + 2 < n and K[i + 1] == "id" and V[i + 2] in ("=", "<") and (
                i == 0 or NL[i] or V[i - 1] in (";", "}", "{", "declare")):
            wf.local_types.add(V[i + 1])
        elif v in ("class", "function", "enum") and i + 1 < n and K[i + 1] == "id":
            wf.local_values.add(V[i + 1])
        elif v in ("const", "let", "var") and i + 1 < n and K[i + 1] == "id":
            wf.local_values.add(V[i + 1])
        i += 1
    wf.local_types -= wf.local_values
    for name, e in wf.exports.items():
        if isinstance(e, tuple) and e[0] == "local" and e[1] not in wf.local_types:
            if e[1] in wf.imported:
                spec, orig, is_t = wf.imported[e[1]]
                wf.exports[name] = "type" if is_t else ("re", spec, orig)
            else:
                wf.has_value_export = True
        elif e == "value" or (isinstance(e, tuple) and e[0] == "re"):
            wf.has_value_export = wf.has_value_export or e == "value"
    if wf.stars:
        wf.has_value_export = wf.has_value_export or None   # unknown until the star sources are checked
    if wf.is_ts and not wf.sfc:
        wf.type_use = _type_only_uses(K, V, NL, skip, set(wf.imported), ext in (".tsx", ".jsx"))
        for name in wf.exported_locals:
            if name in wf.type_use:
                wf.type_use[name] = False
    return wf


_SPAN_END = {",", ")", "]", "}", ";", "=", "=>"}
_STMT_KEYWORDS = {"for", "while", "do", "if", "switch", "try", "return", "throw", "break", "continue", "const", "let",
                  "var", "function", "class", "export", "import"}
_GENERIC_OK = {".", ",", "|", "&", "[", "]", "{", "}", ":", ";", "?", "(", ")", "=>", "=", "...", "-", "+", "<", ">",
               ">>", ">>>"}
_GENERIC_FOLLOW = {"(", "=", "{", "extends", "implements", ")", ",", ";", ">"}
_OBJ_BEFORE = {"=", "(", ",", ":", "[", "?", "||", "&&", "??", "...", "!", "return", "yield", "await", "case", "in", "of",
               "+", "-", "*", "/", "%", "<", ">", "==", "===", "!=", "!==", "+=", "-=", "||=", "&&=", "??=", "|", "&",
               "^", "~", "=>"}


_GENERIC_STOP = {"return", "if", "for", "while", "new", "await", "yield", "delete", "throw", "const", "let", "var",
                 "function", "class", "else", "switch", "case", "break", "continue", "try", "catch", "import", "export"}


def _generic_close(K, V, i, n, in_type=False):
    """i is at '<'. Return the index of the matching '>' if this looks like type arguments, else None."""
    depth, j, limit = 0, i, min(n, i + 300)
    while j < limit:
        v, k = V[j], K[j]
        if v == "<":
            depth += 1
        elif v in (">", ">>", ">>>"):
            depth -= len(v)
            if depth <= 0:
                return j
        elif k == "p" and (v not in _GENERIC_OK or (v == ";" and not in_type)):
            return None
        elif k == "id" and v in _GENERIC_STOP:
            return None
        j += 1
    return None


def _declares(K, V, j):
    """True when the token at j ends the left side of a variable declaration (`let x`, `const {a, b}`, `var [c]`)."""
    if V[j] in ("}", "]"):
        depth = 0
        while j >= 0:
            if V[j] in ("}", "]"):
                depth += 1
            elif V[j] in ("{", "["):
                depth -= 1
                if depth == 0:
                    break
            j -= 1
    elif V[j] == "?":
        j -= 1
    before = V[j - 1] if j >= 1 else None
    if before in ("let", "const", "var", "using"):
        return True
    if before == ",":   # a later declarator: walk back to the statement start at this depth
        depth, q = 0, j - 1
        while q >= 0:
            v = V[q]
            if v in (")", "]", "}"):
                depth += 1
            elif v in ("(", "[", "{"):
                if depth == 0:
                    return False
                depth -= 1
            elif depth == 0 and v in ("let", "const", "var"):
                return True
            elif depth == 0 and v == ";":
                return False
            q -= 1
    return False


_JSX_BEFORE = {None, "(", ",", "=", "=>", "return", "?", ":", "&&", "||", "??", "[", "{", "}", "yield", "default",
               ";", "!", ">"}


def _balanced(V, k, n):
    """k is at a '{'; return the index of its matching '}' (or n)."""
    b = 0
    while k < n:
        if V[k] == "{":
            b += 1
        elif V[k] == "}":
            b -= 1
            if b == 0:
                return k
        k += 1
    return n


def _jsx_end(K, V, i, n):
    """i is at the '<' that opens a JSX element or fragment; return the index after it, or None."""
    depth, j = 0, i
    while j < n:
        v = V[j]
        if v == "{":
            j = _balanced(V, j, n) + 1
            continue
        if v == "<" and K[j] == "p":
            if j + 1 < n and V[j + 1] == "/":
                k = j + 2
                while k < n and V[k] != ">":
                    k += 1
                depth -= 1
                j = k + 1
                if depth <= 0:
                    return j
                continue
            k = j + 1
            while k < n and V[k] != ">":
                if V[k] == "{":
                    k = _balanced(V, k, n)
                elif V[k] == "/" and k + 1 < n and V[k + 1] == ">":
                    break
                k += 1
            if k >= n:
                return None
            if V[k] == "/":
                j = k + 2
                if depth == 0:
                    return j
                continue
            depth += 1
            j = k + 1
            continue
        if depth == 0:
            return None
        j += 1
    return None


def _jsx_mask(K, V):
    """Mark the tokens of each JSX element in a .tsx or .jsx file."""
    n = len(V)
    mask = bytearray(n)
    i = 0
    while i < n:
        if V[i] == "<" and K[i] == "p" and i + 1 < n and (V[i - 1] if i else None) in _JSX_BEFORE and (
                V[i + 1] == ">" or (K[i + 1] == "id" and not (i + 2 < n and V[i + 2] in (",", "extends")))):
            end = _jsx_end(K, V, i, n)
            if end:
                for k in range(i, end):
                    mask[k] = 1
                i = end
                continue
        i += 1
    return mask


def _type_only_uses(K, V, NL, skip, names, jsx):
    """For each imported local name, True when it appears only in type positions (or not at all). TypeScript removes
    such imports from the built code, so they do not exist at runtime. The check is conservative: anything it cannot
    classify counts as a runtime use."""
    if not names:
        return {}
    value_use = set()
    if jsx:
        # JSX text and tags would read as type syntax ("Status: <Badge/>"). Every imported name inside JSX is a
        # value use (tags, attributes, child expressions), and the JSX tokens are hidden from the type scan.
        mask = _jsx_mask(K, V)
        for k in range(len(V)):
            if mask[k] and K[k] == "id" and V[k] in names:
                value_use.add(V[k])
        V = [v if (k != "str" and not m) else "\0" for k, v, m in zip(K, V, mask)]
    else:
        V = [v if k != "str" else "\0" for k, v in zip(K, V)]   # string contents must never look like punctuation
    n = len(V)
    stack = []                  # bracket contexts: 'type', 'obj', 'block', 'paren', 'brack', 'class'
    span = None                 # (depth, start index, first token is '(') while inside a type annotation
    pending_q = {}
    header = None               # 'interface', 'class' or 'implements' while reading a declaration header
    in_case = 0
    alias_depth = None          # depth of a `type X = ...` declaration while reading it
    cont_before = {"|", "&", ",", ":", "<", "=>", "?", ".", "extends", "keyof", "typeof", "readonly", "="}
    cont_start = {"|", "&", ".", "?", "[", "extends"}
    i = 0
    while i < n:
        k, v = K[i], V[i]
        depth = len(stack)
        prev = V[i - 1] if i else None
        # end of an annotation span
        if span is not None and depth == span[0] and i != span[1]:
            if v in _SPAN_END and not (v == "=>" and span[2] and prev == ")"):
                span = None
            elif v == "{" and prev not in ("|", "&", "<", ",", ":", "=>", "(", "keyof", "typeof"):
                span = None
            elif NL[i] and prev not in cont_before and v not in cont_start:
                span = None
        if alias_depth is not None and depth == alias_depth and (v == ";" or (
                NL[i] and prev not in cont_before and v not in cont_start | {"{", "(", "<"})):
            alias_depth = None
        in_type = span is not None or alias_depth is not None or header in ("interface", "implements") or \
            (bool(stack) and stack[-1] == "type")
        if v in ("{", "(", "["):
            if v == "{":
                if header == "interface":
                    ctx = "type"
                elif header in ("class", "implements"):
                    ctx = "class"
                elif in_type:
                    ctx = "type"
                elif prev in _OBJ_BEFORE and prev != "=>":
                    ctx = "obj"
                else:
                    ctx = "block"
                header = None
            else:
                ctx = "type" if in_type else ("paren" if v == "(" else "brack")
            stack.append(ctx)
            i += 1
            continue
        if v in ("}", ")", "]"):
            if stack:
                stack.pop()
            i += 1
            continue
        if v == "<" and (in_type or K[i - 1] == "id" or prev in (")", "]")):
            close = _generic_close(K, V, i, n, in_type)
            if close is not None and (in_type or (close + 1 < n and (V[close + 1] in _GENERIC_FOLLOW
                                                                      or K[close + 1] == "tmpl"))):
                i = close + 1          # type arguments: nothing inside is a runtime use
                continue
        if k == "id":
            if v == "interface" and i + 1 < n and K[i + 1] == "id" and prev != ".":
                header = "interface"
            elif v == "class" and prev != ".":
                header = "class"
            elif v == "implements" and header == "class":
                header = "implements"
            elif v == "type" and i + 2 < n and K[i + 1] == "id" and V[i + 2] in ("=", "<") and (
                    i == 0 or NL[i] or prev in (";", "}", "{", "declare", "export")):
                alias_depth = depth
                i += 2
                continue
            elif (v == "case" or (v == "default" and prev not in ("export", "."))) and prev != ".":
                in_case += 1
        if v == "?" and i + 1 < n and V[i + 1] not in (":", ")", ",", "=", ".", "]"):
            pending_q[depth] = pending_q.get(depth, 0) + 1
        if v == ":" and not in_type:
            top = stack[-1] if stack else "block"
            if pending_q.get(depth):
                pending_q[depth] -= 1
            elif in_case:
                in_case -= 1
            elif not (i + 1 < n and V[i + 1] in _STMT_KEYWORDS) and (
                    prev == ")"                                     # a return type
                    or (top in ("paren", "class") and (K[i - 1] == "id" or prev in ("]", "}", "?")))
                    or (top != "obj" and (K[i - 1] == "id" or prev in ("]", "}", "?")) and _declares(K, V, i - 1))):
                span = (depth, i + 1, i + 1 < n and V[i + 1] == "(")
            i += 1
            continue
        if v in ("as", "satisfies") and k == "id" and not skip[i] and prev not in (".", "{", ",", None):
            j = i + 1                   # the next type atom is a type position
            while j < n and K[j] == "id" and V[j] in ("readonly", "keyof", "typeof", "unique"):
                j += 1
            if j < n and K[j] == "id" and V[j] != "const":
                j += 1
                while j + 1 < n and V[j] == "." and K[j + 1] == "id":
                    j += 2
                if j < n and V[j] == "<":
                    close = _generic_close(K, V, j, n, True)
                    if close is not None:
                        j = close + 1
                i = j
                continue
        if k == "id" and v in names and not skip[i]:
            if prev in (".", "?."):
                pass                    # a property name, not the imported binding
            elif in_type or prev in ("implements", "keyof", "infer", "is") or (
                    prev == "extends" and header in ("interface",)):
                pass                    # a type position
            elif stack and stack[-1] == "obj" and prev in ("{", ",") and i + 1 < n and V[i + 1] == ":":
                pass                    # an object key
            else:
                value_use.add(v)
        i += 1
    return {name: name not in value_use for name in names}


class WebResolver:
    """Resolves JS/TS module specifiers to files: relative paths (with './x.js' meaning x.ts), tsconfig paths and
    baseUrl, package.json "imports", and workspace packages. A bare name that matches none of these does not resolve
    to a local file if it is a Node built-in or a declared dependency. Another bare name can resolve through an '@/'
    or '~/' guess or a src/ folder guess."""

    TRY_EXT = (".ts", ".tsx", ".mts", ".cts", ".js", ".jsx", ".mjs", ".cjs", ".vue", ".svelte")
    SWAP = {".js": (".ts", ".tsx"), ".jsx": (".tsx",), ".mjs": (".mts",), ".cjs": (".cts",)}
    ASSET = re.compile(r"\.(css|scss|sass|less|styl|json|json5|svg|png|jpe?g|gif|webp|avif|ico|bmp|woff2?|ttf|otf|eot|"
                       r"html?|md|mdx|txt|wasm|node|graphql|gql|ya?ml|csv|mp3|mp4|webm|wav|pdf|xml|hbs|ejs|glsl|frag|vert|"
                       r"worker|raw|url)(\?.*)?$", re.I)

    def __init__(self, sources, info, root, js_deps):
        self.index = set(sources)
        self.root = root
        self.deps = js_deps
        self.tsconfigs = {}
        self.pkg_json = {}
        self.workspaces = {}
        # how many folders above the measured root an `extends` may reach: up to the git top level, never further
        self.up_limit, self.up = 0, ""
        top = info.get("top")
        if top:
            up = os.path.relpath(os.path.realpath(root), os.path.realpath(top)).replace(os.sep, "/")
            if up != "." and not up.startswith(".."):
                self.up_limit, self.up = len(up.split("/")), up
        self.unread_configs = []
        for rel in info["configs"]:
            name = rel.rsplit("/", 1)[-1]
            if name in ("tsconfig.json", "jsconfig.json"):
                self.tsconfigs[_parent(rel)] = rel
            elif name == "package.json":
                data = _jsonc(_read(root, rel)) or {}
                if isinstance(data, dict):
                    self.pkg_json[_parent(rel)] = data
                    nm = data.get("name")
                    # two package.json files with one name: the one nearest the root owns it
                    if isinstance(nm, str) and (nm not in self.workspaces or
                                                rel.count("/") < self.workspaces[nm][0].count("/") + 1):
                        self.workspaces[nm] = (_parent(rel), data)
        self._cfg = {}
        self._near = {}
        self.unresolved_relative = 0
        self.relative_total = 0
        self.guessed = 0
        self.alias_total = 0       # imports that match a tsconfig path, a "#" import or an "@/" or "~/" prefix
        self.alias_unresolved = 0

    # tsconfig ---------------------------------------------------------------
    def _cfg_path(self, here, ref):
        """The config file that `extends` or `references` names, relative to the root, or None if it is out of reach."""
        target = os.path.normpath(_join(here, ref)).replace(os.sep, "/")
        if not target.endswith(".json"):
            target = _join(target, "tsconfig.json") if os.path.isdir(os.path.join(self.root, target)) else target + ".json"
        ups = 0
        for part in target.split("/"):
            if part != "..":
                break
            ups += 1
        return target if ups <= self.up_limit else None

    def _load_cfg(self, rel, depth=0):
        if rel in self._cfg:
            return self._cfg[rel]
        self._cfg[rel] = {}
        data = _jsonc(_read(self.root, rel))
        if not isinstance(data, dict):
            self.unread_configs.append(rel)
            return {}
        here = _parent(rel) if not rel.startswith("..") else os.path.dirname(rel)
        merged = {}
        ext = data.get("extends")
        for e in ([ext] if isinstance(ext, str) else ext if isinstance(ext, list) else []):
            if isinstance(e, str) and e.startswith("."):
                target = self._cfg_path(here, e)
                if target is None:
                    self.unread_configs.append(_join(here, e))
                elif depth < 8:
                    parent = dict(self._load_cfg(target, depth + 1))
                    parent.pop("_refs", None)
                    merged.update(parent)
        opts = data.get("compilerOptions") or {}
        if isinstance(opts, dict):
            if isinstance(opts.get("baseUrl"), str):
                b = os.path.normpath(_join(here, opts["baseUrl"]) if here else opts["baseUrl"]).replace(os.sep, "/")
                merged["baseUrl"] = "" if b == "." else b
            if isinstance(opts.get("paths"), dict):
                merged["paths"] = opts["paths"]
                merged["pathsHome"] = here
            for flag in ("verbatimModuleSyntax", "emitDecoratorMetadata", "preserveValueImports"):
                if flag in opts:
                    merged[flag] = bool(opts[flag])
        if "paths" in merged:
            # TypeScript resolves paths against baseUrl when one is set anywhere in the chain, otherwise against the
            # folder of the config that defines them
            merged["pathsBase"] = merged["baseUrl"] if "baseUrl" in merged else merged.get("pathsHome", here)
        refs = []
        for r in data.get("references") or []:
            if isinstance(r, dict) and isinstance(r.get("path"), str) and depth < 8:
                target = self._cfg_path(here, r["path"])
                if target:
                    sub = self._load_cfg(target, depth + 1)
                    raw = _jsonc(_read(self.root, target))
                    inc = raw.get("include") if isinstance(raw, dict) else None
                    refs.append((_parent(target), inc if isinstance(inc, list) else ["**/*"], sub))
        if refs:
            merged["_refs"] = refs
        self._cfg[rel] = merged
        return merged

    @staticmethod
    def _included(cfg_dir, patterns, path):
        if cfg_dir and not path.startswith(cfg_dir + "/"):
            return False
        rel = path[len(cfg_dir) + 1:] if cfg_dir else path
        for pat in patterns:
            if not isinstance(pat, str):
                continue
            pat = pat[2:] if pat.startswith("./") else pat
            if not any(ch in pat for ch in "*?["):
                if rel == pat or rel.startswith(pat.rstrip("/") + "/"):
                    return True
            elif fnmatch.fnmatch(rel, pat) or fnmatch.fnmatch(rel, pat.replace("**/", "")):
                return True
        return False

    def config_for(self, path):
        """The compiler options that apply to `path`: the nearest tsconfig.json, or the project it references
        (for example tsconfig.app.json in a Vite app) whose include list matches the file."""
        d, walked = _parent(path), []
        while True:
            if d in self._near:
                cfg = self._near[d]
                break
            walked.append(d)
            if d in self.tsconfigs:
                cfg = self._load_cfg(self.tsconfigs[d])
                for ref_dir, inc, sub in cfg.get("_refs", ()):
                    if self._included(ref_dir, inc, path):
                        cfg = sub
                        break
                break
            if d == "":
                cfg = {}
                for k in range(1, self.up_limit + 1):   # a tsconfig above a measured subfolder
                    cand = "/".join([".."] * k) + "/tsconfig.json"
                    if os.path.isfile(os.path.join(self.root, cand)):
                        cfg = self._load_cfg(cand)
                        break
                break
            d = _parent(d)
        for w in walked:
            self._near[w] = cfg
        return cfg

    def _norm(self, a, b):
        """Join and normalise a path relative to the root. A path that leaves the root through a config above it
        and comes back in (../../apps/web/src/x for the root apps/web) becomes root-relative again."""
        q = os.path.normpath(_join(a, b)).replace(os.sep, "/")
        if q.startswith("..") and self.up:
            t = os.path.normpath(_join(self.up, q)).replace(os.sep, "/")
            if t == self.up:
                return ""
            if t.startswith(self.up + "/"):
                return t[len(self.up) + 1:]
        return q

    # files --------------------------------------------------------------------
    def try_file(self, base):
        if base.startswith("../") or base == "..":
            return None
        if base in self.index:
            return base
        ext = os.path.splitext(base)[1]
        if ext in self.SWAP:
            stem = base[:-len(ext)]
            for e in self.SWAP[ext]:
                if stem + e in self.index:
                    return stem + e
        for e in self.TRY_EXT:
            if base + e in self.index:
                return base + e
        for e in self.TRY_EXT:
            if _join(base, "index" + e) in self.index:
                return _join(base, "index" + e)
        return None

    def _package_entry(self, pdir, data, sub):
        if sub:
            for base in (_join(pdir, sub), _join(pdir, "src/" + sub)):
                hit = self.try_file(base)
                if hit:
                    return hit
            return None
        cands = []
        for key in ("source", "types", "typings", "module", "main", "browser"):
            if isinstance(data.get(key), str):
                cands.append(data[key])
        exp = data.get("exports")
        if isinstance(exp, str):
            cands.append(exp)
        elif isinstance(exp, dict):
            dot = exp.get(".", exp)
            while isinstance(dot, dict):
                dot = next((dot[k] for k in ("source", "types", "import", "default", "require", "node") if k in dot),
                           next(iter(dot.values()), None))
            if isinstance(dot, str):
                cands.append(dot)
        for c in cands:
            c = c[2:] if c.startswith("./") else c
            c = re.sub(r"\.d\.(m|c)?ts$", "", c)
            for variant in (c, re.sub(r"^(dist|lib|build|esm|cjs|es|out)/", "src/", c)):
                hit = self.try_file(_join(pdir, variant))
                if hit:
                    return hit
        for base in (_join(pdir, "src/index"), _join(pdir, "index"), _join(pdir, "src")):
            hit = self.try_file(base)
            if hit:
                return hit
        return None

    def resolve(self, path, spec):
        spec = spec.split("?", 1)[0]
        if not spec or self.ASSET.search(spec):
            return None
        here = _parent(path)
        if spec.startswith("./") or spec.startswith("../") or spec in (".", ".."):
            self.relative_total += 1
            base = os.path.normpath(_join(here, spec)).replace(os.sep, "/")
            if base.startswith(".."):
                return None
            hit = self.try_file("" if base == "." else base)
            if not hit:
                self.unresolved_relative += 1
            return hit
        if spec.startswith("/") or spec.startswith("node:") or re.match(r"^[a-z]+:", spec):
            return None
        cfg = self.config_for(path)
        counted = False
        if cfg.get("paths"):
            best = None
            for pattern, targets in cfg["paths"].items():
                if not isinstance(targets, list):
                    continue
                if "*" in pattern:
                    pre, post = pattern.split("*", 1)
                    if spec.startswith(pre) and spec.endswith(post) and len(spec) >= len(pre) + len(post):
                        if best is None or len(pre) > len(best[0]):
                            best = (pre, targets, spec[len(pre):len(spec) - len(post)] if post else spec[len(pre):])
                elif pattern == spec:
                    best = (pattern + "\0", targets, "")
                    break
            if best:
                self.alias_total += 1
                counted = True
                for t in best[1]:
                    if not isinstance(t, str):
                        continue
                    t = t.replace("*", best[2])
                    hit = self.try_file(self._norm(cfg["pathsBase"], t))
                    if hit:
                        return hit
                if not spec.startswith("@/") and not spec.startswith("~/"):
                    # a path alias that names no file; it may still be a package that shares the prefix
                    first_ = spec.split("/")[0]
                    pkg_ = "/".join(spec.split("/")[:2]) if spec.startswith("@") else first_
                    if pkg_ not in self.deps and pkg_ not in self.workspaces and first_ not in NODE_BUILTINS:
                        self.alias_unresolved += 1
        if spec.startswith("#"):
            self.alias_total += 1
            d = here
            while True:
                data = self.pkg_json.get(d)
                if data and isinstance(data.get("imports"), dict):
                    for key, tgt in data["imports"].items():
                        while isinstance(tgt, dict):
                            tgt = next((tgt[k] for k in ("source", "types", "import", "default", "node") if k in tgt),
                                       next(iter(tgt.values()), None))
                        if not isinstance(tgt, str):
                            continue
                        if "*" in key:
                            pre, post = key.split("*", 1)
                            if spec.startswith(pre) and spec.endswith(post):
                                tgt = tgt.replace("*", spec[len(pre):len(spec) - len(post)] if post else spec[len(pre):])
                            else:
                                continue
                        elif key != spec:
                            continue
                        hit = self.try_file(os.path.normpath(_join(d, tgt)).replace(os.sep, "/"))
                        if hit:
                            return hit
                    break
                if d == "":
                    break
                d = _parent(d)
            self.alias_unresolved += 1
        first = spec.split("/")[0]
        pkg = "/".join(spec.split("/")[:2]) if spec.startswith("@") else first
        if pkg in self.workspaces:
            pdir, data = self.workspaces[pkg]
            hit = self._package_entry(pdir, data, spec[len(pkg) + 1:] if len(spec) > len(pkg) else "")
            if hit:
                return hit
        if "baseUrl" in cfg:   # TypeScript tries baseUrl before node_modules and built-ins
            hit = self.try_file(self._norm(cfg["baseUrl"], spec))
            if hit:
                return hit
        if first in NODE_BUILTINS or pkg in self.deps:
            return None
        if spec.startswith("@/") or spec.startswith("~/"):
            self.alias_total += 0 if counted else 1
            d = here
            while True:
                for base in (_join(d, "src/" + spec[2:]), _join(d, spec[2:]) if d in self.pkg_json else None):
                    if base:
                        hit = self.try_file(base)
                        if hit:
                            self.guessed += 1
                            return hit
                if d == "":
                    break
                d = _parent(d)
            self.alias_unresolved += 1
            return None
        if "/" in spec and not spec.startswith("@"):
            d = here
            while True:
                if (_join(d, "src/" + first)) in self._dirs():
                    hit = self.try_file(_join(d, "src/" + spec))
                    if hit:
                        self.guessed += 1
                        return hit
                if d == "":
                    break
                d = _parent(d)
        return None

    def _dirs(self):
        if not hasattr(self, "_dirset"):
            s = set()
            for p in self.index:
                d = _parent(p)
                while d and d not in s:
                    s.add(d)
                    d = _parent(d)
            self._dirset = s
        return self._dirset


def _export_kind(files, resolver, path, name, seen):
    """'type', 'value' or None (unknown) for an exported name, following re-exports and `export *`."""
    key = (path, name)
    if key in seen:
        return None
    seen.add(key)
    wf = files.get(path)
    if wf is None:
        return None
    if not wf.is_ts:
        return "value"
    if name == "*":
        return "value" if _has_value(files, resolver, path, set()) else "type"
    e = wf.exports.get(name)
    if e == "type" or e == "value":
        return e
    if isinstance(e, tuple):
        if e[0] == "re":
            t = resolver.resolve(path, e[1])
            return _export_kind(files, resolver, t, e[2], seen) if t else None
        if e[0] == "local":
            if e[1] in wf.local_types:
                return "type"
            return "value"
    if name == "default":
        return None
    for spec in wf.stars:
        t = resolver.resolve(path, spec)
        if t:
            k = _export_kind(files, resolver, t, name, seen)
            if k:
                return k
    return None


def _has_value(files, resolver, path, seen):
    if path in seen:
        return False
    seen.add(path)
    wf = files.get(path)
    if wf is None or not wf.is_ts:
        return True
    if wf.has_value_export:
        return True
    for name, e in wf.exports.items():
        if isinstance(e, tuple) and e[0] == "re":
            t = resolver.resolve(path, e[1])
            if t is None or _export_kind(files, resolver, t, e[2], set()) != "type":
                return True
    for spec in wf.stars:
        t = resolver.resolve(path, spec)
        if t is None or _has_value(files, resolver, t, seen):
            return True
    return False


def web_edges(sources, resolver):
    """Return {(src, dst): kind} for all JS/TS/Vue/Svelte files."""
    files = {p: scan_web(t, p) for p, t in sources.items() if os.path.splitext(p)[1] in WEB_EXT}
    edges = {}
    for path, wf in files.items():
        cfg = resolver.config_for(path) if wf.is_ts else {}
        verbatim = bool(cfg.get("verbatimModuleSyntax") or cfg.get("preserveValueImports"))
        # usage-based elision is left out for Vue and Svelte script blocks (the template can use any import), and
        # when the compiler keeps imports by design
        usage_ok = wf.is_ts and not wf.sfc and not verbatim and not cfg.get("emitDecoratorMetadata")
        for spec, form, bindings, explicit in wf.imports:
            target = resolver.resolve(path, spec)
            if not target or target == path:
                continue
            if form in ("side", "require"):
                kind = "runtime"
            elif form in ("dynamic", "lazyrequire"):
                kind = "deferred"
            elif form == "typeimport" or explicit:
                kind = "type"
            elif not wf.is_ts:
                kind = "runtime"
            elif form == "reexport":
                if not bindings or bindings[0][0] == "*":   # `export *` and `export * as N` stay in the output
                    kind = "runtime"
                else:
                    kinds = [b[2] or (not verbatim and _export_kind(files, resolver, target, b[0], set()) == "type")
                             for b in bindings]
                    kind = "type" if bindings and all(kinds) else "runtime"
            else:
                if not bindings:
                    kind = "runtime"
                else:
                    all_type = True
                    for imported, local, is_t in bindings:
                        if is_t:
                            continue
                        if not verbatim and imported != "*" and \
                                _export_kind(files, resolver, target, imported, set()) == "type":
                            continue
                        if usage_ok and wf.type_use.get(local, False):
                            continue
                        all_type = False
                        break
                    kind = "type" if all_type else "runtime"
            key = (path, target)
            if key not in edges or KIND_RANK[kind] < KIND_RANK[edges[key]]:
                edges[key] = kind
    return edges


# ------------------------------------------------------------------ extraction
def extract(sources, info=None, root=".", prefix=None):
    """Return ({(src, dst): kind}, stats)."""
    info = info or {"configs": [], "requirements": []}
    py_deps, js_deps = declared_dependencies(root, info) if root else (set(), set())
    pyr = PyResolver(sources, info, prefix or [], py_deps)
    problems = []
    edges = {}
    for path, src in sources.items():
        if path.endswith(".py"):
            for t, kind in py_imports(path, src, pyr, problems).items():
                edges[(path, t)] = kind
    web = WebResolver(sources, info, root, js_deps)
    edges.update(web_edges(sources, web))
    stats = {"parse_errors": len(problems), "parse_error_files": [p for p, _ in problems[:20]],
             "relative_imports": pyr.relative_total + web.relative_total,
             "unresolved_relative": pyr.unresolved_relative + web.unresolved_relative,
             "alias_guesses": web.guessed, "alias_imports": web.alias_total,
             "unresolved_alias": web.alias_unresolved, "unread_configs": sorted(set(web.unread_configs))[:10]}
    return edges, stats


# ------------------------------------------------------------------ graph algorithms
def sccs(n, adj):
    """Tarjan, iterative. Components come out sinks-first (reverse topological)."""
    index = [None] * n
    low = [0] * n
    on = [False] * n
    stack, comps, counter = [], [], 0
    for root in range(n):
        if index[root] is not None:
            continue
        work = [(root, 0)]
        while work:
            v, i = work.pop()
            if i == 0:
                index[v] = low[v] = counter
                counter += 1
                stack.append(v)
                on[v] = True
            descended = False
            for j in range(i, len(adj[v])):
                w = adj[v][j]
                if index[w] is None:
                    work.append((v, j + 1))
                    work.append((w, 0))
                    descended = True
                    break
                if on[w]:
                    low[v] = min(low[v], index[w])
            if descended:
                continue
            if low[v] == index[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on[w] = False
                    comp.append(w)
                    if w == v:
                        break
                comps.append(comp)
            if work:
                low[work[-1][0]] = min(low[work[-1][0]], low[v])
    return comps


def els_order(nodes, succ, pred, rank):
    """Eades-Lin-Smyth with heaps: order nodes so that few (weighted) edges point backwards. O(m log n).
    succ[u] and pred[u] map neighbours inside `nodes` to weights."""
    alive = set(nodes)
    od = {u: sum(succ[u].values()) for u in nodes}
    idg = {u: sum(pred[u].values()) for u in nodes}
    sinks = [(rank[u], u) for u in nodes if od[u] == 0]
    srcs = [(rank[u], u) for u in nodes if idg[u] == 0]
    delta = [(idg[u] - od[u], rank[u], u) for u in nodes]
    heapq.heapify(sinks); heapq.heapify(srcs); heapq.heapify(delta)
    s1, s2 = [], []

    def remove(u):
        alive.discard(u)
        for v, w in succ[u].items():
            if v in alive:
                idg[v] -= w
                if idg[v] == 0:
                    heapq.heappush(srcs, (rank[v], v))
                heapq.heappush(delta, (idg[v] - od[v], rank[v], v))
        for v, w in pred[u].items():
            if v in alive:
                od[v] -= w
                if od[v] == 0:
                    heapq.heappush(sinks, (rank[v], v))
                heapq.heappush(delta, (idg[v] - od[v], rank[v], v))

    while alive:
        moved = True
        while moved:
            moved = False
            while sinks:
                _, u = heapq.heappop(sinks)
                if u in alive and od[u] == 0:
                    s2.append(u)
                    remove(u)
                    moved = True
            while srcs:
                _, u = heapq.heappop(srcs)
                if u in alive and idg[u] == 0:
                    s1.append(u)
                    remove(u)
                    moved = True
        if not alive:
            break
        while True:
            d, _, u = heapq.heappop(delta)
            if u in alive and d == idg[u] - od[u]:
                break
        s1.append(u)
        remove(u)
    return s1 + s2[::-1]


def exact_order(nodes, edge_list, weights=None):
    """Minimum (weighted) feedback arc set by dynamic programming over subsets, for small components.
    Returns an order; the edges that point backwards in it are a minimum set to cut."""
    n = len(nodes)
    ix = {u: i for i, u in enumerate(nodes)}
    outmask = [0] * n
    outw = [[] for _ in range(n)]
    for e in edge_list:
        s, t = ix[e[0]], ix[e[1]]
        outmask[s] |= 1 << t
        if weights is not None:
            outw[s].append((1 << t, weights[e]))
    full = (1 << n) - 1
    best = [None] * (1 << n)
    choice = [0] * (1 << n)
    best[0] = 0
    for S in range(1 << n):
        f = best[S]
        if f is None:
            continue
        rest = full & ~S
        while rest:
            low = rest & -rest
            v = low.bit_length() - 1
            if weights is None:
                c = f + (outmask[v] & S).bit_count()
            else:
                c = f + sum(wt for bit, wt in outw[v] if S & bit)
            T = S | low
            if best[T] is None or c < best[T]:
                best[T] = c
                choice[T] = v
            rest ^= low
    order, S = [], full
    while S:
        v = choice[S]
        order.append(nodes[v])
        S &= ~(1 << v)
    return order[::-1]


def _reaches(start, goal, succ, members, removed):
    seen, stack = {start}, [start]
    while stack:
        u = stack.pop()
        if u == goal:
            return True
        for v in succ[u]:
            if v in members and v not in seen and (u, v) not in removed:
                seen.add(v)
                stack.append(v)
    return False


def _sift(order, succ, pred, budget=30_000_000, max_passes=10):
    """Insertion local search: move each node to the slot where the fewest of its edges point backwards, and repeat
    until nothing improves. Each pass costs about n*n steps, so large components get fewer passes."""
    n = len(order)
    passes = min(max_passes, budget // max(1, n * n))
    for _ in range(passes):
        improved = False
        for u in list(order):
            i = order.index(u)
            rest = order[:i] + order[i + 1:]
            su, pu = succ[u], pred[u]
            c = sum(1 for x in pu if x != u)
            best_j, best_c, cur_c = 0, c, None
            for j, x in enumerate(rest):
                if j == i:
                    cur_c = c
                c += (x in su) - (x in pu)
                if c < best_c:
                    best_j, best_c = j + 1, c
            if cur_c is None:
                cur_c = c
            if best_c < cur_c:
                order = rest[:best_j] + [u] + rest[best_j:]
                improved = True
        if not improved:
            break
    return order


def _search(order, succ, pred, edges, budget=12_000_000, penalty=None):
    """Iterated local search: move or reverse a short block of the best order, sift again, keep the result if fewer
    edges point backwards (then, on a tie, if their penalty is lower). The seed depends only on the component, so
    runs repeat exactly."""
    n = len(order)
    if n < 4:
        return order
    rng = random.Random(n * 7919 + len(edges))

    def back(o):
        p = {u: i for i, u in enumerate(o)}
        bad = [(u, v) for u, v in edges if p[v] < p[u]]
        return len(bad), sum(penalty(u, v) for u, v in bad) if penalty else 0
    best, best_c = order, back(order)
    tries = min(200, budget // (n * n * 3))
    for _ in range(tries):
        o = list(best)
        size = rng.randint(2, max(2, n // 8))
        i = rng.randrange(0, n - size + 1)
        block = o[i:i + size]
        if rng.random() < 0.5:
            o[i:i + size] = block[::-1]
        else:
            del o[i:i + size]
            t = rng.randrange(0, len(o) + 1)
            o[t:t] = block
        o = _sift(o, succ, pred, budget=n * n * 3, max_passes=3)
        c = back(o)
        if c < best_c:
            best, best_c = o, c
    return best


def cycle_cuts(members, succ_all, rank, penalty=None):
    """For one strongly connected component: a small set of edges whose removal breaks every cycle, and an order in
    which every other edge points forward. Exact for up to 14 files; otherwise greedy, local search and a put-back
    pass. Among cut sets of the same size, the one with the lowest total penalty wins: the caller gives a lower
    penalty to imports inside functions and a higher one to imports in package __init__ and index files."""
    ms = set(members)
    edges = [(u, v) for u in members for v in succ_all[u] if v in ms]
    nodes = sorted(members, key=rank.get)
    if len(nodes) <= 14:
        weights = None
        if penalty:
            big = 3 * len(edges) + 1   # larger than any total penalty, so the count of cuts comes first
            weights = {e: big + penalty(*e) for e in edges}
        order = exact_order(nodes, edges, weights)
        exact = True
    else:
        succ = {u: {v: 1 for v in succ_all[u] if v in ms} for u in nodes}
        pred = {u: {} for u in nodes}
        for u, v in edges:
            pred[v][u] = 1
        order = _search(_sift(els_order(nodes, succ, pred, rank), succ, pred), succ, pred, edges, penalty=penalty)
        exact = False
    pos = {u: i for i, u in enumerate(order)}
    cuts = {(u, v) for u, v in edges if pos[v] < pos[u]}
    if not exact and len(cuts) * len(edges) <= 40_000_000:
        for e in sorted(cuts, key=lambda e: (-(penalty(*e) if penalty else 0), pos[e[0]] - pos[e[1]], pos[e[0]])):
            trial = cuts - {e}
            if not _reaches(e[1], e[0], succ_all, ms, trial):
                cuts = trial
    # topological order of the component without the cuts, ties broken by the greedy order
    indeg = {u: 0 for u in nodes}
    for u, v in edges:
        if (u, v) not in cuts:
            indeg[v] += 1
    heap = [(pos[u], u) for u in nodes if indeg[u] == 0]
    heapq.heapify(heap)
    topo = []
    while heap:
        _, u = heapq.heappop(heap)
        topo.append(u)
        for v in succ_all[u]:
            if v in ms and (u, v) not in cuts:
                indeg[v] -= 1
                if indeg[v] == 0:
                    heapq.heappush(heap, (pos[v], v))
    return cuts, topo, exact


def module_order(names, weights, start):
    """Order modules so that few dependencies point backwards: exact for up to 12 modules, otherwise greedy plus
    single-module moves. Used only for the views and the wrong-way leads, never for the score."""
    rank = {m: i for i, m in enumerate(start)}
    if len(names) <= 12:
        es = [(a, b) for (a, b) in weights if a != b]
        return exact_order(sorted(names, key=rank.get), es, weights)
    succ = {m: {} for m in names}
    pred = {m: {} for m in names}
    for (a, b), w in weights.items():
        if a != b:
            succ[a][b] = succ[a].get(b, 0) + w
            pred[b][a] = pred[b].get(a, 0) + w
    order = els_order(sorted(names, key=rank.get), succ, pred, rank)
    if len(order) > 400:
        return order
    for _ in range(6):
        improved = False
        for m in list(order):
            i = order.index(m)
            rest = order[:i] + order[i + 1:]
            # cost of placing m at each slot: edges m->x with x before m, and x->m with x after m
            # slot 0: everything after m
            c = sum(pred[m].get(x, 0) for x in rest)
            costs = [c]
            for x in rest:
                c += succ[m].get(x, 0) - pred[m].get(x, 0)
                costs.append(c)
            best_j = min(range(len(costs)), key=lambda j: (costs[j], abs(j - i)))
            if costs[best_j] < costs[i]:
                order = rest[:best_j] + [m] + rest[best_j:]
                improved = True
        if not improved:
            break
    return order


# ------------------------------------------------------------------ modules and layers
def module_map(paths, depth=None, layers=None):
    """Assign each file to a module: declared layers, or folders at a fixed depth, or (default) folders split further
    wherever one would swallow a big share of the code."""
    if layers:
        def layer(p):
            hit = max((l for l in layers if p == l or p.startswith(l + "/")), key=len, default=None)
            return hit if hit is not None else "(other)"
        return {p: layer(p) for p in paths}, 0
    dirs = {p: p.split("/")[:-1] for p in paths}
    cut = lambda p, d: "/".join(dirs[p][:d]) if dirs[p] else "./"
    if depth:
        return {p: cut(p, depth) for p in paths}, depth
    base = 1
    for base in range(1, 5):
        if len({cut(p, base) for p in paths}) >= 8:
            break
    level = {p: base for p in paths}
    limit = max(25, len(paths) // 6)
    for _ in range(8):
        groups = {}
        for p in paths:
            groups.setdefault(cut(p, level[p]), []).append(p)
        big = [g for g in groups.values() if len(g) > limit and any(len(dirs[p]) > level[p] for p in g)]
        if not big:
            break
        for g in big:
            for p in g:
                if len(dirs[p]) > level[p]:
                    level[p] += 1
    return {p: cut(p, level[p]) for p in paths}, "auto"


def read_layers(path):
    out = []
    with open(path, encoding="utf-8") as fh:
        for line in fh:
            line = line.split("#", 1)[0].strip()
            if line.startswith("./"):
                line = line[2:]
            line = line.strip("/")
            if line and line not in out:
                out.append(line)
    return out


# ------------------------------------------------------------------ the score
# Calibrated against a blind panel of language-model raters on 24 public repos (see references/CALIBRATION.md).
# Both parts are ratios, so they stay the same when the repo grows with code of the same shape, and files with no
# internal imports do not count. Below 200 internal dependencies the cuts part divides by 200. This reduces the cut
# density that one pair of files can give.
SCORE_MODEL = {"weights": {"cycles": 0.55, "cuts": 0.45},
               "scales": {"cycles": 0.30, "cuts": 0.0003},
               "cycle_size_scale": 80,
               "component_share": 2,
               "min_deps": 200}
BANDS = ((2.5, "clean"), (4.0, "mostly tidy"), (5.5, "tangled in places"), (7.0, "tangled"), (8.5, "badly tangled"),
         (99, "spaghetti"))


def cycle_weight(size, component=None, model=None):
    """How much one cycle of `size` files counts: 1 - exp(-(size - 1) / scale), where scale is 80 files, or twice
    the size of the cycle's own component when that is smaller. In a component of 40 files or more, a pair of files
    counts about 1%, a 10-file cycle about 11%, a 50-file cycle about half and a 200-file cycle about 90%. In a small
    component the same cycle counts more, because it holds more of the code around it."""
    model = model or SCORE_MODEL
    scale = model["cycle_size_scale"]
    if component:
        scale = min(scale, model["component_share"] * component)
    return 1 - math.exp(-(size - 1) / scale)


def tangle_score(cycles, connected_files, deps, model=None):
    """One number from 1 (clean) up to 8.9 at most (every file in one knot). `cycles` is a list of
    (files in the cycle, cuts that break it) or (files, cuts, files in its component).
      cycles  weighted files in cycles / connected files
      cuts    weighted cuts / max(internal dependencies, 200)
    Each part passes through x / (x + scale), then the weighted sum maps to 1..10. The floor of 200 dependencies
    reduces the cut density that one pair of files can give in a small repo."""
    model = model or SCORE_MODEL
    w, k = model["weights"], model["scales"]
    weighted = [(c[0], c[1], cycle_weight(c[0], c[2] if len(c) > 2 else None, model)) for c in cycles]
    wf = sum(n * g for n, _, g in weighted)
    wc = sum(c * g for _, c, g in weighted)
    x = {"cycles": wf / connected_files if connected_files else 0.0, "cuts": wc / max(deps, model["min_deps"])}
    parts = {p: x[p] / (x[p] + k[p]) for p in x}
    score = round(1 + 9 * sum(w[p] * parts[p] for p in parts), 1)
    verdict = next(label for limit, label in BANDS if score < limit)
    return {"score": score, "verdict": verdict, "score_inputs": {p: round(x[p], 5) for p in x},
            "score_parts": {p: round(parts[p], 3) for p in parts},
            "score_points": {p: round(9 * w[p] * parts[p], 2) for p in parts}}


# ------------------------------------------------------------------ analysis
def analyse(sources, edges, depth=None, layers=None, mode="runtime"):
    """edges: {(src, dst): kind}. mode chooses which import kinds form the graph."""
    max_rank = EDGE_MODES[mode]
    paths = sorted(sources)
    n = len(paths)
    ix = {p: i for i, p in enumerate(paths)}
    loc = [_nonblank(sources[p]) for p in paths]
    included, left_out = {}, {"type": 0, "main": 0, "deferred": 0, "runtime": 0}
    for (s, t), kind in edges.items():
        if s in ix and t in ix and s != t:
            if KIND_RANK[kind] <= max_rank:
                included[(ix[s], ix[t])] = kind
            else:
                left_out[kind] += 1
    E = sorted(included)
    succ = [[] for _ in range(n)]
    for s, t in E:
        succ[s].append(t)
    comps = sccs(n, succ)
    comp_of = [0] * n
    for ci, c in enumerate(comps):
        for v in c:
            comp_of[v] = ci
    # weakly connected components
    parent = list(range(n))

    def find(x):
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x
    for s, t in E:
        a, b = find(s), find(t)
        if a != b:
            parent[a] = b
    deg = [0] * n
    for s, t in E:
        deg[s] += 1
        deg[t] += 1
    connected = [v for v in range(n) if deg[v]]
    wcc_size = {}
    for v in connected:
        r = find(v)
        wcc_size[r] = wcc_size.get(r, 0) + 1
    # cuts per cycle, on the file graph alone
    base_rank = {v: v for v in range(n)}
    cut_set, intra_order, exact_all = set(), {}, True
    hub = [paths[v].rsplit("/", 1)[-1].split(".", 1)[0] in ("__init__", "index") for v in range(n)]

    def penalty(u, v):
        return (0 if included[(u, v)] == "deferred" else 1) + (1 if hub[u] else 0)
    for ci, c in enumerate(comps):
        if len(c) > 1:
            cuts, topo, exact = cycle_cuts(c, succ, base_rank, penalty)
            cut_set |= cuts
            exact_all = exact_all and exact
            for i, u in enumerate(topo):
                intra_order[u] = i
    # file rank: condensation in topological order, then the cut-free order inside each cycle
    file_rank, r = [0] * n, 0
    for c in reversed(comps):
        members = sorted(c, key=lambda u: intra_order.get(u, u))
        for v in members:
            file_rank[v] = r
            r += 1
    # modules and their order
    mmap, mdepth = module_map(paths, depth, layers)
    mod = [mmap[p] for p in paths]
    names = sorted(set(mod))
    w = {}
    for s, t in E:
        if mod[s] != mod[t]:
            w[(mod[s], mod[t])] = w.get((mod[s], mod[t]), 0) + 1
    if layers:
        order = [l for l in layers if l in names] + [m for m in names if m not in layers]
    else:
        mean_rank = {m: 0.0 for m in names}
        cnt = {m: 0 for m in names}
        for v in range(n):
            mean_rank[mod[v]] += file_rank[v]
            cnt[mod[v]] += 1
        start = sorted(names, key=lambda m: (mean_rank[m] / cnt[m], m))
        order = module_order(names, w, start)
    mrank = {m: i for i, m in enumerate(order)}
    final = sorted(range(n), key=lambda v: (mrank[mod[v]], file_rank[v]))
    pos = {v: i for i, v in enumerate(final)}
    kinds = []
    for s, t in E:
        # with declared layers, an edge that touches a file outside every layer is not called backward
        outside = bool(layers) and (mod[s] == "(other)" or mod[t] == "(other)")
        kinds.append(2 if (s, t) in cut_set else (1 if pos[t] < pos[s] and not outside else 0))
    # reach, inside each file's own component
    reach_bits = [0] * len(comps)
    for ci, c in enumerate(comps):
        bits = 0
        for v in c:
            bits |= 1 << v
            for t in succ[v]:
                if comp_of[t] != ci:
                    bits |= reach_bits[comp_of[t]]
        reach_bits[ci] = bits
    reach = [reach_bits[comp_of[v]].bit_count() - 1 for v in range(n)]
    reach_share = [reach[v] / (wcc_size[find(v)] - 1) if deg[v] and wcc_size[find(v)] > 1 else 0.0 for v in range(n)]
    fan_in, fan_out, score = [0] * n, [0] * n, [0] * n
    deferred_in_graph = 0
    for (s, t), k in zip(E, kinds):
        fan_out[s] += 1
        fan_in[t] += 1
        score[s] += k
        score[t] += k
        if included[(s, t)] == "deferred":
            deferred_in_graph += 1
    cyc_comps = sorted((c for c in comps if len(c) > 1), key=lambda c: (-len(c), min(paths[v] for v in c)))
    cyc_id = {}
    for i, c in enumerate(cyc_comps):
        for v in c:
            cyc_id[v] = i + 1
    # the parts of the score
    N = len(connected)
    in_cycle = sum(len(c) for c in cyc_comps)
    largest_by_wcc = {}
    for c in cyc_comps:
        root_ = find(c[0])
        largest_by_wcc[root_] = max(largest_by_wcc.get(root_, 0), len(c))
    knot_files = sum(largest_by_wcc.values())
    cycle_share = in_cycle / N if N else 0.0
    knot_share = knot_files / N if N else 0.0
    cut_share = len(cut_set) / len(E) if E else 0.0
    # files whose cycle exists only through deferred imports
    rt_succ = [[] for _ in range(n)]   # the graph without imports inside functions
    for (s, t), kind in included.items():
        if kind != "deferred":
            rt_succ[s].append(t)
    rt_cycle_files = sum(len(c) for c in sccs(n, rt_succ) if len(c) > 1)
    # layers: wrong-way dependencies between declared layers only
    layer_info = None
    if layers:
        declared = set(layers)
        unmatched = sum(1 for m in mod if m == "(other)")
        empty = [l for l in layers if l not in names]
        viol = sum(1 for s, t in E if mod[s] in declared and mod[t] in declared and mrank[mod[t]] < mrank[mod[s]])
        between = sum(1 for s, t in E if mod[s] in declared and mod[t] in declared and mod[s] != mod[t])
        layer_info = {"layers": layers, "unmatched_files": unmatched, "empty_layers": empty, "violations": viol,
                      "cross_layer_deps": between}
    wrong_way = sum(1 for (s, t), k in zip(E, kinds) if k == 1)
    files = [{"p": paths[v], "m": mrank[mod[v]], "loc": loc[v], "fi": fan_in[v], "fo": fan_out[v], "sc": score[v],
              "cy": cyc_id.get(v, 0), "reach": reach[v]} for v in final]
    out_edges = [[pos[s], pos[t], k] + ([1] if included[(s, t)] == "deferred" else []) for (s, t), k in zip(E, kinds)]
    M = len(order)
    matrix = [[[0, 0] for _ in range(M)] for _ in range(M)]
    for (s, t), k in zip(E, kinds):
        cell = matrix[mrank[mod[s]]][mrank[mod[t]]]
        cell[0] += 1
        cell[1] = max(cell[1], k)
    modules = [{"name": m, "n": sum(1 for x in mod if x == m), "loc": sum(l for l, x in zip(loc, mod) if x == m)}
               for m in order]
    cycles = []
    for i, c in enumerate(cyc_comps):
        cs = set(c)
        cut = sorted([pos[s], pos[t]] for s, t in cut_set if s in cs)
        deferred_cuts = sum(1 for s, t in cut_set if s in cs and included[(s, t)] == "deferred")
        wcc = wcc_size[find(c[0])]
        cycles.append({"id": i + 1, "files": sorted(pos[v] for v in c), "cut": cut, "deferred_cuts": deferred_cuts,
                       "component_files": wcc})
    summary = {
        "files": n, "loc": sum(loc), "connected_files": N, "deps": len(E), "deferred_deps": deferred_in_graph,
        "left_out_deps": {k: v for k, v in left_out.items() if v}, "modules": M,
        "cycles": len(cyc_comps), "cycle_files": in_cycle, "cycle_pct": round(100 * cycle_share, 1),
        "largest_cycle": len(cyc_comps[0]) if cyc_comps else 0, "knot_files": knot_files,
        "knot_pct": round(100 * knot_share, 1), "cut_edges": len(cut_set), "cut_pct": round(100 * cut_share, 2),
        "cuts_exact": exact_all, "cycle_files_import_time": rt_cycle_files,
        "module_wrong_way": wrong_way, "reach_pct": round(100 * sum(reach_share) / N, 1) if N else 0.0,
        "cross_module_pct": round(100 * sum(1 for s, t in E if mod[s] != mod[t]) / len(E), 1) if E else 0.0,
        "edge_mode": mode,
    }
    sizes_cuts = [(len(c["files"]), len(c["cut"]), c["component_files"]) for c in cycles]
    summary.update(tangle_score(sizes_cuts, N, len(E)))
    return {"summary": summary, "modules": modules, "files": files, "edges": out_edges, "cycles": cycles,
            "matrix": matrix, "depth": mdepth, "layers": layer_info}


# ------------------------------------------------------------------ coverage and confidence
def assess(summary, info, stats):
    m_total = sum(info.get("measured_lines", {}).values())
    o_total = sum(info["other_code"].values())
    coverage = m_total / (m_total + o_total) if (m_total + o_total) else 1.0
    rel_total = stats["relative_imports"] + stats.get("alias_imports", 0)
    rel_bad = stats["unresolved_relative"] + stats.get("unresolved_alias", 0)
    unresolved = rel_bad / rel_total if rel_total else 0.0
    parse_share = stats["parse_errors"] / summary["files"] if summary["files"] else 0.0
    N, files = summary["connected_files"], summary["files"]
    level, reasons = 2, []

    def lower(to, why):
        nonlocal level
        level = min(level, to)
        reasons.append(why)
    if coverage < 0.5:
        lower(0, f"only {coverage:.0%} of the code is Python or JS/TS")
    elif coverage < 0.8:
        lower(1, f"{coverage:.0%} of the code is Python or JS/TS")
    if rel_total >= 10 and unresolved > 0.2:
        lower(0, f"{unresolved:.0%} of relative and alias imports did not resolve")
    elif rel_total >= 10 and unresolved > 0.05:
        lower(1, f"{unresolved:.0%} of relative and alias imports did not resolve")
    if parse_share > 0.05:
        lower(0, f"{stats['parse_errors']} files did not parse")
    elif stats["parse_errors"]:
        lower(1, f"{stats['parse_errors']} files did not parse")
    if N < 10:
        lower(0, f"only {N} files import or are imported by another repo file")
    elif N < 30:
        lower(1, f"only {N} connected files, so one cycle moves the score a lot")
    if files >= 30 and N / files < 0.2:
        lower(0, f"only {N} of {files} files have an internal import; path aliases may be unresolved")
    names = {0: "low", 1: "medium", 2: "high"}
    return {"coverage_pct": round(100 * coverage, 1), "unresolved_relative_pct": round(100 * unresolved, 1),
            "confidence": names[level], "confidence_reasons": reasons, "not_measured": coverage < 0.2}


# ------------------------------------------------------------------ history
_GIT_SAFE = {}


def _git_cmd(repo, *args):
    """The git command line for `repo`. Git reads the repo's own config, and some settings there run a command: the
    file system monitor, the clean, smudge and process filters, and the signature check of `git show`. The script
    only reads the repo, so it turns these settings off. Other settings can still run a command, for example when git
    fetches missing objects in a partial clone, so measure only a .git folder that you trust."""
    key = os.path.realpath(repo)
    if key not in _GIT_SAFE:
        opts = ["-c", "core.fsmonitor=false", "-c", "log.showSignature=false"]
        listed = []
        for scope in ("--local", "--worktree"):  # config.worktree holds settings too when worktreeConfig is on
            try:
                res = subprocess.run(["git", "-C", repo, "config", scope, "--includes", "-z", "--name-only",
                                      "--get-regexp", r"^filter\."], capture_output=True, stdin=subprocess.DEVNULL)
                listed += res.stdout.decode("utf-8", "replace").split("\0")
            except OSError:
                pass
        names = {item[len("filter."):item.rindex(".")] for item in listed
                 if item.startswith("filter.") and item.count(".") >= 2}
        for name in sorted(names):
            opts += ["-c", f"filter.{name}.clean=", "-c", f"filter.{name}.smudge=", "-c", f"filter.{name}.process=",
                     "-c", f"filter.{name}.required=false"]
        _GIT_SAFE[key] = opts
    return ["git", "-C", repo, *_GIT_SAFE[key], *args]


def git(repo, *args, binary=False):
    res = subprocess.run(_git_cmd(repo, *args), capture_output=True, stdin=subprocess.DEVNULL)
    if res.returncode != 0:
        raise RuntimeError(res.stderr.decode(errors="replace").strip())
    return res.stdout if binary else res.stdout.decode(errors="replace").strip()


def _export_commit(top, prefix, commit, dest):
    """Write the files that discovery reads at `commit` into dest. It uses `git ls-tree` and `git cat-file`, not
    `git archive`, so export-ignore rules do not hide files. Config files above the measured folder (tsconfig and
    package.json files that an `extends` can point to) are written too. Symlinks and submodules are left out, as in
    the working-tree discovery."""
    listing = git(top, "ls-tree", "-r", "-z", "--full-tree", commit, binary=True)
    wanted = SRC_EXT | set(OTHER_CODE)
    pre = prefix + "/" if prefix else ""
    picks = []
    for entry in listing.split(b"\0"):
        if not entry:
            continue
        meta_, _, raw = entry.partition(b"\t")
        mode, kind, sha = meta_.split()
        if kind != b"blob" or mode == b"120000":
            continue
        path = raw.decode("utf-8", "replace")
        if path.startswith("/") or "\\" in path or os.path.splitdrive(path)[0] or ".." in path.split("/"):
            continue
        base = path.rsplit("/", 1)[-1]
        if path.startswith(pre):
            if not (os.path.splitext(base)[1].lower() in wanted or is_config(base)
                    or re.match(r"requirements.*\.txt$", base)):
                continue
        elif not (TSCONFIG_NAME.match(base) or base == "package.json"):
            continue
        picks.append((sha.decode(), path))
    if picks:
        res = subprocess.run(_git_cmd(top, "cat-file", "--batch"), input="".join(s + "\n" for s, _ in picks).encode(),
                             capture_output=True)
        if res.returncode != 0:
            raise RuntimeError(res.stderr.decode(errors="replace").strip())
        out, pos = res.stdout, 0
        for sha, path in picks:
            nl = out.index(b"\n", pos)
            header = out[pos:nl].split()
            if len(header) < 3 or header[1] != b"blob":
                raise RuntimeError("git cat-file gave no blob for " + path)
            size = int(header[2])
            data = out[nl + 1:nl + 1 + size]
            pos = nl + 1 + size + 1
            target = os.path.join(dest, path)
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "wb") as fh:
                fh.write(data)
    root = os.path.join(dest, prefix) if prefix else dest
    os.makedirs(root, exist_ok=True)
    return root


def measure(root, opts, use_git=True, tracked=None, top=None):
    """Discover, extract and analyse one tree."""
    sources, info = discover(root, opts["include_tests"], opts["excludes"], use_git=use_git, tracked=tracked, top=top)
    if not sources:
        return None
    measured = {}
    for p, t in sources.items():
        lang = LANG[os.path.splitext(p)[1]]
        measured[lang] = measured.get(lang, 0) + _nonblank(t)
    info["measured_lines"] = measured
    edges, stats = extract(sources, info, root, opts.get("prefix"))
    data = analyse(sources, edges, opts["depth"], opts["layers"], opts["edges"])
    data["coverage"] = assess(data["summary"], info, stats)
    data["coverage"].update({"measured_lines": measured, "other_code_lines": info["other_code"],
                             "skipped": {k: v for k, v in info["skipped"].items() if v}, **stats,
                             "excludes_unused": info.get("excludes_unused", []), "python": sys.version.split()[0]})
    s = data["summary"]
    if data["coverage"]["not_measured"]:
        s["verdict"] = "not measured"
    elif data["coverage"]["confidence"] == "low":
        s["verdict"] += " (low confidence)"
    return data


def history(root, samples, opts, rev="HEAD"):
    """Re-measure the codebase at evenly spaced commits on the first-parent line."""
    meta = {"requested": samples, "rows": 0, "skipped": 0}
    try:
        top = git(root, "rev-parse", "--show-toplevel")
        prefix = os.path.relpath(os.path.realpath(root), os.path.realpath(top)).replace(os.sep, "/")
        prefix = "" if prefix == "." else prefix
        commits = git(root, "rev-list", "--first-parent", rev).split()
        meta["shallow"] = git(root, "rev-parse", "--is-shallow-repository") == "true"
        meta["first_parent_commits"] = len(commits)
    except (RuntimeError, OSError):
        return [], meta
    if len(commits) < 2:
        return [], meta
    k = min(samples, len(commits))
    picks = sorted({round(i * (len(commits) - 1) / (k - 1)) for i in range(k)}, reverse=True)
    rows = []
    for n_pick, i in enumerate(picks):
        tries = range(i, max(-1, i - 50), -1) if n_pick == 0 else [i]
        row = None
        for j in tries:
            c = commits[j]
            with tempfile.TemporaryDirectory() as tmp:
                try:
                    tree = _export_commit(top, prefix, c, tmp)
                except RuntimeError:
                    continue
                data = measure(tree, opts, use_git=False, tracked=True, top=tmp)
            if data is None:
                continue
            s = data["summary"]
            row = {"commit": c[:8], "date": git(top, "show", "-s", "--format=%cs", c), **{
                key: s[key] for key in ("files", "connected_files", "deps", "cycle_files", "cycle_pct", "largest_cycle",
                                        "knot_pct", "cut_edges", "cut_pct", "score")},
                   "confidence": data["coverage"]["confidence"]}
            break
        if row:
            rows.append(row)
        else:
            meta["skipped"] += 1
    meta["rows"] = len(rows)
    if rows:
        meta["oldest"] = rows[0]["date"]
    return rows, meta


# ------------------------------------------------------------------ output
def warnings_for(data):
    cov, meta = data["coverage"], data["meta"]
    out = []
    if cov["not_measured"]:
        out.append(f"Not measured: only {cov['coverage_pct']}% of the code is Python or JS/TS, so the score describes a "
                   "small part of the repo.")
    for r in cov["confidence_reasons"]:
        out.append("Confidence " + cov["confidence"] + ": " + r + ".")
    if cov.get("other_code_lines"):
        langs = ", ".join(f"{k} {v:,} lines" for k, v in sorted(cov["other_code_lines"].items(), key=lambda x: -x[1])[:6])
        out.append("Not measured: " + langs + ".")
    if cov.get("parse_errors"):
        out.append(f"{cov['parse_errors']} Python files did not parse and count as having no imports: "
                   + ", ".join(cov["parse_error_files"][:5]) + ".")
    if cov.get("parse_errors") and sys.version_info < (3, 12):
        out.append(f"This is Python {sys.version_info[0]}.{sys.version_info[1]}. Files that use newer syntax do not "
                   "parse with it. Run the script with the newest python3 that is available.")
    if cov.get("unread_configs"):
        out.append("These tsconfig files could not be read, so their path aliases are missing: "
                   + ", ".join(cov["unread_configs"][:5]) + ".")
    if cov.get("unresolved_alias"):
        out.append(f"{cov['unresolved_alias']} imports use a path alias or a '#' import that names no file.")
    if cov.get("excludes_unused"):
        out.append("These --exclude patterns match no file: " + ", ".join(cov["excludes_unused"]) + ".")
    if cov.get("alias_guesses"):
        out.append(f"{cov['alias_guesses']} imports resolved by guessing an alias ('@/' or 'src/'); check one.")
    if meta.get("dirty"):
        out.append("The working tree has uncommitted changes. The headline measures them; the trend measures commits.")
    lay = data.get("layers")
    if lay:
        if lay["unmatched_files"]:
            out.append(f"{lay['unmatched_files']} files match no declared layer. They are left out of the layer check.")
        if lay["empty_layers"]:
            out.append("These declared layers match no file: " + ", ".join(lay["empty_layers"]) + ".")
    h = meta.get("history_info") or {}
    if h.get("requested") and h.get("rows", 0) < 2:
        out.append(f"--history found {h.get('rows', 0)} measurable commits, and a trend needs 2 or more"
                   + (" (the clone is shallow)." if h.get("shallow") else "."))
    elif h.get("shallow"):
        out.append(f"The clone is shallow, so the trend starts at {h.get('oldest', 'the oldest fetched commit')}, not at "
                   "the start of the project.")
    if h.get("skipped"):
        out.append(f"{h['skipped']} history samples had no measurable code and were skipped.")
    return out


def _plural(n, one, many=None):
    return f"{n:,} {one if n == 1 else (many or one + 's')}"


def markdown(data):
    s, f, cov = data["summary"], data["files"], data["coverage"]
    langs = ", ".join(f"{k} ({v:,} lines)" for k, v in sorted(cov["measured_lines"].items(), key=lambda x: -x[1]))
    left = s.get("left_out_deps") or {}
    what = {"type": "type-only import", "main": "import in a __main__ block", "deferred": "import inside a function",
            "runtime": "module-level import"}
    left_txt = ", ".join(_plural(v, what[k], what[k].replace("import", "imports", 1)) for k, v in left.items())
    L = [f"# Tangle report: {data['meta']['name']}", "",
         f"**Tangle score: {s['score']} / 10 ({s['verdict'].replace(' (low confidence)', '')}), confidence "
         f"{cov['confidence']}.** 1 is clean, 8.5 or more is "
         "spaghetti, and the formula cannot go above 8.9. The scale was calibrated against a blind panel of "
         "language-model raters on 24 public repos (references/CALIBRATION.md); "
         "a difference under 1 point between two repos means little.", "",
         f"Measured: {langs}. {_plural(s['files'], 'file')}, {_plural(s['connected_files'], 'connected file')} "
         f"(files that import or are imported by another repo file), {_plural(s['deps'], 'internal import')} "
         f"({s['deferred_deps']:,} of them inside functions or dynamic). Coverage {cov['coverage_pct']}% of code lines.", "",
         f"- Files in import cycles: {s['cycle_files']} of {s['connected_files']} connected files ({s['cycle_pct']}%), "
         f"in {_plural(s['cycles'], 'cycle')}; largest {_plural(s['largest_cycle'], 'file')}",
         f"- Largest cycle of each component: {s['knot_pct']}% of connected files",
         f"- Score parts: cycles {s['score_points']['cycles']} points, cuts {s['score_points']['cuts']} points, "
         "on top of 1. Big cycles count most, pairs of files hardly count (see references/CALIBRATION.md)",
         f"- Imports to cut to break every cycle: {s['cut_edges']} ({s['cut_pct']}% of internal imports"
         + (", exact minimum" if s["cuts_exact"] and s["cut_edges"] else "") + ")",
         f"- Files in cycles that exist only through imports inside functions: "
         f"{max(0, s['cycle_files'] - s['cycle_files_import_time'])}"]
    if left_txt:
        L.append(f"- Left out of the graph: {left_txt} (use --edges all to count them)")
    against = (f"{data['layers']['violations']} imports point up the declared layers" if data.get("layers") else
               f"{s['module_wrong_way']} imports point against the inferred folder order")
    L.append(f"- Context, not in the score: an average file reaches {s['reach_pct']}% of its own component; {against}")
    if data.get("layers"):
        lay = data["layers"]
        L.append(f"- Declared layers: {lay['violations']} of {lay['cross_layer_deps']} imports between layers point "
                 f"upwards; {lay['unmatched_files']} files match no layer")
    warns = warnings_for(data)
    if warns:
        L += ["", "## Warnings", ""] + [f"- {w}" for w in warns]
    L += ["", "## Worst files", ""]
    for x in sorted(f, key=lambda x: (-x["sc"], -x["fi"] - x["fo"]))[:10]:
        if x["sc"]:
            L.append(f"- `{x['p']}`: hotspot {x['sc']}, {x['loc']} lines, used by {x['fi']}, uses {x['fo']}"
                     + (f", cycle {x['cy']}" if x["cy"] else ""))
    if data["cycles"]:
        L += ["", "## Cycles and suggested cuts", ""]
        for c in data["cycles"][:8]:
            L.append(f"- Cycle {c['id']}: {_plural(len(c['files']), 'file')} (of a {c['component_files']}-file "
                     f"component), {_plural(len(c['cut']), 'cut')}"
                     + (f", {c['deferred_cuts']} of them imports inside functions" if c["deferred_cuts"] else ""))
            for a, b in c["cut"][:6]:
                L.append(f"  - `{f[a]['p']}` -> `{f[b]['p']}`")
            if len(c["cut"]) > 6:
                L.append(f"  - and {len(c['cut']) - 6} more in tangle.json")
        if len(data["cycles"]) > 8:
            L.append(f"- and {len(data['cycles']) - 8} more cycles in tangle.json")
    h = data.get("history") or []
    if len(h) > 1:
        lo = min(h, key=lambda r: r["score"])
        hi = max(h, key=lambda r: r["score"])
        L += ["", "## Trend", "",
              f"- {h[0]['date']}: score {h[0]['score']}, {h[0]['cycle_files']} of {h[0]['connected_files']} connected "
              f"files in cycles, {_plural(h[0]['cut_edges'], 'cut')}",
              f"- {h[-1]['date']}: score {h[-1]['score']}, {h[-1]['cycle_files']} of {h[-1]['connected_files']} connected "
              f"files in cycles, {_plural(h[-1]['cut_edges'], 'cut')}",
              f"- Lowest {lo['score']} ({lo['date']}), highest {hi['score']} ({hi['date']}), {len(h)} samples"]
        if h[-1]["score"] < h[0]["score"] and h[-1]["cycle_files"] >= h[0]["cycle_files"] and \
                h[-1]["cut_edges"] >= h[0]["cut_edges"]:
            L.append("- The score fell, but the files in cycles and the cuts did not: the code grew around the same "
                     "cycles. This is not an improvement of the tangle.")
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("repo")
    ap.add_argument("--out", required=True, help="directory for tangle-report.html and tangle.json")
    ap.add_argument("--name", help="title for the report (default: folder name)")
    ap.add_argument("--depth", type=int, help="folder depth that defines a module for the views (default: auto)")
    ap.add_argument("--layers", help="text file of path prefixes, top layer first; checked as layer rules")
    ap.add_argument("--history", type=int, default=0, help="also measure this many past commits for the trend view")
    ap.add_argument("--rev", help="measure this commit instead of the working tree")
    ap.add_argument("--edges", choices=sorted(EDGE_MODES), default="runtime",
                    help="runtime (default): imports that can run, at module level or inside functions; "
                         "import-time: module-level imports only; all: also type-only and __main__ imports")
    ap.add_argument("--include-tests", action="store_true", help="also measure test files (the calibration leaves them out)")
    ap.add_argument("--exclude", action="append", default=[],
                    help="skip paths: a glob from the root, a path from the root, or a plain name that matches a folder "
                         "or file anywhere (repeatable)")
    a = ap.parse_args()
    if a.depth is not None and a.depth < 1:
        ap.error("--depth must be 1 or more")

    root = os.path.abspath(a.repo)
    layers = read_layers(a.layers) if a.layers else None
    prefix, d = [], root
    while os.path.isfile(os.path.join(d, "__init__.py")):
        prefix.insert(0, os.path.basename(d))
        d = os.path.dirname(d)
    opts = {"include_tests": a.include_tests, "excludes": a.exclude, "depth": a.depth, "layers": layers,
            "edges": a.edges, "prefix": prefix}
    meta = {"name": a.name or os.path.basename(root.rstrip("/")), "generated": datetime.date.today().isoformat(),
            "layers_declared": bool(layers), "tests_included": a.include_tests, "edge_mode": a.edges,
            "version": VERSION}
    if a.rev:
        try:
            top = git(root, "rev-parse", "--show-toplevel")
            sub = os.path.relpath(os.path.realpath(root), os.path.realpath(top)).replace(os.sep, "/")
            sub = "" if sub == "." else sub
            full = git(root, "rev-parse", a.rev)
        except (RuntimeError, OSError) as exc:
            sys.exit(f"Cannot read commit {a.rev}: {exc}")
        with tempfile.TemporaryDirectory() as tmp:
            tree = _export_commit(top, sub, full, tmp)
            data = measure(tree, opts, use_git=False, tracked=True, top=tmp)
        meta["commit"] = full[:8]
        meta["commit_date"] = git(root, "show", "-s", "--format=%cs", full)
        meta["source"] = "commit"
    else:
        data = measure(root, opts)
        try:
            meta["commit"] = git(root, "rev-parse", "--short=8", "HEAD")
            meta["commit_date"] = git(root, "show", "-s", "--format=%cs", "HEAD")
            # submodules are not measured, and their own config could set a filter
            meta["dirty"] = bool(git(root, "status", "--porcelain", "--untracked-files=normal", "--ignore-submodules=all",
                                     "--", "."))
            meta["source"] = "working tree"
        except (RuntimeError, OSError):
            meta["source"] = "folder"
    if data is None:
        sys.exit("No Python or JS/TS source files found under " + root)
    meta["languages"] = sorted(data["coverage"]["measured_lines"])
    data["meta"] = meta
    if a.history > 1:
        data["history"], meta["history_info"] = history(root, a.history, opts, a.rev or "HEAD")
    else:
        data["history"] = []
    data["warnings"] = warnings_for(data)

    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "tangle.json"), "w", encoding="utf-8") as fh:
        json.dump(data, fh)
    tpl = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "assets", "report_template.html")
    with open(tpl, encoding="utf-8") as fh:
        page = fh.read()
    blob = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")
    title = htmllib.escape("Tangle report: " + re.sub("[\u202a-\u202e\u2066-\u2069\u200e\u200f]", "", meta["name"]))
    page = re.sub(r"__TANGLE_(TITLE|DATA)__", lambda m: title if m.group(1) == "TITLE" else blob, page)
    with open(os.path.join(a.out, "tangle-report.html"), "w", encoding="utf-8", errors="replace") as fh:
        fh.write(page)
    print(markdown(data))


if __name__ == "__main__":
    main()
