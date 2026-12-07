/* Reservation timeline: cars as rows, time as columns (vis-timeline). */
(function () {
  "use strict";

  const cfg = JSON.parse(document.getElementById("timeline-config").textContent);
  const container = document.getElementById("timeline");
  const { openModal, toast, modal, confirm } = window.RC;
  const MINUTE = 60e3;
  const HOUR = 60 * MINUTE;
  const DAY = 24 * HOUR;
  const ZOOM_DAYS = { day: 1, week: 7, "2weeks": 14, month: 31 };
  const AUTO_REFRESH_MS = 60e3;
  const store = window.localStorage;
  // Phones and tablets: a swipe over a bar scrolls the calendar instead of grabbing the booking.
  const touch = window.matchMedia("(pointer: coarse)").matches;
  const narrow = window.matchMedia("(max-width: 640px)").matches;

  // ---- Language: the page's (EN / SQ switch). Texts come from Django's catalog (gettext). ----

  const LANG = document.documentElement.lang === "sq" ? "sq" : "en";
  if (LANG === "sq" && !vis.moment.locales().includes("sq")) {
    const global = vis.moment.locale();
    vis.moment.defineLocale("sq", {
      months: "Janar_Shkurt_Mars_Prill_Maj_Qershor_Korrik_Gusht_Shtator_Tetor_Nëntor_Dhjetor".split("_"),
      monthsShort: "Jan_Shk_Mar_Pri_Maj_Qer_Kor_Gus_Sht_Tet_Nën_Dhj".split("_"),
      weekdays: "E Diel_E Hënë_E Martë_E Mërkurë_E Enjte_E Premte_E Shtunë".split("_"),
      weekdaysShort: "Die_Hën_Mar_Mër_Enj_Pre_Sht".split("_"),
      weekdaysMin: "D_H_Ma_Më_E_P_Sh".split("_"),
      longDateFormat: {
        LT: "HH:mm", LTS: "HH:mm:ss", L: "DD/MM/YYYY", LL: "D MMMM YYYY",
        LLL: "D MMMM YYYY HH:mm", LLLL: "dddd, D MMMM YYYY HH:mm",
      },
      week: { dow: 1, doy: 4 },
    });
    vis.moment.locale(global); // defineLocale also switches moment's default; keep it as it was
  }
  // vis-timeline's own few words (the "current time" tooltip). Giving `locales` replaces its built-in list,
  // so English must be in it too.
  const VIS_LOCALES = {
    en: { current: "current", time: "time", deleteSelected: "Delete selected" },
    sq: { current: "aktuale", time: "ora", deleteSelected: "Fshi të zgjedhurat" },
  };

  // ---- Time zone: always show Tirana time, whatever the device is set to ----

  const tzParts = new Intl.DateTimeFormat("en-US", {
    timeZone: cfg.timeZone, hourCycle: "h23",
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", second: "2-digit",
  });

  /** Offset of Tirana from UTC in minutes at `date` (60 in winter, 120 in summer). */
  function tzOffset(date) {
    const p = {};
    for (const part of tzParts.formatToParts(date)) p[part.type] = part.value;
    const wallClockAsUtc = Date.UTC(+p.year, +p.month - 1, +p.day, +p.hour, +p.minute, +p.second);
    return Math.round((wallClockAsUtc - Math.floor(date.getTime() / 1000) * 1000) / MINUTE);
  }

  /** moment() in Tirana time; vis-timeline uses this for the axis, snapping and labels. */
  function tzMoment(input) {
    const m = vis.moment(input);
    return m.utcOffset(tzOffset(m.toDate()));
  }

  const fmt = (d) => tzMoment(d).locale(LANG).format("D MMM HH:mm");

  // ---- Data ----

  const groups = new vis.DataSet();
  const items = new vis.DataSet();
  let loaded = null; // {start, end} of what was last fetched
  let requestSeq = 0;
  let dragging = false;
  let lastDragAt = 0; // a click right after a drag or pan is part of that gesture, not a real click

  const state = {
    zoom: store.getItem("tl.zoom") || "week",
    cancelled: store.getItem("tl.cancelled") === "1",
  };
  if (!(state.zoom in ZOOM_DAYS)) state.zoom = "week";

  /** Replace `ds` contents with `rows`, updating in place to avoid flicker. */
  function sync(ds, rows) {
    const keep = new Set(rows.map((r) => r.id));
    ds.remove(ds.getIds().filter((id) => !keep.has(id)));
    ds.update(rows);
  }

  async function load(force) {
    const win = timeline.getWindow();
    if (!force && loaded && win.start >= loaded.start && win.end <= loaded.end) return;
    // Fetch the visible range plus one screen-width either side, so scrolling is smooth.
    const span = win.end - win.start;
    const start = new Date(win.start.getTime() - span);
    const end = new Date(win.end.getTime() + span);
    const params = new URLSearchParams({
      start: start.toISOString(), end: end.toISOString(),
      cancelled: state.cancelled ? "1" : "0",
    });
    const seq = ++requestSeq;
    let data;
    try {
      data = await fetchJson(cfg.dataUrl + "?" + params);
    } catch (err) {
      toast(err.message, "error");
      return;
    }
    if (seq !== requestSeq || dragging) return; // a newer request is on its way, or the user is mid-drag
    sync(groups, data.groups);
    sync(items, data.items);
    loaded = { start, end };
    container.classList.toggle("is-empty", data.groups.length === 0);
  }

  async function fetchJson(url, init) {
    const res = await fetch(url, Object.assign({ headers: { Accept: "application/json" } }, init));
    const type = res.headers.get("Content-Type") || "";
    if (res.redirected || !type.includes("application/json")) {
      // Session expired: the server redirected to the login page.
      window.location.reload();
      throw new Error(gettext("Please log in again."));
    }
    const body = await res.json();
    if (!res.ok) {
      const err = new Error(body.error || gettext("Something went wrong."));
      err.body = body;
      throw err;
    }
    return body;
  }

  function csrfToken() {
    const m = document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/);
    return m ? decodeURIComponent(m[1]) : "";
  }

  // ---- Rendering ----

  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function itemTemplate(item) {
    if (!item || item.customer == null) return "";
    const box = el("div", "res-content");
    box.append(el("strong", null, item.customer), el("span", "res-times", item.pickupLabel + " → " + item.returnLabel));
    const lines = [
      item.customer + (item.phone ? " · " + item.phone : ""),
      item.pickupLabel + " " + item.pickupLocation,
      item.returnLabel + " " + item.returnLocation,
      item.statusLabel + (item.overdue ? " (" + gettext("overdue") + ")" : ""),
    ];
    box.title = lines.join("\n");
    return box;
  }

  function groupTemplate(group) {
    if (!group || group.name == null) return "";
    const box = el("div", "car-label");
    box.append(el("span", "car-name", group.name), el("span", "car-meta", group.plate));
    return box;
  }

  // ---- Dragging (move / resize) ----

  // Drag in half hours, the same steps as the time list in the booking form.
  const snap30 = (date) => new Date(Math.round(date.getTime() / (30 * MINUTE)) * 30 * MINUTE);

  function onMoving(item, callback) {
    dragging = true;
    lastDragAt = Date.now();
    callback(item);
  }

  function carLabel(id) {
    const car = groups.get(id);
    return car ? car.name + " (" + car.plate + ")" : "?";
  }

  /** What a drag changed, as [label, old, new] rows for the confirm dialog. */
  function describeChanges(original, item) {
    const rows = [];
    if (item.group !== original.group) rows.push([gettext("Car"), carLabel(original.group), carLabel(item.group)]);
    if (+new Date(item.start) !== +new Date(original.start)) rows.push([gettext("Pickup"), fmt(original.start), fmt(item.start)]);
    if (+new Date(item.end) !== +new Date(original.end)) rows.push([gettext("Return"), fmt(original.end), fmt(item.end)]);
    return rows;
  }

  async function onMove(item, callback) {
    lastDragAt = Date.now();
    const original = items.get(item.id);
    const changes = describeChanges(original, item);
    if (!changes.length) {
      callback(null); // dropped where it was
      dragging = false;
      return;
    }
    const title = interpolate(gettext("Change %(customer)s's booking?"), { customer: original.customer }, true);
    const sure = await confirm({ title, lines: changes });
    lastDragAt = Date.now(); // the click that closed the dialog isn't a click on the timeline
    if (!sure) {
      callback(null); // snap back
      dragging = false;
      toast(gettext("Not changed."));
      return;
    }
    try {
      const data = await fetchJson(cfg.moveUrl.replace("/0/", "/" + item.id + "/"), {
        method: "POST",
        headers: { Accept: "application/json", "Content-Type": "application/json", "X-CSRFToken": csrfToken() },
        body: JSON.stringify({
          car: item.group,
          start: new Date(item.start).toISOString(),
          end: new Date(item.end).toISOString(),
          version: original.version,
        }),
      });
      callback(null); // let our own update below set the new data (labels, version)
      items.update(data.item);
      toast(gettext("Saved:") + " " + data.item.customer + ", " + data.item.pickupLabel + " → " + data.item.returnLabel);
    } catch (err) {
      callback(null); // snap back
      toast(err.message, "error");
      if (err.body && err.body.stale) load(true);
    } finally {
      dragging = false;
    }
  }

  // ---- Timeline ----

  /** Visible window for a zoom preset around `anchor`: day = that day, longer zooms start the day before. */
  function zoomWindow(name, anchor) {
    const day = tzMoment(anchor).startOf("day");
    const start = name === "day" ? day : day.clone().subtract(1, "day");
    return { start: start.toDate(), end: start.clone().add(ZOOM_DAYS[name], "day").toDate() };
  }

  // Links from search can ask for a date: /?date=2026-12-24 (noon UTC is that same date in Tirana).
  const askedDate = new URLSearchParams(window.location.search).get("date");
  const startAnchor = /^\d{4}-\d{2}-\d{2}$/.test(askedDate || "") ? new Date(askedDate + "T12:00:00Z") : new Date();

  // Passing start/end also stops vis-timeline from zooming to fit all bars on first draw.
  const initialWindow = zoomWindow(state.zoom, startAnchor);

  const timeline = new vis.Timeline(container, items, groups, {
    moment: tzMoment,
    locale: LANG,
    locales: VIS_LOCALES,
    start: initialWindow.start,
    end: initialWindow.end,
    orientation: { axis: "top", item: "top" },
    groupOrder: "order",
    stack: state.cancelled,
    editable: { add: false, updateTime: true, updateGroup: true, remove: false, overrideItems: false },
    // Touch: a bar only drags once it's selected (tapped), so swiping across bars scrolls.
    itemsAlwaysDraggable: touch ? false : { item: true, range: true },
    snap: snap30,
    // Phone: label every day of a week ("Fr 4") instead of every other one.
    maxMinorChars: narrow ? 4 : 7,
    ...(narrow ? { format: { minorLabels: { day: "dd D" } } } : {}),
    zoomMin: 6 * HOUR,
    zoomMax: 92 * DAY,
    zoomKey: "ctrlKey",
    verticalScroll: true,
    horizontalScroll: true,
    horizontalScrollKey: "shiftKey",
    maxHeight: availableHeight(),
    margin: { item: { horizontal: 0, vertical: 6 } },
    showCurrentTime: true,
    showTooltips: false,
    tooltipOnItemUpdateTime: { template: (item) => fmt(item.start) + " → " + fmt(item.end) },
    template: itemTemplate,
    groupTemplate: groupTemplate,
    onMoving: onMoving,
    onMove: onMove,
  });

  function availableHeight() {
    const below = document.body.classList.contains("tl-full") ? 8 : 40; // room for the hint
    return Math.max(300, window.innerHeight - container.getBoundingClientRect().top - below);
  }
  const fitHeight = () => timeline.setOptions({ maxHeight: availableHeight() });
  window.addEventListener("resize", fitHeight);

  let rangeTimer = null;
  timeline.on("rangechange", (props) => {
    if (props.byUser) lastDragAt = Date.now();
  });

  timeline.on("rangechanged", () => {
    clearTimeout(rangeTimer);
    rangeTimer = setTimeout(() => load(false), 150);
  });

  // Clicking a bar opens it. Clicking empty space does nothing: new bookings come from "+ New reservation".
  timeline.on("click", (props) => {
    if (dragging || Date.now() - lastDragAt < 400) return;
    if (props.what === "item" && props.item != null) {
      openModal(cfg.editUrl.replace("/0/", "/" + props.item + "/"));
    }
  });

  // ---- Toolbar ----

  function setZoom(name, anchor) {
    state.zoom = name;
    store.setItem("tl.zoom", name);
    const win = zoomWindow(name, anchor);
    timeline.setWindow(win.start, win.end, { animation: false });
    document.querySelectorAll("[data-zoom]").forEach((b) => b.classList.toggle("active", b.dataset.zoom === name));
  }

  /** The day the current view is "about": its first day (multi-day views also show the day before). */
  function currentAnchor() {
    const start = timeline.getWindow().start.getTime();
    return new Date(state.zoom === "day" ? start + HOUR : start + DAY + HOUR);
  }

  document.querySelectorAll("[data-zoom]").forEach((btn) =>
    btn.addEventListener("click", () => setZoom(btn.dataset.zoom, currentAnchor()))
  );
  document.querySelectorAll("[data-nav]").forEach((btn) =>
    btn.addEventListener("click", () => {
      const w = timeline.getWindow();
      const shift = (w.end - w.start) * Number(btn.dataset.nav);
      timeline.setWindow(w.start.getTime() + shift, w.end.getTime() + shift);
    })
  );
  document.getElementById("today-btn").addEventListener("click", () => setZoom(state.zoom, new Date()));

  const jump = document.getElementById("jump-date");
  jump.addEventListener("change", () => {
    if (jump.value) setZoom(state.zoom, new Date(jump.value + "T12:00:00Z")); // noon UTC is the same date in Tirana
  });

  const cancelledBox = document.getElementById("show-cancelled");
  cancelledBox.checked = state.cancelled;
  cancelledBox.addEventListener("change", () => {
    state.cancelled = cancelledBox.checked;
    store.setItem("tl.cancelled", state.cancelled ? "1" : "0");
    timeline.setOptions({ stack: state.cancelled }); // cancelled bars may overlap live ones
    load(true);
  });

  document.getElementById("new-btn").addEventListener("click", () => openModal(cfg.newUrl));

  // ---- Full screen ----
  // Hides the menu and the hints. Where the browser allows it (computers, Android; not iPhone),
  // the browser's own bars go too. On iPhone, "Add to Home Screen" opens the app without Safari's bars.

  const fsButton = document.getElementById("fullscreen-btn");

  function setFull(on) {
    document.body.classList.toggle("tl-full", on);
    fsButton.setAttribute("aria-pressed", on ? "true" : "false");
    fsButton.title = on ? gettext("Exit full screen") : gettext("Full screen");
    fsButton.querySelector(".fs-label").textContent = fsButton.title;
    requestAnimationFrame(fitHeight);
  }

  fsButton.addEventListener("click", async () => {
    const on = !document.body.classList.contains("tl-full");
    setFull(on);
    try {
      if (on && document.documentElement.requestFullscreen && !document.fullscreenElement) {
        await document.documentElement.requestFullscreen();
      } else if (!on && document.fullscreenElement) {
        await document.exitFullscreen();
      }
    } catch (err) {
      // Not allowed here: the page's own full screen still applies.
    }
  });
  document.addEventListener("fullscreenchange", () => {
    // Left with Esc or the phone's back gesture: leave the page's full screen too.
    if (!document.fullscreenElement && document.body.classList.contains("tl-full")) setFull(false);
    else fitHeight();
  });
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && document.body.classList.contains("tl-full") && !document.fullscreenElement &&
        !document.querySelector("dialog[open]")) {
      setFull(false);
    }
  });

  // Bookings saved or changed in the modal: reload the bars.
  document.body.addEventListener("rc-changed", () => load(true));

  // ---- Start ----

  setZoom(state.zoom, startAnchor);
  load(true);
  // Pick up bookings made by colleagues, and move the "overdue" colouring along.
  setInterval(() => {
    if (!dragging && !modal.open && document.visibilityState === "visible") load(true);
  }, AUTO_REFRESH_MS);
})();
