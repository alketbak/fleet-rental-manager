import re

from django import template
from django.utils.translation import pgettext

register = template.Library()


@register.filter
def tel(phone):
    """'+355 69 111 2233' → '+355691112233' for tel: links."""
    phone = (phone or "").strip()
    return ("+" if phone.startswith("+") else "") + re.sub(r"\D", "", phone)


@register.filter
def duration(delta):
    """timedelta → '2 d 3 h', '5 h 10 min' or '25 min' (Albanian: '2 ditë 3 orë')."""
    if delta is None:
        return ""
    d, h, m = pgettext("days, short", "d"), pgettext("hours, short", "h"), pgettext("minutes, short", "min")
    minutes = max(0, int(delta.total_seconds() // 60))
    days, rest = divmod(minutes, 24 * 60)
    hours, mins = divmod(rest, 60)
    if days:
        return f"{days} {d} {hours} {h}" if hours else f"{days} {d}"
    if hours:
        return f"{hours} {h} {mins} {m}" if mins else f"{hours} {h}"
    return f"{mins} {m}"
