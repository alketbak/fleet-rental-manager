from django.contrib.postgres.operations import UnaccentExtension
from django.db import migrations


class Migration(migrations.Migration):
    """Lets name search ignore accents (ë, ç, ü...)."""

    dependencies = [("rentals", "0001_initial")]

    operations = [UnaccentExtension()]
