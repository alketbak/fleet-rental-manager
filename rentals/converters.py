from datetime import date


class DateConverter:
    """URL part like 2026-12-04."""

    regex = r"\d{4}-\d{2}-\d{2}"

    def to_python(self, value):
        return date.fromisoformat(value)  # ValueError → 404

    def to_url(self, value):
        return value if isinstance(value, str) else value.isoformat()
