import tempfile
from io import StringIO

from django.core.management import CommandError, call_command
from django.test import TestCase

from rentals.management.commands.import_cars import tidy
from rentals.models import Car

HEADER = '"Unique Id","Id","Brand","Mark","Group","Registration Number","Status","Price"\n'


def export(*rows):
    """A RentSyst-style CSV file with the given (id, brand, mark, plate) rows."""
    body = "".join(f'"9{i}","{i}","{brand}","{mark}","Economy","{plate}","active","Day: 35"\n' for i, brand, mark, plate in rows)
    f = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False, encoding="utf-8")
    f.write(HEADER + body + '"","","","","","","",""\n')
    f.close()
    return f.name


def run(path, *args):
    out = StringIO()
    call_command("import_cars", path, *args, stdout=out)
    return out.getvalue()


class ImportCarsTests(TestCase):
    def test_tidy_names(self):
        self.assertEqual(tidy("SKODA SCALA"), "Skoda Scala")
        self.assertEqual(tidy("DACIA Sandero Stepway"), "Dacia Sandero Stepway")
        self.assertEqual(tidy("VW GOLF"), "VW Golf")

    def test_imports_name_and_plate_only(self):
        path = export((2, "SKODA", "FABIA", "CD 123-EF"), (1, "FORD", "TOURNEO CUSTOM", "CD456GH"))
        self.assertIn("2 added", run(path))
        cars = list(Car.objects.values_list("display_order", "plate", "name", "is_active"))
        self.assertEqual(cars, [(10, "CD456GH", "Ford Tourneo Custom", True), (20, "CD123EF", "Skoda Fabia", True)])

    def test_running_twice_updates_instead_of_duplicating(self):
        run(export((1, "SKODA", "FABIA", "CD123EF")))
        out = run(export((1, "SKODA", "SCALA", "CD123EF")))
        self.assertIn("0 added, 1 updated", out)
        self.assertEqual(list(Car.objects.values_list("plate", "name")), [("CD123EF", "Skoda Scala")])

    def test_dry_run_saves_nothing(self):
        self.assertIn("Dry run", run(export((1, "SKODA", "FABIA", "CD123EF")), "--dry-run"))
        self.assertFalse(Car.objects.exists())

    def test_rejects_other_files(self):
        f = tempfile.NamedTemporaryFile("w", suffix=".csv", delete=False)
        f.write("name,plate\nPolo,AA101AA\n")
        f.close()
        with self.assertRaisesMessage(CommandError, "missing column(s) Brand, Mark, Registration Number"):
            run(f.name)

    def test_rejects_duplicate_plates(self):
        with self.assertRaisesMessage(CommandError, "CD123EF"):
            run(export((1, "SKODA", "FABIA", "CD123EF"), (2, "SKODA", "SCALA", "CD123EF")))
        self.assertFalse(Car.objects.exists())
