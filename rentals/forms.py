from datetime import datetime

from django import forms
from django.core.exceptions import ValidationError
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.utils.translation import gettext as _
from django.utils.translation import ngettext

from . import services
from .models import Car, Reservation, format_local

Status = Reservation.Status
DATETIME_LOCAL = "%Y-%m-%dT%H:%M"


class DateTimeSelect(forms.MultiWidget):
    """A hidden date (set by the one-calendar picker, range-picker.js) plus a list of times every 30 minutes.

    Posts name_date + name_time, which are joined back into "YYYY-MM-DDTHH:MM" for the DateTimeField.
    A single combined value under the plain name is still accepted (links, tests).
    A time that isn't on the half hour (e.g. an old booking at 17:49) is added to the list, so editing
    a booking never changes its time by itself.
    """

    template_name = "rentals/widgets/date_time_select.html"
    TIMES = [f"{h:02d}:{m:02d}" for h in range(24) for m in (0, 30)]
    part_labels = ()  # (date, time) names for screen readers, set by the form: "Pickup date", "Pickup time"

    def __init__(self, attrs=None):
        super().__init__({"date": forms.HiddenInput(), "time": forms.Select()}, attrs)

    @staticmethod
    def combine(data, name):
        """The "YYYY-MM-DDTHH:MM" value in `data` (a POST or GET dict), joined from its two parts."""
        day, time = data.get(f"{name}_date"), data.get(f"{name}_time")
        if day is None and time is None:
            return data.get(name)
        if not day and not time:
            return ""
        return f"{day or ''}T{time or ''}"  # half filled in: invalid, but shown back as typed

    def value_from_datadict(self, data, files, name):
        return self.combine(data, name)

    def value_omitted_from_data(self, data, files, name):
        return name not in data and super().value_omitted_from_data(data, files, name)

    def decompress(self, value):
        if not value:
            return [None, None]
        if isinstance(value, datetime):
            if timezone.is_aware(value):
                value = timezone.localtime(value)
            return [value.date().isoformat(), value.strftime("%H:%M")]
        day, _sep, time = str(value).replace(" ", "T", 1).partition("T")
        return [day or None, time[:5] or None]

    def get_context(self, name, value, attrs):
        _day, time = value if isinstance(value, (list, tuple)) else self.decompress(value)
        times = self.TIMES if not time or time in self.TIMES else sorted(self.TIMES + [time])
        self.widgets[1].choices = [("", _("Time"))] + [(t, t) for t in times]
        context = super().get_context(name, value, attrs)
        # Django numbers the parts (id_pickup_at_0, _1); name them like the posted fields instead.
        for index, (suffix, sub) in enumerate(zip(self.widgets_names, context["widget"]["subwidgets"])):
            if sub["attrs"].get("id"):
                sub["attrs"]["id"] = sub["attrs"]["id"].rsplit("_", 1)[0] + suffix
            if self.part_labels:
                sub["attrs"]["aria-label"] = self.part_labels[index]
        return context

    def id_for_label(self, id_):
        return f"{id_}_date" if id_ else id_


