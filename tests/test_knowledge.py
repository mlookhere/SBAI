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
