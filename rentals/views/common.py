from datetime import datetime, time

from django.utils import timezone
from django.utils.dateparse import parse_datetime

from ..models import Reservation, format_local


def parse_aware(value):
    """Parse an ISO datetime from the browser; naive values are taken as Tirana time."""
    if not value:
        return None
    try:
        parsed = parse_datetime(value)
    except ValueError:
        return None
    if parsed is not None and timezone.is_naive(parsed):
        parsed = timezone.make_aware(parsed)
    return parsed


def reservation_json(reservation, now=None):
    """One timeline bar."""
    now = now or timezone.now()
    status = reservation.status
    overdue = status == Reservation.Status.RENTED and reservation.return_at < now
    classes = ["res", f"res-{status}"] + (["res-overdue"] if overdue else [])
    if status in (Reservation.Status.BOOKED, Reservation.Status.RENTED):
        editable = {"updateTime": True, "updateGroup": True, "remove": False}
    else:
        editable = False
    return {
        "id": reservation.pk,
        "group": reservation.car_id,
        "start": reservation.pickup_at.isoformat(),
        "end": reservation.return_at.isoformat(),
        "status": status,
        "statusLabel": reservation.get_status_display(),
        "customer": reservation.customer_name,
        "phone": reservation.phone,
        "pickupLabel": format_local(reservation.pickup_at),
        "returnLabel": format_local(reservation.return_at),
        "pickupLocation": reservation.pickup_location,
        "returnLocation": reservation.return_location,
        "overdue": overdue,
        "version": reservation.updated_at.isoformat(),
        "className": " ".join(classes),
        "editable": editable,
    }


def car_json(car, order):
    """One timeline row."""
    return {"id": car.pk, "name": car.name, "plate": car.plate, "order": order}


def at_local(date, hour, minute=0):
    """Aware datetime for a Tirana wall-clock time on `date`."""
    return timezone.make_aware(datetime.combine(date, time(hour, minute)))
