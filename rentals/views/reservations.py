import json
from datetime import date, timedelta

from django.core.exceptions import ValidationError
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, render
from django.urls import reverse
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .. import services
from ..forms import DateTimeSelect, ReservationForm
from ..models import Car, Reservation
from .common import at_local, parse_aware, reservation_json
from .daily import render_plan

Status = Reservation.Status
DEFAULT_LENGTH = timedelta(days=1)


def _initial_from_query(params):
    """Prefill a new reservation: ?car=<id>&start=<iso>[&snap=day|exact][&end=<iso>]."""
    initial = {}
    car_id = params.get("car", "")
    if car_id.isdigit() and Car.objects.filter(pk=car_id, is_active=True).exists():
        initial["car"] = int(car_id)
    start = parse_aware(params.get("start"))
    if start is not None:
        local = timezone.localtime(start)
        if params.get("snap") == "day":
            pickup = at_local(local.date(), 10)  # zoomed out: the clicked day, 10:00
        elif params.get("snap") == "exact":
            pickup = local.replace(second=0, microsecond=0)  # a time the user typed (availability page)
        else:
            minutes = round((local.hour * 60 + local.minute) / 30) * 30  # nearest half hour
            pickup = at_local(local.date(), 0) + timedelta(minutes=minutes)
        initial["pickup_at"] = pickup
        initial["return_at"] = pickup + DEFAULT_LENGTH
        end = parse_aware(params.get("end"))
        if end is not None and end > pickup:
            initial["return_at"] = end
    return initial


def _render_modal(request, form, reservation=None, *, message="", error="", trigger=None):
    context = {
        "form": form,
        "reservation": reservation,
        "message": message,
        "error": error,
        "action_url": reverse("reservation_edit", args=[reservation.pk]) if reservation else reverse("reservation_create"),
    }
    if reservation is not None:
        context["transitions"] = [
            (status, label)
            for status, label in [(Status.RENTED, _("Mark rented")), (Status.RETURNED, _("Mark returned"))]
            if services.can_change_status(reservation, status)
        ]
        context["can_cancel"] = services.can_change_status(reservation, Status.CANCELLED)
        context["undoable"] = services.last_undoable_change(reservation)
    response = render(request, "rentals/_reservation_modal.html", context)
    if trigger:
        response["HX-Trigger"] = json.dumps(trigger)
    return response


def _saved(message):
    """Tell the page to close the modal, show `message` and reload the timeline."""
    return HttpResponse(status=204, headers={"HX-Trigger": json.dumps({"reservationSaved": message})})


def _save_form(form, user=None):
    """Save, turning a last-moment database conflict into a form error. Returns the reservation or None."""
    reservation = form.save(commit=False)
    if user is not None and not reservation.pk:
        reservation.created_by = user
    try:
        reservation.save()
    except ValidationError as exc:
        form.add_error(None, exc)
        return None
    return reservation


@require_http_methods(["GET", "POST"])
def reservation_create(request):
    if request.method == "POST":
        form = ReservationForm(request.POST)
        if form.is_valid() and (reservation := _save_form(form, request.user)):
            return _saved(_("Booked %(car)s for %(customer)s.") % {"car": reservation.car.name, "customer": reservation.customer_name})
    else:
        form = ReservationForm(initial=_initial_from_query(request.GET))
    return _render_modal(request, form)


@require_GET
def reservation_car_field(request):
    """Just the car picker, for the dates currently in the form.

    ?pickup_at_date=&pickup_at_time=&return_at_date=&return_at_time=&car=&reservation=
    (or ?pickup_at=YYYY-MM-DDTHH:MM&return_at=...).
    """
    instance = None
    reservation_id = request.GET.get("reservation", "")
    if reservation_id.isdigit():
        instance = get_object_or_404(Reservation, pk=reservation_id)
    initial = {
        "pickup_at": parse_aware(DateTimeSelect.combine(request.GET, "pickup_at")),
        "return_at": parse_aware(DateTimeSelect.combine(request.GET, "return_at")),
    }
    car = request.GET.get("car", "")
    if car.isdigit():
        initial["car"] = int(car)
    form = ReservationForm(instance=instance, initial=initial)
    return render(request, "rentals/_car_field.html", {"form": form})


