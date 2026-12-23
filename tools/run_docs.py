"""Run the code blocks in the tutorials, the how-to guides and the README (#460).

Each page runs top to bottom in an empty folder of its own, as a reader would follow it:
bash blocks in a shell, Python blocks in one interpreter that keeps its variables, as a
notebook does. ``uv run X`` runs X from the current environment, and the install lines
(``git clone``, ``cd braidworks``, ``uv sync``) are left out.

    uv run python tools/run_docs.py                 # offline: what CI runs on each PR
    uv run python tools/run_docs.py --live          # every block for real (weekly)
    uv run python tools/run_docs.py docs/how-to/run-queries.md --live

Offline, blocks that query a source or build local data are not run. They are checked:
the command line must parse, Python must compile, and a route must exist from what the
query has to what it wants.

Every ```` ```bash ```` and ```` ```python ```` block runs unless a comment before it says otherwise.
Readers don't see these comments:

    <!-- run: skip: needs a published snapshot -->     not run; the reason is required
    <!-- run: live -->                                 needs the network, or a live block's output
    <!-- run: save inputs.csv -->                      written to a file for a later block (any language)
    <!-- run: first
    printf 'Escherichia coli\\n' > taxa.txt
    -->                                                commands to run first, e.g. to make the
                                                       reader's file (``first python`` for Python)
"""

from __future__ import annotations

import argparse
import ast
import contextlib
import io
import json
import os
import re
import shlex
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass
from functools import cache
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LANGUAGES = ("bash", "python")
TIMEOUT = 900
RETRY_WAIT = 30

_PART = re.compile(
    r"<!-- run: (?P<directive>.*?)\s*-->|^(?P<indent> *)```(?P<lang>\w*)[^\n]*\n(?P<body>.*?)^ *```",
    re.DOTALL | re.MULTILINE,
)
_INSTALL = re.compile(r"^\s*(git clone |cd braidworks\s*$|uv sync\b)")
_LIVE = {
    "bash": re.compile(r"\bbraidworks (get|weave|run|resume|setup [a-z]|setup --all)\b"),
    "python": re.compile(r"\bbw\.get\(|\bSession\(|auto_setup|\.enter_async_context\("),
}
# `uv run X` means X in this environment, and `braidworks setup SOURCE` gets the yes a reader
# would type.
_PRELUDE = """
uv() {
  if [ "$1" != run ]; then command uv "$@"; return; fi
  shift
  while [ "$1" = --no-sync ]; do shift; done
  "$@"
}
braidworks() {
  if [ "$1" = setup ] && [ -n "${2:-}" ] && [ "${2#-}" = "$2" ]; then set -- "$@" --yes; fi
  # offline, doctor and setup --list must not ask the sources for their newest releases
  if [ -n "${DOCS_OFFLINE:-}" ] && { [ "$1" = doctor ] || [[ " $* " == *" --list "* ]]; }; then
    set -- "$@" --offline
  fi
  command braidworks "$@"
}
"""

# One interpreter per page. It reads blocks as JSON lines and answers on its own pipe, so
# what a block prints cannot be taken for an answer.
_KERNEL = """
import ast, json, os, sys, traceback
answers = os.fdopen(int(sys.argv[1]), "w", buffering=1)
names = {"__name__": "__main__"}
for line in sys.stdin:
    block = json.loads(line)
    try:
        tree = ast.parse(block["code"], block["name"])
        last = tree.body.pop() if tree.body and isinstance(tree.body[-1], ast.Expr) else None
        exec(compile(tree, block["name"], "exec"), names)
        if last is not None:
            value = eval(compile(ast.Expression(last.value), block["name"], "eval"), names)
            if value is not None:
                print(value)
        answer = ""
    except BaseException as exc:
        answer = traceback.format_exc()
    sys.stdout.flush()
    print(json.dumps(answer), file=answers)
"""


class DocsError(Exception):
    """A block does not work, or a comment is wrong."""


@dataclass(frozen=True)
class Block:
    page: str
    line: int
    lang: str
    code: str
    skip: str = ""
    live: bool = False
    save: str = ""

    @property
    def where(self) -> str:
        return f"{self.page}:{self.line}"


