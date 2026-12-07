import io
from datetime import date, datetime
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from openpyxl import load_workbook

from rentals import reports
from rentals.models import Reservation
from rentals.reports import Period
from rentals.services import change_status

from .factories import dt, make_car, make_reservation

Status = Reservation.Status


def row_for(table, first_cell):
    return dict(zip([c.label for c in table.columns], next(r for r in table.rows if r[0] == first_cell)))


class PeriodTests(TestCase):
    def test_months_and_years(self):
        self.assertEqual(Period.month(2026, 12), Period(date(2026, 12, 1), date(2027, 1, 1)))
        self.assertEqual(Period.month(2026, 2).days, 28)
        self.assertEqual(Period.year(2026).days, 365)
        self.assertEqual(Period.month(2026, 12).label, "December 2026")
        self.assertEqual(Period.year(2026).label, "2026")
        self.assertEqual(Period.month(2026, 1).slug, "2026-01")


class StatisticsTests(TestCase):
    def setUp(self):
        self.fabia = make_car(plate="XY111AA", name="Skoda Fabia", display_order=1)
        self.scala = make_car(plate="XY222BB", name="Skoda Scala", display_order=2)
        # 30 Nov 10:00 → 3 Dec 10:00: 14 hours in November, 2 days 10 hours in December.
        self.across = make_reservation(self.fabia, dt(30, 10, month=11), dt(3, 10), customer="Arben", price=Decimal("105"))
        self.december = make_reservation(self.scala, dt(5, 10), dt(9, 10), customer="Elira", price=Decimal("160"))
        self.unpriced = make_reservation(self.fabia, dt(10, 10), dt(12, 10), customer="Marco")
        self.cancelled = make_reservation(self.scala, dt(20, 10), dt(22, 10), customer="Anna", price=Decimal("80"))
        change_status(self.cancelled, Status.CANCELLED)

    def test_month_rows(self):
        table = reports.by_month(2026)
        self.assertEqual(len(table.rows), 12)

        nov = row_for(table, date(2026, 11, 1))
        self.assertEqual(nov["Bookings"], 1)  # belongs to its pickup month
        self.assertAlmostEqual(nov["Rental days"], 14 / 24)
        self.assertEqual(nov["Revenue (EUR)"], Decimal("105"))

        dec = row_for(table, date(2026, 12, 1))
        self.assertEqual(dec["Bookings"], 2)
        self.assertEqual(dec["Cancelled"], 1)
        self.assertAlmostEqual(dec["Rental days"], (2 + 10 / 24) + 4 + 2)
        self.assertAlmostEqual(dec["Utilisation"], dec["Rental days"] / (2 * 31))
        self.assertEqual(dec["Revenue (EUR)"], Decimal("160"))  # cancelled and unpriced add nothing
        self.assertAlmostEqual(dec["Avg length (days)"], 3)  # (4 + 2) / 2
        self.assertEqual(dec["Avg per day (EUR)"], Decimal("40"))  # 160 / 4 priced days

        jan = row_for(table, date(2026, 1, 1))
        self.assertEqual((jan["Bookings"], jan["Rental days"], jan["Avg length (days)"]), (0, 0, None))

    def test_month_totals_add_up(self):
        totals = dict(zip([c.label for c in reports.by_month(2026).columns], reports.by_month(2026).totals))
        self.assertEqual(totals["Bookings"], 3)
        self.assertEqual(totals["Cancelled"], 1)
        self.assertAlmostEqual(totals["Rental days"], 3 + 4 + 2)
        self.assertEqual(totals["Revenue (EUR)"], Decimal("265"))
        self.assertAlmostEqual(totals["Utilisation"], 9 / (2 * 365))

    def test_rental_days_ignore_the_dst_change(self):
        # Clocks go forward on 29 Mar 2026: 10:00 to 10:00 two days later is still 2 rental days.
        make_reservation(self.scala, dt(28, 10, month=3), dt(30, 10, month=3))
        mar = row_for(reports.by_month(2026), date(2026, 3, 1))
        self.assertEqual(mar["Rental days"], 2)

    def test_by_car(self):
        table = reports.by_car(Period.month(2026, 12))
        self.assertEqual([row[1] for row in table.rows], ["XY111AA", "XY222BB"])
        fabia = row_for(table, "Skoda Fabia")
        self.assertEqual(fabia["Bookings"], 1)  # the 30 Nov booking counts for November
        self.assertAlmostEqual(fabia["Rental days"], (2 + 10 / 24) + 2)
        self.assertAlmostEqual(fabia["Utilisation"], fabia["Rental days"] / 31)
        self.assertEqual(table.totals[:3], ["Total", "2 cars", 2])

    def test_inactive_cars_only_appear_when_they_were_rented(self):
        old = make_car(plate="ZZ001ZZ", name="Old Polo", is_active=False)
        make_car(plate="ZZ002ZZ", name="Sold Golf", is_active=False)
        make_reservation(old, dt(14, 10), dt(15, 10))
        plates = [row[1] for row in reports.by_car(Period.month(2026, 12)).rows]
        self.assertIn("ZZ001ZZ", plates)
        self.assertNotIn("ZZ002ZZ", plates)

    def test_bookings_list(self):
        table = reports.bookings(Period.month(2026, 12))
        self.assertEqual([row[5] for row in table.rows], ["Elira", "Marco", "Anna"])  # by pickup, cancelled included
        self.assertEqual(table.rows[0][0], datetime(2026, 12, 5, 10, 0))  # Tirana time
        self.assertEqual(table.rows[2][10], "Cancelled")


class ReportViewTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("staff"))
        car = make_car(plate="XY111AA", name="Skoda Fabia")
        make_reservation(car, dt(5, 10), dt(8, 10), customer="Gjergj Kolë", phone="+355 69 111 2233", price=Decimal("90"))
        make_reservation(car, dt(10, 10), dt(11, 10), customer="=HYPERLINK(\"x\")", notes="-cmd")

    def download(self, **params):
        return self.client.get(reverse("reports_download"), {"year": 2026, **params})

    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self.client.get(reverse("reports")).status_code, 302)
        self.assertEqual(self.download(format="xlsx").status_code, 302)

    def test_page(self):
        response = self.client.get(reverse("reports"), {"year": 2026, "month": 12})
        self.assertContains(response, "By month, 2026")
        self.assertContains(response, "By car, December 2026")
        self.assertContains(response, "2 bookings picked up in December 2026")
        self.assertContains(response, "?year=2026&amp;month=12&amp;format=xlsx")

    def test_bad_choices_fall_back_to_this_year(self):
        response = self.client.get(reverse("reports"), {"year": "1900", "month": "13"})
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context["month"])

    def test_excel(self):
        response = self.download(month=12, format="xlsx")
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="rental-report-2026-12.xlsx"')
        book = load_workbook(io.BytesIO(response.content))
        self.assertEqual(book.sheetnames, ["By month 2026", "By car December 2026", "Bookings December 2026"])
        months = book["By month 2026"]
        self.assertEqual(months["A1"].value, "Month")
        self.assertEqual(months["A13"].value, datetime(2026, 12, 1))
        self.assertEqual(months["B13"].value, 2)
        self.assertEqual(months["A14"].value, "Total")
        rows = book["Bookings December 2026"]
        self.assertEqual(rows["F2"].value, "Gjergj Kolë")
        self.assertEqual(rows["F3"].value, '=HYPERLINK("x")')  # kept as text, not a formula
        self.assertEqual(rows["F3"].data_type, "s")

    def test_csv(self):
        response = self.download(month=12, format="csv", table="bookings")
        self.assertEqual(response["Content-Disposition"], 'attachment; filename="bookings-2026-12.csv"')
        text = response.content.decode("utf-8")
        self.assertTrue(text.startswith("﻿Pickup,Return,Days,"))
        self.assertIn("2026-12-05 10:00,2026-12-08 10:00,3.00,Skoda Fabia,XY111AA,Gjergj Kolë,+355 69 111 2233", text)
        self.assertIn("'=HYPERLINK", text)
        self.assertIn("'-cmd", text)

        months = self.download(format="csv", table="by-month").content.decode("utf-8")
        self.assertIn("2026-12,2,4.00,", months)
        self.assertIn("Utilisation %", months)

    def test_unknown_format(self):
        self.assertEqual(self.download(format="pdf").status_code, 404)
        self.assertEqual(self.download(format="csv", table="secrets").status_code, 404)
