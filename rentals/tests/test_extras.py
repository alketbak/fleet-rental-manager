from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from rentals.models import Reservation
from rentals.services import availability, change_status, search_reservations

from .factories import dt, make_car, make_reservation
from .test_booking_times import picked

Status = Reservation.Status


class SearchTests(TestCase):
    def setUp(self):
        self.polo = make_car(plate="AA101AA", name="VW Polo")
        self.duster = make_car(plate="AB301CD", name="Dacia Duster")
        self.arben = make_reservation(self.polo, dt(1, 10), dt(3, 10), customer="Arben Hoxha", phone="+355 69 111 2233")
        self.kole = make_reservation(self.duster, dt(5, 10), dt(8, 10), customer="Gjergj Kolë", phone="068 222 3344")
        self.marco = make_reservation(self.polo, dt(10, 10), dt(12, 10), customer="Marco Rossi", phone="+39 333 123 4567")

    def found(self, query):
        return [r.pk for r in search_reservations(query)]

    def test_name_partial_and_case_insensitive(self):
        self.assertEqual(self.found("arb"), [self.arben.pk])
        self.assertEqual(self.found("ROSSI"), [self.marco.pk])

    def test_name_words_in_any_order(self):
        self.assertEqual(self.found("hoxha arben"), [self.arben.pk])
        self.assertEqual(self.found("arben rossi"), [])

    def test_name_ignores_accents(self):
        self.assertEqual(self.found("kole"), [self.kole.pk])
        self.assertEqual(self.found("Kolë"), [self.kole.pk])

    def test_phone_ignores_formatting_country_code_and_leading_zero(self):
        self.assertEqual(self.found("069 111 2233"), [self.arben.pk])  # local format of +355 69...
        self.assertEqual(self.found("+355691112233"), [self.arben.pk])
        self.assertEqual(self.found("00355 69 111 2233"), [self.arben.pk])
        self.assertEqual(self.found("1112"), [self.arben.pk])  # any part of the number
        self.assertEqual(self.found("68-222"), [self.kole.pk])

    def test_plate_ignores_spaces_and_case(self):
        self.assertEqual(self.found("aa 101 aa"), [self.marco.pk, self.arben.pk])  # newest pickup first
        self.assertEqual(self.found("ab301"), [self.kole.pk])

    def test_cancelled_reservations_are_found_too(self):
        change_status(self.marco, Status.CANCELLED)
        self.assertEqual(self.found("rossi"), [self.marco.pk])

    def test_empty_query_finds_nothing(self):
        self.assertEqual(self.found("   "), [])

    def test_short_digit_strings_do_not_match_every_phone(self):
        self.assertEqual(self.found("3"), [])


class AvailabilityTests(TestCase):
    def setUp(self):
        self.polo = make_car(plate="AA101AA", name="VW Polo", display_order=1)
        self.golf = make_car(plate="AA201AA", name="VW Golf", display_order=2)
        self.duster = make_car(plate="AA301AA", name="Dacia Duster", display_order=3)
        self.inactive = make_car(plate="ZZ999ZZ", name="Old Fiat", is_active=False)
        self.booking = make_reservation(self.polo, dt(5, 10), dt(8, 10), customer="Arben Hoxha")

    def free(self, start, end, **kwargs):
        return [car.plate for car in availability(start, end, **kwargs).free]

    def test_free_and_busy(self):
        result = availability(dt(6, 10), dt(7, 10))
        self.assertEqual([c.plate for c in result.free], ["AA201AA", "AA301AA"])
        self.assertEqual([(car.plate, [r.pk for r in rs]) for car, rs in result.busy], [("AA101AA", [self.booking.pk])])

    def test_back_to_back_counts_as_free(self):
        self.assertIn("AA101AA", self.free(dt(8, 10), dt(9, 10)))
        self.assertIn("AA101AA", self.free(dt(4, 10), dt(5, 10)))
        self.assertNotIn("AA101AA", self.free(dt(8, 9), dt(9, 10)))

    def test_cancelled_bookings_do_not_block(self):
        change_status(self.booking, Status.CANCELLED)
        self.assertIn("AA101AA", self.free(dt(6, 10), dt(7, 10)))

    def test_inactive_cars_are_never_listed(self):
        result = availability(dt(20, 10), dt(21, 10))
        plates = [c.plate for c in result.free] + [car.plate for car, _ in result.busy]
        self.assertNotIn("ZZ999ZZ", plates)

    def test_free_car_still_out_with_previous_renter_is_flagged(self):
        late = make_reservation(self.golf, dt(1, 10), dt(3, 10), customer="Late Larry")
        change_status(late, Status.RENTED)
        result = availability(dt(10, 10), dt(11, 10), now=dt(4, 12))
        golf = next(c for c in result.free if c.plate == "AA201AA")
        self.assertEqual(golf.not_back, late)


class ExtrasViewTests(TestCase):
    def setUp(self):
        self.client.force_login(get_user_model().objects.create_user("staff"))
        self.car = make_car(plate="AA101AA", name="VW Polo")
        make_reservation(self.car, dt(5, 10), dt(8, 10), customer="Arben Hoxha", phone="+355 69 111 2233")

    def test_pages_require_login(self):
        self.client.logout()
        for name in ("search", "availability"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 302)

    def test_search_page(self):
        response = self.client.get(reverse("search"), {"q": "hoxha"})
        self.assertContains(response, "Arben Hoxha")
        self.assertContains(response, "1 match.")
        self.assertContains(response, "/day/2026-12-05/")
        self.assertContains(response, "?date=2026-12-05")
        self.assertContains(self.client.get(reverse("search"), {"q": "nobody"}), "Nothing found")

    def test_availability_page(self):
        response = self.client.get(reverse("availability"), {"from": "2026-12-06T10:00", "to": "2026-12-07T10:00"})
        self.assertContains(response, "0 free")
        self.assertContains(response, "Arben Hoxha")
        response = self.client.get(reverse("availability"), {"from": "2026-12-08T10:00", "to": "2026-12-09T10:00"})
        self.assertContains(response, "1 free")
        self.assertContains(response, "snap=exact")

    def test_availability_page_validates_input(self):
        response = self.client.get(reverse("availability"), {"from": "2026-12-09T10:00", "to": "2026-12-08T10:00"})
        self.assertContains(response, "The return must be after the pickup.")
        response = self.client.get(reverse("availability"), {"from": "2026-12-09T10:00"})
        self.assertContains(response, "Enter both")
        response = self.client.get(reverse("availability"))
        self.assertIsNone(response.context["result"])  # first visit: just the form, prefilled

    def test_book_button_prefills_exact_period(self):
        response = self.client.get(
            reverse("reservation_create"),
            {"car": self.car.pk, "snap": "exact", "start": dt(9, 10, 15).isoformat(), "end": dt(12, 18).isoformat()},
        )
        self.assertEqual(picked(response.content.decode(), "pickup_at"), ("2026-12-09", "10:15"))
        self.assertEqual(picked(response.content.decode(), "return_at"), ("2026-12-12", "18:00"))
