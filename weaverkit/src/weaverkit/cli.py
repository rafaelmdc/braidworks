"""The ``weaverkit`` command line: ``new`` (scaffold) and ``verify`` (conform).

    weaverkit new    --spec weaver.spec.toml --dest weavers/madin_weaver
    weaverkit verify --spec weaver.spec.toml [--package madin_weaver]
    weaverkit index  [--root .] [--out weavers-index.tsv] [--keys-out keys-index.md]
    weaverkit view   [--out braidworks-view.html] [--from K --to K] [--policy local_first]

``new`` validates the spec, then stamps a package. ``verify`` validates the spec
and — if the built package is importable — checks its manifest, reachability, and
fingerprints against the spec. ``verify --strict`` is the definition-of-done: it
additionally fails while any scaffold placeholder remains (``NotImplementedError``,
``# TODO(...)``, a ``-TODO`` fingerprint) or the golden examples can't actually run.
Both exit non-zero on any problem, so they slot straight into a Makefile or CI gate.
"""

from __future__ import annotations

import argparse
import asyncio
import importlib
import sys
import tomllib
from datetime import date
from pathlib import Path

from braidworks.core import ATTRIBUTION_REQUIRED, citation_requirement, is_known_license

from weaverkit.conformance import (
    check_fingerprints,
    check_golden,
    check_local_data,
    check_manifest,
    check_request_policies,
    description_warnings,
    request_policy_warnings,
)
from weaverkit.index import uncatalogued_outputs, write_index, write_key_index
from weaverkit.patterns import check_api_backends
from weaverkit.scaffold import ScaffoldError, scaffold
from weaverkit.spec import SpecError, WeaverSpec, load_spec, validate_spec

# Substrings the scaffold leaves at unimplemented spots; --strict fails while any
# remain. '# TODO(' / '-TODO"' are scaffold-specific (won't flag generic TODOs).
_INCOMPLETE_MARKERS = ("NotImplementedError", '-TODO"', "# TODO(")
# Unique placeholder input the scaffolded live-E2E ships with (see scaffold _TEST_E2E_API).
_E2E_PLACEHOLDER = "TODO-real-input"


def _load_validated(spec_path: str) -> tuple[WeaverSpec | None, list[str]]:
    """Load and validate a spec. Returns (spec | None, problems)."""
    try:
        spec = load_spec(spec_path)
    except SpecError as exc:
        return None, [str(exc)]
    return spec, validate_spec(spec)


def _print_problems(header: str, problems: list[str]) -> None:
    print(header, file=sys.stderr)
    for p in problems:
        print(f"  - {p}", file=sys.stderr)


def _provenance_warnings(spec: WeaverSpec) -> list[str]:
    """Advisory checks on a spec's reference metadata (issue #1). Non-fatal.

    Surfaces gaps that would weaken automatic references: an unrecognized license id
    (classifies as 'restricted'), or a missing citation under a license that requires
    attribution. These warn rather than fail so existing weavers keep verifying while
    the metadata is brought up to standard.
    """
    warnings: list[str] = []
    if not is_known_license(spec.license):
        warnings.append(
            f"license {spec.license!r} is not a known identifier (weaverkit treats it as "
            "'restricted'); prefer an SPDX id like 'CC-BY-4.0' / 'CC0-1.0' so references "
            "render correctly"
        )
    elif citation_requirement(spec.license) == ATTRIBUTION_REQUIRED and not spec.citation.strip():
        warnings.append(
            f"license {spec.license!r} requires attribution but [weaver].citation is empty "
            "— add the DOI / reference so a braid can credit this source"
        )
    if not spec.bibtex:
        warnings.append(
            "add a BibTeX entry ([weaver].bibtex) so exported results can cite this source "
            "in full; without one, exports build a short @misc from the citation"
        )
    return warnings


