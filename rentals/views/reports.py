from urllib.parse import urlencode

from django.http import Http404, HttpResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.dates import MONTHS
from django.utils.translation import gettext as _
from django.views.decorators.http import require_GET

from .. import reports


def _choice(request):
    """(year, month or None) from the query string; the current year by default."""
    years = reports.year_choices()
    year = request.GET.get("year", "")
    year = int(year) if year.isdigit() and int(year) in years else timezone.localdate().year
    month = request.GET.get("month", "")
    month = int(month) if month.isdigit() and 1 <= int(month) <= 12 else None
    return years, year, month


def _period(year, month):
    return reports.Period.month(year, month) if month else reports.Period.year(year)


def _download_url(year, month, **params):
    query = {"year": year, **({"month": month} if month else {}), **params}
    return reverse("reports_download") + "?" + urlencode(query)


@require_GET
def reports_page(request):
    years, year, month = _choice(request)
    period = _period(year, month)

    months = reports.by_month(year)
    months.row_links = [reverse("reports") + f"?year={year}&month={m}" for m in range(1, 13)]
    cars = reports.by_car(period)
    bookings_count = len(reports.bookings(period).rows)

    return render(
        request,
        "rentals/reports.html",
        {
            "years": years,
            "year": year,
            "month": month,
            "month_names": list(MONTHS.items()),
            "period": period,
            "months_table": months,
            "cars_table": cars,
            "bookings_count": bookings_count,
            "excel_url": _download_url(year, month, format="xlsx"),
            # Template variables can't contain "-": by-month → by_month.
            "csv_urls": {
                name.replace("-", "_"): _download_url(year, month, format="csv", table=name)
                for name in ("by-month", "by-car", "bookings")
            },
        },
    )


@require_GET
def reports_download(request):
    _years, year, month = _choice(request)
    period = _period(year, month)
    tables = {
        "by-month": lambda: reports.by_month(year),
        "by-car": lambda: reports.by_car(period),
        "bookings": lambda: reports.bookings(period),
    }
    fmt = request.GET.get("format")

    if fmt == "xlsx":
        body = reports.to_excel([build() for build in tables.values()])
        response = HttpResponse(
            body, content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        )
        filename = f"rental-report-{period.slug}.xlsx"
    elif fmt == "csv" and request.GET.get("table") in tables:
        name = request.GET["table"]
        response = HttpResponse(reports.to_csv(tables[name]()), content_type="text/csv; charset=utf-8")
        filename = f"{name}-{year if name == 'by-month' else period.slug}.csv"
    else:
        raise Http404(_("Unknown report format."))

    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
