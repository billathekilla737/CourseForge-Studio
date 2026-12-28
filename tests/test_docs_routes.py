"""Which files a document verb acts on."""
import unittest

from courseforge.docs.routes import _ids
from courseforge.routing import HTTPError


class WhichFiles(unittest.TestCase):
    def test_nothing_named_means_all(self):
        self.assertIsNone(_ids({}))

    def test_ticked_rows(self):
        self.assertEqual([str(i) for i in _ids({"keys": ["2"]})], ["2"])

    def test_an_empty_list_is_refused(self):
        with self.assertRaises(HTTPError):
            _ids({"keys": []})


if __name__ == "__main__":
    unittest.main()
