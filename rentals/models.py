import re

from django.conf import settings
from django.contrib.postgres.constraints import ExclusionConstraint
from django.contrib.postgres.fields import DateTimeRangeField, RangeBoundary, RangeOperators
from django.core.exceptions import ValidationError
from django.db import IntegrityError, models, transaction
from django.db.models import F, Func, Q
from django.utils import timezone
from django.utils.dateformat import format as format_date
from django.utils.translation import gettext_lazy as _
from django.utils.translation import pgettext_lazy

DEFAULT_LOCATION = "Tirana Airport"
OVERLAP_CONSTRAINT = "reservation_no_overlap"
ORDER_CONSTRAINT = "reservation_return_after_pickup"


class TsTzRange(Func):
    """Postgres tstzrange(start, end, bounds) for the exclusion constraint."""

    function = "TSTZRANGE"
    output_field = DateTimeRangeField()


def format_local(dt):
    """'5 Dec 10:00' in Europe/Tirane."""
    return format_date(timezone.localtime(dt), "j M H:i")


class Car(models.Model):
    name = models.CharField(_("name / model"), max_length=100)
    plate = models.CharField(_("plate"), max_length=20, unique=True, help_text=_("Stored in capitals without spaces."))
    display_order = models.PositiveIntegerField(
        _("display order"), default=0, help_text=_("Lower numbers are shown first.")
    )
    is_active = models.BooleanField(
        _("active"), default=True, help_text=_("Inactive cars are hidden from the calendar and availability.")
    )

    class Meta:
        ordering = ["display_order", "name", "plate"]
        verbose_name = _("car")
        verbose_name_plural = _("cars")

    def __str__(self):
        return f"{self.name} ({self.plate})"

    def save(self, *args, **kwargs):
        self.plate = normalize_plate(self.plate)
        super().save(*args, **kwargs)

    def clean(self):
        self.plate = normalize_plate(self.plate)


def normalize_plate(plate):
    return re.sub(r"[\s-]+", "", plate or "").upper()