@require_http_methods(["GET", "POST"])
def reservation_edit(request, pk):
    reservation = get_object_or_404(Reservation.objects.select_related("car", "created_by"), pk=pk)
    if request.method == "POST":
        form = ReservationForm(request.POST, instance=reservation)
        if form.is_valid() and _save_form(form):
            return _saved(_("Saved %(customer)s.") % {"customer": reservation.customer_name})
        # Re-read so the status buttons reflect the database, not the half-edited form.
        reservation.refresh_from_db()
    else:
        form = ReservationForm(instance=reservation)
    return _render_modal(request, form, reservation)


def _plan_day(request):
    """The daily-plan date a status button was pressed on, or None when it came from the timeline modal."""
    try:
        return date.fromisoformat(request.POST.get("day", ""))
    except ValueError:
        return None


@require_POST
def reservation_status(request, pk):
    reservation = get_object_or_404(Reservation, pk=pk)
    to_status = request.POST.get("to", "")
    if to_status not in Status.values:
        return HttpResponse(_("Unknown status."), status=400)
    day = _plan_day(request)
    try:
        services.change_status(reservation, to_status, request.user)
    except ValidationError as exc:
        if day:
            return render_plan(request, day, changed_pk=pk, error=" ".join(exc.messages))
        reservation.refresh_from_db()
        return _render_modal(request, ReservationForm(instance=reservation), reservation, error=" ".join(exc.messages))
    message = _("Marked %(status)s.") % {"status": Status(to_status).label.lower()}
    if day:
        return render_plan(request, day, changed_pk=pk, message=f"{reservation.customer_name}: {message}")
    return _render_modal(
        request,
        ReservationForm(instance=reservation),
        reservation,
        message=message,
        trigger={"reservationChanged": message},
    )


@require_POST
def reservation_undo(request, pk):
    reservation = get_object_or_404(Reservation, pk=pk)
    day = _plan_day(request)
    try:
        services.undo_last_status_change(reservation, request.user)
    except ValidationError as exc:
        if day:
            return render_plan(request, day, changed_pk=pk, error=" ".join(exc.messages))
        reservation.refresh_from_db()
        return _render_modal(request, ReservationForm(instance=reservation), reservation, error=" ".join(exc.messages))
    message = _("Undone: back to %(status)s.") % {"status": reservation.get_status_display().lower()}
    if day:
        return render_plan(request, day, changed_pk=pk, message=f"{reservation.customer_name}: {message}")
    return _render_modal(
        request, ReservationForm(instance=reservation), reservation, message=message, trigger={"reservationChanged": message}
    )


@require_POST
def reservation_move(request, pk):
    """Timeline drag: JSON {car, start, end, version} → {item} or {error} with status 409."""
    try:
        data = json.loads(request.body)
        car_id = int(data["car"])
        pickup_at = parse_aware(data["start"])
        return_at = parse_aware(data["end"])
        version = parse_aware(data.get("version"))
        if pickup_at is None or return_at is None:
            raise ValueError
    except (ValueError, KeyError, TypeError):
        return JsonResponse({"error": _("Invalid request.")}, status=400)
    get_object_or_404(Reservation, pk=pk)
    try:
        reservation = services.move_reservation(
            pk, car_id=car_id, pickup_at=pickup_at, return_at=return_at, version=version
        )
    except ValidationError as exc:
        return JsonResponse(
            {"error": " ".join(exc.messages), "stale": getattr(exc, "code", None) == "stale"}, status=409
        )
    return JsonResponse({"item": reservation_json(reservation)})
