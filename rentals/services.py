"""Business rules that span more than one model: status changes, undo, moves and the daily plan."""

import re
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Prefetch, Q
from django.utils import timezone
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy

from .models import Car, Reservation, StatusChange, normalize_plate

Status = Reservation.Status

# Allowed status changes: booked → rented → returned, and booked → cancelled.
TRANSITIONS = {
    Status.BOOKED: {Status.RENTED, Status.CANCELLED},
    Status.RENTED: {Status.RETURNED},
    Status.RETURNED: set(),
    Status.CANCELLED: set(),
}


def can_change_status(reservation, to_status):
    return to_status in TRANSITIONS.get(reservation.status, set())


@transaction.atomic
def change_status(reservation, to_status, user=None):
    """Move a reservation to `to_status` and log it. Raises ValidationError if not allowed."""
    locked = Reservation.objects.select_for_update().get(pk=reservation.pk)
    if not can_change_status(locked, to_status):
        raise ValidationError(
            _("A %(current)s reservation can't be marked %(target)s."),
            code="invalid_transition",
            params={"current": locked.get_status_display().lower(), "target": Status(to_status).label.lower()},
        )
    StatusChange.objects.create(
        reservation=locked, from_status=locked.status, to_status=to_status, changed_by=user
    )
    locked.status = to_status
    locked.save(update_fields=["status", "updated_at"])
    _refresh(reservation, locked)
    return locked


def last_undoable_change(reservation):
    return reservation.status_changes.filter(undone_at__isnull=True).first()


@transaction.atomic
def undo_last_status_change(reservation, user=None):
    """Revert the newest status change that hasn't been undone yet."""
    locked = Reservation.objects.select_for_update().get(pk=reservation.pk)
    change = last_undoable_change(locked)
    if change is None:
        raise ValidationError(_("There is no status change to undo."), code="nothing_to_undo")
    if change.to_status != locked.status:
        raise ValidationError(
            _("The status was changed somewhere else, so the last change can't be undone."), code="stale"
        )
    locked.status = change.from_status
    if change.to_status == Status.CANCELLED:
        # Un-cancelling: the slot may have been given to someone else meanwhile.
        locked.clean()
    locked.save(update_fields=["status", "updated_at"])
    change.undone_at = timezone.now()
    change.undone_by = user
    change.save(update_fields=["undone_at", "undone_by"])
    _refresh(reservation, locked)
    return locked


def _refresh(target, source):
    """Copy the new status onto the caller's instance so it isn't stale."""
    if target is not source:
        target.status = source.status
        target.updated_at = source.updated_at


@transaction.atomic
def move_reservation(reservation_id, *, car_id, pickup_at, return_at, version=None):
    """Change a reservation's car and/or times (timeline drag). Raises ValidationError if not allowed.

    Booked and rented reservations can change anything; a rented one moved to another car simply moves
    there entirely (the new car must be free for the whole booking).

    `version` is the `updated_at` the client saw; if the reservation changed since, the move is refused.
    """
    reservation = Reservation.objects.select_for_update().select_related("car").get(pk=reservation_id)
    if version is not None and reservation.updated_at != version:
        raise ValidationError(
            _("Someone else changed this reservation meanwhile. The calendar has been refreshed."), code="stale"
        )

    if reservation.status not in (Status.BOOKED, Status.RENTED):
        raise ValidationError(
            _("A %(status)s reservation can't be changed."),
            code="locked",
            params={"status": reservation.get_status_display().lower()},
        )

    if car_id != reservation.car_id:
        car = Car.objects.filter(pk=car_id, is_active=True).first()
        if car is None:
            raise ValidationError(_("That car doesn't exist or is inactive."), code="invalid_car")
        reservation.car = car

    reservation.pickup_at = pickup_at
    reservation.return_at = return_at
    reservation.full_clean()
    reservation.save()
    return reservation


# --- Daily plan -------------------------------------------------------------

# A status change made this recently can be undone straight from the daily plan.
UNDO_WINDOW = timedelta(minutes=30)


def day_bounds(day):
    """[start, end) of a calendar day in Tirana time (23 or 25 hours long on DST change days)."""
    start = timezone.make_aware(datetime.combine(day, time.min))
    end = timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min))
    return start, end


@dataclass
class DailyPlan:
    day: date
    pickups: list
    returns: list
    overdue: list


