"""Fill an empty database with demo cars and reservations around today."""

from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from rentals.models import Car, Reservation
from rentals.services import change_status

CARS = [
    ("VW Polo", "AA101AA"),
    ("Toyota Yaris", "AA102AA"),
    ("Fiat Panda", "AA103AA"),
    ("VW Golf", "AA201AA"),
    ("Skoda Octavia", "AA202AA"),
    ("Dacia Duster", "AA301AA"),
    ("Toyota RAV4", "AA302AA"),
    ("Mercedes Vito", "AA401AA"),
]

CUSTOMERS = [
    ("Arben Hoxha", "+355 69 111 2233"),
    ("Elira Shehu", "+355 68 222 3344"),
    ("Marco Rossi", "+39 333 123 4567"),
    ("Anna Müller", "+49 151 2345 6789"),
    ("Dritan Kola", "+355 67 333 4455"),
    ("Sara Leka", "+355 69 444 5566"),
]


class Command(BaseCommand):
    help = "Create demo cars and reservations (only on an empty database)."

    @transaction.atomic
    def handle(self, *args, **options):
        if Car.objects.exists() or Reservation.objects.exists():
            raise CommandError("The database already has cars or reservations; not adding demo data.")

        cars = [
            Car.objects.create(name=name, plate=plate, display_order=i * 10) for i, (name, plate) in enumerate(CARS)
        ]

        today = timezone.localdate()

        def at(day_offset, hour, minute=0):
            return timezone.make_aware(datetime.combine(today + timedelta(days=day_offset), time(hour, minute)))

        # (car index, customer index, pickup day, pickup hour, return day, return hour, status)
        plan = [
            (0, 0, -3, 10, 0, 10, "rented"),     # returns today
            (0, 1, 0, 10, 4, 18, "booked"),      # back-to-back pickup at 10:00
            (1, 2, -1, 14, 3, 9, "rented"),
            (2, 3, 0, 16, 7, 12, "booked"),      # pickup today
            (3, 4, -6, 9, -1, 9, "rented"),      # overdue (should have returned yesterday)
            (4, 5, -5, 11, -2, 11, "returned"),
            (4, 0, 2, 8, 9, 8, "booked"),
            (5, 1, 1, 12, 5, 12, "booked"),
            (6, 2, -2, 18, 6, 18, "rented"),
            (7, 3, 3, 10, 10, 10, "booked"),
            (7, 4, 0, 13, 2, 13, "cancelled"),
        ]
        for car_i, cust_i, p_day, p_hour, r_day, r_hour, status in plan:
            name, phone = CUSTOMERS[cust_i]
            reservation = Reservation.objects.create(
                car=cars[car_i],
                customer_name=name,
                phone=phone,
                pickup_at=at(p_day, p_hour),
                return_at=at(r_day, r_hour),
                price=Decimal(35 * (r_day - p_day)),
            )
            path = {"rented": ["rented"], "returned": ["rented", "returned"], "cancelled": ["cancelled"]}
            for step in path.get(status, []):
                change_status(reservation, step)

        self.stdout.write(self.style.SUCCESS(f"Created {len(cars)} cars and {len(plan)} reservations."))
