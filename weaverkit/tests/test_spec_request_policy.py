"""[backend.<name>]: each API backend declares how its provider wants to be asked (#550)."""

from pathlib import Path

from braidworks.core.request_policy import RequestPolicy
from weaverkit.spec import load_spec, validate_spec

FIXTURE = Path(__file__).parent / "fixtures" / "resolver.weaver.spec.toml"
POLICY = """
[backend.api]
rate = 3
rate_with_key = 10
max_in_flight = 4
chunk_size = 250
policy_url = "https://example.org/limits"
"""


def _spec(tmp_path, extra):
    text = FIXTURE.read_text()
    first = text.index("\nconsumes = ", text.index("[[capability]]"))
    text = text[:first] + "\nmax_batch_size = 10" + text[first:]
    i = text.index("\n[[capability]]")
    path = tmp_path / "w.toml"
    path.write_text(text[:i] + "\n" + extra + text[i:])
    return load_spec(path)


def test_a_declared_policy_is_read_as_a_core_request_policy(tmp_path):
    spec = _spec(tmp_path, POLICY)
    assert validate_spec(spec) == []
    assert spec.request_policies() == {
        "api": RequestPolicy(
            rate=3,
            rate_with_key=10,
            max_in_flight=4,
            chunk_size=250,
            policy_url="https://example.org/limits",
        )
    }


def test_bad_values_unknown_keys_and_unknown_backends_are_reported(tmp_path):
    spec = _spec(
        tmp_path, "[backend.api]\nmax_in_flight = 0\nburst = 3\n\n[backend.ftp]\nrate = 1\n"
    )
    problems = "\n".join(validate_spec(spec))
    assert "max_in_flight" in problems
    assert "burst" in problems
    assert "ftp" in problems


def test_the_generated_vocab_carries_the_policy(tmp_path):
    from weaverkit.scaffold import generate_files

    spec = _spec(tmp_path, POLICY)
    vocab = generate_files(spec, spec_toml="")[Path(f"src/{spec.package}/vocab.py")]
    namespace: dict = {}
    exec(compile(vocab, "vocab.py", "exec"), namespace)  # noqa: S102 - our own generated code
    assert namespace["REQUEST_POLICIES"] == spec.request_policies()


def test_verify_warns_about_missing_policies_urls_and_small_batches(tmp_path):
    from weaverkit.conformance import request_policy_warnings

    bare = _spec(tmp_path, "")
    assert any("[backend.api]" in w for w in request_policy_warnings(bare))
    no_url = _spec(tmp_path, "[backend.api]\nrate = 3\nchunk_size = 500\n")
    warnings = "\n".join(request_policy_warnings(no_url))
    assert "policy_url" in warnings
    assert "chunk_size" in warnings  # a capability batches 10 ids, requests take 500
    assert request_policy_warnings(_spec(tmp_path, POLICY.replace("250", "1"))) == []


def test_conformance_checks_the_backend_uses_the_declared_policy(tmp_path):
    from types import SimpleNamespace

    from weaverkit.conformance import check_request_policies

    spec = _spec(tmp_path, POLICY)
    declared = spec.request_policies()["api"]

    class Weaver:
        def __init__(self, policy):
            self._backends = {"api": SimpleNamespace(request_policy=policy)}

        def request_policy(self, backend):
            return getattr(self._backends.get(backend), "request_policy", None)

    assert check_request_policies(Weaver(declared), spec) == []
    assert check_request_policies(Weaver(None), spec)
    assert check_request_policies(Weaver(RequestPolicy(rate=99)), spec)


def test_a_capability_can_state_its_own_request_size(tmp_path):
    from weaverkit.conformance import request_policy_warnings

    spec = _spec(tmp_path, "[backend.api]\nchunk_size = 500\npolicy_url = 'x'\n")
    text = (
        (tmp_path / "w.toml")
        .read_text()
        .replace("max_batch_size = 10", "max_batch_size = 10\nchunk_size = 10", 1)
    )
    (tmp_path / "w.toml").write_text(text)
    spec = load_spec(tmp_path / "w.toml")
    assert not any("max_batch_size" in w for w in request_policy_warnings(spec))


def test_a_built_weaver_says_which_backends_send_requests(tmp_path):
    from weaverkit.conformance import request_policy_warnings

    class Weaver:
        def supports_request_pacing(self, backend):
            return backend == "api"

    spec = _spec(tmp_path, "")
    warnings = request_policy_warnings(spec, Weaver())
    assert any("[backend.api]" in w for w in warnings)
    assert not any("[backend.local]" in w for w in warnings)


def test_a_backend_entry_that_is_not_a_table_is_reported(tmp_path):
    spec = _spec(tmp_path, "[backend]\napi = 3\n")
    assert any("[backend.api]" in p for p in validate_spec(spec))
