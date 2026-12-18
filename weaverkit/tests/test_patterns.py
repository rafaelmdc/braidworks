"""weaverkit.patterns: what verify flags in an API backend's code (#552)."""

from __future__ import annotations

import textwrap
from pathlib import Path
from types import MappingProxyType, SimpleNamespace

import pytest
from braidworks.core import ApiBackend, Batch, LookupRecord, RequestPolicy, handles
from weaverkit.patterns import api_backend_problems, scan_package


def _package(tmp_path: Path, files: dict[str, str]) -> Path:
    root = tmp_path / "toy_weaver"
    (root / "backends").mkdir(parents=True)
    (root / "__init__.py").write_text("")
    (root / "backends" / "__init__.py").write_text("")
    for name, body in files.items():
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(body))
    return root


def _rules(tmp_path, files):
    return sorted(f.rule for f in scan_package(_package(tmp_path, files), "toy_weaver"))


API_HEADER = "import httpx\nfrom braidworks.core.http_pacing import PacedHTTPClient\n"


def test_a_clean_api_backend_has_no_findings(tmp_path):
    body = API_HEADER + textwrap.dedent("""
    from braidworks.core import ApiBackend, InvalidResponse

    class Toy(ApiBackend):
        async def one(self, batch):
            for page in range(3):
                pass
            return [x for x in range(0, 10)]
    """)
    assert _rules(tmp_path, {"backends/api.py": body}) == []


@pytest.mark.parametrize(
    ("code", "rule"),
    [
        ("import asyncio\nasync def f(xs): await asyncio.gather(*xs)", "BW001"),
        ("from asyncio import gather as g\nasync def f(xs): await g(*xs)", "BW001"),
        ("import asyncio\nasync def f(c): asyncio.create_task(c)", "BW001"),
        (
            "from braidworks.core import map_bounded\nasync def f(): await map_bounded([], f)",
            "BW001",
        ),
        ("def f(ids):\n    for i in range(0, len(ids), 50): pass", "BW002"),
        ("def f(ids): return [ids[i:i+9] for i in range(0, len(ids), 9)]", "BW002"),
        ("def f(): return httpx.AsyncClient(base_url='x')", "BW003"),
        ("def f(c): return PacedHTTPClient(c, 'x')", "BW003"),
        ("class _InvalidResponse(ValueError): pass", "BW004"),
        (
            "from braidworks.core import is_not_found_status\ndef f(r): return is_not_found_status(r)",
            "BW005",
        ),
        ("def f():\n    try: pass\n    except (httpx.HTTPStatusError, ValueError): pass", "BW005"),
        ("import asyncio\nasync def f(): await asyncio.sleep(1)", "BW006"),
        ("import time\ndef f(): time.sleep(1)", "BW006"),
        (
            (
                "async def f(self, url):\n    while url:\n        r = await self.http.get(url)\n"
                "        url = r.json().get('next')"
            ),
            "BW007",
        ),
        (
            (
                "async def f(self, url):\n    while url:\n"
                "        r = await self.get_if_found(url)\n        url = None"
            ),
            "BW007",
        ),
    ],
)
def test_each_rule_flags_its_pattern(tmp_path, code, rule):
    assert _rules(tmp_path, {"backends/api.py": API_HEADER + code}) == [rule]


def test_a_step_of_one_is_not_a_chunk_loop(tmp_path):
    code = API_HEADER + "def f(ids):\n    for i in range(0, len(ids), 1): pass"
    assert _rules(tmp_path, {"backends/api.py": code}) == []


def test_package_modules_an_api_backend_imports_are_checked_too(tmp_path):
    files = {
        "backends/api.py": API_HEADER
        + "from toy_weaver.helpers import go\nfrom ..jobs import run\n",
        "helpers.py": "import asyncio\nasync def go(xs): await asyncio.gather(*xs)\n",
        "jobs.py": "import time\ndef run(): time.sleep(1)\n",
        "unrelated.py": "import asyncio\nasync def other(xs): await asyncio.gather(*xs)\n",
    }
    findings = scan_package(_package(tmp_path, files), "toy_weaver")
    assert sorted((f.rule, f.path) for f in findings) == [
        ("BW001", "toy_weaver/helpers.py"),
        ("BW006", "toy_weaver/jobs.py"),
    ]


