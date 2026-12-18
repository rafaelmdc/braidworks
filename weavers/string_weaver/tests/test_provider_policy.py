"""Source recommendations are explicit and correlation stays bounded and echoed."""

import httpx
from string_weaver.backends.api import StringApiBackend


async def test_mapping_explicitly_requests_echo_query_and_caller_identity():
    calls = []

    def handler(request):
        if request.url.path.endswith("/interaction_partners"):
            return httpx.Response(200, json=[])
        calls.append(request)
        assert request.url.params["echo_query"] == "1"
        assert request.url.params["caller_identity"] == "braidworks"
        return httpx.Response(
            200,
            json=[
                {"queryItem": "P04637", "queryIndex": 0, "stringId": "9606.tp53"},
                {"queryItem": "Q00987", "queryIndex": 1, "stringId": "9606.mdm2"},
            ],
        )

    async with httpx.AsyncClient(
        base_url="https://fixture", transport=httpx.MockTransport(handler)
    ) as client:
        records = await StringApiBackend(client=client).fetch(
            "list_interactions",
            [{"protein.uniprot.accession": a} for a in ["P04637", "Q00987"]],
            requested_outputs=frozenset(),
            groups_to_compute=frozenset(),
        )
    # both mapped (no partners at this threshold: a miss with a warning, not an error)
    assert all(not r.error and r.warnings for r in records)
    assert len(calls) == 1


def test_provider_default_rate_is_one_request_per_second():
    backend = StringApiBackend()
    paced = backend.http
    assert paced._target == ("string", "api", 1.0)
