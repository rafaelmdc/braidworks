"""Integration checks for deterministic taxonomy resolution."""

from __future__ import annotations

import tarfile
import tempfile
import unittest
from pathlib import Path

# Single source of the mini dump (also used by conftest + weaverkit verify --strict).
from ncbi_weaver.fixture import NAMES_DMP, NODES_DMP
from taxonomy_resolver.build import build_taxonomy_database
from taxonomy_resolver.policy import MatchType, ResolutionStatus, WarningCode
from taxonomy_resolver.schemas import ResolveRequest
from taxonomy_resolver.service import TaxonomyResolverService


class DeterministicResolutionTests(unittest.TestCase):
    """Verify deterministic resolution behavior against a tiny synthetic taxonomy DB."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        tmpdir_path = Path(self._tmpdir.name)
        dump_path = tmpdir_path / "mini_taxdump.tar.gz"
        self.db_path = tmpdir_path / "mini_taxonomy.sqlite"
        self._write_taxdump_archive(dump_path)
        build_taxonomy_database(dump_path, self.db_path)
        self.service = TaxonomyResolverService(self.db_path)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_resolves_exact_scientific_name(self) -> None:
        result = self.service.resolve_name(
            ResolveRequest(
                original_name="Faecalibacterium prausnitzii",
                provided_level="species",
                allow_fuzzy=False,
            )
        )

        self.assertEqual(result.status, ResolutionStatus.RESOLVED_EXACT_SCIENTIFIC)
        self.assertEqual(result.match_type, MatchType.EXACT_SCIENTIFIC)
        self.assertTrue(result.auto_accept)
        self.assertEqual(result.matched_taxid, 853)
        self.assertEqual(result.lineage[-1].name, "Faecalibacterium prausnitzii")

    def test_resolves_exact_synonym(self) -> None:
        result = self.service.resolve_name(
            ResolveRequest(
                original_name="F. prausnitzii",
                provided_level="species",
                allow_fuzzy=False,
            )
        )

        self.assertEqual(result.status, ResolutionStatus.RESOLVED_EXACT_SYNONYM)
        self.assertEqual(result.match_type, MatchType.EXACT_SYNONYM)
        self.assertIn(WarningCode.SYNONYM_MATCHED, result.warnings)
        self.assertEqual(result.matched_name, "Faecalibacterium prausnitzii")

    def test_resolves_normalized_exact_name(self) -> None:
        result = self.service.resolve_name(
            ResolveRequest(
                original_name="faecalibacterium_prausnitzii",
                provided_level="species",
                allow_fuzzy=False,
            )
        )

        self.assertEqual(result.status, ResolutionStatus.RESOLVED_NORMALIZED)
        self.assertEqual(result.match_type, MatchType.NORMALIZED)
        self.assertIn(WarningCode.NORMALIZED_MATCHED, result.warnings)
        self.assertEqual(result.matched_taxid, 853)

    def test_surfaces_level_conflict_for_deterministic_match(self) -> None:
        result = self.service.resolve_name(
            ResolveRequest(
                original_name="Faecalibacterium prausnitzii",
                provided_level="genus",
                allow_fuzzy=False,
            )
        )

        self.assertEqual(result.status, ResolutionStatus.LEVEL_CONFLICT)
        self.assertTrue(result.review_required)
        self.assertFalse(result.auto_accept)
        self.assertIn(WarningCode.PROVIDED_LEVEL_CONFLICT, result.warnings)

    def test_requires_manual_review_for_ambiguous_exact_synonym(self) -> None:
        result = self.service.resolve_name(
            ResolveRequest(
                original_name="Shared synonym",
                provided_level="species",
                allow_fuzzy=False,
            )
        )

        self.assertEqual(result.status, ResolutionStatus.MANUAL_REVIEW_REQUIRED)
        self.assertEqual(result.match_type, MatchType.EXACT_SYNONYM)
        self.assertTrue(result.review_required)
        self.assertEqual(len(result.candidates), 2)
        self.assertIn(WarningCode.MULTIPLE_EXACT_CANDIDATES, result.warnings)

    def test_get_lineage_returns_cached_entries(self) -> None:
        lineage = self.service.get_lineage(853)

        self.assertEqual(lineage[-1]["taxid"], 853)
        self.assertEqual(lineage[-1]["rank"], "species")
        self.assertEqual(lineage[-1]["name"], "Faecalibacterium prausnitzii")

    def test_returns_unique_fuzzy_candidate_for_typo(self) -> None:
        result = self.service.resolve_name(
            ResolveRequest(
                original_name="Faecalibacterim prausnitzii",
                provided_level="species",
                allow_fuzzy=True,
            )
        )

        self.assertEqual(result.status, ResolutionStatus.SUGGESTED_FUZZY_UNIQUE)
        self.assertEqual(result.match_type, MatchType.FUZZY)
        self.assertTrue(result.review_required)
        self.assertFalse(result.auto_accept)
        self.assertEqual(len(result.candidates), 1)
        self.assertEqual(result.candidates[0].taxid, 853)

    def test_returns_multiple_fuzzy_candidates_when_scores_are_close(self) -> None:
        result = self.service.resolve_name(
            ResolveRequest(
                original_name="Faecalibacterium prausnitzii gam",
                provided_level="species",
                allow_fuzzy=True,
            )
        )

        self.assertEqual(result.status, ResolutionStatus.AMBIGUOUS_FUZZY_MULTIPLE)
        self.assertEqual(result.match_type, MatchType.FUZZY)
        self.assertGreaterEqual(len(result.candidates), 2)
        self.assertIn(WarningCode.MULTIPLE_FUZZY_CANDIDATES, result.warnings)

    def test_returns_unresolved_for_unrelated_name(self) -> None:
        result = self.service.resolve_name(
            ResolveRequest(
                original_name="Zzzzzzz organism",
                provided_level="species",
                allow_fuzzy=True,
            )
        )

        self.assertEqual(result.status, ResolutionStatus.UNRESOLVED_NO_MATCH)

    def test_strain_label_offers_the_species_for_review(self) -> None:
        # "<binomial> strain X1" is not an NCBI name; the species is offered, review-only.
        result = self.service.resolve_name(
            ResolveRequest(original_name="Faecalibacterium altus strain BW9600")
        )
        self.assertTrue(result.review_required)
        self.assertFalse(result.auto_accept)
        self.assertEqual(result.metadata["transform_rule"], "binomial_from_strain_label")
        self.assertEqual([c.taxid for c in result.candidates], [854])

    def test_fuzzy_pool_covers_the_whole_genus(self) -> None:
        # The pool used to stop at `limit` rows of a six-letter prefix, so large genera
        # lost most species before scoring (#403).
        from taxonomy_resolver.db import fetch_fuzzy_name_pool

        pool = fetch_fuzzy_name_pool(self.db_path, "faecalibacterium minr", limit=1)
        names = {row["normalized_name"] for row in pool}
        self.assertIn("faecalibacterium minor", names)
        self.assertGreater(len(names), 1)

    def test_transformed_placeholder_suffix_recovers_base_taxon(self) -> None:
        result = self.service.resolve_name(
            ResolveRequest(
                original_name="Faecalibacterium sp.",
                provided_level="species",
                allow_fuzzy=True,
            )
        )

        self.assertEqual(result.status, ResolutionStatus.LEVEL_CONFLICT)
        self.assertTrue(result.review_required)
        self.assertFalse(result.auto_accept)
        self.assertEqual(result.matched_taxid, 239934)
        self.assertEqual(result.matched_rank, "genus")
        self.assertIn(WarningCode.TRANSFORM_APPLIED, result.warnings)
        self.assertIn(WarningCode.VAGUE_LABEL_DETECTED, result.warnings)
        self.assertIn(WarningCode.PLACEHOLDER_LABEL_DETECTED, result.warnings)
        self.assertEqual(result.metadata["transform_rule"], "strip_placeholder_suffix")
        self.assertEqual(result.metadata["transformed_name"], "Faecalibacterium")

    def test_transformed_exact_hit_stays_manual_review_when_no_level_conflict(self) -> None:
        result = self.service.resolve_name(
            ResolveRequest(
                original_name="Faecalibacterium spp.",
                provided_level="genus",
                allow_fuzzy=True,
            )
        )

        self.assertEqual(result.status, ResolutionStatus.MANUAL_REVIEW_REQUIRED)
        self.assertTrue(result.review_required)
        self.assertFalse(result.auto_accept)
        self.assertEqual(result.matched_taxid, 239934)
        self.assertIn(WarningCode.TRANSFORM_APPLIED, result.warnings)

    def test_service_initialization_skips_taxonomy_index_creation_on_open(self) -> None:
        # Preserve the reference-read contract with a real read-only connection;
        # the old mock asserted writable initialization, which is now prohibited.
        import sqlite3

        with TaxonomyResolverService(self.db_path) as service:
            with self.assertRaises(sqlite3.OperationalError):
                service._taxonomy_connection.execute("CREATE TABLE forbidden (value)")
            self.assertNotEqual(service.taxonomy_db_path, service.cache_db_path)
            self.assertEqual(
                service.get_taxonomy_build_info()["taxonomy_build_version"],
                self.service.get_taxonomy_build_info()["taxonomy_build_version"],
            )

    def _write_taxdump_archive(self, archive_path: Path) -> None:
        """Create a small tar.gz archive matching the builder's expectations."""

        with tarfile.open(archive_path, "w:gz") as archive:
            self._add_text_member(archive, "nodes.dmp", NODES_DMP)
            self._add_text_member(archive, "names.dmp", NAMES_DMP)

    def _add_text_member(self, archive: tarfile.TarFile, name: str, content: str) -> None:
        """Add one UTF-8 text member to a tar archive."""

        data = content.encode("utf-8")
        info = tarfile.TarInfo(name=name)
        info.size = len(data)
        archive.addfile(info, fileobj=_BytesReader(data))


class _BytesReader:
    """Small file-like wrapper used to write tar members in tests."""

    def __init__(self, data: bytes) -> None:
        self._data = data
        self._offset = 0

    def read(self, size: int = -1) -> bytes:
        """Read bytes from the in-memory tar member payload."""

        if size == -1:
            size = len(self._data) - self._offset
        start = self._offset
        end = min(len(self._data), self._offset + size)
        self._offset = end
        return self._data[start:end]
