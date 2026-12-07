from datetime import datetime
from zoneinfo import ZoneInfo

from rentals.models import Car, Reservation

TIRANE = ZoneInfo("Europe/Tirane")


def dt(day, hour, minute=0, month=12, year=2026):
    """Local Tirana time."""
    return datetime(year, month, day, hour, minute, tzinfo=TIRANE)


def make_car(plate="AA001AA", name="VW Polo", **kwargs):
    return Car.objects.create(plate=plate, name=name, **kwargs)


def make_reservation(car, pickup, ret, *, customer="Test Customer", status=Reservation.Status.BOOKED, **kwargs):
    """Validates like a form would, then saves."""
    reservation = Reservation(car=car, customer_name=customer, pickup_at=pickup, return_at=ret, status=status, **kwargs)
    reservation.full_clean()
    reservation.save()
    return reservation