def _version_drift_warning(spec: WeaverSpec, spec_path: str) -> list[str]:
    """Warn when the spec version disagrees with the package's pyproject version.

    The two are independent sites that must stay in lockstep (the spec drives the
    manifest version; pyproject drives the released artifact and its git tag). Drift
    means a tag no longer identifies the manifest it shipped with. Non-fatal — read
    from the pyproject.toml next to the spec; silently skip if it isn't there.
    """
    pyproject = Path(spec_path).resolve().parent / "pyproject.toml"
    try:
        data = tomllib.loads(pyproject.read_text())
    except (OSError, tomllib.TOMLDecodeError):
        return []
    proj_version = str(data.get("project", {}).get("version", "")).strip()
    if proj_version and proj_version != spec.version:
        return [
            (
                f"version drift: spec version {spec.version!r} != pyproject version "
                f"{proj_version!r} — reconcile so the released artifact matches its tag"
            )
        ]
    return []


def cmd_new(args: argparse.Namespace) -> int:
    spec, problems = _load_validated(args.spec)
    if problems:
        _print_problems(f"spec {args.spec} is invalid:", problems)
        return 1
    assert spec is not None
    try:
        written = scaffold(
            spec,
            args.dest,
            spec_toml=Path(args.spec).read_text(),
            force=args.force,
        )
    except ScaffoldError as exc:
        print(f"cannot scaffold: {exc}", file=sys.stderr)
        return 1
    print(f"scaffolded {spec.package} into {args.dest} ({len(written)} files)")
    print("next: implement the # TODO backend fetch/fingerprint, then `make verify`")
    return 0


class BuilderNotFound(Exception):
    """The package imports, but has no ``build_<package>()`` introspection builder."""


def _build_weaver(package: str):
    """Import and call ``<package>.factory.build_<package>`` (the zero-config builder).

    Raises :class:`BuilderNotFound` (not a bare ``AttributeError``) when the builder
    is misnamed, so ``verify`` can report a fix instead of crashing with a traceback.
    """
    module = importlib.import_module(f"{package}.factory")
    builder = getattr(module, f"build_{package}", None)
    if builder is None:
        raise BuilderNotFound(
            f"{package}.factory has no build_{package}(). verify calls the zero-config "
            f"introspection builder by that exact name. fix: add (or alias) "
            f"build_{package}() that wires the backends present-but-unconfigured."
        )
    return builder()


def _completeness_problems(package: str) -> list[str]:
    """Source files still carrying scaffold placeholders (NotImplemented / TODO).

    Scans the package ``src/`` plus the sibling ``tests/test_e2e_live.py`` — the live
    drift test ships with a ``"TODO-real-input"`` placeholder that is skipped without
    ``BRAIDWORKS_RUN_LIVE=1``, so it could otherwise pass ``--strict`` un-filled.
    """
    module = importlib.import_module(package)
    if not getattr(module, "__file__", None):
        return []
    pkg_dir = Path(module.__file__).parent
    problems: list[str] = []
    for py in sorted(pkg_dir.rglob("*.py")):
        text = py.read_text()
        hit = next((m for m in _INCOMPLETE_MARKERS if m in text), None)
        if hit is not None:
            rel = py.relative_to(pkg_dir.parent)
            problems.append(f"{rel}: still a scaffold placeholder ({hit!r}) — implement it")

    # The live-E2E test lives outside src/ (weaver_root/tests/), so the rglob above
    # never sees it. Check it explicitly when present (editable/source checkout).
    e2e = pkg_dir.parent.parent / "tests" / "test_e2e_live.py"
    if e2e.is_file() and _E2E_PLACEHOLDER in e2e.read_text():
        problems.append(
            f"tests/test_e2e_live.py: still a scaffold placeholder "
            f"({_E2E_PLACEHOLDER!r}) — replace with a real known-truth example"
        )
    return problems


def _build_fixture_weaver(package: str):
    """Return a fixture-backed weaver via ``build_<package>_fixture()``, or None.

    The fixture is the deterministic substrate for ``--strict`` golden (Decision E):
    a weaver wired against a tiny, committed/synthesized dataset that needs no
    download or network. Optional — absent is fine unless no backend is otherwise
    runnable.
    """
    module = importlib.import_module(f"{package}.factory")
    builder = getattr(module, f"build_{package}_fixture", None)
    return builder() if builder is not None else None


