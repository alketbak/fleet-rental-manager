from datetime import date, timedelta

from django.shortcuts import redirect, render
from django.utils import timezone
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from .. import services


def plan_context(day, *, changed_pk=None, message="", error=""):
    today = timezone.localdate()
    relative = {0: _("Today"), 1: _("Tomorrow"), -1: _("Yesterday")}.get((day - today).days, "")
    return {
        "plan": services.daily_plan(day),
        "day": day,
        "today": today,
        "relative": relative,
        "prev_day": day - timedelta(days=1),
        "next_day": day + timedelta(days=1),
        "changed_pk": changed_pk,
        "message": message,
        "error": error,
    }


def render_plan(request, day, **kwargs):
    """Just the plan sections; what htmx swaps in after a button press or auto-refresh."""
    return render(request, "rentals/_daily_plan.html", plan_context(day, **kwargs))


@require_GET
def daily(request, day=None):
    if day is None:
        picked = request.GET.get("date")
        if picked:
            try:
                return redirect("daily_day", day=date.fromisoformat(picked))
            except ValueError:
                pass
        day = timezone.localdate()
    if request.headers.get("HX-Request"):
        return render_plan(request, day)
    return render(request, "rentals/daily.html", plan_context(day))