def test_local_backends_are_not_api_backends(tmp_path):
    code = "def f(ids):\n    for i in range(0, len(ids), 500): pass\n"  # SQL parameter limit
    assert _rules(tmp_path, {"backends/local.py": code}) == []


def test_a_finding_says_where_and_what_to_use_instead(tmp_path):
    root = _package(
        tmp_path, {"backends/api.py": API_HEADER + "class XInvalidResponse(ValueError): pass\n"}
    )
    (finding,) = scan_package(root, "toy_weaver")
    assert finding.line == 3
    assert "braidworks.core.InvalidResponse" in str(finding)
    assert str(finding).startswith("toy_weaver/backends/api.py:3: BW004")


def test_a_module_that_only_imports_httpx_is_not_an_api_backend(tmp_path):
    code = "import httpx\ndef f(ids):\n    for i in range(0, len(ids), 500): pass\n"
    assert _rules(tmp_path, {"backends/local.py": code}) == []


def test_a_module_that_builds_a_client_is_an_api_backend(tmp_path):
    code = (
        "import httpx\nimport time\ndef f():\n    time.sleep(1)\n    return httpx.AsyncClient()\n"
    )
    assert _rules(tmp_path, {"backends/raw.py": code}) == ["BW003", "BW006"]


def test_the_package_init_and_fixture_are_not_followed(tmp_path):
    files = {
        "__init__.py": "from toy_weaver import fixture\n",
        "fixture.py": "import httpx\ndef c(): return httpx.AsyncClient()\n",
        "backends/api.py": API_HEADER + "from toy_weaver import fixture\nimport toy_weaver\n",
    }
    assert scan_package(_package(tmp_path, files), "toy_weaver") == []


# --- the wired backends match the spec ---------------------------------------------


class _Good(ApiBackend):
    source = "toy"
    request_policy = RequestPolicy()

    def fingerprint(self):
        return "toy-v1"

    @handles("describe_thing")
    async def describe(self, batch: Batch) -> list[LookupRecord]:
        return [LookupRecord(q) for q in batch.queries]


def _spec(policies, capabilities):
    caps = [SimpleNamespace(id=c, backends=b, chunk_size=None) for c, b in capabilities]
    return SimpleNamespace(
        backends=("api", "local"),
        capabilities=caps,
        request_policies=lambda: dict.fromkeys(policies, RequestPolicy()),
    )


def _weaver(**backends):
    return SimpleNamespace(_backends=backends)


def test_a_backend_with_a_policy_must_be_an_api_backend():
    spec = _spec(["api"], [("describe_thing", ("api",))])
    assert api_backend_problems(_weaver(api=_Good(base_url="https://t.test")), spec) == []
    (problem,) = api_backend_problems(_weaver(api=object()), spec)
    assert "ApiBackend" in problem


def test_an_api_backend_must_have_a_policy_in_the_spec():
    spec = _spec([], [("describe_thing", ("api",))])
    (problem,) = api_backend_problems(_weaver(api=_Good(base_url="https://t.test")), spec)
    assert "[backend.api]" in problem


def test_handlers_must_match_the_spec_capabilities_for_the_backend():
    spec = _spec(
        ["api"], [("describe_thing", ("api",)), ("list_things", ()), ("local_only", ("local",))]
    )
    (problem,) = api_backend_problems(_weaver(api=_Good(base_url="https://t.test")), spec)
    assert "list_things" in problem and "local_only" not in problem


