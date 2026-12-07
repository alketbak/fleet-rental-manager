from django.urls import path, register_converter

from . import views
from .converters import DateConverter

register_converter(DateConverter, "date")

urlpatterns = [
    path("", views.timeline, name="timeline"),
    path("day/", views.daily, name="daily"),
    path("day/<date:day>/", views.daily, name="daily_day"),
    path("search/", views.search, name="search"),
    path("availability/", views.availability, name="availability"),
    path("reports/", views.reports_page, name="reports"),
    path("reports/download/", views.reports_download, name="reports_download"),
    path("api/timeline/", views.timeline_data, name="timeline_data"),
    path("reservations/", views.reservation_list, name="reservations"),
    path("reservations/new/", views.reservation_create, name="reservation_create"),
    path("reservations/car-field/", views.reservation_car_field, name="reservation_car_field"),
    path("reservations/<int:pk>/", views.reservation_edit, name="reservation_edit"),
    path("reservations/<int:pk>/move/", views.reservation_move, name="reservation_move"),
    path("reservations/<int:pk>/status/", views.reservation_status, name="reservation_status"),
    path("reservations/<int:pk>/undo/", views.reservation_undo, name="reservation_undo"),
]
