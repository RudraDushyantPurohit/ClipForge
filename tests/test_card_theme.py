import unittest

from video.cards import _accent_color, BRAND_GOLD


class CardThemeTests(unittest.TestCase):
    def test_missing_or_invalid_palette_uses_channel_default(self):
        self.assertEqual(_accent_color({}), BRAND_GOLD)
        self.assertEqual(_accent_color({"palette": {"accent": "red"}}), BRAND_GOLD)

    def test_dark_brand_color_is_brightened_for_legibility(self):
        red = _accent_color({"palette": {"accent": "#800000"}})
        self.assertGreater(red[0], red[1])
        self.assertGreater(red[1], 0)

    def test_light_brand_color_is_preserved(self):
        self.assertEqual(_accent_color({"palette": {"accent": "#00BFFF"}}), (0, 191, 255))
