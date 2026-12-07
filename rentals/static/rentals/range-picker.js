/* One calendar for a booking's pickup and return dates.
 *
 * First click = pickup, second click = return; the days in between are highlighted (and previewed while
 * the mouse moves). The "Pickup" / "Return" boxes above the calendar say which date the next click sets:
 * click "Return" to change only the return date of an existing booking.
 * The dates are written to the hidden pickup_at_date / return_at_date inputs; the times are the lists below.
 * A "change" event on those inputs makes htmx reload the list of free cars.
 */
(function () {
  "use strict";

  const TZ = "Europe/Tirane";
  const DAY = 86400000;
  const SQ = document.documentElement.lang === "sq"; // the EN / SQ switch
  const WEEKDAYS = SQ ? ["Hë", "Ma", "Më", "En", "Pr", "Sh", "Di"] : ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"];
  // Albanian names written out here (not every phone's browser has them), as Django writes them on the pages.
  const SQ_MONTHS = "Janar_Shkurt_Mars_Prill_Maj_Qershor_Korrik_Gusht_Shtator_Tetor_Nëntor_Dhjetor".split("_");
  const SQ_MONTHS_SHORT = "Jan_Shk_Mar_Pri_Maj_Qer_Kor_Gus_Sht_Tet_Nën_Dhj".split("_");
  const SQ_DAYS = "E dielë_E hënë_E martë_E mërkurë_E enjte_E premte_E shtunë".split("_");
  const SQ_DAYS_SHORT = "Die_Hën_Mar_Mër_Enj_Pre_Sht".split("_");

  // Dates are handled as UTC midnights (plain calendar days, no time zone shifts).
  const parse = (s) => (/^\d{4}-\d{2}-\d{2}$/.test(s || "") ? Date.UTC(+s.slice(0, 4), +s.slice(5, 7) - 1, +s.slice(8, 10)) : null);
  const iso = (t) => new Date(t).toISOString().slice(0, 10);
  const firstOfMonth = (t) => { const d = new Date(t); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), 1); };
  const addMonths = (t, n) => { const d = new Date(t); return Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + n, 1); };
  const today = () =>
    parse(new Intl.DateTimeFormat("en-CA", { timeZone: TZ, year: "numeric", month: "2-digit", day: "2-digit" }).format(new Date()));
  const fmt = (options, albanian) =>
    SQ ? { format: (t) => albanian(new Date(t)) } : new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", ...options });
  const monthTitle = fmt({ month: "long", year: "numeric" }, (d) => SQ_MONTHS[d.getUTCMonth()] + " " + d.getUTCFullYear());
  const shortDay = fmt({ weekday: "short", day: "numeric", month: "short" },
    (d) => SQ_DAYS_SHORT[d.getUTCDay()] + " " + d.getUTCDate() + " " + SQ_MONTHS_SHORT[d.getUTCMonth()]);
  const longDay = fmt({ weekday: "long", day: "numeric", month: "long", year: "numeric" },
    (d) => SQ_DAYS[d.getUTCDay()] + ", " + d.getUTCDate() + " " + SQ_MONTHS[d.getUTCMonth()] + " " + d.getUTCFullYear());

  function minutes(time) {
    const m = /^(\d{2}):(\d{2})$/.exec(time || "");
    return m ? +m[1] * 60 + +m[2] : null;
  }

  function lengthText(start, end, pickupTime, returnTime) {
    const p = minutes(pickupTime), r = minutes(returnTime);
    if (start === null || end === null || p === null || r === null) return "";
    const total = (end - start) / 60000 + (r - p);
    if (total <= 0) return gettext("Return must be after pickup");
    const days = Math.floor(total / 1440), hours = Math.floor((total % 1440) / 60), mins = total % 60;
    const parts = [];
    if (days) parts.push(interpolate(ngettext("%s day", "%s days", days), [days]));
    if (hours) parts.push(hours + " " + pgettext("hours, short", "h"));
    if (mins) parts.push(mins + " " + pgettext("minutes, short", "min"));
    return parts.join(" ");
  }

  function init(root) {
    if (root.dataset.ready) return;
    root.dataset.ready = "1";

    const pickup = root.querySelector('input[name="pickup_at_date"]');
    const ret = root.querySelector('input[name="return_at_date"]');
    const pickupTime = root.querySelector('select[name="pickup_at_time"]');
    const returnTime = root.querySelector('select[name="return_at_time"]');
    const calendar = root.querySelector(".range-calendar");
    const chips = { pickup: root.querySelector('[data-part="pickup"]'), return: root.querySelector('[data-part="return"]') };
    const lengthBox = root.querySelector(".range-length");
    const pickupLocked = pickup.disabled;
    const returnLocked = ret.disabled;

    let start = parse(pickup.value);
    let end = parse(ret.value);
    let active = pickupLocked || (start !== null && end === null) ? "return" : "pickup";
    let hover = null;
    let view = firstOfMonth(start ?? today());

    function setActive(part) {
      if ((part === "pickup" && pickupLocked) || (part === "return" && returnLocked)) return;
      active = part;
      const target = part === "pickup" ? start : end ?? start;
      if (target !== null && (target < view || target >= addMonths(view, 2))) view = firstOfMonth(target);
      render();
    }

    function pick(day) {
      if (active === "pickup" && !pickupLocked) {
        start = day;
        if (end !== null && end < day) end = null;
        active = returnLocked ? "pickup" : "return";
      } else if (!returnLocked) {
        if (start === null || day < start) {
          if (pickupLocked) return; // a locked pickup: the return can't go before it
          start = day; // clicked before the pickup: start again from here
          end = null;
          active = "return";
        } else {
          end = day;
          active = pickupLocked ? "return" : "pickup";
        }
      }
      hover = null;
      save();
      render();
    }

    function save() {
      const before = [pickup.value, ret.value];
      if (!pickupLocked) pickup.value = start === null ? "" : iso(start);
      if (!returnLocked) ret.value = end === null ? "" : iso(end);
      if (before[0] !== pickup.value || before[1] !== ret.value) {
        // One event is enough: htmx sends both dates and both times with it.
        (returnLocked ? pickup : ret).dispatchEvent(new Event("change", { bubbles: true }));
      }
    }

    function paint() {
      const previewEnd = end ?? (active === "return" && hover !== null && start !== null && hover >= start ? hover : null);
      calendar.querySelectorAll("button[data-day]").forEach((btn) => {
        const day = +btn.dataset.day;
        btn.classList.toggle("is-start", day === start);
        btn.classList.toggle("is-end", day === end);
        btn.classList.toggle("in-range", start !== null && previewEnd !== null && day > start && day < previewEnd);
        btn.classList.toggle("is-preview", end === null && day === previewEnd);
        btn.setAttribute("aria-pressed", day === start || day === end ? "true" : "false");
      });
      for (const [part, chip] of Object.entries(chips)) {
        const day = part === "pickup" ? start : end;
        const time = (part === "pickup" ? pickupTime : returnTime).value;
        chip.querySelector(".range-chip-value").textContent =
          day === null ? gettext("Choose a date") : shortDay.format(day) + (time ? ", " + time : "");
        chip.classList.toggle("is-active", active === part && !chip.disabled);
        chip.setAttribute("aria-pressed", active === part ? "true" : "false");
      }
      lengthBox.textContent = lengthText(start, end, pickupTime.value, returnTime.value);
    }

    function render() {
      const todayDay = today();
      const months = [view, addMonths(view, 1)].map((first) => {
        const month = document.createElement("div");
        month.className = "range-month";
        const title = document.createElement("div");
        title.className = "range-title";
        title.textContent = monthTitle.format(first);
        const grid = document.createElement("div");
        grid.className = "range-grid";
        WEEKDAYS.forEach((w) => {
          const head = document.createElement("span");
          head.className = "range-weekday";
          head.textContent = w;
          grid.append(head);
        });
        const offset = (new Date(first).getUTCDay() + 6) % 7; // Monday first
        for (let i = 0; i < offset; i++) grid.append(document.createElement("span"));
        for (let day = first; day < addMonths(first, 1); day += DAY) {
          const btn = document.createElement("button");
          btn.type = "button";
          btn.dataset.day = day;
          btn.textContent = new Date(day).getUTCDate();
          btn.setAttribute("aria-label", longDay.format(day));
          if (day === todayDay) btn.classList.add("is-today");
          if (day < todayDay) btn.classList.add("is-past");
          const locked =
            (pickupLocked && returnLocked) || (pickupLocked && start !== null && day < start && active === "return");
          if (locked) btn.disabled = true;
          grid.append(btn);
        }
        month.append(title, grid);
        return month;
      });

      const prev = document.createElement("button");
      prev.type = "button";
      prev.className = "range-nav range-prev";
      prev.setAttribute("aria-label", gettext("Previous month"));
      prev.textContent = "‹";
      const next = document.createElement("button");
      next.type = "button";
      next.className = "range-nav range-next";
      next.setAttribute("aria-label", gettext("Next month"));
      next.textContent = "›";
      const wrap = document.createElement("div");
      wrap.className = "range-months";
      wrap.append(...months);
      calendar.replaceChildren(prev, wrap, next);
      paint();
    }

    calendar.addEventListener("click", (e) => {
      const btn = e.target.closest("button");
      if (!btn || btn.disabled) return;
      if (btn.classList.contains("range-prev")) { view = addMonths(view, -1); render(); }
      else if (btn.classList.contains("range-next")) { view = addMonths(view, 1); render(); }
      else if (btn.dataset.day) pick(+btn.dataset.day);
    });
    calendar.addEventListener("mouseover", (e) => {
      const btn = e.target.closest("button[data-day]");
      const day = btn ? +btn.dataset.day : null;
      if (day !== hover) { hover = day; if (active === "return" && end === null) paint(); }
    });
    calendar.addEventListener("mouseleave", () => { hover = null; paint(); });
    for (const [part, chip] of Object.entries(chips)) chip.addEventListener("click", () => setActive(part));
    // The capture listener in modal.js may fill the return time from the pickup time first.
    [pickupTime, returnTime].forEach((select) => select.addEventListener("change", () => setTimeout(paint)));

    render();
  }

  htmx.onLoad((element) => {
    if (element.matches && element.matches("[data-range]")) init(element);
    element.querySelectorAll && element.querySelectorAll("[data-range]").forEach(init);
  });
})();
