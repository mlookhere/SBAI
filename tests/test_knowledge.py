import unittest

from knowledge_search import search


class KnowledgeTests(unittest.TestCase):
    def test_relevant_note_has_source(self):
        notes = search("foundation mail")
        self.assertEqual(notes[0]["id"], "mail-unlock")
        self.assertTrue(notes[0]["source_url"].startswith("https://"))

    def test_historical_excluded_by_default(self):
        self.assertNotIn("sect-rush", [x["id"] for x in search("outer battlefield")])
        self.assertIn("sect-rush", [x["id"] for x in
                                   search("outer battlefield", include_archive=True)])

    def test_purchase_reference_excluded(self):
        self.assertNotIn("store-vouchers", [x["id"] for x in search("voucher")])

    def test_empty_and_unknown(self):
        self.assertEqual(search(""), [])
        self.assertEqual(search("zzzznotamechanic"), [])

    def test_limit(self):
        self.assertLessEqual(len(search("foundation", limit=1)), 1)
        with self.assertRaises(ValueError):
            search("foundation", limit=0)

    def test_community_hypothesis_has_provenance(self):
        notes = search("defense shred true damage")
        note = next(x for x in notes if x["id"] == "library-damage-model")
        self.assertEqual(note["source_kind"], "community_strategy")
        self.assertEqual(note["scope"], "hypothesis")
        self.assertEqual(note["validation"], "unverified_live")
        self.assertIn("skyblade-library.neocities.org", note["source_url"])

    def test_community_builds_retrievable(self):
        notes = search("mortal boss deduction", limit=10)
        self.assertIn("library-fire-boss", [x["id"] for x in notes])
        self.assertIn("library-thunder-boss", [x["id"] for x in notes])
