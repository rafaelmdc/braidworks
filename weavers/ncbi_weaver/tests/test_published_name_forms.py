"""Names as researchers publish them, against the forms NCBI stores (#405).

The real-name benchmark (docs/internal/benchmarks/404-names.md) found that NCBI lists
many former names only with the authority attached, that a case-exact synonym of one
taxon could hide a common name of another, that an acronym was accepted outright, and
that a typo in the genus found nothing. Each test below is one of those, in a tiny dump
that copies NCBI's real rows.
"""

from __future__ import annotations

import io
import tarfile
import tempfile
import unittest
from pathlib import Path

from taxonomy_resolver.build import build_taxonomy_database
from taxonomy_resolver.normalize import strip_authority
from taxonomy_resolver.policy import ResolutionStatus, WarningCode
from taxonomy_resolver.schemas import ResolveRequest
from taxonomy_resolver.service import TaxonomyResolverService

# taxid, parent, rank
NODES = [
    (1, 1, "no rank"),
    (2, 1, "superkingdom"),
    (1783272, 2, "kingdom"),
    (1239, 1783272, "phylum"),
    (816, 2, "genus"),
    (820, 816, "species"),
    (909656, 2, "genus"),
    (821, 909656, "species"),
    (95818, 2, "phylum"),
    (574697, 2, "genus"),
    (10357, 2, "genus"),
    (12305, 2, "species"),
    (1485, 2, "genus"),
    (2719313, 2, "genus"),
    (208479, 2719313, "species"),
]
# taxid, name, class: copied from the NCBI dump of 2026-11-05.
NAMES = [
    (1, "root", "scientific name"),
    (2, "Bacteria", "scientific name"),
    (1783272, "Bacillati", "scientific name"),
    (1783272, "Firmicutes", "synonym"),
    (1239, "Bacillota", "scientific name"),
    (1239, "firmicutes", "blast name"),
    (1239, "Firmicutes Gibbons and Murray 1978 (Approved Lists 1980)", "synonym"),
    (816, "Bacteroides", "scientific name"),
    (820, "Bacteroides uniformis", "scientific name"),
    (909656, "Phocaeicola", "scientific name"),
    (821, "Phocaeicola vulgatus", "scientific name"),
    (821, "Bacteroides vulgatus Eggerth and Gagnon 1933 (Approved Lists 1980)", "synonym"),
    (95818, "Candidatus Saccharimonadota", "scientific name"),
    (95818, '"Candidatus Saccharibacteria" Albertsen et al. 2013', "synonym"),
    (574697, "Butyricimonas", "scientific name"),
    (10357, "Cytomegalovirus", "scientific name"),
    (12305, "Cucumber mosaic virus", "scientific name"),
    (12305, "CMV", "acronym"),
    (1485, "Clostridium", "scientific name"),
    (2719313, "Enterocloster", "scientific name"),
    (208479, "Enterocloster bolteae", "scientific name"),
    (208479, "Clostridium bolteae", "synonym"),
]


def _dmp(rows: list[tuple]) -> bytes:
    return "".join("\t|\t".join(str(v) for v in row) + "\t|\n" for row in rows).encode()


class PublishedNameFormTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory()
        root = Path(cls._tmp.name)
        nodes = [(t, p, r, "", 0, 0, 11, 0, 11, 0, 0, 0, "") for t, p, r in NODES]
        names = [(t, n, "", c) for t, n, c in NAMES]
        dump = root / "taxdump.tar.gz"
        with tarfile.open(dump, "w:gz") as archive:
            for member, rows in (("nodes.dmp", nodes), ("names.dmp", names)):
                data = _dmp(rows)
                info = tarfile.TarInfo(member)
                info.size = len(data)
                archive.addfile(info, io.BytesIO(data))
        db = root / "taxonomy.sqlite"
        build_taxonomy_database(dump, db)
        cls.service = TaxonomyResolverService(db)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.service.close()
        cls._tmp.cleanup()

    def resolve(self, name: str):
        return self.service.resolve_name(ResolveRequest(original_name=name))

    def test_former_name_stored_only_with_its_authority_resolves(self) -> None:
        result = self.resolve("Bacteroides vulgatus")
        self.assertEqual(result.status, ResolutionStatus.RESOLVED_EXACT_SYNONYM)
        self.assertEqual(result.matched_taxid, 821)
        self.assertIn(WarningCode.SYNONYM_MATCHED, result.warnings)

    def test_quoted_candidatus_name_with_authority_resolves(self) -> None:
        result = self.resolve("Candidatus Saccharibacteria")
        self.assertEqual(result.matched_taxid, 95818)

    def test_synonym_of_one_taxon_and_name_of_another_goes_to_review(self) -> None:
        result = self.resolve("Firmicutes")
        self.assertEqual(result.status, ResolutionStatus.MANUAL_REVIEW_REQUIRED)
        self.assertIsNone(result.matched_taxid)
        self.assertEqual({c.taxid for c in result.candidates}, {1239, 1783272})

    def test_acronym_alone_is_offered_not_accepted(self) -> None:
        result = self.resolve("CMV")
        self.assertEqual(result.status, ResolutionStatus.MANUAL_REVIEW_REQUIRED)
        self.assertIn(WarningCode.ACRONYM_MATCHED, result.warnings)
        self.assertEqual([c.taxid for c in result.candidates], [12305])

    def test_typo_in_the_genus_suggests_the_species(self) -> None:
        result = self.resolve("Bacteriodes uniformis")
        self.assertTrue(result.review_required)
        self.assertIn(820, [c.taxid for c in result.candidates])

    def test_typo_in_a_one_word_name_suggests_the_genus(self) -> None:
        result = self.resolve("Butiricimonas")
        self.assertTrue(result.review_required)
        self.assertIn(574697, [c.taxid for c in result.candidates])

    def test_typo_of_a_former_name_suggests_the_species(self) -> None:
        result = self.resolve("Clostridium boltae")
        self.assertTrue(result.review_required)
        self.assertIn(208479, [c.taxid for c in result.candidates])


class StripAuthorityTests(unittest.TestCase):
    def test_strips_real_ncbi_authorities(self) -> None:
        cases = {
            "Bacteroides vulgatus Eggerth and Gagnon 1933 (Approved Lists 1980)": (
                "Bacteroides vulgatus"
            ),
            "Eubacterium rectale (Hauduroy et al. 1937) Prevot 1938 (Approved Lists 1980)": (
                "Eubacterium rectale"
            ),
            '"Candidatus Saccharibacteria" Albertsen et al. 2013': "Candidatus Saccharibacteria",
            "Ruminococcus bicirculans (ex Wegman et al. 2014)": "Ruminococcus bicirculans",
            "Lactobacillus delbrueckii subsp. bulgaricus (Orla-Jensen 1919) Weiss et al. 1984": (
                "Lactobacillus delbrueckii subsp. bulgaricus"
            ),
            "Bacillus foo de Vos 1950": "Bacillus foo",
        }
        for stored, bare in cases.items():
            with self.subTest(stored=stored):
                self.assertEqual(strip_authority(stored), bare)

    def test_leaves_names_without_an_authority_alone(self) -> None:
        for stored in (
            "Escherichia coli",
            "Escherichia coli O157:H7 str. 2001",
            "Lactobacillus sp. 2001",
            "uncultured bacterium",
        ):
            with self.subTest(stored=stored):
                self.assertIsNone(strip_authority(stored))


if __name__ == "__main__":
    unittest.main()