def _first_runnable_backend(weaver, backends: tuple[str, ...]) -> str | None:
    """First backend whose fingerprint shows it's configured (so golden can run)."""
    for b in backends:
        try:
            fp = weaver.backend_fingerprint(b)
        except Exception:  # noqa: BLE001 - an unconfigured backend just isn't runnable
            fp = None
        text = str(fp).strip().lower()
        if fp and text not in ("", "unknown") and not text.startswith("unconfigured:"):
            return b
    return None


def _today() -> date:
    from datetime import UTC, datetime

    return datetime.now(UTC).date()


def _upstream_checks(
    spec: WeaverSpec, spec_path: str | Path, *, today: date | None = None
) -> tuple[list[str], list[str]]:
    """``(problems, warnings)`` for the source's upstream.toml beside its spec (#463)."""
    from weaverkit import upstream

    path = Path(spec_path).parent / upstream.FILENAME
    if not path.is_file():
        return [], [
            (
                f"no {upstream.FILENAME}: list every call the provider offers and what you "
                "decided (`weaverkit upstream --source <db>`; --strict requires it)"
            )
        ]
    index = upstream.load(path)
    found = upstream.problems(index, {c.id for c in spec.capabilities})
    warnings = []
    if upstream.stale(index, today=today or _today()):
        warnings.append(
            f"{upstream.FILENAME} was last checked against the provider on {index.checked}; "
            "compare it again (`weaverkit upstream --source <db>`)"
        )
    return [f"{upstream.FILENAME}: {p}" for p in found], warnings


def _strict_problems(package: str, spec: WeaverSpec, weaver) -> list[str]:
    """Definition-of-done: no placeholders, and golden runs against deterministic data.

    Golden runs against a fixture (``build_<package>_fixture()``) when present, else
    against an already-configured backend on the introspection build (e.g. a bundled
    local dataset). It never falls back to external data, so the result is
    reproducible regardless of CI's environment (Decision E).
    """
    problems = _completeness_problems(package)
    if problems:
        return problems  # golden can't run while fetch is still a placeholder
    if not spec.golden:
        problems.append(
            "--strict: spec has no golden examples; add at least one known "
            "input -> expected output so behavior is verified, not just structure"
        )
        return problems
    candidate = _build_fixture_weaver(package) or weaver
    backend = _first_runnable_backend(candidate, spec.backends)
    if backend is None:
        problems.append(
            "--strict: golden cannot run — no configured backend and no fixture. fix: add "
            f"build_{package}_fixture() returning a weaver backed by a tiny deterministic "
            "dataset so golden runs reproducibly (see weaverkit/docs/decisions.md, Decision E)"
        )
        return problems
    try:
        problems += asyncio.run(check_golden(candidate, spec, backend=backend))
    except Exception as exc:  # noqa: BLE001 - convert any run failure into a finding
        problems.append(
            f"--strict: golden examples could not run on backend {backend!r} "
            f"({exc}); check the fixture / backend and the fetch implementation"
        )
    return problems


