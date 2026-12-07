"""English / Albanian: the EN / SQ switch, and the pages, messages and scripts in Albanian."""

import re
from datetime import timedelta
from pathlib import Path

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import SimpleTestCase, TestCase
from django.urls import reverse
from django.utils import translation

from rentals import reports
from rentals.models import Reservation
from rentals.templatetags.rentals_tags import duration

from .factories import dt, make_car, make_reservation


class LanguageSwitchTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("staff")
        # Each request switches the language for the rest of the test run's thread: back to English afterwards.
        self.addCleanup(translation.activate, settings.LANGUAGE_CODE)

    def use_albanian(self):
        self.client.cookies[settings.LANGUAGE_COOKIE_NAME] = "sq"

    def test_english_by_default(self):
        self.client.force_login(self.user)
        html = self.client.get(reverse("timeline")).content.decode()
        self.assertIn('<html lang="en-gb">', html)
        self.assertIn("New reservation", html)
        self.assertRegex(html, r'value="en-gb"[^>]*aria-pressed="true"')

    def test_switch_works_before_logging_in_and_comes_back_to_the_page(self):
        login = reverse("login")
        self.assertIn('name="language" value="sq"', self.client.get(login).content.decode())
        response = self.client.post(reverse("set_language"), {"language": "sq", "next": login})
        self.assertRedirects(response, login, fetch_redirect_response=False)
        self.assertEqual(response.cookies[settings.LANGUAGE_COOKIE_NAME].value, "sq")
        html = self.client.get(login).content.decode()
        self.assertIn('<html lang="sq">', html)
        self.assertIn("Fjalëkalimi", html)
        self.assertIn(">Hyr</button>", html)

    def test_pages_in_albanian(self):
        self.use_albanian()
        self.client.force_login(self.user)
        car = make_car()
        make_reservation(car, dt(4, 10), dt(6, 10), customer="Arben", status=Reservation.Status.RENTED)

        html = self.client.get(reverse("timeline")).content.decode()
        self.assertIn('<html lang="sq">', html)
        self.assertRegex(html, r'value="sq"[^>]*aria-pressed="true"')
        for text in ("Kalendari i Rezervimeve", "Plani ditor", "Rezervim i ri", "Ekran i plotë", "Dil", "Me vonesë"):
            self.assertIn(text, html)
        self.assertNotIn("New reservation", html)

        daily = self.client.get(reverse("daily_day", args=["2026-12-04"])).content.decode()
        self.assertIn("E premte 4 Dhjetor", daily)  # Django's own Albanian day and month names
        self.assertIn("Marrjet", daily)
        self.assertIn("Me qira", daily)  # the status

        listing = self.client.get(reverse("reservations")).content.decode()
        self.assertIn("2 ditë", listing)  # the length: 2 d → 2 ditë
        self.assertIn("Të shtuarat së fundi në fillim", listing)

        data = self.client.get(reverse("timeline_data"), {"start": "2026-12-01T00:00", "end": "2026-12-31T00:00"})
        self.assertEqual(data.json()["items"][0]["statusLabel"], "Me qira")

    def test_form_and_messages_in_albanian(self):
        self.use_albanian()
        self.client.force_login(self.user)
        car = make_car()
        make_reservation(car, dt(4, 10), dt(6, 10), customer="Arben")

        html = self.client.get(reverse("reservation_create")).content.decode()
        self.assertIn("Ora e marrjes", html)
        self.assertIn("Zgjidh fillimisht marrjen dhe kthimin", html)
        response = self.client.post(
            reverse("reservation_create"),
            {"pickup_at": "2026-12-05T10:00", "return_at": "2026-12-07T10:00", "car": car.pk, "customer_name": "Besa",
             "pickup_location": "Tirana Airport", "return_location": "Tirana Airport"},
        )
        self.assertIn("është e rezervuar tashmë nga Arben", response.content.decode())

    def test_script_texts(self):
        url = reverse("javascript-catalog")
        self.assertEqual(self.client.get(url).status_code, 200)  # no login needed: also used on the login page
        self.use_albanian()
        self.assertIn("Po, ruaje", self.client.get(url).content.decode())


class AlbanianFormatTests(SimpleTestCase):
    def test_durations(self):
        with translation.override("sq"):
            self.assertEqual(duration(timedelta(days=2, hours=3)), "2 ditë 3 orë")
            self.assertEqual(duration(timedelta(minutes=25)), "25 min")
        self.assertEqual(duration(timedelta(days=2, hours=3)), "2 d 3 h")

    def test_report_labels_and_numbers(self):
        with translation.override("sq"):
            self.assertEqual(reports.Period.month(2026, 12).label, "Dhjetor 2026")
            self.assertEqual(reports.display(0.6, "days"), "0,6")
            self.assertEqual(reports.display(None, "money"), "–")
        self.assertEqual(reports.Period.month(2026, 12).label, "December 2026")
        self.assertEqual(reports.display(1234.5, "money"), "1,234.50")

    def test_statuses_and_validation(self):
        with translation.override("sq"):
            self.assertEqual(str(Reservation.Status.CANCELLED.label), "Anuluar")
            reservation = Reservation(pickup_at=dt(5, 10), return_at=dt(5, 9))
            with self.assertRaises(ValidationError) as caught:
                reservation.clean()
            self.assertEqual(caught.exception.messages, ["Kthimi duhet të jetë pas marrjes."])


class TranslationFilesTests(SimpleTestCase):
    """Every text has its Albanian translation (run makemessages, translate, compilemessages after changes)."""

    def test_nothing_left_untranslated(self):
        folder = Path(settings.BASE_DIR) / "locale" / "sq" / "LC_MESSAGES"
        for name in ("django.po", "djangojs.po"):
            text = (folder / name).read_text(encoding="utf-8")
            self.assertNotIn("#, fuzzy", text, name)
            for entry in text.split("\n\n")[1:]:  # the first block is the header
                translations = re.findall(r'^msgstr(?:\[\d\])? ((?:".*"\n?)+)', entry + "\n", re.M)
                self.assertTrue(translations, entry)
                for value in translations:
                    self.assertNotEqual("".join(re.findall(r'"(.*)"', value)), "", f"{name}: not translated:\n{entry}")


class TimelineScriptLanguageTests(SimpleTestCase):
    def test_calendar_keeps_its_english_words(self):
        # vis-timeline's `locales` option replaces its built-in list: without "en" the English calendar
        # stays empty (it crashes looking up the "current time" words).
        js = (Path(settings.BASE_DIR) / "rentals" / "static" / "rentals" / "timeline.js").read_text(encoding="utf-8")
        self.assertRegex(js, r"VIS_LOCALES = \{\s*en: \{ current:")
        self.assertRegex(js, r"\n\s*sq: \{ current:")
