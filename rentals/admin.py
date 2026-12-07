from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.utils.translation import gettext as _
from django.utils.translation import gettext_lazy, ngettext

from . import services
from .models import Car, Reservation, StatusChange


@admin.register(Car)
class CarAdmin(admin.ModelAdmin):
    list_display = ["name", "plate", "display_order", "is_active"]
    list_editable = ["display_order", "is_active"]
    list_filter = ["is_active"]
    search_fields = ["name", "plate"]


class StatusChangeInline(admin.TabularInline):
    model = StatusChange
    fields = ["changed_at", "from_status", "to_status", "changed_by", "undone_at", "undone_by"]
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


def _status_action(to_status, description, done_message):
    def action(modeladmin, request, queryset):
        done = 0
        for reservation in queryset:
            try:
                services.change_status(reservation, to_status, request.user)
                done += 1
            except ValidationError as exc:
                modeladmin.message_user(request, f"{reservation}: {' '.join(exc.messages)}", messages.ERROR)
        if done:
            modeladmin.message_user(request, done_message(done) % {"n": done}, messages.SUCCESS)

    action.__name__ = f"mark_{to_status}"
    action.short_description = description
    return action


@admin.register(Reservation)
class ReservationAdmin(admin.ModelAdmin):
    list_display = ["customer_name", "phone", "car", "pickup_at", "return_at", "status", "price"]
    list_filter = ["status", "car"]
    search_fields = ["customer_name", "phone", "phone_digits", "car__plate", "car__name"]
    date_hierarchy = "pickup_at"
    list_select_related = ["car"]
    autocomplete_fields = ["car"]
    readonly_fields = ["status", "created_by", "created_at", "updated_at"]
    fieldsets = [
        (None, {"fields": ["car", "customer_name", "phone"]}),
        (gettext_lazy("Dates and places"), {"fields": [("pickup_at", "pickup_location"), ("return_at", "return_location")]}),
        (None, {"fields": ["price", "notes"]}),
        (gettext_lazy("Status"), {"fields": ["status", "created_by", "created_at", "updated_at"]}),
    ]
    inlines = [StatusChangeInline]
    actions = [
        _status_action(
            Reservation.Status.RENTED,
            gettext_lazy("Mark selected as rented"),
            lambda n: ngettext("%(n)d reservation marked rented.", "%(n)d reservations marked rented.", n),
        ),
        _status_action(
            Reservation.Status.RETURNED,
            gettext_lazy("Mark selected as returned"),
            lambda n: ngettext("%(n)d reservation marked returned.", "%(n)d reservations marked returned.", n),
        ),
        _status_action(
            Reservation.Status.CANCELLED,
            gettext_lazy("Mark selected as cancelled"),
            lambda n: ngettext("%(n)d reservation marked cancelled.", "%(n)d reservations marked cancelled.", n),
        ),
        "undo_last_status_change",
    ]

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)

    @admin.action(description=gettext_lazy("Undo the last status change of selected"))
    def undo_last_status_change(self, request, queryset):
        done = 0
        for reservation in queryset:
            try:
                services.undo_last_status_change(reservation, request.user)
                done += 1
            except ValidationError as exc:
                self.message_user(request, f"{reservation}: {' '.join(exc.messages)}", messages.ERROR)
        if done:
            message = ngettext(
                "Undid the last status change of %(n)d reservation.",
                "Undid the last status change of %(n)d reservations.",
                done,
            )
            self.message_user(request, message % {"n": done}, messages.SUCCESS)
