import unittest

from names import clean_names


class CleanNamesTests(unittest.TestCase):
    def test_trim_and_deduplicate(self):
        self.assertEqual(clean_names([" Ada ", "", "ADA", "Lin"]), ["Ada", "Lin"])

    def test_unicode_casefold(self):
        self.assertEqual(clean_names(["Straße", "STRASSE"]), ["Straße"])