def cmd_watch(args: argparse.Namespace) -> int:
    """Probe each API source live, compare with its baselines, and report (#456)."""
    import json as _json
    import os
    from datetime import UTC, datetime

    from weaverkit.spec import load_spec as _load
    from weaverkit.watch.model import Run
    from weaverkit.watch.probes import load_observations
    from weaverkit.watch.run import api_backends, decide, summary, watch, watch_local

    weavers = Path(args.weavers)
    sources = args.source or sorted(
        d.name.removesuffix("_weaver")
        for d in weavers.glob("*_weaver")
        if (d / "weaver.spec.toml").is_file() and api_backends(_load(d / "weaver.spec.toml"))
    )
    extra = load_observations(Path(args.observations), sources) if args.observations else []
    today = datetime.now(UTC).date().isoformat()
    run = Run(
        id=os.environ.get("GITHUB_RUN_ID", "local"),
        date=today,
        commit=os.environ.get("GITHUB_SHA", "")[:7],
        trigger=args.trigger,
    )
    results = asyncio.run(
        watch(weavers, sources, extra=extra, record_baselines=args.record, date=today)
    )
    if not args.record:
        from braidworks.core.localdata import sources as local_sources

        chosen = {k: v for k, v in local_sources().items() if not args.source or k in args.source}
        specs = {
            name: _load(weavers / f"{name}_weaver" / "weaver.spec.toml")
            for name in chosen
            if (weavers / f"{name}_weaver" / "weaver.spec.toml").is_file()
        }
        results += watch_local(chosen, specs)
    rows: list[dict[str, str]] = []
    if args.history and Path(args.history).is_file():
        import csv

        with Path(args.history).open(encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle, delimiter="\t"))
    verdicts = decide(results, rows, run)
    actions = []
    if args.issues != "off" and verdicts:
        from weaverkit.watch.classify import history_from_rows
        from weaverkit.watch.issues import GhTracker, IssueSink, default_author

        tracker = GhTracker(author=default_author())
        if args.issues == "open":
            tracker.ensure_labels()
        server = os.environ.get("GITHUB_SERVER_URL", "https://github.com")
        repo = os.environ.get("GITHUB_REPOSITORY", "")
        run_url = f"{server}/{repo}/actions/runs/{run.id}" if repo else ""
        history = {
            v.source: history_from_rows(rows, v.source, exclude_run=run.id) for v in verdicts
        }
        sink = IssueSink(tracker, dry_run=args.issues != "open", run_url=run_url)
        actions = sink.apply(verdicts, history, run)
    text = summary(run, results, verdicts, actions)
    if args.summary:
        with Path(args.summary).open("a", encoding="utf-8") as handle:
            handle.write(text)
    else:
        print(text)
    if args.json:
        Path(args.json).write_text(
            _json.dumps(
                {
                    "run": run.to_json(),
                    "results": [r.to_json() for r in results],
                    "verdicts": [v.to_json() for v in verdicts],
                    "issues": [a.line() for a in actions],
                },
                indent=1,
            )
            + "\n",
            encoding="utf-8",
        )
    return 0


def cmd_upstream(args: argparse.Namespace) -> int:
    """Write a source's upstream.toml from its provider's API definition (#463)."""
    import json as _json

    from weaverkit import upstream
    from weaverkit.spec import load_spec as _load
    from weaverkit.watch.signals import load_definitions

    folder = Path(args.weavers) / f"{args.source}_weaver"
    spec = _load(folder / "weaver.spec.toml")
    path = folder / upstream.FILENAME
    previous = upstream.load(path) if path.is_file() else None
    urls = spec.watch.openapi_urls if spec.watch else ()
    if not urls:
        if previous is None:
            upstream.write(path, upstream.UpstreamIndex(_today().isoformat(), spec.source_url))
        print(f"{args.source} publishes no API definition: list its calls in {path} by hand")
        return 0
    baseline = folder / "watch" / "api.json"
    endpoints = _json.loads(baseline.read_text())["endpoints"] if baseline.is_file() else {}
    index = upstream.from_definition(
        load_definitions(urls), endpoints, url=" ".join(urls), today=_today(), previous=previous
    )
    upstream.write(path, index)
    counts = {
        d or "undecided": sum(c.decision == d for c in index.calls)
        for d in ("", *upstream.DECISIONS)
    }
    print(
        f"{path}: {len(index.calls)} calls · "
        + ", ".join(f"{n} {d}" for d, n in counts.items() if n)
    )
    return 0


