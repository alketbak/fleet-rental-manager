from datetime import timedelta

from django.http import JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from ..models import Car, Reservation
from .common import car_json, parse_aware, reservation_json

MAX_RANGE = timedelta(days=400)


@require_GET
def timeline(request):
    config = {
        "dataUrl": reverse("timeline_data"),
        "newUrl": reverse("reservation_create"),
        "editUrl": reverse("reservation_edit", args=[0]),
        "moveUrl": reverse("reservation_move", args=[0]),
        "timeZone": "Europe/Tirane",
    }
    return render(request, "rentals/timeline.html", {"config": config})


@require_GET
def timeline_data(request):
    """Cars (rows) and the reservations overlapping [start, end)."""
    start = parse_aware(request.GET.get("start"))
    end = parse_aware(request.GET.get("end"))
    if start is None or end is None or end <= start or end - start > MAX_RANGE:
        return JsonResponse({"error": _("Invalid date range.")}, status=400)

    cars = list(Car.objects.filter(is_active=True).order_by("display_order", "name", "plate"))

    reservations = Reservation.objects.filter(car__in=cars, pickup_at__lt=end, return_at__gt=start)
    if request.GET.get("cancelled") != "1":
        reservations = reservations.exclude(status=Reservation.Status.CANCELLED)

    now = timezone.now()
    return JsonResponse(
        {
            "groups": [car_json(car, order) for order, car in enumerate(cars)],
            "items": [reservation_json(r, now) for r in reservations],
        }
    )