def blocks(text: str, page: str = "page") -> list[Block]:
    """The page's runnable blocks in order, with what the comments before each one say."""
    found: list[Block] = []
    skip, live, save = "", False, ""
    after_live = False  # later Python on the page uses what a live block made
    for part in _PART.finditer(text):
        line = text[: part.start()].count("\n") + 1
        directive = part["directive"]
        if directive is not None:
            verb, _, rest = directive.partition("\n")
            if verb in ("first", "first python"):
                lang = "python" if verb.endswith("python") else "bash"
                found.append(Block(page, line, lang, rest, live=bool(_LIVE[lang].search(rest))))
            elif verb == "live":
                live = True
            elif verb.startswith("save "):
                save = verb.removeprefix("save ").strip()
            elif verb.startswith("skip: ") and verb.removeprefix("skip: ").strip():
                skip = verb.removeprefix("skip: ").strip()
            else:
                raise DocsError(f"{page}:{line}: cannot read the comment 'run: {verb}'")
            continue
        if part["lang"] in LANGUAGES or save:
            indent = len(part["indent"])
            code = "".join(x[indent:] or "\n" for x in part["body"].splitlines(keepends=True))
            if part["lang"] == "bash":
                code = "".join(x for x in code.splitlines(keepends=True) if not _INSTALL.match(x))
            needs = live or (part["lang"] in _LIVE and bool(_LIVE[part["lang"]].search(code)))
            if part["lang"] == "python":
                needs = needs or after_live
                after_live = needs and not skip and not save
            found.append(Block(page, line, part["lang"], code, skip, needs, save))
        skip, live, save = "", False, ""
    return found


# --- checking a live block without the network -----------------------------------------


@cache
def _registry():
    from braidworks.core import DiscoveryPolicy, discover_registry

    return discover_registry(policy=DiscoveryPolicy.TOLERANT).registry


def _check_route(have: list[str], want: list[str]) -> None:
    from braidworks.core import Braider, NoPathError, NoPlanError

    try:
        Braider(_registry()).plan(available_types=frozenset(have), target_types=frozenset(want))
    except (NoPathError, NoPlanError) as exc:
        raise DocsError(f"no route from {', '.join(have)} to {', '.join(want)}: {exc}") from exc


def commands(script: str) -> list[list[str]]:
    """The simple commands in a bash block, without redirections."""
    found = []
    for line in re.sub(r"\\\n", " ", script).splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars="|&;<>")
        lexer.whitespace_split = True
        words: list[str] = []
        redirected = False
        for token in lexer:
            if set(token) <= set("<>"):
                redirected = True
            elif set(token) <= set("|&;"):
                found.append(words)
                words = []
            elif redirected:
                redirected = False
            else:
                words.append(token)
        found.append(words)
    return [words for words in found if words]


def check_command(words: list[str]) -> None:
    """A ``braidworks`` command line must parse, and a query must have a route."""
    from braidworks.core.cli import build_parser

    if words[:2] == ["uv", "run"]:
        words = words[2:]
    if not words or Path(words[0]).name != "braidworks":
        return
    said = io.StringIO()
    try:
        with contextlib.redirect_stderr(said), contextlib.redirect_stdout(said):
            args = build_parser().parse_args(words[1:])
    except SystemExit as exc:
        if exc.code:
            raise DocsError(said.getvalue().strip().splitlines()[-1]) from None
        return
    if words[1] not in ("get", "weave") or getattr(args, "for_each", None):
        return
    have = _types(args.have) + _types(getattr(args, "in_type", None))
    have += [c.rpartition("=")[2] for c in getattr(args, "column", None) or []]
    if have:  # else the types are in the input file's header
        _check_route(have, _types(args.want))


def _types(value) -> list[str]:
    items = [value] if isinstance(value, str) else (value or [])
    return [t.partition("=")[0].strip() for item in items for t in item.split(",") if t.strip()]


def check_python(code: str, where: str) -> None:
    """The code must compile, and each ``get`` with literal fields must have a route."""
    try:
        tree = ast.parse(code, where)
    except SyntaxError as exc:
        raise DocsError(f"does not compile: {exc}") from exc
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and getattr(node.func, "attr", "") == "get":
            given = {}
            for keyword in node.keywords:
                with contextlib.suppress(ValueError):
                    given[keyword.arg] = ast.literal_eval(keyword.value)
            if "have" in given and "want" in given:
                _check_route(_types(given["have"]), _types(given["want"]))


def check(block: Block) -> None:
    if block.lang == "python":
        check_python(block.code, block.where)
    elif block.lang == "bash":
        for words in commands(block.code):
            check_command(words)


# --- running ------------------------------------------------------------------------------


