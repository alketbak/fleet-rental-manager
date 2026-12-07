import json
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from rentals.models import Reservation
from rentals.services import change_status, move_reservation

from .test_booking_times import picked
from .factories import dt, make_car, make_reservation

Status = Reservation.Status


class MoveServiceTests(TestCase):
    def setUp(self):
        self.car = make_car()
        self.other_car = make_car(plate="BB002BB", name="Toyota Yaris")
        self.res = make_reservation(self.car, dt(5, 10), dt(8, 10))

    def move(self, **kwargs):
        args = {"car_id": self.res.car_id, "pickup_at": self.res.pickup_at, "return_at": self.res.return_at}
        args.update(kwargs)
        return move_reservation(self.res.pk, **args)

    def test_booked_can_move_in_time_and_to_another_car(self):
        moved = self.move(car_id=self.other_car.pk, pickup_at=dt(6, 9), return_at=dt(9, 9))
        self.assertEqual((moved.car, moved.pickup_at, moved.return_at), (self.other_car, dt(6, 9), dt(9, 9)))

    def test_move_onto_busy_slot_is_refused(self):
        make_reservation(self.other_car, dt(7, 10), dt(9, 10), customer="Elira Shehu")
        with self.assertRaises(ValidationError) as ctx:
            self.move(car_id=self.other_car.pk)
        self.assertIn("already booked by Elira Shehu", ctx.exception.messages[0])
        self.res.refresh_from_db()
        self.assertEqual(self.res.car, self.car)

    def test_rented_can_change_everything(self):
        # E.g. the customer gets another car mid-rental: the whole booking simply moves to that car.
        change_status(self.res, Status.RENTED)
        moved = self.move(car_id=self.other_car.pk, pickup_at=dt(4, 18), return_at=dt(10, 10))
        self.assertEqual((moved.car, moved.pickup_at, moved.return_at), (self.other_car, dt(4, 18), dt(10, 10)))
        self.assertEqual(moved.status, Status.RENTED)

    def test_rented_moved_to_a_busy_car_is_refused(self):
        change_status(self.res, Status.RENTED)
        make_reservation(self.other_car, dt(4, 10), dt(6, 10), customer="Elira Shehu")  # overlaps the start
        with self.assertRaises(ValidationError) as ctx:
            self.move(car_id=self.other_car.pk)
        self.assertIn("already booked by Elira Shehu", ctx.exception.messages[0])

    def test_returned_and_cancelled_are_locked(self):
        for status in (Status.RETURNED, Status.CANCELLED):
            Reservation.objects.filter(pk=self.res.pk).update(status=status)
            with self.subTest(status=status), self.assertRaises(ValidationError):
                self.move(return_at=dt(9, 10))

    def test_stale_version_is_refused(self):
        seen = self.res.updated_at
        Reservation.objects.filter(pk=self.res.pk).update(notes="changed", updated_at=seen + timedelta(seconds=1))
        with self.assertRaises(ValidationError) as ctx:
            self.move(return_at=dt(9, 10), version=seen)
        self.assertEqual(ctx.exception.code, "stale")

    def test_inactive_car_is_refused(self):
        self.other_car.is_active = False
        self.other_car.save()
        with self.assertRaises(ValidationError):
            self.move(car_id=self.other_car.pk)

    def test_return_before_pickup_is_refused(self):
        with self.assertRaises(ValidationError):
            self.move(return_at=dt(4, 10))


class TimelineViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("staff", password="x")
        self.client.force_login(self.user)
        self.car = make_car()
        self.suv = make_car(plate="SU001VV", name="Dacia Duster")
        self.inactive = make_car(plate="IN001AA", is_active=False)
        self.res = make_reservation(self.car, dt(5, 10), dt(8, 10), customer="Arben Hoxha")

    def data(self, start, end, **params):
        url = reverse("timeline_data")
        return self.client.get(url, {"start": start.isoformat(), "end": end.isoformat(), **params})

    def test_pages_require_login(self):
        self.client.logout()
        for url in (reverse("timeline"), reverse("timeline_data"), reverse("reservation_create")):
            response = self.client.get(url)
            self.assertEqual(response.status_code, 302)
            self.assertIn(reverse("login"), response["Location"])

    def test_timeline_page_renders(self):
        response = self.client.get(reverse("timeline"))
        self.assertContains(response, 'id="timeline"')

    def test_data_returns_active_cars_and_items_in_range(self):
        far = make_reservation(self.car, dt(20, 10), dt(22, 10))
        body = self.data(dt(4, 0), dt(10, 0)).json()
        self.assertEqual([g["plate"] for g in body["groups"]], ["SU001VV", "AA001AA"])  # by display order, then name
        self.assertEqual([i["id"] for i in body["items"]], [self.res.pk])
        self.assertNotIn(far.pk, [i["id"] for i in body["items"]])
        item = body["items"][0]
        self.assertEqual(item["pickupLabel"], "5 Dec 10:00")
        self.assertEqual(item["group"], self.car.pk)

    def test_range_edges_are_half_open(self):
        # A reservation ending exactly at the window start isn't included.
        body = self.data(dt(8, 10), dt(9, 10)).json()
        self.assertEqual(body["items"], [])

    def test_cancelled_hidden_unless_requested(self):
        change_status(self.res, Status.CANCELLED)
        self.assertEqual(self.data(dt(4, 0), dt(10, 0)).json()["items"], [])
        self.assertEqual(len(self.data(dt(4, 0), dt(10, 0), cancelled="1").json()["items"]), 1)

    def test_bad_range_is_rejected(self):
        self.assertEqual(self.data(dt(10, 0), dt(4, 0)).status_code, 400)
        self.assertEqual(self.client.get(reverse("timeline_data")).status_code, 400)

    def move(self, **body):
        payload = {
            "car": self.car.pk,
            "start": dt(5, 10).isoformat(),
            "end": dt(8, 10).isoformat(),
            "version": self.res.updated_at.isoformat(),
        }
        payload.update(body)
        return self.client.post(
            reverse("reservation_move", args=[self.res.pk]), json.dumps(payload), content_type="application/json"
        )

    def test_move_endpoint_saves_and_returns_item(self):
        response = self.move(car=self.suv.pk, start=dt(6, 10).isoformat())
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["item"]["group"], self.suv.pk)
        self.res.refresh_from_db()
        self.assertEqual((self.res.car, self.res.pickup_at), (self.suv, dt(6, 10)))

    def test_move_endpoint_reports_overlap(self):
        make_reservation(self.suv, dt(7, 10), dt(9, 10), customer="Elira Shehu")
        response = self.move(car=self.suv.pk)
        self.assertEqual(response.status_code, 409)
        self.assertIn("already booked by Elira Shehu", response.json()["error"])
        self.assertFalse(response.json()["stale"])

    def test_move_endpoint_reports_stale(self):
        response = self.move(version=(self.res.updated_at - timedelta(seconds=5)).isoformat())
        self.assertEqual(response.status_code, 409)
        self.assertTrue(response.json()["stale"])

    def test_move_endpoint_rejects_garbage(self):
        response = self.client.post(
            reverse("reservation_move", args=[self.res.pk]), "not json", content_type="application/json"
        )
        self.assertEqual(response.status_code, 400)


class ReservationModalTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("staff", password="x")
        self.client.force_login(self.user)
        self.car = make_car()

    def form_data(self, **overrides):
        data = {
            "car": self.car.pk,
            "customer_name": "Marco Rossi",
            "phone": "+39 333 123 4567",
            "pickup_at": "2026-12-05T10:00",
            "return_at": "2026-12-08T10:00",
            "pickup_location": "Tirana Airport",
            "return_location": "Tirana Airport",
            "price": "105",
            "notes": "",
        }
        data.update(overrides)
        return data

    def test_new_form_is_prefilled_from_click(self):
        response = self.client.get(
            reverse("reservation_create"), {"car": self.car.pk, "start": dt(5, 14, 47).isoformat(), "snap": "day"}
        )
        html = response.content.decode()
        self.assertEqual(picked(html, "pickup_at"), ("2026-12-05", "10:00"))  # zoomed out: clicked day at 10:00
        self.assertEqual(picked(html, "return_at"), ("2026-12-06", "10:00"))
        response = self.client.get(reverse("reservation_create"), {"car": self.car.pk, "start": dt(5, 14, 47).isoformat()})
        self.assertEqual(picked(response.content.decode(), "pickup_at"), ("2026-12-05", "15:00"))  # nearest half hour

    def test_create_saves_and_triggers_refresh(self):
        response = self.client.post(reverse("reservation_create"), self.form_data())
        self.assertEqual(response.status_code, 204)
        self.assertIn("reservationSaved", response["HX-Trigger"])
        reservation = Reservation.objects.get()
        self.assertEqual(reservation.pickup_at, dt(5, 10))
        self.assertEqual(reservation.created_by, self.user)
        self.assertEqual(reservation.phone_digits, "393331234567")

    def test_create_overlap_shows_error_in_form(self):
        make_reservation(self.car, dt(6, 10), dt(7, 10), customer="Arben Hoxha")
        response = self.client.post(reverse("reservation_create"), self.form_data())
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "already booked by Arben Hoxha")
        self.assertEqual(Reservation.objects.count(), 1)

    def test_edit_detects_concurrent_change(self):
        res = make_reservation(self.car, dt(5, 10), dt(8, 10))
        stale = (res.updated_at - timedelta(seconds=5)).isoformat()
        response = self.client.post(reverse("reservation_edit", args=[res.pk]), self.form_data(version=stale))
        self.assertContains(response, "Someone else changed this reservation")

    def test_rented_reservation_can_change_car_and_pickup(self):
        res = make_reservation(self.car, dt(5, 10), dt(8, 10))
        change_status(res, Status.RENTED)
        other = make_car(plate="ZZ999ZZ")
        response = self.client.post(
            reverse("reservation_edit", args=[res.pk]),
            self.form_data(car=other.pk, pickup_at="2026-12-04T15:30", return_at="2026-12-09T10:00"),
        )
        self.assertEqual(response.status_code, 204)
        res.refresh_from_db()
        self.assertEqual((res.car, res.pickup_at, res.return_at, res.status), (other, dt(4, 15, 30), dt(9, 10), Status.RENTED))

    def test_returned_reservation_ignores_posted_car_and_dates(self):
        res = make_reservation(self.car, dt(5, 10), dt(8, 10))
        change_status(res, Status.RENTED)
        change_status(res, Status.RETURNED)
        other = make_car(plate="ZZ999ZZ")
        response = self.client.post(
            reverse("reservation_edit", args=[res.pk]),
            self.form_data(car=other.pk, pickup_at="2026-12-01T10:00", return_at="2026-12-09T10:00", notes="Paid"),
        )
        self.assertEqual(response.status_code, 204)
        res.refresh_from_db()
        self.assertEqual((res.car, res.pickup_at, res.return_at, res.notes), (self.car, dt(5, 10), dt(8, 10), "Paid"))

    def test_rented_bars_can_be_dragged_anywhere(self):
        res = make_reservation(self.car, dt(5, 10), dt(8, 10))
        change_status(res, Status.RENTED)
        response = self.client.get(reverse("timeline_data"), {"start": "2026-12-01T00:00", "end": "2026-12-31T00:00"})
        item = next(i for i in response.json()["items"] if i["id"] == res.pk)
        self.assertEqual(item["editable"], {"updateTime": True, "updateGroup": True, "remove": False})

    def test_status_buttons_and_undo(self):
        res = make_reservation(self.car, dt(5, 10), dt(8, 10))
        response = self.client.post(reverse("reservation_status", args=[res.pk]), {"to": "cancelled"})
        self.assertContains(response, "Marked cancelled.")
        self.assertIn("reservationChanged", response["HX-Trigger"])
        response = self.client.post(reverse("reservation_status", args=[res.pk]), {"to": "rented"})
        self.assertContains(response, "can&#x27;t be marked rented")
        response = self.client.post(reverse("reservation_undo", args=[res.pk]))
        self.assertContains(response, "Undone: back to booked.")
        res.refresh_from_db()
        self.assertEqual(res.status, Status.BOOKED)