def cmd_verify(args: argparse.Namespace) -> int:
    spec, problems = _load_validated(args.spec)
    if problems:
        _print_problems(f"spec {args.spec} is invalid:", problems)
        return 1
    assert spec is not None

    package = args.package or spec.package
    try:
        weaver = _build_weaver(package)
    except BuilderNotFound as exc:
        _print_problems(f"{package}: cannot build to verify:", [str(exc)])
        return 1
    except ModuleNotFoundError:
        if args.strict:
            _print_problems(
                f"--strict: package {package!r} is not importable:",
                ["run from the weaver's directory, or pass --package"],
            )
            return 1
        print(
            f"spec is valid; package {package!r} is not importable, so manifest/"
            "fingerprint checks were skipped (run from the weaver's directory, or "
            "pass --package)."
        )
        return 0

    conformance = check_manifest(weaver.MANIFEST, spec)
    conformance += check_fingerprints(weaver, list(spec.backends))
    upstream_problems, upstream_warnings = _upstream_checks(spec, args.spec)
    conformance += upstream_problems
    conformance += check_local_data(package, weaver.MANIFEST, spec)
    conformance += check_request_policies(weaver, spec)
    conformance += check_api_backends(weaver, spec, package)
    if conformance:
        _print_problems(f"{package} does not conform to {args.spec}:", conformance)
        return 1

    advisories = _provenance_warnings(spec) + _version_drift_warning(spec, args.spec)
    advisories += request_policy_warnings(spec, weaver)
    advisories += description_warnings(weaver.MANIFEST, spec)
    if not args.strict:
        advisories += upstream_warnings
    for w in advisories:
        print(f"warning: {w}", file=sys.stderr)

    if args.strict:
        incomplete = _strict_problems(package, spec, weaver) + [
            w for w in upstream_warnings if w.startswith("no ")
        ]
        if incomplete:
            _print_problems(f"{package} is not done (--strict):", incomplete)
            return 1
        print(f"{package} is complete: conforms + no placeholders + golden examples pass")
        return 0

    print(f"{package} conforms to {args.spec} (spec valid, manifest + fingerprints OK)")
    return 0


def cmd_index(args: argparse.Namespace) -> int:
    rows = write_index(args.root, args.out)
    write_key_index(args.root, args.keys_out)
    if (Path(args.root) / "braidworks-meta").is_dir():  # the repository: refresh core's catalogue
        from weaverkit.catalogue import write_catalogue

        write_catalogue(args.root)
    weavers = sorted({r.weaver for r in rows})
    unmet = sum(1 for r in rows if r.unmet_inputs)
    print(
        f"indexed {len(rows)} capabilities across {len(weavers)} weaver(s) "
        f"-> {args.out} + key catalog -> {args.keys_out}"
    )
    if unmet:
        print(
            f"note: {unmet} capability row(s) have unmet inputs (no other weaver "
            "produces them). That's allowed — see the 'unmet_inputs' column."
        )
    uncatalogued = uncatalogued_outputs(rows)
    if uncatalogued:
        print(
            f"note: {len(uncatalogued)} produced field(s) are not in the output catalog "
            "(weaverkit.keys.OUTPUT_KEYS) or SHARED_KEYS — catalog them to keep names "
            f"consistent: {', '.join(uncatalogued)}"
        )
    return 0


def cmd_view(args: argparse.Namespace) -> int:
    from weaverkit.view import parse_policy, write_view

    from_types = frozenset(args.from_type or ())
    to_types = frozenset(args.to_type or ())
    if bool(from_types) ^ bool(to_types):
        print("--from and --to must be given together (or neither)", file=sys.stderr)
        return 1
    try:
        policy = parse_policy(args.policy)
    except ValueError as exc:
        print(str(exc), file=sys.stderr)
        return 1

    data = write_view(
        args.out,
        from_types=from_types or None,
        to_types=to_types or None,
        policy=policy,
    )
    net = data["network"]["stats"]
    extras = f", route {sorted(from_types)} -> {sorted(to_types)}" if data["paths"] else ""
    print(
        f"wrote {args.out} — {net['weavers']} weaver(s), {net['types']} join key(s), "
        f"{net['edges']} link(s)" + extras
    )
    for problem in data["meta"]["problems"]:
        print(f"  note: {problem}", file=sys.stderr)
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    """Run the interactive GUI server (requires the optional ``[serve]`` extra)."""
    from weaverkit.serve import serve

    try:
        serve(
            host=args.host,
            port=args.port,
            open_browser=not args.no_open,
            data_dir=args.data_dir,
        )
    except RuntimeError as exc:  # missing [serve] extra
        print(str(exc), file=sys.stderr)
        return 1
    except KeyboardInterrupt:  # pragma: no cover
        print()
    return 0


