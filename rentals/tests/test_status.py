from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase

from rentals.models import Reservation, StatusChange
from rentals.services import change_status, undo_last_status_change

from .factories import dt, make_car, make_reservation

Status = Reservation.Status


class StatusTransitionTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("staff")
        self.car = make_car()
        self.reservation = make_reservation(self.car, dt(5, 10), dt(8, 10))

    def status(self):
        return Reservation.objects.get(pk=self.reservation.pk).status

    def test_happy_path_booked_rented_returned(self):
        change_status(self.reservation, Status.RENTED, self.user)
        self.assertEqual(self.status(), Status.RENTED)
        change_status(self.reservation, Status.RETURNED, self.user)
        self.assertEqual(self.status(), Status.RETURNED)
        log = list(self.reservation.status_changes.order_by("changed_at", "pk").values_list("from_status", "to_status"))
        self.assertEqual(log, [("booked", "rented"), ("rented", "returned")])
        self.assertEqual(self.reservation.status_changes.first().changed_by, self.user)

    def test_caller_instance_is_updated(self):
        change_status(self.reservation, Status.RENTED)
        self.assertEqual(self.reservation.status, Status.RENTED)

    def test_booked_can_be_cancelled(self):
        change_status(self.reservation, Status.CANCELLED)
        self.assertEqual(self.status(), Status.CANCELLED)

    def test_forbidden_transitions(self):
        forbidden = {
            Status.BOOKED: [Status.RETURNED, Status.BOOKED],
            Status.RENTED: [Status.BOOKED, Status.CANCELLED, Status.RENTED],
            Status.RETURNED: [Status.BOOKED, Status.RENTED, Status.CANCELLED],
            Status.CANCELLED: [Status.BOOKED, Status.RENTED, Status.RETURNED],
        }
        for current, targets in forbidden.items():
            Reservation.objects.filter(pk=self.reservation.pk).update(status=current)
            for target in targets:
                with self.subTest(current=current, target=target), self.assertRaises(ValidationError):
                    change_status(self.reservation, target)
                self.assertEqual(self.status(), current)
        self.assertFalse(StatusChange.objects.exists())

    def test_only_booked_can_be_cancelled_message(self):
        change_status(self.reservation, Status.RENTED)
        with self.assertRaises(ValidationError) as ctx:
            change_status(self.reservation, Status.CANCELLED)
        self.assertEqual(ctx.exception.messages, ["A rented reservation can't be marked cancelled."])


class UndoTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("staff")
        self.car = make_car()
        self.reservation = make_reservation(self.car, dt(5, 10), dt(8, 10))

    def status(self):
        return Reservation.objects.get(pk=self.reservation.pk).status

    def test_undo_reverts_the_last_change_and_keeps_the_log(self):
        change_status(self.reservation, Status.RENTED)
        change_status(self.reservation, Status.RETURNED)
        undo_last_status_change(self.reservation, self.user)
        self.assertEqual(self.status(), Status.RENTED)
        undone = StatusChange.objects.get(to_status=Status.RETURNED)
        self.assertIsNotNone(undone.undone_at)
        self.assertEqual(undone.undone_by, self.user)
        self.assertEqual(StatusChange.objects.count(), 2)

    def test_repeated_undo_walks_back_further(self):
        change_status(self.reservation, Status.RENTED)
        change_status(self.reservation, Status.RETURNED)
        undo_last_status_change(self.reservation)
        undo_last_status_change(self.reservation)
        self.assertEqual(self.status(), Status.BOOKED)
        with self.assertRaises(ValidationError):
            undo_last_status_change(self.reservation)

    def test_nothing_to_undo(self):
        with self.assertRaises(ValidationError):
            undo_last_status_change(self.reservation)

    def test_undo_then_redo(self):
        change_status(self.reservation, Status.RENTED)
        undo_last_status_change(self.reservation)
        change_status(self.reservation, Status.RENTED)
        self.assertEqual(self.status(), Status.RENTED)
        undo_last_status_change(self.reservation)
        self.assertEqual(self.status(), Status.BOOKED)

    def test_undo_cancel(self):
        change_status(self.reservation, Status.CANCELLED)
        undo_last_status_change(self.reservation)
        self.assertEqual(self.status(), Status.BOOKED)

    def test_undo_cancel_is_refused_when_the_slot_was_taken(self):
        change_status(self.reservation, Status.CANCELLED)
        make_reservation(self.car, dt(6, 10), dt(7, 10), customer="Elira Shehu")
        with self.assertRaises(ValidationError) as ctx:
            undo_last_status_change(self.reservation)
        self.assertIn("already booked by Elira Shehu", ctx.exception.messages[0])
        self.assertEqual(self.status(), Status.CANCELLED)
        self.assertIsNone(StatusChange.objects.get().undone_at)

    def test_undo_refused_if_status_changed_elsewhere(self):
        change_status(self.reservation, Status.RENTED)
        Reservation.objects.filter(pk=self.reservation.pk).update(status=Status.RETURNED)
        with self.assertRaises(ValidationError):
            undo_last_status_change(self.reservation)
        self.assertEqual(self.status(), Status.RETURNED)
