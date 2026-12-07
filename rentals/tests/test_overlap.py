from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from rentals.models import Reservation

from .factories import dt, make_car, make_reservation

Status = Reservation.Status


class OverlapValidationTests(TestCase):
    """Model validation (what forms and the drag API use)."""

    def setUp(self):
        self.car = make_car()
        self.existing = make_reservation(self.car, dt(5, 10), dt(8, 10), customer="Arben Hoxha")

    def assert_overlap(self, pickup, ret, car=None):
        with self.assertRaises(ValidationError) as ctx:
            make_reservation(car or self.car, pickup, ret)
        self.assertIn("already booked by Arben Hoxha", " ".join(ctx.exception.messages))

    def test_overlapping_reservation_is_rejected(self):
        self.assert_overlap(dt(7, 9), dt(10, 9))  # starts inside
        self.assert_overlap(dt(4, 9), dt(5, 11))  # ends inside
        self.assert_overlap(dt(4, 9), dt(9, 9))  # covers it
        self.assert_overlap(dt(6, 9), dt(6, 12))  # inside it
        self.assert_overlap(dt(5, 10), dt(8, 10))  # identical

    def test_error_message_names_dates_in_local_time(self):
        with self.assertRaises(ValidationError) as ctx:
            make_reservation(self.car, dt(6, 9), dt(6, 12))
        self.assertEqual(
            ctx.exception.messages, ["VW Polo (AA001AA) is already booked by Arben Hoxha, 5 Dec 10:00 – 8 Dec 10:00."]
        )

    def test_back_to_back_is_allowed(self):
        make_reservation(self.car, dt(8, 10), dt(10, 10))  # picked up the minute it's returned
        make_reservation(self.car, dt(3, 10), dt(5, 10))  # returned the minute the next pickup starts

    def test_other_car_is_not_affected(self):
        make_reservation(make_car(plate="BB002BB"), dt(6, 9), dt(7, 9))

    def test_cancelled_reservations_do_not_block(self):
        self.existing.status = Status.CANCELLED
        self.existing.save()
        make_reservation(self.car, dt(6, 9), dt(7, 9))

    def test_a_cancelled_reservation_may_overlap(self):
        make_reservation(self.car, dt(6, 9), dt(7, 9), status=Status.CANCELLED)

    def test_rented_and_returned_reservations_still_block(self):
        for status in (Status.RENTED, Status.RETURNED):
            Reservation.objects.filter(pk=self.existing.pk).update(status=status)
            self.assert_overlap(dt(6, 9), dt(7, 9))

    def test_editing_a_reservation_does_not_conflict_with_itself(self):
        self.existing.return_at = dt(9, 10)
        self.existing.full_clean()
        self.existing.save()

    def test_moving_onto_a_busy_car_is_rejected(self):
        other_car = make_car(plate="BB002BB")
        moving = make_reservation(other_car, dt(6, 9), dt(7, 9))
        moving.car = self.car
        with self.assertRaises(ValidationError):
            moving.full_clean()

    def test_return_must_be_after_pickup(self):
        for ret in (dt(5, 10), dt(4, 10)):
            with self.assertRaises(ValidationError) as ctx:
                make_reservation(make_car(plate=f"CC{ret.day}CC"), dt(5, 10), ret)
            self.assertIn("return_at", ctx.exception.message_dict)


class OverlapDatabaseConstraintTests(TestCase):
    """The database refuses overlaps even when model validation is skipped."""

    def setUp(self):
        self.car = make_car()
        make_reservation(self.car, dt(5, 10), dt(8, 10), customer="Arben Hoxha")

    def test_save_without_validation_gets_a_readable_error(self):
        reservation = Reservation(car=self.car, customer_name="X", pickup_at=dt(6, 9), return_at=dt(7, 9))
        with self.assertRaises(ValidationError) as ctx:
            reservation.save()  # no full_clean(): only the DB constraint can catch this
        self.assertIn("already booked by Arben Hoxha", ctx.exception.messages[0])
        self.assertEqual(Reservation.objects.count(), 1)

    def test_raw_insert_and_update_are_refused(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Reservation.objects.bulk_create(
                [Reservation(car=self.car, customer_name="X", pickup_at=dt(6, 9), return_at=dt(7, 9))]
            )
        other = make_reservation(self.car, dt(8, 10), dt(9, 10))
        with self.assertRaises(IntegrityError), transaction.atomic():
            Reservation.objects.filter(pk=other.pk).update(pickup_at=dt(7, 10))

    def test_back_to_back_is_allowed_by_the_database(self):
        Reservation.objects.bulk_create(
            [Reservation(car=self.car, customer_name="X", pickup_at=dt(8, 10), return_at=dt(9, 10))]
        )

    def test_cancelled_rows_are_ignored_by_the_database(self):
        Reservation.objects.bulk_create(
            [
                Reservation(
                    car=self.car, customer_name="X", pickup_at=dt(6, 9), return_at=dt(7, 9), status=Status.CANCELLED
                )
            ]
        )

    def test_database_refuses_return_before_pickup(self):
        with self.assertRaises(IntegrityError), transaction.atomic():
            Reservation.objects.bulk_create(
                [Reservation(car=self.car, customer_name="X", pickup_at=dt(20, 10), return_at=dt(20, 10))]
            )