class Reservation(models.Model):
    class Status(models.TextChoices):
        BOOKED = "booked", _("Booked")
        RENTED = "rented", _("Rented")
        RETURNED = "returned", _("Returned")
        CANCELLED = "cancelled", _("Cancelled")

    car = models.ForeignKey(Car, on_delete=models.PROTECT, related_name="reservations", verbose_name=pgettext_lazy("reservation field", "car"))
    customer_name = models.CharField(_("customer name"), max_length=150)
    phone = models.CharField(_("phone"), max_length=40, blank=True)
    # Digits of `phone` only, kept in sync on save; used for search.
    phone_digits = models.CharField(max_length=40, blank=True, editable=False, db_index=True)
    pickup_at = models.DateTimeField(_("pickup"))
    return_at = models.DateTimeField(_("return"))
    pickup_location = models.CharField(_("pickup location"), max_length=150, default=DEFAULT_LOCATION)
    return_location = models.CharField(_("return location"), max_length=150, default=DEFAULT_LOCATION)
    price = models.DecimalField(_("price"), max_digits=10, decimal_places=2, null=True, blank=True)
    notes = models.TextField(_("notes"), blank=True)
    status = models.CharField(_("status"), max_length=10, choices=Status.choices, default=Status.BOOKED)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        editable=False,
        related_name="+",
        verbose_name=_("created by"),
    )
    created_at = models.DateTimeField(_("created at"), auto_now_add=True)
    updated_at = models.DateTimeField(_("updated at"), auto_now=True)

    class Meta:
        ordering = ["pickup_at"]
        verbose_name = _("reservation")
        verbose_name_plural = _("reservations")
        indexes = [
            models.Index(fields=["pickup_at"]),
            models.Index(fields=["return_at"]),
        ]
        constraints = [
            models.CheckConstraint(condition=Q(return_at__gt=F("pickup_at")), name=ORDER_CONSTRAINT),
            # A car can't have two non-cancelled reservations whose [pickup, return) ranges overlap.
            # '[)' means a return at 10:00 and the next pickup at 10:00 are allowed.
            ExclusionConstraint(
                name=OVERLAP_CONSTRAINT,
                expressions=[
                    (TsTzRange("pickup_at", "return_at", RangeBoundary()), RangeOperators.OVERLAPS),
                    ("car", RangeOperators.EQUAL),
                ],
                condition=~Q(status="cancelled"),
            ),
        ]

    def __str__(self):
        return f"{self.customer_name} – {self.car} – {format_local(self.pickup_at)}"

    # --- validation -------------------------------------------------------

    def conflicts(self):
        """Non-cancelled reservations of the same car that overlap this one."""
        qs = Reservation.objects.filter(
            car_id=self.car_id, pickup_at__lt=self.return_at, return_at__gt=self.pickup_at
        ).exclude(status=self.Status.CANCELLED)
        if self.pk:
            qs = qs.exclude(pk=self.pk)
        return qs.select_related("car")

    def overlap_error(self):
        conflict = self.conflicts().first()
        if conflict is None:
            return ValidationError(_("This car is already booked for that time."), code="overlap")
        return ValidationError(
            _("%(car)s is already booked by %(customer)s, %(start)s – %(end)s."),
            code="overlap",
            params={
                "car": conflict.car,
                "customer": conflict.customer_name,
                "start": format_local(conflict.pickup_at),
                "end": format_local(conflict.return_at),
            },
        )

    def clean(self):
        if self.pickup_at and self.return_at and self.return_at <= self.pickup_at:
            raise ValidationError({"return_at": _("The return must be after the pickup.")}, code="order")
        if (
            self.car_id
            and self.pickup_at
            and self.return_at
            and self.status != self.Status.CANCELLED
            and self.conflicts().exists()
        ):
            raise self.overlap_error()

    def validate_constraints(self, exclude=None):
        # clean() already checks both constraints with friendlier messages, so skip
        # Django's generic duplicate check. The database still enforces them.
        exclude = set(exclude or ()) | {"pickup_at", "return_at"}
        super().validate_constraints(exclude=exclude)

    # --- saving -----------------------------------------------------------

    def save(self, *args, **kwargs):
        self.phone_digits = re.sub(r"\D", "", self.phone or "")
        if kwargs.get("update_fields") is not None and "phone" in kwargs["update_fields"]:
            kwargs["update_fields"] = {*kwargs["update_fields"], "phone_digits"}
        try:
            # Savepoint, so a constraint error doesn't break an outer transaction.
            with transaction.atomic():
                super().save(*args, **kwargs)
        except IntegrityError as exc:
            constraint = getattr(getattr(exc.__cause__, "diag", None), "constraint_name", None)
            if constraint == OVERLAP_CONSTRAINT:
                # Someone else saved an overlapping booking at the same moment.
                raise self.overlap_error() from exc
            if constraint == ORDER_CONSTRAINT:
                raise ValidationError(_("The return must be after the pickup."), code="order") from exc
            raise


class StatusChange(models.Model):
    """Log of status changes; the newest one that isn't undone can be undone."""

    reservation = models.ForeignKey(
        Reservation, on_delete=models.CASCADE, related_name="status_changes", verbose_name=_("reservation")
    )
    from_status = models.CharField(_("from"), max_length=10, choices=Reservation.Status.choices)
    to_status = models.CharField(_("to"), max_length=10, choices=Reservation.Status.choices)
    changed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("changed by"),
    )
    changed_at = models.DateTimeField(_("changed at"), default=timezone.now)
    undone_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
        verbose_name=_("undone by"),
    )
    undone_at = models.DateTimeField(_("undone at"), null=True, blank=True)

    class Meta:
        ordering = ["-changed_at", "-pk"]
        verbose_name = _("status change")
        verbose_name_plural = _("status changes")

    def __str__(self):
        return f"{self.get_from_status_display()} → {self.get_to_status_display()}"