def test_conformance_fails_on_an_api_backend_that_does_not_use_the_base():
    from weaverkit.conformance import WeaverConformanceTests

    class Case(WeaverConformanceTests):
        def build_weaver(self):
            weaver = SimpleNamespace(_backends={"api": object()})
            return weaver

        def _spec(self):
            return _spec(["api"], [("describe_thing", ("api",))])

    with pytest.raises(AssertionError, match="ApiBackend"):
        Case().test_api_backends_use_the_base()


def test_verify_fails_on_a_hand_written_pattern(tmp_path, capsys, monkeypatch):
    import sys

    from weaverkit.cli import main
    from weaverkit.scaffold import scaffold
    from weaverkit.spec import load_spec

    fixture = Path(__file__).parent / "fixtures" / "resolver.weaver.spec.toml"
    spec = load_spec(fixture)
    dest = tmp_path / "out"
    scaffold(spec, dest, spec_toml=fixture.read_text())
    api = dest / "src" / spec.package / "backends" / "api.py"
    api.write_text(
        api.read_text() + "\n\nasync def _by_hand(xs):\n    import asyncio\n\n"
        "    return await asyncio.gather(*xs)\n"
    )
    monkeypatch.syspath_prepend(str(dest / "src"))
    try:
        code = main(["verify", "--spec", str(dest / "weaver.spec.toml"), "--package", spec.package])
    finally:
        for name in [m for m in sys.modules if m.split(".")[0] == spec.package]:
            del sys.modules[name]
    out = capsys.readouterr()
    assert code == 1
    assert f"{spec.package}/backends/api.py" in out.out + out.err and "BW001" in out.out + out.err


def test_an_api_backend_source_is_the_weaver_id():
    # source keys the shared limiter and BRAIDWORKS_RATE_LIMITS=<weaver>:api=...
    spec = _spec(["api"], [("describe_thing", ("api",))])
    good = SimpleNamespace(_backends={"api": _Good(base_url="https://t.test")})
    good.MANIFEST = SimpleNamespace(weaver_id="toy")
    assert api_backend_problems(good, spec) == []
    good.MANIFEST = SimpleNamespace(weaver_id="other")
    (problem,) = api_backend_problems(good, spec)
    assert "source 'toy'" in problem and "'other'" in problem


def test_an_api_backend_carries_the_spec_capability_chunk_sizes():
    spec = _spec(["api"], [("describe_thing", ("api",))])
    spec.capabilities[0].chunk_size = 7
    weaver = SimpleNamespace(_backends={"api": _Good(base_url="https://t.test")})
    (problem,) = api_backend_problems(weaver, spec)
    assert "chunk sizes" in problem and "describe_thing" in problem

    class Sized(_Good):
        chunk_sizes = MappingProxyType({"describe_thing": 7})

    weaver = SimpleNamespace(_backends={"api": Sized(base_url="https://t.test")})
    assert api_backend_problems(weaver, spec) == []


def test_a_while_loop_without_requests_is_not_paging(tmp_path):
    code = API_HEADER + "def f(xs):\n    while xs:\n        xs.pop()\n"
    assert _rules(tmp_path, {"backends/api.py": code}) == []


def test_every_backend_extends_one_of_the_two_bases(tmp_path):
    from braidworks.core import LocalBackend

    class Local(LocalBackend):
        source = "toy"
        fingerprint_key = "toy"
        bundled_release = "1"

        @handles("local_only")
        def local_only(self, batch, con):
            return []

    spec = _spec([], [("local_only", ("local",))])
    weaver = SimpleNamespace(_backends={"local": Local()})
    weaver.MANIFEST = SimpleNamespace(weaver_id="toy")
    assert api_backend_problems(weaver, spec) == []
    (problem,) = api_backend_problems(SimpleNamespace(_backends={"local": object()}), spec)
    assert "LocalBackend" in problem and "ApiBackend" in problem
    spec = _spec([], [("local_only", ("local",)), ("local_two", ("local",))])
    (problem,) = api_backend_problems(weaver, spec)
    assert "local_two" in problem