def cmd_references(args: argparse.Namespace) -> int:
    """Print the citations for discovered weavers: all, a chosen set, or a braid path."""
    import json as _json

    from braidworks.core import format_references, references_for, references_for_braid
    from braidworks.core.exceptions import NoPathError, NoPlanError
    from braidworks.core.planner import Braider

    from weaverkit.view import discover_registry, parse_policy

    discovery = discover_registry()
    registry = discovery.registry

    from_types = frozenset(args.from_type or ())
    to_types = frozenset(args.to_type or ())
    if bool(from_types) ^ bool(to_types):
        print("--from and --to must be given together (or neither)", file=sys.stderr)
        return 1

    if from_types:
        try:
            policy = parse_policy(args.policy)
        except ValueError as exc:
            print(str(exc), file=sys.stderr)
            return 1
        try:
            braid = Braider(registry).plan(from_types, to_types, backend_policy=policy)
        except (NoPathError, NoPlanError) as exc:
            print(
                f"no braid for {sorted(from_types)} -> {sorted(to_types)}: {exc}",
                file=sys.stderr,
            )
            return 1
        refs = references_for_braid(braid, registry)
    elif args.weaver:
        refs = references_for(args.weaver, registry)
    else:
        refs = references_for([m.weaver_id for m in registry.manifests()], registry)

    if args.json:
        print(_json.dumps([r.to_json() for r in refs], indent=2))
    else:
        text = format_references(refs)
        print(text if text else "(no references — no source provenance found)")
    for problem in discovery.problems:
        print(f"note: {problem}", file=sys.stderr)
    return 0


