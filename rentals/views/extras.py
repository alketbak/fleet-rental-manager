from datetime import timedelta

from django.core.paginator import Paginator
from django.shortcuts import render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from .. import services
from ..forms import DATETIME_LOCAL
from ..models import Car, Reservation
from .common import parse_aware


@require_GET
def search(request):
    query = request.GET.get("q", "").strip()
    results = list(services.search_reservations(query)) if query else []
    return render(
        request,
        "rentals/search.html",
        {
            "search_query": query,
            "results": results,
            "limited": len(results) >= services.SEARCH_LIMIT,
            "now": timezone.now(),
        },
    )


def _default_period():
    """Next full hour, for one day."""
    start = timezone.localtime().replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
    return start, start + timedelta(days=1)


@require_GET
def availability(request):
    start = parse_aware(request.GET.get("from"))
    end = parse_aware(request.GET.get("to"))
    if start is None and end is None:
        start, end = _default_period()
        result, error = None, ""
    elif start is None or end is None:
        result, error = None, _("Enter both the pickup and the return time.")
    elif end <= start:
        result, error = None, _("The return must be after the pickup.")
    else:
        result, error = services.availability(start, end), ""

    context = {
        "result": result,
        "error": error,
        "start": start,
        "end": end,
        "start_value": timezone.localtime(start).strftime(DATETIME_LOCAL) if start else "",
        "end_value": timezone.localtime(end).strftime(DATETIME_LOCAL) if end else "",
        "length": (end - start) if start and end and end > start else None,
    }
    return render(request, "rentals/availability.html", context)


PAGE_SIZE = 50


@require_GET
def reservation_list(request):
    """Every reservation, newest added first, with filters."""
    filters = {
        "q": request.GET.get("q", "").strip(),
        "status": request.GET.get("status", ""),
        "car": request.GET.get("car", ""),
        "when": request.GET.get("when", ""),
        "sort": request.GET.get("sort", ""),
    }
    if filters["status"] not in Reservation.Status.values:
        filters["status"] = ""
    if not filters["car"].isdigit():
        filters["car"] = ""
    if filters["when"] not in services.LIST_WHEN:
        filters["when"] = ""
    if filters["sort"] not in services.LIST_SORTS:
        filters["sort"] = "added"

    now = timezone.now()
    reservations = services.list_reservations(
        query=filters["q"],
        status=filters["status"],
        car_id=int(filters["car"]) if filters["car"] else None,
        when=filters["when"],
        sort=filters["sort"],
        now=now,
    )
    page = Paginator(reservations, PAGE_SIZE).get_page(request.GET.get("page"))
    for r in page:
        r.length = r.return_at - r.pickup_at
        r.is_overdue = r.status == Reservation.Status.RENTED and r.return_at < now

    return render(
        request,
        "rentals/reservations.html",
        {
            "page": page,
            "filters": filters,
            "filtered": any(filters[k] for k in ("q", "status", "car", "when")),
            "statuses": Reservation.Status.choices,
            "cars": Car.objects.order_by("-is_active", "display_order", "name", "plate"),
            "whens": services.LIST_WHEN.items(),
            "sorts": [(key, label) for key, (label, order) in services.LIST_SORTS.items()],
        },
    )