def daily_plan(day, now=None):
    """Pickups and returns on `day` (cancelled excluded), plus cars still out after their return time."""
    now = now or timezone.now()
    start, end = day_bounds(day)
    recent_changes = Prefetch(
        "status_changes",
        queryset=StatusChange.objects.filter(undone_at__isnull=True, changed_at__gte=now - UNDO_WINDOW),
        to_attr="recent_changes",
    )
    base = Reservation.objects.select_related("car").prefetch_related(recent_changes)
    active = base.exclude(status=Status.CANCELLED)
    pickups = active.filter(pickup_at__gte=start, pickup_at__lt=end).order_by("pickup_at", "car__display_order")
    returns = active.filter(return_at__gte=start, return_at__lt=end).order_by("return_at", "car__display_order")
    overdue = base.filter(status=Status.RENTED, return_at__lt=now).order_by("return_at")

    plan = DailyPlan(day=day, pickups=list(pickups), returns=list(returns), overdue=list(overdue))
    for reservation in plan.pickups + plan.returns + plan.overdue:
        latest = reservation.recent_changes[0] if reservation.recent_changes else None
        # Offer undo only if that change is what produced the current status.
        reservation.undo_change = latest if latest and latest.to_status == reservation.status else None
        reservation.late_by = now - reservation.return_at if reservation in plan.overdue else None
        reservation.pickup_missed = reservation.status == Status.BOOKED and reservation.pickup_at < now
        reservation.car_still_out = None

    # A booked pickup whose car is still out with the previous customer: warn the staff.
    waiting = [r for r in plan.pickups if r.status == Status.BOOKED]
    if waiting:
        still_out = Reservation.objects.filter(status=Status.RENTED, car_id__in={r.car_id for r in waiting})
        out_by_car = {r.car_id: r for r in still_out}
        for reservation in waiting:
            previous = out_by_car.get(reservation.car_id)
            if previous and previous.pickup_at < reservation.pickup_at:
                reservation.car_still_out = previous
    return plan


# --- Search -----------------------------------------------------------------

SEARCH_LIMIT = 100


def search_condition(query):
    """Q matching a customer name, phone number or plate, or None for an empty query.

    Names match accent-insensitively and word by word ("hoxha arben" finds "Arben Hoxha", "kole" finds "Kolë").
    Phones match on digits, ignoring spaces, + and leading zeros ("069 111 2233" finds "+355 69 111 2233").
    """
    query = (query or "").strip()
    if not query:
        return None

    by_name = Q()
    for word in query.split():
        by_name &= Q(customer_name__unaccent__icontains=word)
    condition = by_name

    digits = re.sub(r"\D", "", query).lstrip("0")
    if len(digits) >= 3:
        condition |= Q(phone_digits__contains=digits)

    plate = normalize_plate(query)
    if len(plate) >= 2:
        condition |= Q(car__plate__icontains=plate)
    return condition


def search_reservations(query):
    """Reservations matching a customer name, phone number or plate (see search_condition). Newest pickups first."""
    condition = search_condition(query)
    if condition is None:
        return Reservation.objects.none()
    return Reservation.objects.filter(condition).select_related("car").order_by("-pickup_at")[:SEARCH_LIMIT]


# --- Reservations list --------------------------------------------------------

LIST_SORTS = {
    "added": (gettext_lazy("Newest added first"), ("-created_at", "-pk")),
    "pickup": (gettext_lazy("Pickup date, earliest first"), ("pickup_at", "pk")),
    "pickup_desc": (gettext_lazy("Pickup date, latest first"), ("-pickup_at", "-pk")),
}
LIST_WHEN = {
    "": gettext_lazy("All dates"),
    "current": gettext_lazy("Current & upcoming"),
    "finished": gettext_lazy("Finished"),
}


def list_reservations(query="", status="", car_id=None, when="", sort="added", now=None):
    """All reservations, filtered for the Reservations page.

    "current": not over yet, or still out with the customer (an overdue rental counts as current).
    "finished": the return time has passed and the car isn't still out.
    """
    now = now or timezone.now()
    reservations = Reservation.objects.select_related("car", "created_by")
    condition = search_condition(query)
    if condition is not None:
        reservations = reservations.filter(condition)
    if status in Status.values:
        reservations = reservations.filter(status=status)
    if car_id:
        reservations = reservations.filter(car_id=car_id)
    still_out = Q(status=Status.RENTED)
    if when == "current":
        reservations = reservations.filter(Q(return_at__gt=now) | still_out)
    elif when == "finished":
        reservations = reservations.filter(return_at__lte=now).exclude(still_out)
    return reservations.order_by(*LIST_SORTS.get(sort, LIST_SORTS["added"])[1])


# --- Availability -----------------------------------------------------------


@dataclass
class Availability:
    free: list  # cars with no booking in the period
    busy: list  # (car, [conflicting reservations])


def availability(start, end, now=None, exclude_reservation_id=None):
    """Which active cars are free for the whole of [start, end).

    `exclude_reservation_id`: ignore this booking (when editing it, it mustn't block itself).
    """
    now = now or timezone.now()
    cars = list(Car.objects.filter(is_active=True).order_by("display_order", "name", "plate"))

    conflicts = {}
    overlapping = (
        Reservation.objects.filter(car__in=cars, pickup_at__lt=end, return_at__gt=start)
        .exclude(status=Status.CANCELLED)
        .exclude(pk=exclude_reservation_id)
        .order_by("pickup_at")
    )
    for reservation in overlapping:
        conflicts.setdefault(reservation.car_id, []).append(reservation)

    # Free on paper, but the previous renter hasn't brought it back yet.
    not_back = {
        r.car_id: r
        for r in Reservation.objects.filter(car__in=cars, status=Status.RENTED, return_at__lt=now)
    }

    result = Availability(free=[], busy=[])
    for car in cars:
        if car.pk in conflicts:
            result.busy.append((car, conflicts[car.pk]))
        else:
            car.not_back = not_back.get(car.pk)
            result.free.append(car)
    return result
