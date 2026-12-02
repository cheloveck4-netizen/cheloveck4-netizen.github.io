"""Regression checks for the canonical HOME-ACCENTS-V7 homepage."""
from html.parser import HTMLParser
from pathlib import Path
import re
import unittest


class Layout(HTMLParser):
    def __init__(self):
        super().__init__()
        self.tags = []

    def handle_starttag(self, name, attributes):
        self.tags.append((name, dict(attributes)))


class HomeV7Test(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.homepage = Path(__file__).resolve().parents[2].joinpath("index.html").read_text(encoding="utf-8")
        cls.layout = Layout()
        cls.layout.feed(cls.homepage)

    def test_library_and_motion(self):
        slides = [attrs["data-guide"] for _, attrs in self.layout.tags
                  if "hc-slide" in attrs.get("class", "").split()]
        self.assertEqual(slides, [f"GUIDE-{index:03d}" for index in range(6, 21)])
        carousel = re.search(r'<script id="home-accents-v3-carousel">(.*?)</script>',
                             self.homepage, re.S).group(1)
        self.assertRegex(carousel, r"\b2000\b")
        self.assertIn("animation:home-portrait-pullback-v2 10s", self.homepage)

    def test_release_links_and_consultation_credit(self):
        self.assertIn("HOME-ACCENTS-V7-2026-12-02", self.homepage)
        links = [attrs.get("href", "") for name, attrs in self.layout.tags if name == "a"]
        for path in ("/library/", "/articles/"):
            self.assertTrue(any(link.startswith(path) for link in links), path)
        prices = re.findall(r'<div class="price-amount">([0-9 ]+) ₽', self.homepage)
        self.assertEqual(prices, ["1 500", "3 000", "5 000", "2 500", "15 000"])
        self.assertIn("Доплата при переходе</span><strong>12 000 ₽", self.homepage)


if __name__ == "__main__":
    unittest.main()
