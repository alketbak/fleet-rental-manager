from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from rentals.models import Reservation
from rentals.services import change_status, list_reservations

from .factories import dt, make_car, make_reservation

Status = Reservation.Status


class ListReservationsTests(TestCase):
    def setUp(self):
        self.fabia = make_car(plate="XY111AA", name="Skoda Fabia")
        self.scala = make_car(plate="XY222BB", name="Skoda Scala")
        self.past = make_reservation(self.fabia, dt(1, 10), dt(3, 10), customer="Arben Hoxha", phone="+355 69 111 2233")
        self.late = make_reservation(self.scala, dt(2, 10), dt(4, 10), customer="Elira Shehu")
        change_status(self.late, Status.RENTED)  # due back 4 Dec, still out
        self.future = make_reservation(self.fabia, dt(10, 10), dt(12, 10), customer="Gjergj Kolë")
        self.cancelled = make_reservation(self.scala, dt(15, 10), dt(16, 10), customer="Marco Rossi")
        change_status(self.cancelled, Status.CANCELLED)

    def ids(self, **filters):
        return [r.pk for r in list_reservations(now=dt(6, 12), **filters)]

    def test_newest_added_first_by_default(self):
        self.assertEqual(self.ids(), [self.cancelled.pk, self.future.pk, self.late.pk, self.past.pk])

    def test_sort_by_pickup(self):
        self.assertEqual(self.ids(sort="pickup"), [self.past.pk, self.late.pk, self.future.pk, self.cancelled.pk])
        self.assertEqual(self.ids(sort="pickup_desc")[0], self.cancelled.pk)

    def test_filters(self):
        self.assertEqual(self.ids(status="rented"), [self.late.pk])
        self.assertEqual(self.ids(car_id=self.fabia.pk), [self.future.pk, self.past.pk])
        self.assertEqual(self.ids(query="kole"), [self.future.pk])  # accents ignored
        self.assertEqual(self.ids(query="069 111 2233"), [self.past.pk])
        self.assertEqual(self.ids(query="XY222BB"), [self.cancelled.pk, self.late.pk])

    def test_current_and_finished(self):
        # On 6 Dec the late rental is past its return time but still out, so it is current, not finished.
        self.assertEqual(self.ids(when="current"), [self.cancelled.pk, self.future.pk, self.late.pk])
        self.assertEqual(self.ids(when="finished"), [self.past.pk])


class ReservationListPageTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("frontdesk")
        self.client.force_login(self.user)
        self.car = make_car(plate="XY111AA", name="Skoda Fabia")

    def get(self, **params):
        return self.client.get(reverse("reservations"), params)

    def test_requires_login(self):
        self.client.logout()
        self.assertEqual(self.get().status_code, 302)

    def test_empty(self):
        self.assertContains(self.get(), "No reservations yet")
        self.assertContains(self.get(q="nobody"), "No reservations match these filters")

    def test_rows(self):
        r = make_reservation(self.car, dt(5, 10), dt(8, 10), customer="Arben Hoxha", phone="+355 69 111 2233", notes="Child seat")
        r.created_by = self.user
        r.save()
        response = self.get()
        self.assertContains(response, "1 in total")
        self.assertContains(response, f'data-modal-url="{reverse("reservation_edit", args=[r.pk])}"')
        self.assertContains(response, 'href="tel:+355691112233"')
        self.assertContains(response, "Sat 5 Dec 2026 10:00")
        self.assertContains(response, "3 d")
        self.assertContains(response, "Child seat")
        self.assertContains(response, "by frontdesk")

    def test_bad_filters_are_ignored(self):
        make_reservation(self.car, dt(5, 10), dt(8, 10))
        response = self.get(status="lost", car="x", when="someday", sort="random", page="99")
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "1 in total")

    def test_pages_keep_the_filters(self):
        start = dt(1, 0)
        Reservation.objects.bulk_create(
            Reservation(
                car=self.car,
                customer_name=f"Customer {i}",
                pickup_at=start + timedelta(hours=2 * i),
                return_at=start + timedelta(hours=2 * i + 1),
            )
            for i in range(51)
        )
        response = self.get(car=self.car.pk)
        self.assertContains(response, "51 found")
        self.assertContains(response, "Page 1 of 2")
        self.assertContains(response, f"?car={self.car.pk}&amp;page=2")
        self.assertEqual(len(self.get(page=2).context["page"].object_list), 1)
