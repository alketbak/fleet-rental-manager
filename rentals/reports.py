"""Statistics for the Reports page and its Excel / CSV downloads.

How things are counted (the page explains the same):
- A booking belongs to the month of its pickup. Cancelled bookings only appear in "Cancelled".
- Rental days: the time cars were booked or out within the period, in Tirana clock time (24 hours = 1 day).
  A booking from 30 Nov 10:00 to 3 Dec 10:00 gives 0.6 days to November and 2.4 days to December.
- Revenue: the prices of the bookings picked up in the period (bookings without a price add nothing).
- Utilisation: rental days ÷ (cars × days in the period). The cars are the active ones, plus any
  deactivated car that was rented in that period.
"""

import csv
import io
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal

from django.conf import settings
from django.db.models import Max, Min
from django.utils import formats, timezone
from django.utils.dates import MONTHS
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from .models import Car, Reservation

Status = Reservation.Status
DAY_SECONDS = 86400


# --- Periods ----------------------------------------------------------------


@dataclass(frozen=True)
class Period:
    start: date
    end: date  # exclusive

    @classmethod
    def year(cls, year):
        return cls(date(year, 1, 1), date(year + 1, 1, 1))

    @classmethod
    def month(cls, year, month):
        return cls(date(year, month, 1), date(year + month // 12, month % 12 + 1, 1))

    @property
    def is_month(self):
        return self.days <= 31

    @property
    def days(self):
        return (self.end - self.start).days

    @property
    def label(self):
        return f"{MONTHS[self.start.month]} {self.start.year}" if self.is_month else str(self.start.year)

    @property
    def slug(self):
        return f"{self.start:%Y-%m}" if self.is_month else f"{self.start:%Y}"

    def local_bounds(self):
        """[start, end) as naive Tirana wall-clock datetimes."""
        return datetime.combine(self.start, time.min), datetime.combine(self.end, time.min)

    def aware_bounds(self):
        start, end = self.local_bounds()
        return timezone.make_aware(start), timezone.make_aware(end)


def local(dt):
    """Naive Tirana wall-clock time, so a DST night doesn't make a day 23 or 25 hours long."""
    return timezone.localtime(dt).replace(tzinfo=None)


def length_days(reservation):
    return (local(reservation.return_at) - local(reservation.pickup_at)).total_seconds() / DAY_SECONDS


def days_within(reservation, period):
    start, end = period.local_bounds()
    overlap = min(local(reservation.return_at), end) - max(local(reservation.pickup_at), start)
    return max(overlap.total_seconds(), 0) / DAY_SECONDS


def picked_up_in(reservation, period):
    start, end = period.local_bounds()
    return start <= local(reservation.pickup_at) < end


def year_choices():
    """Every year with bookings, plus the current one."""
    years = Reservation.objects.aggregate(first=Min("pickup_at"), last=Max("pickup_at"))
    this_year = timezone.localdate().year
    first = local(years["first"]).year if years["first"] else this_year
    last = local(years["last"]).year if years["last"] else this_year
    return list(range(min(first, this_year), max(last, this_year) + 1))


# --- Tables -------------------------------------------------------------------


@dataclass
class Column:
    label: str
    kind: str = "text"  # text, int, days, pct, money, datetime, month


@dataclass
class Table:
    name: str  # used in file names: by-month, by-car, bookings
    title: str
    sheet: str  # Excel sheet name (max 31 characters)
    columns: list
    rows: list
    totals: list = None
    row_links: list = field(default_factory=list)

    def display_rows(self):
        """For the page: [(cells, link)], each cell is (text, kind)."""
        links = self.row_links or [None] * len(self.rows)
        return [(self._cells(row), link) for row, link in zip(self.rows, links)]

    def display_totals(self):
        return self._cells(self.totals) if self.totals else None

    def _cells(self, row):
        return [(display(value, col.kind), col.kind) for value, col in zip(row, self.columns)]


def money_label(text):
    return f"{text} ({settings.CURRENCY})"


def sheet_name(text):
    """Excel allows at most 31 characters and none of []:*?/\\ in a sheet name."""
    return "".join(" " if c in "[]:*?/\\" else c for c in text)[:31]


def metric_columns():
    return [
        Column(_("Bookings"), "int"),
        Column(_("Rental days"), "days"),
        Column(_("Utilisation"), "pct"),
        Column(money_label(_("Revenue")), "money"),
        Column(_("Avg length (days)"), "days"),
        Column(money_label(_("Avg per day")), "money"),
        Column(_("Cancelled"), "int"),
    ]


@dataclass
class Summary:
    bookings: int = 0
    cancelled: int = 0
    rental_days: float = 0.0
    capacity_days: int = 0  # cars × days
    revenue: Decimal = Decimal("0")
    booked_days: float = 0.0  # full length of the bookings picked up in the period
    priced_days: float = 0.0  # same, only those with a price

    def add(self, other):
        for name in self.__dataclass_fields__:
            setattr(self, name, getattr(self, name) + getattr(other, name))
        return self

    def values(self):
        return [
            self.bookings,
            self.rental_days,
            self.rental_days / self.capacity_days if self.capacity_days else None,
            self.revenue,
            self.booked_days / self.bookings if self.bookings else None,
            self.revenue / Decimal(self.priced_days) if self.priced_days else None,
            self.cancelled,
        ]


def summarise(reservations, period, fleet):
    """Totals for `reservations` within `period`; `fleet` is the set of car ids that count as available."""
    result = Summary()
    cars = set(fleet)
    for r in reservations:
        if r.status == Status.CANCELLED:
            if picked_up_in(r, period):
                result.cancelled += 1
            continue
        if picked_up_in(r, period):
            result.bookings += 1
            length = length_days(r)
            result.booked_days += length
            if r.price is not None:
                result.revenue += r.price
                result.priced_days += length
        days = days_within(r, period)
        if days:
            result.rental_days += days
            cars.add(r.car_id)
    result.capacity_days = len(cars) * period.days
    return result


def _overlapping(period):
    start, end = period.aware_bounds()
    return list(Reservation.objects.filter(pickup_at__lt=end, return_at__gt=start).select_related("car"))


def _active_car_ids():
    return set(Car.objects.filter(is_active=True).values_list("pk", flat=True))


def by_month(year):
    reservations = _overlapping(Period.year(year))
    fleet = _active_car_ids()
    rows, total = [], Summary()
    for month in range(1, 13):
        period = Period.month(year, month)
        summary = summarise(reservations, period, fleet)
        total.add(summary)
        rows.append([period.start] + summary.values())
    return Table(
        name="by-month",
        title=_("By month, %(year)s") % {"year": year},
        sheet=sheet_name(_("By month %(period)s") % {"period": year}),
        columns=[Column(_("Month"), "month")] + metric_columns(),
        rows=rows,
        totals=[_("Total")] + total.values(),
    )


def by_car(period):
    reservations = _overlapping(period)
    used = {r.car_id for r in reservations if r.status != Status.CANCELLED}
    cars = Car.objects.filter(pk__in=_active_car_ids() | used).order_by("display_order", "name", "plate")
    rows = []
    for car in cars:
        own = [r for r in reservations if r.car_id == car.pk]
        rows.append([car.name, car.plate] + summarise(own, period, {car.pk}).values())
    car_count = ngettext("%(n)d car", "%(n)d cars", len(rows)) % {"n": len(rows)}
    totals = [_("Total"), car_count] + summarise(reservations, period, {c.pk for c in cars}).values()
    return Table(
        name="by-car",
        title=_("By car, %(period)s") % {"period": period.label},
        sheet=sheet_name(_("By car %(period)s") % {"period": period.label}),
        columns=[Column(_("Car")), Column(_("Plate"))] + metric_columns(),
        rows=rows,
        totals=totals,
    )


def bookings(period):
    start, end = period.aware_bounds()
    reservations = (
        Reservation.objects.filter(pickup_at__gte=start, pickup_at__lt=end).select_related("car").order_by("pickup_at")
    )
    rows = [
        [
            local(r.pickup_at),
            local(r.return_at),
            length_days(r),
            r.car.name,
            r.car.plate,
            r.customer_name,
            r.phone,
            r.pickup_location,
            r.return_location,
            r.price,
            r.get_status_display(),
            r.notes,
            local(r.created_at),
        ]
        for r in reservations
    ]
    return Table(
        name="bookings",
        title=_("Bookings, %(period)s") % {"period": period.label},
        sheet=sheet_name(_("Bookings %(period)s") % {"period": period.label}),
        columns=[
            Column(_("Pickup"), "datetime"),
            Column(_("Return"), "datetime"),
            Column(_("Days"), "days"),
            Column(_("Car")),
            Column(_("Plate")),
            Column(_("Customer")),
            Column(_("Phone")),
            Column(_("Pickup location")),
            Column(_("Return location")),
            Column(money_label(_("Price")), "money"),
            Column(_("Status")),
            Column(_("Notes")),
            Column(_("Created"), "datetime"),
        ],
        rows=rows,
    )


# --- Output -------------------------------------------------------------------


def display(value, kind):
    """Text for the page, in the page's language: 1,234.5 in English, 1.234,5 in Albanian."""
    if value is None:
        return "–"
    if kind == "int":
        return formats.number_format(value, force_grouping=True)
    if kind == "days":
        return formats.number_format(value, 1, force_grouping=True)
    if kind == "pct":
        return formats.number_format(value * 100, 1) + "%"
    if kind == "money":
        return formats.number_format(value, 2, force_grouping=True)
    if kind == "datetime":
        return formats.date_format(value, "j M Y H:i")
    if kind == "month" and isinstance(value, date):
        return str(MONTHS[value.month])
    return str(value)


def _csv_value(value, kind):
    if value is None:
        return ""
    if kind == "days":
        return f"{value:.2f}"
    if kind == "pct":
        return f"{value * 100:.1f}"
    if kind == "money":
        return f"{value:.2f}"
    if kind == "datetime":
        return f"{value:%Y-%m-%d %H:%M}"
    if kind == "month" and isinstance(value, date):
        return f"{value:%Y-%m}"
    text = str(value)
    # Keep spreadsheet programs from running text as a formula ("=..."), but leave phone numbers like +355... alone.
    if text[:1] in ("=", "@", "\t", "\r") or (text[:1] in "+-" and text[1:2] and not text[1:2].isdigit() and text[1:2] != " "):
        text = "'" + text
    return text


def to_csv(table):
    """UTF-8 with a byte order mark, so Excel shows ë and ç correctly."""
    out = io.StringIO()
    out.write("﻿")
    writer = csv.writer(out)
    writer.writerow([col.label + (" %" if col.kind == "pct" else "") for col in table.columns])
    for row in table.rows + ([table.totals] if table.totals else []):
        writer.writerow([_csv_value(value, col.kind) for value, col in zip(row, table.columns)])
    return out.getvalue()


EXCEL_FORMATS = {
    "int": "#,##0",
    "days": "#,##0.0",
    "pct": "0.0%",
    "money": "#,##0.00",
    "datetime": "dd/mm/yyyy hh:mm",
    "month": "mmmm yyyy",
}


def to_excel(tables):
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill
    from openpyxl.utils import get_column_letter

    workbook = Workbook()
    workbook.remove(workbook.active)
    bold = Font(bold=True)
    header_fill = PatternFill("solid", fgColor="E8ECF2")

    for table in tables:
        sheet = workbook.create_sheet(table.sheet)
        sheet.append([col.label for col in table.columns])
        for cell in sheet[1]:
            cell.font, cell.fill = bold, header_fill

        rows = table.rows + ([table.totals] if table.totals else [])
        for row in rows:
            sheet.append([float(v) if isinstance(v, Decimal) else v for v in row])
            for cell, col in zip(sheet[sheet.max_row], table.columns):
                if col.kind in EXCEL_FORMATS and not isinstance(cell.value, str):
                    cell.number_format = EXCEL_FORMATS[col.kind]
                elif isinstance(cell.value, str) and cell.value.startswith("="):
                    cell.data_type = "s"  # text that looks like a formula stays text
        if table.totals:
            for cell in sheet[sheet.max_row]:
                cell.font = bold

        sheet.freeze_panes = "A2"
        if table.rows:
            sheet.auto_filter.ref = f"A1:{get_column_letter(len(table.columns))}{len(table.rows) + 1}"
        for index, col in enumerate(table.columns, start=1):
            texts = [col.label] + [display(row[index - 1], col.kind) for row in rows]
            width = max(len(t) for t in texts) + 2
            sheet.column_dimensions[get_column_letter(index)].width = min(max(width, 9), 50)

    out = io.BytesIO()
    workbook.save(out)
    return out.getvalue()