class Page:
    """One page's empty folder, its environment and its Python interpreter."""

    def __init__(self, folder: Path, data: Path, *, live: bool = False) -> None:
        self.folder = folder
        (folder / "examples").symlink_to(ROOT / "examples")  # the checkout's, as pages name it
        bin_folder = Path(sys.executable).parent
        self.env = {
            **os.environ,
            "PATH": f"{bin_folder}{os.pathsep}{os.environ['PATH']}",
            "BRAIDWORKS_DATA_DIR": str(data),
            "HOME": str(folder),  # a page may use ~/.cache; never the real one
            "MPLBACKEND": "agg",
            **({} if live else {"DOCS_OFFLINE": "1"}),
        }
        self._python: subprocess.Popen | None = None
        self._answers = None

    def run(self, block: Block) -> None:
        if block.save:
            target = self.folder / block.save
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(block.code, encoding="utf-8")
        elif block.lang == "bash":
            self._bash(block)
        else:
            self._run_python(block)

    def _bash(self, block: Block) -> None:
        done = subprocess.run(
            ["bash", "-euo", "pipefail", "-c", _PRELUDE + block.code],
            cwd=self.folder, env=self.env, stdin=subprocess.DEVNULL, timeout=TIMEOUT,
            capture_output=True, text=True, check=False,
        )  # fmt: skip
        if done.returncode:
            raise DocsError(f"exit {done.returncode}\n{_tail(done.stdout)}{_tail(done.stderr)}")

    def _run_python(self, block: Block) -> None:
        if self._python is None:
            read, write = os.pipe()
            self._python = subprocess.Popen(
                [sys.executable, "-c", _KERNEL, str(write)], cwd=self.folder, env=self.env,
                stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, text=True, pass_fds=(write,),
            )  # fmt: skip
            os.close(write)
            self._answers = os.fdopen(read)
        print(
            json.dumps({"code": block.code, "name": block.where}),
            file=self._python.stdin, flush=True,
        )  # fmt: skip
        answer = self._answers.readline()
        if not answer:
            raise DocsError("the Python interpreter stopped")
        if problem := json.loads(answer):
            raise DocsError(_tail(problem))

    def close(self) -> None:
        if self._python is not None:
            self._python.stdin.close()
            self._python.wait(timeout=60)
            self._answers.close()


def _tail(text: str, lines: int = 15) -> str:
    kept = text.strip().splitlines()[-lines:]
    return "".join(f"    {line}\n" for line in kept)


def run_page(path: Path, data: Path, *, live: bool) -> list[str]:
    """Run or check one page; the problems found. After a failure the rest of the page is
    left out: it depends on what failed."""
    name = str(path.relative_to(ROOT)) if path.is_relative_to(ROOT) else str(path)
    try:
        found = blocks(path.read_text(encoding="utf-8"), name)
    except DocsError as exc:
        print(f"✗ {exc}")
        return [str(exc)]
    ran = checked = skipped = 0
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="docs-") as tmp:
        page = Page(Path(tmp), data, live=live)
        try:
            for block in found:
                if block.skip:
                    skipped += 1
                elif block.live and not live:
                    check(block)
                    checked += 1
                    if block.save:
                        page.run(block)
                else:
                    page.run(block)
                    ran += 1
        except (DocsError, subprocess.TimeoutExpired) as exc:
            problem = f"{block.where} ({block.lang}): {exc}"
            print(f"✗ {problem}", flush=True)
            return [problem]
        finally:
            page.close()
    seconds = time.monotonic() - started
    print(
        f"✓ {name}: {ran} run, {checked} checked, {skipped} skipped ({seconds:.0f} s)", flush=True
    )
    return []


def pages() -> list[Path]:
    return [
        ROOT / "README.md",
        *sorted((ROOT / "docs/tutorials").glob("*.md")),
        *sorted((ROOT / "docs/how-to").glob("*.md")),
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("pages", nargs="*", type=Path, help="only these pages (default: all)")
    parser.add_argument("--live", action="store_true", help="run every block for real")
    args = parser.parse_args(argv)
    problems = []
    with tempfile.TemporaryDirectory(prefix="docs-data-") as data:
        for path in [p.resolve() for p in args.pages] or pages():
            problem = run_page(path, Path(data), live=args.live)
            if problem and args.live:  # a source may have been briefly unreachable
                print("  trying the page once more", flush=True)
                time.sleep(RETRY_WAIT)
                problem = run_page(path, Path(data), live=True)
            problems += problem
    if problems:
        print(f"\n{len(problems)} page(s) have a block that does not work")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
