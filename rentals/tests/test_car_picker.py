import re

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from rentals.forms import ReservationForm
from rentals.models import Reservation
from rentals.services import change_status

from .factories import dt, make_car, make_reservation

Status = Reservation.Status


def offered(html):
    """Car option labels in a rendered <select name="car">, without the placeholder."""
    select = re.search(r'<select name="car".*?</select>', html, re.S).group(0)
    return [label for value, label in re.findall(r'<option value="(\d*)"[^>]*>([^<]*)</option>', select) if value]


class CarPickerTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("staff"))
        self.polo = make_car(plate="AA101AA", name="VW Polo")
        self.golf = make_car(plate="AA201AA", name="VW Golf")
        self.duster = make_car(plate="AA301AA", name="Dacia Duster")
        make_car(plate="ZZ999ZZ", name="Old Fiat", is_active=False)
        self.booking = make_reservation(self.polo, dt(5, 10), dt(8, 10), customer="Arben Hoxha")

    def car_field(self, **params):
        return self.client.get(reverse("reservation_car_field"), params).content.decode()

    def test_dates_come_before_the_car(self):
        names = list(ReservationForm().fields)
        self.assertLess(names.index("return_at"), names.index("car"))
        self.assertLess(names.index("car"), names.index("customer_name"))

    def test_without_dates_the_car_list_waits(self):
        html = self.client.get(reverse("reservation_create")).content.decode()
        self.assertIn("Pick the pickup and return first", html)
        self.assertEqual(offered(html), [])

    def test_only_free_active_cars_are_offered(self):
        html = self.car_field(pickup_at="2026-12-06T10:00", return_at="2026-12-07T10:00")
        self.assertEqual(offered(html), ["Dacia Duster (AA301AA)", "VW Golf (AA201AA)"])  # display order, then name
        self.assertNotIn("<optgroup", html)
        self.assertIn("2 of 3 cars free for these dates", html)

    def test_back_to_back_car_is_offered(self):
        html = self.car_field(pickup_at="2026-12-08T10:00", return_at="2026-12-09T10:00")
        self.assertIn("VW Polo (AA101AA)", offered(html))

    def test_cancelled_bookings_do_not_hide_a_car(self):
        change_status(self.booking, Status.CANCELLED)
        html = self.car_field(pickup_at="2026-12-06T10:00", return_at="2026-12-07T10:00")
        self.assertIn("VW Polo (AA101AA)", offered(html))

    def test_busy_preselected_car_explains_why(self):
        html = self.car_field(pickup_at="2026-12-06T10:00", return_at="2026-12-07T10:00", car=self.polo.pk)
        self.assertIn("VW Polo (AA101AA) is booked then by Arben Hoxha, 5 Dec 10:00 – 8 Dec 10:00", html)
        self.assertNotIn("selected", re.search(r'<select name="car".*?</select>', html, re.S).group(0))

    def test_free_preselected_car_stays_selected(self):
        html = self.car_field(pickup_at="2026-12-06T10:00", return_at="2026-12-07T10:00", car=self.golf.pk)
        self.assertRegex(html, rf'<option value="{self.golf.pk}" selected>')

    def test_return_before_pickup(self):
        html = self.car_field(pickup_at="2026-12-07T10:00", return_at="2026-12-06T10:00")
        self.assertIn("The return must be after the pickup", html)
        self.assertEqual(offered(html), [])

    def test_editing_a_booking_does_not_hide_its_own_car(self):
        html = self.client.get(reverse("reservation_edit", args=[self.booking.pk])).content.decode()
        self.assertIn("VW Polo (AA101AA)", offered(html))
        self.assertRegex(html, rf'<option value="{self.polo.pk}" selected>')
        html = self.car_field(
            pickup_at="2026-12-06T10:00", return_at="2026-12-09T10:00", reservation=self.booking.pk, car=self.polo.pk
        )
        self.assertIn("VW Polo (AA101AA)", offered(html))

    def test_overdue_car_is_marked_not_back_yet(self):
        late = make_reservation(self.golf, dt(1, 10), dt(2, 10), customer="Late Larry")
        change_status(late, Status.RENTED)
        html = self.car_field(pickup_at="2030-01-06T10:00", return_at="2030-01-07T10:00")
        self.assertIn("VW Golf (AA201AA) – not back yet", offered(html))

    def test_date_inputs_reload_the_car_list(self):
        html = self.client.get(reverse("reservation_create")).content.decode()
        self.assertIn(f'hx-get="{reverse("reservation_car_field")}"', html)
        html = self.client.get(reverse("reservation_edit", args=[self.booking.pk])).content.decode()
        self.assertIn(f'hx-get="{reverse("reservation_car_field")}?reservation={self.booking.pk}"', html)

    def test_rented_booking_offers_the_free_cars(self):
        change_status(self.booking, Status.RENTED)
        make_reservation(self.golf, dt(7, 10), dt(9, 10), customer="Elira")
        html = self.client.get(reverse("reservation_edit", args=[self.booking.pk])).content.decode()
        self.assertNotRegex(html, r'<select name="car"[^>]*disabled')
        self.assertEqual(offered(html), ["Dacia Duster (AA301AA)", "VW Polo (AA101AA)"])

    def test_returned_booking_shows_its_car_locked(self):
        change_status(self.booking, Status.RENTED)
        change_status(self.booking, Status.RETURNED)
        html = self.client.get(reverse("reservation_edit", args=[self.booking.pk])).content.decode()
        self.assertRegex(html, r'<select name="car"[^>]*disabled')
        self.assertNotIn(reverse("reservation_car_field"), html)  # the car can't change, so no reloading

    def test_saving_a_busy_car_still_gives_the_readable_error(self):
        response = self.client.post(
            reverse("reservation_create"),
            {
                "pickup_at": "2026-12-06T10:00",
                "return_at": "2026-12-07T10:00",
                "car": self.polo.pk,
                "customer_name": "Someone",
                "pickup_location": "Tirana Airport",
                "return_location": "Tirana Airport",
            },
        )
        self.assertContains(response, "already booked by Arben Hoxha")
