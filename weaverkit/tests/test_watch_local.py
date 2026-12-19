"""New upstream releases of local data in the weekly watch (#458)."""

from __future__ import annotations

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