class ReservationForm(forms.ModelForm):
    # The `updated_at` the user saw when opening the form, to catch edits made meanwhile.
    version = forms.CharField(widget=forms.HiddenInput, required=False)

    class Meta:
        model = Reservation
        # Dates first: the car list then only offers cars that are free for those dates.
        fields = [
            "pickup_at",
            "return_at",
            "car",
            "customer_name",
            "phone",
            "pickup_location",
            "return_location",
            "price",
            "notes",
        ]
        widgets = {
            "pickup_at": DateTimeSelect(),
            "return_at": DateTimeSelect(),
            "phone": forms.TextInput(attrs={"type": "tel", "autocomplete": "off"}),
            "customer_name": forms.TextInput(attrs={"autocomplete": "off"}),
            "price": forms.NumberInput(attrs={"step": "0.01", "min": "0", "inputmode": "decimal"}),
            "notes": forms.Textarea(attrs={"rows": 2}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        instance = self.instance
        # Active cars, plus the current car even if it was deactivated later.
        cars = Car.objects.filter(is_active=True)
        if instance.pk:
            cars = cars | Car.objects.filter(pk=instance.car_id)
            self.fields["version"].initial = instance.updated_at.isoformat()
        self.fields["car"].queryset = cars.order_by("display_order", "name", "plate")
        for name in ("pickup_at", "return_at"):
            self.fields[name].input_formats = [DATETIME_LOCAL, "%Y-%m-%d %H:%M"]
        self.fields["pickup_at"].widget.part_labels = (_("Pickup date"), _("Pickup time"))
        self.fields["return_at"].widget.part_labels = (_("Return date"), _("Return time"))

        # Same rules as dragging on the timeline: booked and rented can change anything (a rented
        # booking given another car simply moves there entirely); returned and cancelled are locked.
        if instance.pk and instance.status not in (Status.BOOKED, Status.RENTED):
            for name in ("car", "pickup_at", "return_at"):
                self.fields[name].disabled = True

        self.car_summary = ""
        self.car_hint = ""
        self._offer_free_cars_only()

    # --- "dates first, then the free cars" ------------------------------------

    def car_field_url(self):
        """Where the car list is reloaded from when a date changes."""
        url = reverse("reservation_car_field")
        return f"{url}?reservation={self.instance.pk}" if self.instance.pk else url

    def _period(self):
        """The pickup/return currently in the form (posted data, or the initial values)."""
        values = []
        for name in ("pickup_at", "return_at"):
            field = self.fields[name]
            if self.is_bound and not field.disabled:
                try:
                    values.append(field.clean(self[name].data))
                except ValidationError:
                    values.append(None)
            else:
                values.append(self.get_initial_for_field(field, name))
        return values

    def _selected_car_id(self):
        value = self.data.get(self.add_prefix("car")) if self.is_bound else self.get_initial_for_field(self.fields["car"], "car")
        value = getattr(value, "pk", value)
        return int(value) if str(value or "").isdigit() else None

    def _offer_free_cars_only(self):
        """Show only the cars that are free for the chosen dates.

        Validation still accepts any active car: if a car is taken between opening the form and
        saving, the user gets the readable "already booked by ..." message instead of "invalid choice".
        """
        field = self.fields["car"]
        if field.disabled:
            return  # returned / cancelled: the car can't change
        for name in ("pickup_at", "return_at"):
            if not self.fields[name].disabled:
                self.fields[name].widget.attrs.update(
                    {
                        "hx-get": self.car_field_url(),
                        "hx-trigger": "change",
                        "hx-target": "#car-field",
                        "hx-swap": "outerHTML",
                        # Only the dates and the car: customer details stay out of the URL.
                        "hx-include": "#id_pickup_at_date, #id_pickup_at_time, #id_return_at_date, "
                        "#id_return_at_time, #id_car",
                    }
                )

        start, end = self._period()
        if start is None or end is None:
            field.widget.choices = [("", _("Pick the pickup and return first"))]
            field.widget.attrs["disabled"] = True
            return
        if end <= start:
            field.widget.choices = [("", _("The return must be after the pickup"))]
            field.widget.attrs["disabled"] = True
            return

        result = services.availability(start, end, exclude_reservation_id=self.instance.pk)
        total = len(result.free) + len(result.busy)
        not_back = " – " + _("not back yet")
        free = [(car.pk, f"{car.name} ({car.plate})" + (not_back if car.not_back else "")) for car in result.free]
        if free:
            field.widget.choices = [("", _("Choose a car (%(free)d free)") % {"free": len(free)})] + free
        else:
            field.widget.choices = [("", _("No car is free for these dates"))]
        self.car_summary = ngettext(
            "%(free)d of %(total)d car free for these dates",
            "%(free)d of %(total)d cars free for these dates",
            total,
        ) % {"free": len(result.free), "total": total}

        selected = self._selected_car_id()
        busy = {car.pk: (car, conflicts) for car, conflicts in result.busy}
        if selected in busy:
            car, conflicts = busy[selected]
            other = conflicts[0]
            self.car_hint = _(
                "%(car)s is booked then by %(customer)s, %(start)s – %(end)s. Choose another car or change the dates."
            ) % {
                "car": f"{car.name} ({car.plate})",
                "customer": other.customer_name,
                "start": format_local(other.pickup_at),
                "end": format_local(other.return_at),
            }

    @property
    def detail_fields(self):
        """Everything after the dates and the car."""
        return [self[name] for name in self.fields if name not in ("pickup_at", "return_at", "car", "version")]

    @property
    def locked_note(self):
        status = self.instance.status if self.instance.pk else Status.BOOKED
        if status in (Status.RETURNED, Status.CANCELLED):
            if status == Status.RETURNED:
                return _("This reservation is returned: car and dates are locked.")
            return _("This reservation is cancelled: car and dates are locked.")
        return ""

    def clean(self):
        cleaned = super().clean()
        version = cleaned.get("version")
        if self.instance.pk and version:
            seen = parse_datetime(version)
            if seen != self.instance.updated_at:
                raise ValidationError(
                    _(
                        "Someone else changed this reservation while you had it open. "
                        "Close this window and open it again to see their changes."
                    )
                )
        return cleaned
