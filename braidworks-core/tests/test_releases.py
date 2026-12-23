"""Is there a newer upstream release than the local copy? (#458)"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from braidworks.core.localdata import DatasetStatus, LocalDataset
from braidworks.core.releases import LatestRelease, age, check_releases, compare

DATASET = LocalDataset("toy", "toy", "d", "CC0-1.0", "toy", "toy.sqlite")


def _status(release="R1", state="ready"):
    return DatasetStatus("toy", "toy", state, Path("x"), release=release)


class Provider:
    def __init__(self, latest):
        self._latest = latest

    def datasets(self):
        return (DATASET,)

    def latest_release(self, dataset, client):
        if isinstance(self._latest, Exception):
            raise self._latest
        return self._latest


class NoHook:
    def datasets(self):
        return (DATASET,)


def _check(provider, status):
    (result,) = check_releases([(provider, DATASET, status)])
    return result


@pytest.mark.parametrize(
    ("have", "latest", "stale_after_days", "state"),
    [
        ("R232", "R232", 0, "current"),
        ("R226", "R232", 0, "newer"),
        ("1.2.9", "1.2.12", 0, "newer"),  # by number, not by text
        ("1.2.12", "1.2.9", 0, "current"),  # never call an older release newer
        ("releases/2026-11-01", "releases/2026-12-01", 0, "newer"),
        ("2026-12-01", "2026-12-19", 30, "current"),  # a daily dump: within the window
        ("2026-06-01", "2026-12-19", 30, "newer"),
        ("custom-content-sha256:ab12", "R232", 0, "unknown"),  # not comparable
        ("", "R232", 0, "unknown"),
    ],
)
def test_releases_compare_by_date_or_number(have, latest, stale_after_days, state):
    assert compare(have, LatestRelease(latest, stale_after_days=stale_after_days)) == state


def test_a_newer_release_is_reported_with_its_name():
    result = _check(Provider(LatestRelease("R2")), _status("R1"))
    assert (result.state, result.latest) == ("newer", "R2")


def test_a_source_without_releases_says_so():
    assert _check(NoHook(), _status()).state == "unpublished"


def test_an_unreachable_source_is_unknown_and_never_raises():
    for failure in (httpx.ConnectTimeout("slow"), ValueError("page changed")):
        result = _check(Provider(failure), _status())
        assert (result.state, result.detail) == ("unknown", type(failure).__name__)


def test_missing_data_still_learns_the_latest():
    result = _check(Provider(LatestRelease("R2")), _status("", state="missing"))
    assert (result.state, result.latest) == ("unknown", "R2")


def test_age_is_in_whole_days():
    now = datetime(2026, 12, 19, 12, tzinfo=UTC)
    assert age((now - timedelta(days=45)).isoformat(), now) == "45 days ago"
    assert age((now - timedelta(days=1)).isoformat(), now) == "1 day ago"
    assert age(now.isoformat(), now) == "today"
    assert age("", now) == "" and age("not a date", now) == ""


class _Ready(Provider):
    """A provider whose one dataset is built, 45 days ago."""

    def __init__(self, folder, latest):
        super().__init__(latest)
        self._file = folder / "toy.txt"
        self._file.write_text("x")

    def datasets(self):
        return (
            LocalDataset("pdbe", "toy", "d", "CC0-1.0", "", str(self._file), bundled=True,
                         release="R1"),
        )  # fmt: skip


def _doctor(monkeypatch, capsys, provider, *flags):
    from braidworks.core import localdata
    from tests.test_cli import _doctor_report, _run, cli

    monkeypatch.setattr(cli, "discover_registry", _doctor_report())
    monkeypatch.setattr(localdata, "sources", lambda: {"pdbe": provider})
    assert _run("doctor", *flags) == 0
    return capsys.readouterr().out


def test_doctor_names_a_newer_release_and_how_to_get_it(monkeypatch, capsys, tmp_path):
    out = _doctor(monkeypatch, capsys, _Ready(tmp_path, LatestRelease("R2")))
    assert "! pdbe/toy  release R1" in out
    assert "R2 is out: braidworks setup pdbe --dataset toy --refresh" in out


def test_doctor_does_not_suggest_a_rebuild_that_would_change_nothing(monkeypatch, capsys, tmp_path):
    out = _doctor(monkeypatch, capsys, _Ready(tmp_path, LatestRelease("R2", pinned="R1")))
    assert "R2 is out (this version of Braidworks uses R1)" in out and "--refresh" not in out


def test_doctor_offline_asks_nobody(monkeypatch, capsys, tmp_path):
    provider = _Ready(tmp_path, AssertionError("asked upstream"))
    out = _doctor(monkeypatch, capsys, provider, "--offline")
    assert "✓ pdbe/toy  release R1" in out and "could not check" not in out


def test_setup_list_shows_the_newer_release(monkeypatch, capsys, tmp_path):
    import json

    from braidworks.core import localdata
    from tests.test_cli import _run

    provider = _Ready(tmp_path, LatestRelease("R2"))
    monkeypatch.setattr(localdata, "sources", lambda: {"pdbe": provider})
    assert _run("setup", "--list") == 0
    assert "! newer release: R2" in capsys.readouterr().out
    assert _run("setup", "--list", "--format", "json") == 0
    assert json.loads(capsys.readouterr().out)[0]["latest"]["state"] == "newer"
    assert _run("setup", "--list", "--offline", "--format", "json") == 0
    assert "latest" not in json.loads(capsys.readouterr().out)[0]


# --- are the files a source's setup downloads still there? (#572) ----------------------


class Files:
    """A provider with a plain file, a file addressed by a param, one the user supplies,
    and a crawl."""

    def datasets(self):
        from braidworks.core.capability import Parameter
        from braidworks.core.localdata import DataInput

        return (
            LocalDataset(
                "toy", "toy", "d", "CC0-1.0", "toy", "toy.sqlite",
                inputs=(
                    DataInput("plain", kind="file", url="https://x.test/plain.zip"),
                    DataInput("dated", kind="file", url="https://x.test/{month}.bz2"),
                    DataInput("own", kind="file", optional=True),
                    DataInput("api", kind="crawl"),
                ),
                params=(Parameter("month", "string", default="202611"),),
            ),
        )  # fmt: skip


def _downloads(respond):
    from braidworks.core.releases import check_downloads

    asked = []

    def handler(request):
        asked.append(str(request.url))
        return respond(request)

    checks = check_downloads(Files(), transport=httpx.MockTransport(handler))
    assert sorted(asked) == ["https://x.test/202611.bz2", "https://x.test/plain.zip"]
    return {c.input: (c.state, c.detail) for c in checks}


def test_files_that_are_there_are_ok():
    reply = httpx.Response(200, headers={"content-type": "application/zip"})
    assert _downloads(lambda r: reply) == {"plain": ("ok", ""), "dated": ("ok", "")}


def test_a_missing_file_or_a_web_page_in_its_place_is_gone():
    def respond(request):
        if "plain" in str(request.url):  # what VMH answers for a file it moved
            return httpx.Response(200, headers={"content-type": "text/html; charset=utf-8"})
        return httpx.Response(404)

    assert _downloads(respond) == {
        "plain": ("gone", "a web page instead of the file"),
        # an address made from options (this month) may just not be published yet
        "dated": ("unknown", "status 404 for the newest default"),
    }


def test_an_outage_or_a_refusal_is_unknown_not_gone():
    def respond(request):
        if "plain" in str(request.url):
            raise httpx.ConnectTimeout("slow")
        return httpx.Response(503)

    assert _downloads(respond) == {
        "plain": ("unknown", "ConnectTimeout"),
        "dated": ("unknown", "status 503"),
    }


def test_verify_does_not_accuse_data_that_ships_with_the_package(monkeypatch, capsys, tmp_path):
    from braidworks.core import localdata
    from tests.test_cli import _run

    provider = _Ready(tmp_path, LatestRelease("R1"))  # bundled: no build record to compare
    monkeypatch.setattr(localdata, "sources", lambda: {"pdbe": provider})
    assert _run("setup", "--verify", "--offline") == 0
    out = capsys.readouterr().out
    assert "ships with the package" in out and "CHANGED" not in out
