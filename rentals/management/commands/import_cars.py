"""Import cars from a RentSyst vehicle export (CSV).

Only three columns are used: Brand + Mark become the car's name ("Skoda Scala"), and Registration Number
becomes the plate. The RentSyst "Id" sets the display order, so the cars are listed in the same order.
A plate that already exists is updated, not duplicated, so running it twice is safe.

    python manage.py import_cars vehicles.csv
    cat vehicle.csv | docker compose exec -T web python manage.py import_cars -     # from your own machine
"""

import csv
import io
import sys

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction

from rentals.models import Car, normalize_plate

REQUIRED = ("Brand", "Mark", "Registration Number")


def tidy(text):
    """'SKODA' -> 'Skoda', 'Sandero Stepway' stays; acronyms of up to 3 letters (BMW, VW) stay in capitals."""
    words = []
    for word in text.split():
        words.append(word if len(word) <= 3 and word.isupper() else word.capitalize())
    return " ".join(words)


class Command(BaseCommand):
    help = "Add or update cars from a RentSyst vehicle CSV export (Brand, Mark, Registration Number)."

    def add_arguments(self, parser):
        parser.add_argument("csv_file", help="Path to the CSV file, or - to read it from standard input.")
        parser.add_argument("--dry-run", action="store_true", help="Only show what would change.")

    def handle(self, csv_file, dry_run=False, **options):
        if csv_file == "-":
            text = sys.stdin.read()
        else:
            try:
                with open(csv_file, encoding="utf-8-sig") as f:
                    text = f.read()
            except OSError as exc:
                raise CommandError(f"Can't read {csv_file}: {exc.strerror}") from exc

        reader = csv.DictReader(io.StringIO(text.lstrip("﻿")))
        missing = [c for c in REQUIRED if c not in (reader.fieldnames or [])]
        if missing:
            raise CommandError(f"Not a RentSyst vehicle export: missing column(s) {', '.join(missing)}.")

        rows = []
        for line, row in enumerate(reader, start=2):
            plate = normalize_plate(row["Registration Number"])
            if not plate:
                continue  # blank line at the end of the export
            name = tidy(f"{row['Brand']} {row['Mark']}")
            if not name:
                raise CommandError(f"Line {line}: {plate} has no brand or mark.")
            order = int(row["Id"]) * 10 if (row.get("Id") or "").isdigit() else 0
            rows.append((plate, name, order))

        plates = [plate for plate, _, _ in rows]
        duplicates = sorted({p for p in plates if plates.count(p) > 1})
        if duplicates:
            raise CommandError(f"The same registration number appears twice: {', '.join(duplicates)}.")

        added = updated = unchanged = 0
        with transaction.atomic():
            for plate, name, order in rows:
                car = Car.objects.filter(plate=plate).first()
                if car is None:
                    self.stdout.write(f"  add     {plate:<10} {name}")
                    if not dry_run:
                        Car.objects.create(plate=plate, name=name, display_order=order)
                    added += 1
                elif (car.name, car.display_order) != (name, order):
                    self.stdout.write(f"  update  {plate:<10} {car.name} -> {name}")
                    if not dry_run:
                        car.name, car.display_order = name, order
                        car.save(update_fields=["name", "display_order"])
                    updated += 1
                else:
                    unchanged += 1
            if dry_run:
                transaction.set_rollback(True)

        prefix = "Dry run, nothing saved: would have " if dry_run else ""
        self.stdout.write(
            self.style.SUCCESS(f"{prefix}{added} added, {updated} updated, {unchanged} already up to date.")
        )
