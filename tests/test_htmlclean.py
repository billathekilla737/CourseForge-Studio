"""An assignment description is somebody else's web page, shown inside ours."""
import unittest

from courseforge.htmlclean import clean, looks_empty

BASE = "https://canvas.example.edu"


class NothingRuns(unittest.TestCase):
    def test_code_goes_and_the_words_around_it_stay(self):
        for bad in ("<script>alert(1)</script>", "<SCRIPT src='//evil.example/x.js'></SCRIPT>",
                    "<style>body{display:none}</style>", "<svg onload=alert(1)><g>x</g></svg>",
                    "<object data='x'><p>alert</p></object>", "<form action='/x'>alert</form>",
                    '<link rel="stylesheet" href="https://evil.example/x.css">',
                    '<meta http-equiv="refresh" content="0;url=https://evil.example">'):
            with self.subTest(bad=bad):
                out = clean(f"<p>Before</p>{bad}<p>After</p>", BASE)
                self.assertEqual(out, "<p>Before</p><p>After</p>")

    def test_no_handler_and_no_script_address_survives(self):
        for bad in ('<img src="x.png" onerror="alert(1)">', '<p onclick="alert(1)">x</p>',
                    '<a href="javascript:alert(1)">x</a>', '<a href=" JaVaScRiPt:alert(1)">x</a>',
                    '<a href="java&#10;script:alert(1)">x</a>',
                    '<img src="data:text/html,alert(1)">',
                    '<iframe src="javascript:alert(1)"></iframe>'):
            with self.subTest(bad=bad):
                self.assertNotIn("alert", clean(bad, BASE))

    def test_text_that_looks_like_a_tag_stays_text(self):
        self.assertEqual(clean("<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>"),
                         "<p>&lt;script&gt;alert(1)&lt;/script&gt;</p>")
        self.assertNotIn('<img src="x" onerror', clean('<img alt="&quot;><img src=x onerror=1>">'))

    def test_a_style_cannot_cover_the_studio_or_fetch_anything(self):
        out = clean('<div style="color:red; position:fixed; z-index:9; inset:0">x</div>')
        self.assertIn("color:red", out)
        for word in ("position", "z-index", "inset"):
            self.assertNotIn(word, out)
        self.assertNotIn("style", clean('<p style="background:url(https://evil.example/a)">x</p>'))
        self.assertNotIn("fixed", clean('<p style="pos\\ition:fixed">x</p>'))
        self.assertNotIn("fixed", clean('<p style="pos/**/ition:fixed">x</p>'))


class TheDescriptionStillReads(unittest.TestCase):
    def test_canvas_links_and_pictures_point_at_canvas(self):
        out = clean('<a href="/courses/1/files/2">f</a><img src="/files/3/preview" alt="Chart">',
                    BASE)
        self.assertIn(f'href="{BASE}/courses/1/files/2"', out)
        self.assertIn(f'src="{BASE}/files/3/preview"', out)
        self.assertIn('alt="Chart"', out)

    def test_an_embedded_video_becomes_a_link(self):
        out = clean('<iframe src="https://video.example/v/1"></iframe>', BASE)
        self.assertNotIn("<iframe", out)
        self.assertIn('href="https://video.example/v/1"', out)

    def test_open_and_stray_tags_cannot_unbalance_the_page(self):
        self.assertEqual(clean("</div></div><div><b>x"), "<div><b>x</b></div>")

    def test_a_class_is_dropped(self):
        self.assertEqual(clean('<p class="btn">x</p>'), "<p>x</p>")

    def test_blank_is_blank(self):
        self.assertTrue(looks_empty("<p>&nbsp;</p>"))
        self.assertFalse(looks_empty("<p>x</p>"))
        self.assertEqual(clean("  "), "")


if __name__ == "__main__":
    unittest.main()