def cmd_capability_docs(args: argparse.Namespace) -> int:
    from weaverkit.capability_docs import update_capability_docs

    try:
        changed = update_capability_docs(Path(args.root), check=args.check)
    except (SpecError, OSError, ValueError) as exc:
        print(f"capability docs: {exc}", file=sys.stderr)
        return 1
    for path in changed:
        print(f"{'stale' if args.check else 'updated'}: {path}")
    return 1 if args.check and changed else 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="weaverkit", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    p_docs = sub.add_parser(
        "capability-docs", help="update marked capability inventories from specs"
    )
    p_docs.add_argument("--root", default=".", help="workspace or package directory")
    p_docs.add_argument("--check", action="store_true", help="fail on drift without writing")
    p_docs.set_defaults(func=cmd_capability_docs)

    p_new = sub.add_parser("new", help="scaffold a weaver package from a spec")
    p_new.add_argument("--spec", required=True, help="path to weaver.spec.toml")
    p_new.add_argument("--dest", required=True, help="destination package directory")
    p_new.add_argument("--force", action="store_true", help="overwrite a non-empty dest")
    p_new.set_defaults(func=cmd_new)

    p_verify = sub.add_parser("verify", help="check a weaver conforms to its spec")
    p_verify.add_argument("--spec", required=True, help="path to weaver.spec.toml")
    p_verify.add_argument(
        "--package",
        default=None,
        help="importable package name (defaults to <db_name>_weaver)",
    )
    p_verify.add_argument(
        "--strict",
        action="store_true",
        help="definition-of-done: fail if any scaffold placeholder remains or golden can't run",
    )
    p_verify.set_defaults(func=cmd_verify)

    p_up = sub.add_parser(
        "upstream", help="list every call a source's provider offers, keeping decisions (#463)"
    )
    p_up.add_argument("--source", required=True, help="the source, e.g. ncbi")
    p_up.add_argument("--weavers", default="weavers", help="the weavers folder")
    p_up.set_defaults(func=cmd_upstream)

    p_watch = sub.add_parser(
        "watch",
        help="probe API sources live and report what changed upstream (#456)",
    )
    p_watch.add_argument("--weavers", default="weavers", help="the weavers folder")
    p_watch.add_argument("--source", action="append", help="a source to watch (repeatable)")
    p_watch.add_argument(
        "--observations", help="a folder of observations the live tests wrote (JSON lines)"
    )
    p_watch.add_argument(
        "--record", action="store_true",
        help="write what came back into the baselines (then review the diff in a PR)",
    )  # fmt: skip
    p_watch.add_argument("--summary", help="append the markdown summary here (else print it)")
    p_watch.add_argument("--json", help="write the run's findings and verdicts as JSON here")
    p_watch.add_argument(
        "--history", help="the drift log (docs/internal/live-runs.tsv): earlier verdicts"
    )
    p_watch.add_argument(
        "--issues", default="off", choices=["off", "dry-run", "open"],
        help="open/update/close one GitHub issue per broken source (dry-run: only say so)",
    )  # fmt: skip
    p_watch.add_argument("--trigger", default="dispatch", choices=["schedule", "dispatch", "test"])
    p_watch.set_defaults(func=cmd_watch)

    p_index = sub.add_parser(
        "index", help="build a key index (consumes/produces) across all weavers"
    )
    p_index.add_argument("--root", default=".", help="workspace root to scan (default: .)")
    p_index.add_argument(
        "--out", default="weavers-index.tsv", help="output file (.tsv or .csv; default .tsv)"
    )
    p_index.add_argument(
        "--keys-out",
        default="keys-index.md",
        help="human-readable key map (Markdown; default keys-index.md)",
    )
    p_index.set_defaults(func=cmd_index)

    p_view = sub.add_parser(
        "view", help="write the offline Sources page (the source grid) as one HTML file"
    )
    p_view.add_argument(
        "--out",
        default="braidworks-view.html",
        help="output HTML file (default: braidworks-view.html)",
    )
    p_view.add_argument(
        "--from",
        dest="from_type",
        action="append",
        metavar="KEY",
        help="a starting/available type for the braid path (repeatable)",
    )
    p_view.add_argument(
        "--to",
        dest="to_type",
        action="append",
        metavar="KEY",
        help="a target type for the braid path (repeatable)",
    )
    p_view.add_argument(
        "--policy",
        default="local_first",
        help="backend policy for the path: local_first|api_first|local_only|api_only",
    )
    p_view.set_defaults(func=cmd_view)

    p_serve = sub.add_parser(
        "serve", help="run the interactive GUI (build/plan braids in the browser)"
    )
    p_serve.add_argument("--port", type=int, default=8765, help="port (default: 8765)")
    p_serve.add_argument("--host", default="127.0.0.1", help="bind host (default: localhost)")
    p_serve.add_argument(
        "--data-dir",
        metavar="DIR",
        help="folder that browser-chosen cache/run files must live in (default: current dir)",
    )
    p_serve.add_argument(
        "--no-open", action="store_true", help="do not open a browser automatically"
    )
    p_serve.set_defaults(func=cmd_serve)

    p_refs = sub.add_parser(
        "references",
        help="print source citations for weavers (all, a chosen set, or a braid path)",
    )
    p_refs.add_argument(
        "--weaver",
        action="append",
        metavar="ID",
        help="restrict to this weaver id (repeatable; default: all discovered weavers)",
    )
    p_refs.add_argument(
        "--from",
        dest="from_type",
        action="append",
        metavar="KEY",
        help="cite only sources on the braid path from this type (repeatable; needs --to)",
    )
    p_refs.add_argument(
        "--to",
        dest="to_type",
        action="append",
        metavar="KEY",
        help="target type for the braid path (repeatable; needs --from)",
    )
    p_refs.add_argument(
        "--policy",
        default="local_first",
        help="backend policy for the path: local_first|api_first|local_only|api_only",
    )
    p_refs.add_argument("--json", action="store_true", help="emit JSON instead of text")
    p_refs.set_defaults(func=cmd_references)

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main())
