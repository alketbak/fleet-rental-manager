import json
import re
from pathlib import Path

from django.contrib.auth import get_user_model
from django.contrib.staticfiles import finders
from django.templatetags.static import static
from django.test import SimpleTestCase, TestCase, override_settings
from django.urls import reverse

from rentals.storage import DevStaticFilesStorage

DEV_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "rentals.storage.DevStaticFilesStorage"},
}


class DevStaticFilesStorageTests(SimpleTestCase):
    def test_url_carries_the_file_version(self):
        self.assertRegex(DevStaticFilesStorage().url("rentals/timeline.js"), r"^/static/rentals/timeline\.js\?v=\d+$")

    def test_unknown_file_has_no_version(self):
        self.assertEqual(DevStaticFilesStorage().url("rentals/nope.js"), "/static/rentals/nope.js")

    @override_settings(STORAGES=DEV_STORAGES)
    def test_static_tag_uses_it(self):
        self.assertTrue(re.match(r"/static/rentals/app\.css\?v=\d+$", static("rentals/app.css")))


class PhoneTests(TestCase):
    """The pieces that make the app usable on a phone."""

    def test_menu_full_screen_and_home_screen(self):
        self.client.force_login(get_user_model().objects.create_user("staff"))
        html = self.client.get(reverse("timeline")).content.decode()
        self.assertIn('class="menu-toggle" aria-expanded="false" aria-controls="site-nav"', html)
        self.assertIn('<nav id="site-nav">', html)
        self.assertIn('id="fullscreen-btn"', html)
        self.assertIn('rel="manifest"', html)
        self.assertIn('rel="apple-touch-icon"', html)
        self.assertIn('name="apple-mobile-web-app-capable" content="yes"', html)

    def test_manifest_icons_exist(self):
        path = finders.find("rentals/manifest.json")
        manifest = json.loads(Path(path).read_text())
        self.assertEqual((manifest["start_url"], manifest["display"]), ("/", "standalone"))
        for icon in manifest["icons"]:
            image = Path(path).parent / icon["src"]
            width = int.from_bytes(image.read_bytes()[16:20], "big")  # PNG header
            self.assertEqual(f"{width}x{width}", icon["sizes"])
        self.assertIsNotNone(finders.find("rentals/icon-180.png"))
