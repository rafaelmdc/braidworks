"""New upstream releases of local data in the weekly watch (#458)."""

from __future__ import annotations

from types import SimpleNamespace

from braidworks.core.localdata import LocalDataset
from braidworks.core.releases import LatestRelease
from weaverkit.watch.classify import HEALTHY, ISSUE_LABELS, NEW_RELEASE, WORKING
from weaverkit.watch.model import Run
from weaverkit.watch.run import decide, summary, watch_local

RUN = Run("1", "2026-12-21")


class Provider:
    """Two datasets of one release, as GTDB's crosswalk and trees."""

    def __init__(self, latest):
        self._latest = latest

    def datasets(self):
        return tuple(
            LocalDataset("toy", name, "d", "CC0-1.0", "toy-absent", f"{name}.sqlite")
            for name in ("table", "tree")
        )

    def latest_release(self, dataset, client):
        if isinstance(self._latest, Exception):
            raise self._latest
        return self._latest


class NoReleases:
    def datasets(self):
        return Provider(None).datasets()


def test_a_release_newer_than_the_pinned_one_gives_one_new_release_verdict():
    results = watch_local({"toy": Provider(LatestRelease("R232", pinned="R226"))})
    (verdict,) = decide(results, [], RUN)
    assert (verdict.source, verdict.backend, verdict.verdict) == ("toy", "local", NEW_RELEASE)
    (finding,) = verdict.findings  # one per source, not one per dataset
    assert finding.detail == "R226 to R232"
    assert ISSUE_LABELS[NEW_RELEASE] == "upstream-release"
    assert NEW_RELEASE in WORKING  # the source's answers are fine


def test_the_pinned_release_being_the_latest_is_healthy():
    (verdict,) = decide(watch_local({"toy": Provider(LatestRelease("R2", pinned="R2"))}), [], RUN)
    assert verdict.verdict == HEALTHY


def test_a_rolling_source_is_listed_but_never_an_issue():
    results = watch_local({"toy": Provider(LatestRelease("2026-12-19"))})
    (verdict,) = decide(results, [], RUN)
    assert verdict.verdict == HEALTHY
    text = summary(RUN, results, [verdict])
    assert "| toy | 2026-12-19 | — |" in text


def test_an_unreadable_release_is_noted_and_not_judged():
    results = watch_local({"toy": Provider(ValueError("page changed"))})
    assert decide(results, [], RUN) == []
    assert "toy: latest release: ValueError" in summary(RUN, results)


def test_sources_without_releases_are_left_out():
    assert watch_local({"toy": NoReleases()}) == []


def test_the_issue_names_both_releases():
    from weaverkit.watch.issues import render_body

    results = watch_local({"toy": Provider(LatestRelease("R232", pinned="R226"))})
    (verdict,) = decide(results, [], RUN)
    assert "R226 to R232" in render_body(verdict, RUN, "")


# --- download addresses (#572) ----------------------------------------------------------


def _with_downloads(monkeypatch, *states):
    from braidworks.core.releases import DownloadCheck
    from weaverkit.watch import run

    checks = [DownloadCheck("toy", "table", f"file{i}", *s) for i, s in enumerate(states)]
    monkeypatch.setattr(run, "check_downloads", lambda provider: checks)
    return watch_local({"toy": NoReleases()})


def test_a_moved_download_breaks_the_source_even_without_releases(monkeypatch):
    from weaverkit.watch.issues import render_body

    results = _with_downloads(monkeypatch, ("ok", ""), ("gone", "a web page instead of the file"))
    (verdict,) = decide(results, [], RUN)
    assert (verdict.backend, verdict.verdict) == ("local", "broke")
    assert ISSUE_LABELS[verdict.verdict] == "upstream-break"
    body = render_body(verdict, RUN, "")
    assert "table file1" in body and "a web page instead of the file" in body


def test_downloads_in_place_are_healthy_so_the_issue_can_close(monkeypatch):
    (verdict,) = decide(_with_downloads(monkeypatch, ("ok", "")), [], RUN)
    assert verdict.verdict == HEALTHY


def test_a_download_that_could_not_be_checked_is_only_noted(monkeypatch):
    results = _with_downloads(monkeypatch, ("unknown", "status 503"))
    assert decide(results, [], RUN) == []
    assert "toy: download table file0: status 503" in summary(RUN, results)


def test_a_404_for_a_dated_default_download_is_unknown_not_gone():
    import httpx
    from braidworks.core.capability import Parameter
    from braidworks.core.localdata import DataInput
    from braidworks.core.releases import check_downloads

    class Monthly:
        def datasets(self):
            return (LocalDataset("toy", "m", "d", "CC0-1.0", "toy", "m.sqlite",
                                 inputs=(DataInput("dump", kind="file", url="https://x.test/{month}.bz2"),),
                                 params=(Parameter("month", "string", default="202612"),)),)  # fmt: skip

    (check,) = check_downloads(
        Monthly(), transport=httpx.MockTransport(lambda r: httpx.Response(404))
    )
    assert check.state == "unknown"  # this month's dump may not be published yet


def test_retired_sources_are_not_watched(tmp_path, monkeypatch):
    from weaverkit.watch import run

    monkeypatch.setattr(
        run, "check_downloads", lambda provider: (_ for _ in ()).throw(AssertionError)
    )
    retired = SimpleNamespace(retired=(SimpleNamespace(backends=("local",)),))
    assert run.watch_local({"toy": NoReleases()}, specs={"toy": retired}) == []
