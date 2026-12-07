from datetime import date, datetime, time, timedelta
from datetime import timezone as dt_timezone

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from rentals.models import Reservation, StatusChange
from rentals.services import change_status, daily_plan, day_bounds

from .factories import dt, make_car, make_reservation

Status = Reservation.Status
DAY = date(2026, 12, 5)


def ids(reservations):
    return [r.pk for r in reservations]


class DayBoundsTests(TestCase):
    def test_normal_day_is_local_midnight_to_midnight(self):
        start, end = day_bounds(DAY)
        self.assertEqual(start, dt(5, 0))
        self.assertEqual(end, dt(6, 0))

    def test_dst_days(self):
        def real_length(day):
            start, end = day_bounds(day)
            # Subtracting two Tirana-time datetimes uses wall-clock time; compare real instants instead.
            return end.astimezone(dt_timezone.utc) - start.astimezone(dt_timezone.utc)

        self.assertEqual(real_length(date(2026, 3, 29)), timedelta(hours=23))  # clocks go forward
        self.assertEqual(real_length(date(2026, 10, 25)), timedelta(hours=25))  # clocks go back


class DailyPlanQueryTests(TestCase):
    def setUp(self):
        self.polo = make_car(plate="AA001AA", name="VW Polo")
        self.golf = make_car(plate="AA002AA", name="VW Golf")
        self.now = dt(5, 12)

    def plan(self, day=DAY):
        return daily_plan(day, now=self.now)

    def test_pickups_are_on_that_local_day_sorted_by_time(self):
        late = make_reservation(self.polo, dt(5, 18), dt(7, 10))
        early = make_reservation(self.golf, dt(5, 8), dt(6, 10))
        midnight = make_reservation(self.golf, dt(5, 0), dt(5, 8))  # local midnight belongs to the 5th
        make_reservation(self.polo, dt(4, 9), dt(5, 9))  # previous day
        make_reservation(make_car(plate="CC003CC"), dt(6, 0), dt(6, 9))  # next local midnight is the 6th
        self.assertEqual(ids(self.plan().pickups), [midnight.pk, early.pk, late.pk])

    def test_utc_vs_local_day(self):
        # 23:30 UTC on the 4th is 00:30 on the 5th in Tirana.
        r = make_reservation(
            self.polo, datetime(2026, 12, 4, 23, 30, tzinfo=dt_timezone.utc), dt(6, 10)
        )
        self.assertEqual(ids(self.plan().pickups), [r.pk])
        self.assertEqual(ids(self.plan(date(2026, 12, 4)).pickups), [])

    def test_returns_are_on_that_local_day_sorted_by_time(self):
        a = make_reservation(self.polo, dt(1, 10), dt(5, 17))
        b = make_reservation(self.golf, dt(2, 10), dt(5, 9))
        make_reservation(self.golf, dt(5, 10), dt(6, 10))  # returns tomorrow
        self.assertEqual(ids(self.plan().returns), [b.pk, a.pk])

    def test_cancelled_are_excluded_other_statuses_included(self):
        booked = make_reservation(self.polo, dt(5, 8), dt(5, 10))
        rented = make_reservation(self.polo, dt(5, 10), dt(5, 12))
        change_status(rented, Status.RENTED)
        returned = make_reservation(self.polo, dt(5, 12), dt(5, 14))
        change_status(returned, Status.RENTED)
        change_status(returned, Status.RETURNED)
        cancelled = make_reservation(self.golf, dt(5, 9), dt(5, 11))
        change_status(cancelled, Status.CANCELLED)
        plan = self.plan()
        self.assertEqual(ids(plan.pickups), [booked.pk, rented.pk, returned.pk])
        self.assertEqual(ids(plan.returns), [booked.pk, rented.pk, returned.pk])

    def test_overdue_is_rented_past_return_on_any_day(self):
        long_ago = make_reservation(self.polo, dt(1, 10), dt(3, 10))
        this_morning = make_reservation(self.golf, dt(2, 10), dt(5, 9))
        not_yet = make_reservation(self.polo, dt(4, 10), dt(5, 15))
        no_show = make_reservation(make_car(plate="CC003CC"), dt(3, 10), dt(4, 10))  # booked, never picked up
        returned = make_reservation(self.golf, dt(1, 10), dt(2, 10))
        for r in (long_ago, this_morning, not_yet, returned):
            change_status(r, Status.RENTED)
        change_status(returned, Status.RETURNED)

        plan = self.plan()
        self.assertEqual(ids(plan.overdue), [long_ago.pk, this_morning.pk])
        self.assertNotIn(no_show.pk, ids(plan.overdue))
        self.assertEqual(plan.overdue[0].late_by, timedelta(days=2, hours=2))
        # Overdue doesn't depend on the day being viewed.
        self.assertEqual(ids(self.plan(date(2026, 12, 20)).overdue), [long_ago.pk, this_morning.pk])
        # An overdue car due back today is flagged in today's returns too.
        today_return = next(r for r in plan.returns if r.pk == this_morning.pk)
        self.assertEqual(today_return.late_by, timedelta(hours=3))

    def test_missed_pickup_flag(self):
        missed = make_reservation(self.polo, dt(5, 9), dt(6, 9))
        upcoming = make_reservation(self.golf, dt(5, 15), dt(6, 9))
        flags = {r.pk: r.pickup_missed for r in self.plan().pickups}
        self.assertEqual(flags, {missed.pk: True, upcoming.pk: False})

    def test_pickup_warns_when_car_is_still_out(self):
        previous = make_reservation(self.polo, dt(1, 10), dt(5, 9), customer="Arben Hoxha")
        change_status(previous, Status.RENTED)
        blocked = make_reservation(self.polo, dt(5, 10), dt(7, 10))
        free = make_reservation(self.golf, dt(5, 11), dt(7, 10))
        warnings = {r.pk: r.car_still_out for r in self.plan().pickups}
        self.assertEqual(warnings, {blocked.pk: previous, free.pk: None})
        # Once the car is back, the warning goes away.
        change_status(previous, Status.RETURNED)
        self.assertIsNone(self.plan().pickups[0].car_still_out)

    def test_undo_offered_only_for_recent_change_that_set_current_status(self):
        r = make_reservation(self.polo, dt(5, 10), dt(6, 10))
        change_status(r, Status.RENTED)
        StatusChange.objects.update(changed_at=self.now - timedelta(minutes=5))
        self.assertIsNotNone(self.plan().pickups[0].undo_change)
        self.now += timedelta(hours=1)  # outside the undo window
        self.assertIsNone(self.plan().pickups[0].undo_change)

    def test_query_count_does_not_grow_with_rows(self):
        def count_queries():
            with CaptureQueriesContext(connection) as ctx:
                self.plan()
            return len(ctx.captured_queries)

        make_reservation(make_car(plate="QQ0QQ"), dt(5, 10), dt(5, 11))
        one_row = count_queries()
        for i in range(1, 6):
            make_reservation(make_car(plate=f"QQ{i}QQ"), dt(5, 10), dt(5, 11))
        self.assertEqual(count_queries(), one_row)


class DailyViewTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user("staff")
        self.client.force_login(self.user)
        self.car = make_car()
        self.today = timezone.localdate()

    def at(self, days, hour):
        return timezone.make_aware(datetime.combine(self.today + timedelta(days=days), time(hour)))

    def test_requires_login(self):
        self.client.logout()
        response = self.client.get(reverse("daily"))
        self.assertEqual(response.status_code, 302)

    def test_defaults_to_today(self):
        response = self.client.get(reverse("daily"))
        self.assertEqual(response.context["day"], self.today)
        self.assertContains(response, "Today")

    def test_date_picker_redirects_and_bad_dates_404(self):
        response = self.client.get(reverse("daily"), {"date": "2026-12-24"})
        self.assertRedirects(response, "/day/2026-12-24/")
        self.assertEqual(self.client.get("/day/2026-13-45/").status_code, 404)
        self.assertEqual(self.client.get(reverse("daily"), {"date": "nonsense"}).status_code, 200)

    def test_lists_show_phone_link_and_buttons(self):
        make_reservation(self.car, self.at(0, 23), self.at(2, 10), customer="Marco Rossi", phone="+39 333 123 4567")
        response = self.client.get(reverse("daily"))
        self.assertContains(response, 'href="tel:+393331234567"')
        self.assertContains(response, "Mark rented")
        self.assertContains(response, "Marco Rossi")

    def test_mark_rented_from_daily_plan_rerenders_plan_with_undo(self):
        r = make_reservation(self.car, self.at(0, 23), self.at(2, 10), customer="Marco Rossi")
        response = self.client.post(
            reverse("reservation_status", args=[r.pk]), {"to": "rented", "day": self.today.isoformat()}
        )
        self.assertTemplateUsed(response, "rentals/_daily_plan.html")
        self.assertContains(response, 'id="plan"')
        self.assertContains(response, "Marco Rossi: Marked rented.")
        self.assertContains(response, "Undo “Booked → Rented”")
        self.assertNotContains(response, "Mark rented</button>")
        r.refresh_from_db()
        self.assertEqual(r.status, Status.RENTED)

        response = self.client.post(reverse("reservation_undo", args=[r.pk]), {"day": self.today.isoformat()})
        self.assertContains(response, "Marco Rossi: Undone: back to booked.")
        self.assertContains(response, "Mark rented")

    def test_invalid_transition_shows_error_in_plan(self):
        r = make_reservation(self.car, self.at(0, 23), self.at(2, 10))
        response = self.client.post(
            reverse("reservation_status", args=[r.pk]), {"to": "returned", "day": self.today.isoformat()}
        )
        self.assertContains(response, "can&#x27;t be marked returned")

    def test_overdue_section(self):
        r = make_reservation(self.car, self.at(-5, 10), self.at(-1, 10), customer="Late Larry")
        change_status(r, Status.RENTED)
        response = self.client.get(reverse("daily_day", args=[self.today + timedelta(days=3)]))
        self.assertContains(response, "Overdue")
        self.assertContains(response, "Late Larry")
        self.assertContains(response, "Mark returned")

    def test_htmx_refresh_returns_only_the_plan(self):
        response = self.client.get(reverse("daily"), headers={"HX-Request": "true"})
        self.assertTemplateUsed(response, "rentals/_daily_plan.html")
        self.assertTemplateNotUsed(response, "rentals/daily.html")
