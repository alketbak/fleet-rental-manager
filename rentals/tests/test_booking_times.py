import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from rentals.forms import DateTimeSelect, ReservationForm
from rentals.models import Reservation

from .factories import dt, make_car, make_reservation


def picked(html, name):
    """(date, time) shown in the pickup_at / return_at fields of a rendered form."""
    day = re.search(rf'name="{name}_date"[^>]*value="([^"]*)"', html)
    select = re.search(rf'<select name="{name}_time".*?</select>', html, re.S).group(0)
    time = re.search(r'<option value="([^"]*)" selected>', select)
    return (day.group(1) if day else None, time.group(1) if time else None)


def time_options(html, name):
    select = re.search(rf'<select name="{name}_time".*?</select>', html, re.S).group(0)
    return re.findall(r'<option value="([^"]*)"', select)


class DateTimeSelectTests(TestCase):
    def test_times_every_half_hour(self):
        html = ReservationForm().as_p()
        options = time_options(html, "pickup_at")
        self.assertEqual(options[:4], ["", "00:00", "00:30", "01:00"])
        self.assertEqual(options[-1], "23:30")
        self.assertEqual(len(options), 1 + 48)
        self.assertRegex(html, r'<input type="hidden" name="pickup_at_date"')  # set by the calendar
        self.assertIn('aria-label="Pickup time"', html)
        self.assertIn('aria-label="Return time"', html)

    def test_combine(self):
        self.assertEqual(DateTimeSelect.combine({"x_date": "2026-12-05", "x_time": "10:30"}, "x"), "2026-12-05T10:30")
        self.assertEqual(DateTimeSelect.combine({"x": "2026-12-05T10:30"}, "x"), "2026-12-05T10:30")
        self.assertEqual(DateTimeSelect.combine({"x_date": "", "x_time": ""}, "x"), "")
        self.assertEqual(DateTimeSelect.combine({"x_date": "2026-12-05", "x_time": ""}, "x"), "2026-12-05T")
        self.assertIsNone(DateTimeSelect.combine({}, "x"))

    def test_free_car_list_reloads_from_both_parts(self):
        html = ReservationForm().as_p()
        self.assertIn('hx-include="#id_pickup_at_date, #id_pickup_at_time, #id_return_at_date, #id_return_at_time, #id_car"', html)
        self.assertEqual(html.count('hx-get="/reservations/car-field/"'), 4)  # both date boxes and both time lists
        for part in ("pickup_at_date", "pickup_at_time", "return_at_date", "return_at_time"):
            self.assertIn(f'name="{part}"', html)
            self.assertRegex(html, rf'name="{part}"[^>]*id="id_{part}"')  # the ids hx-include points at exist


class BookingTimesTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("staff"))
        self.car = make_car(plate="XY111AA", name="Skoda Fabia")

    def data(self, **overrides):
        data = {
            "pickup_at_date": "2026-12-05",
            "pickup_at_time": "10:30",
            "return_at_date": "2026-12-08",
            "return_at_time": "09:00",
            "car": self.car.pk,
            "customer_name": "Arben Hoxha",
            "pickup_location": "Tirana Airport",
            "return_location": "Tirana Airport",
        }
        data.update(overrides)
        return data

    def test_form_has_one_calendar_with_the_times_below(self):
        html = self.client.get(reverse("reservation_create")).content.decode()
        self.assertEqual(html.count("data-range"), 1)
        calendar, times = html.index('class="range-calendar"'), html.index('class="range-times"')
        self.assertLess(calendar, times)
        self.assertLess(times, html.index('name="pickup_at_time"'))
        self.assertLess(html.index('name="pickup_at_time"'), html.index('name="return_at_time"'))

    def test_rented_booking_can_change_both_dates(self):
        from rentals.services import change_status

        r = make_reservation(self.car, dt(5, 10), dt(8, 10))
        change_status(r, Reservation.Status.RENTED)
        html = self.client.get(reverse("reservation_edit", args=[r.pk])).content.decode()
        self.assertNotIn("disabled", re.search(r'<div class="range-chips">.*?</div>', html, re.S).group(0))
        self.assertNotRegex(html, r'name="pickup_at_date"[^>]*disabled')
        self.assertEqual(picked(html, "pickup_at"), ("2026-12-05", "10:00"))
        self.assertEqual(picked(html, "return_at"), ("2026-12-08", "10:00"))

    def test_returned_booking_locks_the_calendar(self):
        from rentals.services import change_status

        r = make_reservation(self.car, dt(5, 10), dt(8, 10))
        change_status(r, Reservation.Status.RENTED)
        change_status(r, Reservation.Status.RETURNED)
        html = self.client.get(reverse("reservation_edit", args=[r.pk])).content.decode()
        self.assertRegex(html, r'data-part="pickup" disabled')
        self.assertRegex(html, r'data-part="return" disabled')

    def test_saves_date_and_time(self):
        response = self.client.post(reverse("reservation_create"), self.data())
        self.assertEqual(response.status_code, 204)
        r = Reservation.objects.get()
        self.assertEqual((r.pickup_at, r.return_at), (dt(5, 10, 30), dt(8, 9)))

    def test_half_filled_is_an_error_and_keeps_what_was_chosen(self):
        response = self.client.post(reverse("reservation_create"), self.data(return_at_time=""))
        self.assertContains(response, "Enter a valid date/time.")
        self.assertEqual(picked(response.content.decode(), "return_at"), ("2026-12-08", ""))
        self.assertFalse(Reservation.objects.exists())

    def test_old_odd_time_is_kept_when_editing(self):
        r = make_reservation(self.car, dt(4, 17, 49), dt(17, 17, 49), customer="Gec")
        html = self.client.get(reverse("reservation_edit", args=[r.pk])).content.decode()
        self.assertEqual(picked(html, "pickup_at"), ("2026-12-04", "17:49"))
        options = time_options(html, "pickup_at")
        self.assertLess(options.index("17:30"), options.index("17:49"))
        self.assertLess(options.index("17:49"), options.index("18:00"))

        form = ReservationForm(instance=r)
        data = self.data(
            pickup_at_date="2026-12-04", pickup_at_time="17:49", return_at_date="2026-12-17", return_at_time="17:49",
            customer_name="Gec", version=form["version"].value(),
        )
        self.assertEqual(self.client.post(reverse("reservation_edit", args=[r.pk]), data).status_code, 204)
        r.refresh_from_db()
        self.assertEqual((r.pickup_at, r.return_at), (dt(4, 17, 49), dt(17, 17, 49)))

    def test_car_list_reads_both_parts(self):
        make_reservation(self.car, dt(5, 10), dt(8, 10))
        params = {"pickup_at_date": "2026-12-06", "pickup_at_time": "10:00", "return_at_date": "2026-12-07"}
        html = self.client.get(reverse("reservation_car_field"), params).content.decode()
        self.assertIn("Pick the pickup and return first", html)  # no return time yet
        params["return_at_time"] = "10:00"
        html = self.client.get(reverse("reservation_car_field"), params).content.decode()
        self.assertIn("0 of 1 car free for these dates", html)
