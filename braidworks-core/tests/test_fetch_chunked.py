"""fetch_chunked: the batching pattern every API backend shares (#550)."""

from __future__ import annotations

import asyncio

import httpx
from braidworks.core.backend_support import InvalidResponse, fetch_chunked
from braidworks.core.records import LookupRecord


def _record(query, payload):
    if payload is None:
        return LookupRecord(query=query)
    return LookupRecord(query=query, found=True, values={"name": payload})


async def test_ids_are_deduplicated_sorted_chunked_and_answered_in_input_order():
    asked = []

    async def request(ids):
        asked.append(list(ids))
        return {i: f"name of {i}" for i in ids if i != "c"}

    queries = [{"id": x} for x in ["d", "a", "c", "b", "a", "e"]]
    records = await fetch_chunked(
        queries, key=lambda q: q["id"], request=request, to_record=_record, chunk_size=2
    )
    assert sorted(asked) == [["a", "b"], ["c", "d"], ["e"]]
    assert [r.query["id"] for r in records] == ["d", "a", "c", "b", "a", "e"]
    assert [r.found for r in records] == [True, True, False, True, True, True]
    assert records[0].values == {"name": "name of d"}


async def test_a_failed_chunk_fails_only_its_own_ids_and_not_found_is_a_miss():
    async def request(ids):
        if "b" in ids:
            raise InvalidResponse("bad response")
        if "c" in ids:
            raise httpx.HTTPStatusError(
                "gone", request=httpx.Request("GET", "https://x"), response=httpx.Response(404)
            )
        return dict.fromkeys(ids, "ok")

    queries = [{"id": x} for x in ["a", "b", "c"]]
    a, b, c = await fetch_chunked(
        queries, key=lambda q: q["id"], request=request, to_record=_record, chunk_size=1,
        source="Toy",
    )  # fmt: skip
    assert a.found and not a.error
    assert b.error and "Toy" in b.error and "bad response" in b.error
    assert not c.found and not c.error


async def test_an_empty_id_is_a_miss_without_asking():
    asked = []

    async def request(ids):
        asked.append(ids)
        return {}

    [record] = await fetch_chunked(
        [{"id": "  "}], key=lambda q: q["id"].strip(), request=request, to_record=_record
    )
    assert not record.found and not record.error and asked == []


async def test_chunks_go_out_together_up_to_the_limit():
    active = peak = 0

    async def request(ids):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.01)
        active -= 1
        return dict.fromkeys(ids, "ok")

    queries = [{"id": str(i)} for i in range(20)]
    await fetch_chunked(
        queries, key=lambda q: q["id"], request=request, to_record=_record,
        chunk_size=2, max_in_flight=3,
    )  # fmt: skip
    assert peak == 3


async def test_a_custom_error_record_is_used():
    async def request(ids):
        raise InvalidResponse("down")

    [record] = await fetch_chunked(
        [{"id": "a"}], key=lambda q: q["id"], request=request, to_record=_record,
        on_error=lambda query, message: LookupRecord(query=query, error="custom: " + message),
    )  # fmt: skip
    assert record.error.startswith("custom: ")


async def test_fetch_chunks_returns_what_was_found_and_what_failed_by_key():
    from braidworks.core.backend_support import fetch_chunks

    async def request(ids):
        if "b" in ids:
            raise httpx.ConnectError("down")
        return {i: i.upper() for i in ids if i != "c"}

    found, failed = await fetch_chunks(["c", "a", "b", "a"], request, chunk_size=1, source="Toy")
    assert found == {"a": "A"}
    assert set(failed) == {"b"} and failed["b"].startswith("Toy error: ")


async def test_a_bug_is_not_turned_into_an_error_value():
    import pytest

    async def request(ids):
        raise RuntimeError("a bug")

    with pytest.raises(RuntimeError, match="a bug"):
        await fetch_chunked(
            [{"id": "a"}], key=lambda q: q["id"], request=request, to_record=_record
        )


async def test_bad_json_is_an_error_for_the_chunk():
    import json

    async def request(ids):
        return json.loads("not json")

    [record] = await fetch_chunked(
        [{"id": "a"}], key=lambda q: q["id"], request=request, to_record=_record
    )
    assert record.error and "JSONDecodeError" in record.error


async def test_a_plain_value_error_is_a_bug_and_propagates():
    import pytest

    async def request(ids):
        raise ValueError("a bug, not a bad response")

    with pytest.raises(ValueError, match="a bug"):
        await fetch_chunked(
            [{"id": "a"}], key=lambda q: q["id"], request=request, to_record=_record
        )


async def test_a_returned_invalid_response_fails_only_that_id():
    from braidworks.core.backend_support import fetch_chunks

    async def request(ids):
        return {i: InvalidResponse(f"{i} is ambiguous") if i == "b" else i for i in ids}

    found, failed = await fetch_chunks(["a", "b", "c"], request, chunk_size=3, source="Toy")
    assert found == {"a": "a", "c": "c"}
    assert failed == {"b": "Toy error: b is ambiguous"}


async def test_integer_ids_are_chunked_in_numeric_order():
    from braidworks.core.backend_support import fetch_chunks

    asked = []

    async def request(ids):
        asked.append(ids)
        return {}

    await fetch_chunks([10, 2, 1, 100], request, chunk_size=2, max_in_flight=1)
    assert asked == [[1, 2], [10, 100]]


async def test_all_or_nothing_cancels_the_rest_on_the_first_failure():
    import asyncio

    from braidworks.core.backend_support import fetch_chunks

    drained = asyncio.Event()

    async def request(ids):
        if ids == ["a"]:
            await asyncio.sleep(0)
            raise InvalidResponse("job a failed")
        try:
            await asyncio.Event().wait()  # never answers on its own
        finally:
            drained.set()

    found, failed = await asyncio.wait_for(
        fetch_chunks(["a", "b"], request, chunk_size=1, source="Toy", all_or_nothing=True), 2
    )
    assert found == {}
    assert failed == {"a": "Toy error: InvalidResponse: job a failed", "b": failed["a"]}
    assert drained.is_set()


async def test_a_404_can_be_an_error_when_it_never_means_no_match():
    from braidworks.core.backend_support import fetch_chunks

    async def request(ids):
        raise httpx.HTTPStatusError(
            "gone", request=httpx.Request("POST", "https://x/run"), response=httpx.Response(404)
        )

    found, failed = await fetch_chunks(["a"], request, source="Jobs", not_found_is_miss=False)
    assert found == {} and failed["a"].startswith("Jobs error: HTTPStatusError")
