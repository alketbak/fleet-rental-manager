"""The "Demo" label next to the app name, shown when DEMO_MODE is on."""

from django.conf import settings
from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import translation

BADGE = 'class="demo-badge"'


class DemoLabelTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("frontdesk")
        self.addCleanup(translation.activate, settings.LANGUAGE_CODE)

    @override_settings(DEMO_MODE=True)
    def test_shown_on_the_pages_and_the_login_page(self):
        self.assertContains(self.client.get(reverse("login")), BADGE)
        self.client.force_login(self.user)
        self.assertContains(self.client.get(reverse("timeline")), BADGE)

    @override_settings(DEMO_MODE=False)
    def test_hidden_when_off(self):
        self.assertNotContains(self.client.get(reverse("login")), BADGE)
        self.client.force_login(self.user)
        self.assertNotContains(self.client.get(reverse("timeline")), BADGE)
