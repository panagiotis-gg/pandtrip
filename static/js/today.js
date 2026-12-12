// The travel-day screen. Everything here is drawn from the phone's own copy of the trips, so it
// works the same with or without a connection. Changes are shown at once and sent when possible.
(() => {
  "use strict";

  const root = document.getElementById("today");
  if (!root) return;
  const store = window.travelStore;
  const sync = window.travelSync;
  const logic = window.travelLogic;
  const t = JSON.parse(document.getElementById("today-text").textContent);
  // The order of the place sections, the same as on the Places tab.
  const CATEGORIES = ["eat", "see", "museum", "nature", "shop", "other"];
  const decimal = t.decimal_separator || ".";
  let chosen = null;
  let snapshotTrips = [];
  let here = null;
  const NEAR_METRES = 1500;

  // Small helpers that build elements with text only, so nothing from data is read as HTML.
  const el = (tag, attrs = {}, ...children) => {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(attrs)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === "class") node.className = value;
      else if (key === "text") node.textContent = value;
      else if (key.startsWith("on")) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? "" : value);
    }
    for (const child of children.flat()) if (child) node.append(child);
    return node;
  };
  const icon = (paths, className = "") => {
    const ns = "http://www.w3.org/2000/svg";
    const svg = document.createElementNS(ns, "svg");
    svg.setAttribute("viewBox", "0 0 24 24");
    svg.setAttribute("aria-hidden", "true");
    if (className) svg.setAttribute("class", className);
    for (const d of paths) {
      const path = document.createElementNS(ns, "path");
      path.setAttribute("d", d);
      svg.append(path);
    }
    return svg;
  };
  const personIcon = () => icon(["M12 12a4 4 0 1 0 0-8 4 4 0 0 0 0 8z", "M4 21a8 8 0 0 1 16 0"], "app-avatar-icon");
  // The day's forecast, filled in when it arrives; nothing shows offline without a kept answer.
  const weatherLine = (day) => {
    const node = el("span", { class: "app-weather", hidden: true });
    if (day.weather && window.appWeather) {
      window.appWeather.day(day.weather, day.date).then((found) => window.appWeather.render(node, found, { outdoor: day.weather.outdoor }));
    }
    return node;
  };
  // A screen part with nothing in it yet: a picture, a short line, and the one thing to do next.
  const emptyState = (icon, text, url, label) =>
    el(
      "div",
      { class: "app-empty-state" },
      el("span", { class: "app-empty-icon", "aria-hidden": "true", text: icon }),
      el("p", { class: "app-empty-text", text }),
      url ? el("a", { class: "btn btn-primary app-empty-action", href: url, text: label }) : null,
    );
  const link = (href, text) => el("a", { class: "app-tap-link", href, rel: "noopener", target: "_blank", text });
  const fill = (template, values) =>
    template.replace(/%\((\w+)\)s/g, (_match, name) => (name in values ? values[name] : ""));

  const localDate = (date = new Date()) => {
    const offset = date.getTimezoneOffset() * 60000;
    return new Date(date.getTime() - offset).toISOString().slice(0, 10);
  };
  const dayTitle = (iso) =>
    new Date(`${iso}T12:00:00`).toLocaleDateString(t.language, {
      weekday: "long",
      day: "numeric",
      month: "long",
    });
  const clock = (iso) =>
    new Date(iso).toLocaleTimeString(t.language, { hour: "2-digit", minute: "2-digit" });

  // Status: connection, changes waiting, and when the copy was last refreshed.
  function statusBar(snapshot, waiting) {
    const lines = [];
    if (!sync.reachable()) {
      lines.push(
        snapshot && snapshot.synced_at
          ? fill(t.offline_since, { time: clock(snapshot.synced_at) })
          : t.offline,
      );
    }
    if (waiting) lines.push(fill(waiting === 1 ? t.waiting_one : t.waiting_many, { count: waiting }));
    if (!lines.length) return null;
    return el("div", { class: "alert alert-warning", role: "status" }, ...lines.map((line) => el("div", { text: line })));
  }

  // Changes the server couldn't apply, because someone changed the same thing elsewhere.
  function conflictList(conflicts) {
    if (!conflicts.length) return null;
    return el(
      "section",
      { class: "app-card mb-3", "aria-labelledby": "conflicts-title" },
      el("h2", { class: "h6 mt-0", id: "conflicts-title", text: t.conflicts_title }),
      conflicts.map((entry) =>
        el(
          "div",
          { class: "app-conflict" },
          el("p", { class: "mb-2", text: entry.status === "rejected" ? entry.message : t.conflict_text }),
          el("p", { class: "small text-body-secondary mb-2", text: [entry.op.name, describe(entry.op)].filter(Boolean).join(": ") }),
          el(
            "div",
            { class: "d-flex gap-2" },
            entry.status === "conflict"
              ? el("button", {
                  class: "btn btn-sm btn-primary",
                  type: "button",
                  text: t.keep_mine,
                  onclick: async () => {
                    await store.dropConflict(entry.op_id);
                    const { op_id, made_at, ...rest } = logic.retryOnTop(entry.op, entry.current, "");
                    await sync.record(rest);
                  },
                })
              : null,
            el("button", {
              class: "btn btn-sm btn-outline-secondary",
              type: "button",
              text: entry.status === "conflict" ? t.keep_theirs : t.dismiss,
              onclick: async () => {
                await store.dropConflict(entry.op_id);
                sync.syncNow();
                draw();
              },
            }),
          ),
        ),
      ),
    );
  }

  function describe(op) {
    const labels = {
      item_done: op.done ? t.change_done : t.change_undone,
      item_note: t.change_note,
      item_time: t.change_time,
      item_skip: t.change_skip,
      item_restore: t.change_restore,
      item_delay: t.change_time,
      place_status: t.change_status,
      place_note: t.change_note,
      pin_add: t.change_pin,
      pin_remove: t.change_pin_removed,
      journal: t.change_journal,
      packing_add: t.change_packing,
      packing_toggle: t.change_packing,
    };
    return labels[op.kind] || "";
  }

  function legLine(leg) {
    if (!leg) return null;
    const parts = [];
    if (leg.minutes !== null) {
      parts.push(`${leg.estimated ? "≈ " : ""}${leg.minutes} ${t.minutes} · ${logic.formatDistance(leg.metres, decimal)}`);
    }
    parts.push(leg.mode_label.toLowerCase());
    return el(
      "li",
      { class: "app-leg" },
      el("span", { class: "app-leg-time", text: parts.join(" · ") }),
      el(
        "span",
        { class: "app-leg-links small" },
        link(leg.directions_url, t.route),
        leg.ride_url ? [" · ", link(leg.ride_url, t.ride)] : null,
      ),
    );
  }

  function noteEditor(item) {
    const area = el("textarea", { rows: "2", class: "form-control mb-2", "aria-label": t.note });
    area.value = item.note || "";
    const form = el(
      "form",
      {
        class: "app-note-form",
        onsubmit: async (event) => {
          event.preventDefault();
          await sync.record({ kind: "item_note", item_id: item.id, version: item.version, note: area.value, name: item.name });
        },
      },
      area,
      el("button", { class: "btn btn-sm btn-primary", type: "submit", text: t.save }),
    );
    return el("details", { class: "app-note" }, el("summary", { text: item.note ? t.edit_note : t.add_note }), form);
  }

  // Everything else a stop can do, in its action menu: hold the row or tap ⋯.
  function stopMenu(item, row, note) {
    const change = (kind, extra = {}) => () =>
      sync.record({ kind, item_id: item.id, version: item.version, name: item.name, ...extra });
    const planned = item.status === "planned";
    const skipped = item.status === "skipped";
    const items = [
      skipped ? null : { label: item.status === "done" ? t.undo_done_short : t.done, onClick: () => toggleDone(item) },
      item.place ? { label: t.directions, href: item.place.directions_url, external: true } : null,
      planned ? { label: t.later_15, onClick: change("item_delay", { minutes: 15 }) } : null,
      planned ? { label: t.later_30, onClick: change("item_delay", { minutes: 30 }) } : null,
      planned ? { label: t.skip, onClick: change("item_skip") } : null,
      skipped ? { label: t.put_back, onClick: change("item_restore") } : null,
      {
        label: item.note ? t.edit_note : t.add_note,
        onClick: () => {
          note.open = true;
          note.querySelector("textarea")?.focus();
        },
      },
    ];
    return (anchor, opener) => window.appMenu?.show(anchor, { title: item.name, items, row, opener });
  }

  const toggleDone = (item) =>
    sync.record({ kind: "item_done", item_id: item.id, version: item.version, done: item.status !== "done", name: item.name });
  const skipItem = (item) => sync.record({ kind: "item_skip", item_id: item.id, version: item.version, name: item.name });

  // A flight, train, ferry or coach, with when to leave and be there.
  function transportRow(item) {
    const tr = item.transport;
    const at = { flight: t.at_airport, ferry: t.at_port }[tr.kind] || t.at_station;
    const steps = [
      tr.leave_at ? [tr.leave_at, t.leave, `${tr.access_mode_label} · ${tr.access_minutes} ${t.minutes}`] : null,
      [tr.at_terminal, at, fill(t.before, { minutes: tr.buffer_minutes })],
      [item.starts_at, t.departs, tr.origin],
      [item.ends_at, tr.next_day ? `${t.arrives} (${t.arrives_next_day})` : t.arrives, `${tr.destination} · ${fill(t.out_around, { time: tr.out_at })}`],
    ].filter(Boolean);
    return el(
      "li",
      { class: `app-transport app-transport-${tr.kind}${item.status !== "planned" ? " is-done" : ""}`, id: `item-${item.id}` },
      el("div", { class: "app-transport-head" }, el("span", { class: "app-eyebrow", text: [tr.kind_label, tr.reference].filter(Boolean).join(" · ") })),
      el("p", { class: "app-transport-route", text: `${tr.origin} → ${tr.destination}` }),
      el(
        "ol",
        { class: "app-steps-chain" },
        steps.map(([time, title, line]) => el("li", {}, el("time", { text: time }), el("span", {}, el("strong", { text: title }), line))),
      ),
      item.note ? el("p", { class: "small mb-0 mt-2", text: item.note }) : null,
      item.warnings.map((warning) => el("span", { class: "app-warning", role: "note", text: `⚠ ${warning}` })),
    );
  }

  function itemRow(item, first) {
    if (item.transport) return transportRow(item);
    const done = item.status === "done";
    const skipped = item.status === "skipped";
    const place = item.place;
    const note = item.can_edit ? noteEditor(item) : null;
    let openMenu = () => {};
    const front = el(
      "div",
      { class: "app-swipe-front" },
      el("div", { class: "app-plan-time" }, item.starts_at, el("span", { text: item.ends_at })),
      el(
        "div",
        { class: "app-plan-body text-break" },
        // Tapping the name opens the place's page: photo, description, Listen.
        item.details_url
          ? el("a", { class: "app-row-title app-details-link", href: `${item.details_url}?back=/today/`, text: item.name })
          : el("span", { class: "app-row-title", text: item.name }),
        place && place.locality ? el("span", { class: "small text-body-secondary d-block", text: place.locality }) : null,
        skipped ? el("span", { class: "small text-body-secondary d-block", text: t.skipped }) : null,
        item.note ? el("span", { class: "small d-block", text: item.note }) : null,
        skipped ? null : item.warnings.map((warning) => el("span", { class: "app-warning", role: "note", text: `⚠ ${warning}` })),
        note,
      ),
      item.can_edit
        ? el(
            "div",
            { class: "app-plan-check" },
            skipped
              ? null
              : el("button", {
                  type: "button",
                  class: done ? "is-on" : "",
                  "aria-label": fill(done ? t.undo_done : t.mark_done, { name: item.name }),
                  text: done ? "✓" : "",
                  onclick: () => toggleDone(item),
                }),
            el("button", {
              type: "button",
              class: "app-dots",
              "aria-label": `${t.more}: ${item.name}`,
              "aria-haspopup": "menu",
              onclick: (event) => openMenu(event.currentTarget, event.currentTarget),
            }),
          )
        : null,
    );
    const swipe = el(
      "div",
      { class: "app-swipe" },
      el("div", { class: "app-swipe-under", "aria-hidden": "true" }, el("span", { text: done ? t.undo : t.done }), el("span", { text: t.skip })),
      front,
    );
    if (item.can_edit) {
      const menu = stopMenu(item, swipe, note);
      openMenu = (anchor, opener) => menu(anchor, opener);
      swipe.setAttribute("data-menu-row", "");
      swipe.dataset.menuOpen = "1";
      swipe.addEventListener("app-menu", () => menu(swipe));
    }
    if (item.can_edit && !skipped && window.appGestures) {
      window.appGestures.bindSwipe(swipe, {
        right: () => toggleDone(item),
        left: done ? null : () => skipItem(item),
      });
    }
    return el("li", { class: `app-stop${done ? " is-done" : ""}${skipped ? " is-skipped" : ""}`, id: `item-${item.id}` }, swipe);
  }

  // Minutes from now until a clock time today; negative when it has passed.
  const minutesUntil = (hhmm) => {
    const [h, m] = hhmm.split(":").map(Number);
    const now = new Date();
    return h * 60 + m - (now.getHours() * 60 + now.getMinutes());
  };
  const duration = (minutes) => {
    if (minutes < 60) return `${minutes}′`;
    const hours = Math.floor(minutes / 60);
    return minutes % 60 ? `${hours} ${t.hours_short} ${minutes % 60}′` : `${hours} ${t.hours_short}`;
  };

  // The next thing to do today, big, with when to set off. Swipe it right when done.
  function nextCard(day) {
    if (day.date !== localDate()) return null;
    const item = day.items.find(
      (entry) => entry.status === "planned" && (entry.transport?.next_day || minutesUntil(entry.ends_at) >= 0),
    );
    if (!item) return null;
    const tr = item.transport;
    const setOff = tr
      ? tr.leave_at || tr.at_terminal
      : item.leg && item.leg.minutes !== null
        ? logic.shiftClock(item.starts_at, -item.leg.minutes)
        : item.starts_at;
    const until = minutesUntil(setOff);
    const started = minutesUntil(item.starts_at) <= 0;
    const badge = started && !tr ? t.under_way : until <= 0 ? t.leave_now : fill(t.leave_in, { time: duration(until) });
    const line = tr
      ? `${tr.origin} → ${tr.destination} · ${item.starts_at}`
      : [item.place && item.place.locality, item.leg && item.leg.minutes !== null ? `${item.leg.mode_label} ${item.leg.minutes}′` : null]
          .filter(Boolean)
          .join(" · ");
    const directions = tr ? null : item.place && item.place.directions_url;
    const front = el(
      "div",
      { class: "app-swipe-front" },
      el(
        "div",
        { class: "app-next-top" },
        el("span", { class: "app-eyebrow", text: `${t.next} · ${item.starts_at}` }),
        el("span", { class: "app-next-count", text: badge }),
      ),
      el("p", { class: "app-next-name", text: item.name }),
      line ? el("p", { class: "app-next-line", text: line }) : null,
      el(
        "div",
        { class: "app-next-actions" },
        directions ? el("a", { class: "btn btn-primary", href: directions, rel: "noopener", target: "_blank", text: t.directions }) : null,
        item.can_edit ? el("button", { class: "btn btn-outline-light", type: "button", text: t.done, onclick: () => toggleDone(item) }) : null,
      ),
      item.can_edit ? el("p", { class: "app-next-hint", text: t.swipe_done }) : null,
    );
    const card = el(
      "section",
      { class: "app-next app-swipe", "aria-label": t.next },
      el("div", { class: "app-swipe-under", "aria-hidden": "true" }, el("span", { text: t.done }), el("span")),
      front,
    );
    if (item.can_edit && window.appGestures) window.appGestures.bindSwipe(card, { right: () => toggleDone(item) });
    return card;
  }

  // Saved places close to where the person stands: the reminder that works offline too.
  function nearMeSection(snapshot) {
    const heading = el("h2", { class: "h6", id: "near-title", text: t.near_title });
    if (!here) {
      return el(
        "section",
        { "aria-labelledby": "near-title" },
        heading,
        el("button", { class: "btn btn-outline-primary w-100", type: "button", text: t.near_button, onclick: locate }),
      );
    }
    const found = logic.nearby(snapshot, here, NEAR_METRES, 8);
    return el(
      "section",
      { "aria-labelledby": "near-title" },
      heading,
      found.length
        ? el(
            "div",
            { class: "app-group" },
            found.map(({ place, metres }) =>
              el(
                "div",
                { class: "app-result" },
                el(
                  "div",
                  { class: "text-break" },
                  el(
                    "a",
                    { class: "app-row-link", href: `${place.url}?back=/today/` },
                    el("div", { class: "app-row-title", text: `${place.must_see ? "★ " : ""}${place.name}` }),
                    el("div", {
                      class: "small text-body-secondary",
                      text: [
                        `${logic.formatDistance(metres, decimal)}, ${t[`compass_${logic.compassPoint(here, place)}`]}`,
                        place.category_label,
                        place.shared_by ? place.status_label : "",
                      ].filter(Boolean).join(" · "),
                    }),
                  ),
                  link(place.directions_url, t.directions),
                ),
                visitButton(snapshot, place),
              ),
            ),
          )
        : el("p", { class: "small text-body-secondary px-1", text: t.near_none }),
      el("button", { class: "btn btn-link px-1", type: "button", text: t.near_again, onclick: locate }),
    );
  }

  // The trip's day page, built from the pattern the server gave ("/trips/0/days/DAY/").
  function dayUrl(tripId, date) {
    return t.day_url.replace("/0/", `/${tripId}/`).replace("DAY", date);
  }

  function dayPlan(trip, day) {
    const index = trip.days.findIndex((entry) => entry.date === day.date);
    const go = (offset) => () => {
      chosen = { tripId: trip.id, date: trip.days[index + offset].date };
      draw();
    };
    const items = day.items;
    const rows = [];
    let first = true;
    for (const item of items) {
      if (!first && item.leg) rows.push(legLine(item.leg));
      rows.push(itemRow(item, first));
      first = false;
    }
    const shortDay = new Date(`${day.date}T12:00:00`).toLocaleDateString(t.language, { weekday: "short", day: "numeric", month: "short" });
    const tripUrl = t.day_url.split("/days/")[0].replace("/0", `/${trip.id}`) + "/";
    const tripMenu = (event) => {
      const button = event.currentTarget;
      const others = (snapshotTrips || []).filter((entry) => entry.id !== trip.id && entry.days.length);
      window.appMenu?.show(button, {
        title: trip.name,
        opener: button,
        items: [
          { label: t.open_trip, href: tripUrl },
          ...others.map((entry) => ({
            label: entry.name,
            onClick: () => {
              const today = entry.days.find((d) => d.date === localDate());
              chosen = { tripId: entry.id, date: (today || entry.days[0]).date };
              draw();
            },
          })),
        ],
      });
    };
    const section = el(
      "section",
      { class: "app-pager" },
      el(
        "div",
        { class: "app-title-bar" },
        el(
          "div",
          {},
          el("p", { class: "app-eyebrow", text: `${fill(t.day_of, { day: index + 1, days: trip.days.length })} · ${shortDay}` }),
          el("h1", { class: "app-title", text: day.cities.join(" → ") || trip.name }),
          weatherLine(day),
        ),
        el(
          "span",
          { class: "app-head-actions" },
          el("a", { class: "app-avatar", href: t.profile_url, "aria-label": t.profile }, personIcon()),
        ),
      ),
      // Adding sits at the bottom right, where the thumb is, as on a day's page.
      trip.can_edit
        ? el("a", { class: "app-fab", href: `${dayUrl(trip.id, day.date)}#add-sheet`, "aria-label": t.add_to_day }, icon(["M12 5v14M5 12h14"]))
        : null,
      el(
        "div",
        { class: "app-day-switch" },
        el("button", { class: "app-trip-button", type: "button", "aria-haspopup": "menu", "aria-label": `${t.switch_trip}: ${trip.name}`, text: trip.name, onclick: tripMenu }),
        el(
          "span",
          { class: "app-day-arrows", role: "group", "aria-label": t.days },
          el("button", { class: "app-icon-button", type: "button", "aria-label": t.previous_day, text: "‹", disabled: index === 0, onclick: go(-1) }),
          el("button", { class: "app-icon-button", type: "button", "aria-label": t.next_day, text: "›", disabled: index === trip.days.length - 1, onclick: go(1) }),
        ),
      ),
      nextCard(day),
      items.length
        ? [el("h2", { class: "h6", text: t.your_day }), el("ol", { class: "app-timeline" }, rows)]
        : emptyState("🗓️", t.nothing_planned, trip.can_edit ? `${dayUrl(trip.id, day.date)}#add-sheet` : null, t.add_to_day),
    );
    // Swipe the day sideways for the one before or after.
    if (window.appGestures) {
      window.appGestures.track(section, {
        canStart: (event) => !event.target.closest(".app-swipe, select, input, textarea"),
        onMove: (dx) => {
          section.style.transition = "none";
          section.style.transform = `translateX(${dx * 0.5}px)`;
        },
        onEnd: (dx) => {
          section.style.transition = "";
          section.style.transform = "";
          if (dx < -100 && index < trip.days.length - 1) go(1)();
          else if (dx > 100 && index > 0) go(-1)();
        },
      });
    }
    return section;
  }

  // Where the phone is. A precise fix first; indoors that often times out, so then an approximate
  // one from Wi-Fi and cell towers, which is plenty for "near me". Each failure says why.
  function readLocation(onFound, { fresh }) {
    if (!navigator.geolocation) {
      alertBox(t.no_location);
      return;
    }
    if (!window.isSecureContext) {
      alertBox(t.location_needs_https);
      return;
    }
    const failed = (error) => {
      const reasons = { 1: t.location_denied, 2: t.location_unavailable, 3: t.location_timeout };
      alertBox(reasons[error && error.code] || t.location_unavailable);
    };
    navigator.geolocation.getCurrentPosition(
      onFound,
      (error) => {
        if (error && error.code === 1) {
          failed(error);
          return;
        }
        navigator.geolocation.getCurrentPosition(onFound, failed, {
          enableHighAccuracy: false,
          timeout: 20000,
          maximumAge: 5 * 60 * 1000,
        });
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: fresh ? 0 : 30000 },
    );
  }

  // Pins: save where you stand, and find your way back to it.
  function savePin(kind, label, tripId) {
    readLocation(
      (position) => {
        document.getElementById("today-alert").hidden = true;
        sync.record({
          kind: "pin_add",
          client_id: crypto.randomUUID(),
          kind_of_pin: kind,
          label,
          lat: position.coords.latitude,
          lon: position.coords.longitude,
          accuracy: Math.round(position.coords.accuracy),
          saved_at: new Date().toISOString(),
          trip_id: tripId,
        });
      },
      { fresh: true },
    );
  }

  function locate() {
    readLocation(
      (position) => {
        document.getElementById("today-alert").hidden = true;
        here = { lat: position.coords.latitude, lon: position.coords.longitude };
        draw();
      },
      { fresh: false },
    );
  }

  function alertBox(text) {
    const box = document.getElementById("today-alert");
    box.textContent = text;
    box.hidden = false;
  }

  function pinSection(snapshot, tripId) {
    const pins = snapshot.pins || [];
    const labels = { hotel: t.pin_hotel, car: t.pin_car, other: t.pin_other };
    return el(
      "section",
      { "aria-labelledby": "pins-title" },
      el("h2", { class: "h6", id: "pins-title", text: t.pins_title }),
      // One button; what the spot is gets chosen in its menu, as on iPhone.
      el("button", {
        class: "btn btn-outline-primary w-100 app-save-spot",
        type: "button",
        "aria-haspopup": "menu",
        text: t.save_spot,
        onclick: (event) =>
          window.appMenu
            ? window.appMenu.show(event.currentTarget, {
                title: t.save_spot_as,
                opener: event.currentTarget,
                items: [
                  { label: `🛏️ ${t.pin_hotel}`, onClick: () => savePin("hotel", "", tripId) },
                  { label: `🅿️ ${t.pin_car}`, onClick: () => savePin("car", "", tripId) },
                  { label: `⭐ ${t.pin_other}`, onClick: () => savePin("other", "", tripId) },
                ],
              })
            : savePin("other", "", tripId),
      }),
      pins.length
        ? el(
            "div",
            { class: "app-group mt-2" },
            pins.map((pin) => {
              const way = here
                ? `${logic.formatDistance(logic.distanceMetres(here, pin), decimal)}, ${t[`compass_${logic.compassPoint(here, pin)}`]}`
                : null;
              const directions = `https://www.google.com/maps/dir/?api=1&travelmode=walking&destination=${pin.lat},${pin.lon}`;
              const name = pin.label || labels[pin.kind] || labels.other;
              const actions = [
                { label: t.walk_back, href: directions, external: true },
                { label: t.remove, danger: true, onClick: () => sync.record({ kind: "pin_remove", client_id: pin.client_id }) },
              ];
              const row = el(
                "div",
                { class: "app-result", "data-menu-row": "", "data-menu-open": "1" },
                el(
                  "div",
                  { class: "text-break" },
                  el("div", { class: "app-row-title", text: name }),
                  el("div", { class: "small text-body-secondary", text: fill(t.pinned_at, { time: clock(pin.saved_at) }) }),
                  way ? el("div", { class: "small fw-semibold", text: way }) : null,
                  link(directions, t.walk_back),
                ),
                el("button", {
                  class: "app-dots",
                  type: "button",
                  "aria-label": `${t.more}: ${name}`,
                  "aria-haspopup": "menu",
                  onclick: (event) => window.appMenu?.show(event.currentTarget, { title: name, items: actions, row, opener: event.currentTarget }),
                }),
              );
              row.addEventListener("app-menu", () => window.appMenu?.show(row, { title: name, items: actions, row }));
              return row;
            }),
          )
        : null,
      pins.length
        ? el("button", { class: "btn btn-link px-1", type: "button", text: t.how_far, onclick: locate })
        : null,
    );
  }

  // Saved places in the day's cities still waiting for a visit.
  // Visited, or back to not yet. Places others on the trip shared can be marked by anyone who
  // can change the trip, and the whole group sees it.
  function visitButton(snapshot, place) {
    if (place.shared_by) {
      const trip = (snapshot.trips || []).find((entry) => entry.id === place.trip_id);
      if (!trip || !trip.can_edit) return null;
    }
    const visited = place.status === "visited";
    const op = { kind: "place_status", saved_id: place.id, version: place.version, status: visited ? "want" : "visited", name: place.name };
    if (place.shared_by) op.trip_id = place.trip_id;
    return el("button", {
      class: `btn btn-sm ${visited ? "btn-outline-secondary" : "btn-outline-primary"}`,
      type: "button",
      text: visited ? t.not_yet : t.visited,
      "aria-label": fill(visited ? t.mark_not_visited : t.mark_visited, { name: place.name }),
      onclick: () => sync.record(op),
    });
  }

  // The places in the day's cities, in sections by category; the visited ones stay, ticked, last.
  function placesSection(snapshot, day) {
    const places = logic.placesInCities(snapshot, day.cities, true);
    if (!places.length) return null;
    const open = places.filter((place) => place.status !== "visited").length;
    const groups = CATEGORIES.map((category) =>
      places
        .filter((place) => (CATEGORIES.includes(place.category) ? place.category : "other") === category)
        .sort((a, b) => (a.status === "visited") - (b.status === "visited")),
    ).filter((group) => group.length);
    const row = (place) => {
      const visited = place.status === "visited";
      return el(
        "div",
        { class: `app-result${visited ? " is-visited" : ""}` },
        el(
          "div",
          { class: "text-break" },
          // Tapping the place opens its page: photo, description, Listen, notes.
          el(
            "a",
            { class: "app-row-link", href: `${place.url}?back=/today/` },
            el("div", { class: "app-row-title", text: `${visited ? "✓ " : place.must_see ? "★ " : ""}${place.name}` }),
            el("div", {
              class: "small text-body-secondary",
              text: [visited ? t.been_there : place.status === "scheduled" ? t.scheduled : "", place.shared_by ? place.status_label : ""].filter(Boolean).join(" · "),
            }),
          ),
          visited ? null : link(place.directions_url, t.directions),
        ),
        visitButton(snapshot, place),
      );
    };
    // Each category folds, so the day stays on top: tap a heading to see its places.
    return el(
      "section",
      { "aria-labelledby": "places-title" },
      el("h2", { class: "h6", id: "places-title", text: fill(t.places_here, { count: open }) }),
      groups.map((group) => {
        const category = CATEGORIES.includes(group[0].category) ? group[0].category : "other";
        return el(
          "details",
          { class: "app-fold app-place-fold", open: openCategories.has(category), ontoggle: (event) => (event.currentTarget.open ? openCategories.add(category) : openCategories.delete(category)) },
          el(
            "summary",
            { class: "app-place-section", "data-category": category },
            el("span", { class: "app-place-section-name", text: group[0].category_label }),
            " ",
            el("span", { class: "app-count", text: String(group.length) }),
          ),
          el("div", { class: "app-group" }, group.map(row)),
        );
      }),
    );
  }

  // What's folded open stays open when the page redraws after a change.
  const openCategories = new Set();
  let journalOpen = false;

  // The day's journal, written on the phone and sent when there's a connection.
  function journalSection(trip, day) {
    if (!trip.can_edit && !day.journal) return null;
    const heading = el("h2", { class: "h6", id: "journal-title", text: t.journal });
    if (!trip.can_edit) {
      return el("section", { "aria-labelledby": "journal-title" }, heading, el("p", { class: "app-card app-selectable", text: day.journal }));
    }
    const area = el("textarea", { rows: "3", maxlength: "4000", class: "form-control mb-2", "aria-labelledby": "journal-title", placeholder: t.journal_placeholder });
    area.value = day.journal || "";
    const saved = el("span", { class: "small text-body-secondary", role: "status" });
    // Folded to one line until tapped: what's written so far, or an invitation to write.
    const preview = (day.journal || "").trim();
    return el(
      "details",
      { class: "app-fold app-journal-fold", open: journalOpen, ontoggle: (event) => (journalOpen = event.currentTarget.open) },
      el(
        "summary",
        { class: "app-fold-summary" },
        el("span", { class: "app-fold-title", id: "journal-title", text: `📝 ${t.journal}` }),
        el("span", { class: "app-fold-preview", text: preview ? preview.slice(0, 60) + (preview.length > 60 ? "…" : "") : t.journal_add }),
      ),
      el(
        "form",
        {
          class: "app-card mb-3",
          onsubmit: async (event) => {
            event.preventDefault();
            if (area.value.trim() === (day.journal || "").trim()) return;
            await sync.record({ kind: "journal", trip_id: trip.id, date: day.date, text: area.value, base: day.journal || "", name: t.journal });
          },
        },
        area,
        el("div", { class: "d-flex align-items-center justify-content-between gap-2" }, saved, el("button", { class: "btn btn-primary", type: "submit", text: t.save })),
      ),
    );
  }

  // The trip's packing list, ticked on the phone even without a connection.
  let packingOpen = false;
  function packingSection(trip) {
    const things = trip.packing || [];
    if (!trip.can_edit && !things.length) return null;
    const packed = things.filter((thing) => thing.packed).length;
    const toggle = (thing) => () => {
      window.appHaptic?.();
      sync.record({ kind: "packing_toggle", trip_id: trip.id, item_id: thing.id, client_id: thing.client_id, packed: !thing.packed, name: thing.text });
    };
    const input = el("input", { class: "form-control", maxlength: "100", placeholder: t.something_to_take, "aria-label": t.something_to_take, autocomplete: "off" });
    const box = el(
      "details",
      { class: "app-fold app-journal-fold app-packing-today", ontoggle: (event) => (packingOpen = event.currentTarget.open) },
      el("summary", { class: "app-fold-summary" }, el("span", { class: "app-fold-title", text: `🧳 ${t.packing_list}` }), el("span", { class: "app-fold-preview", text: things.length ? fill(t.packed_count, { packed, count: things.length }) : "" })),
      things.length
        ? el(
            "ul",
            { class: "app-group list-unstyled mb-2" },
            things.map((thing) =>
              el(
                "li",
                { class: `app-link-row app-pack-row${thing.packed ? " is-packed" : ""}` },
                trip.can_edit
                  ? el(
                      "span",
                      { class: "app-plan-check" },
                      el("button", {
                        type: "button",
                        class: thing.packed ? "is-on" : "",
                        "aria-pressed": String(thing.packed),
                        "aria-label": fill(t.packed_name, { name: thing.text }),
                        text: "✓",
                        onclick: toggle(thing),
                      }),
                    )
                  : el("span", { "aria-hidden": "true", text: thing.packed ? "✓" : "○" }),
                el("span", { class: "app-pack-text text-break flex-fill", text: thing.text }),
              ),
            ),
          )
        : null,
      trip.can_edit
        ? el(
            "form",
            {
              class: "d-flex gap-2 mb-3",
              onsubmit: async (event) => {
                event.preventDefault();
                const text = input.value.trim();
                if (!text) return;
                packingOpen = true;
                await sync.record({ kind: "packing_add", trip_id: trip.id, client_id: crypto.randomUUID(), text, name: text });
              },
            },
            input,
            el("button", { class: "btn btn-primary", type: "submit", text: t.add }),
          )
        : null,
    );
    box.open = packingOpen;
    return el("section", { class: "mb-3", "aria-label": t.packing_list }, box);
  }

  async function draw() {
    const [snapshot, waiting, conflicts] = await Promise.all([
      store.getSnapshot(),
      store.queued(),
      store.conflicts(),
    ]);
    const content = [statusBar(snapshot, waiting.length), conflictList(conflicts)];
    if (!snapshot) {
      content.push(
        navigator.onLine
          ? el("p", { class: "app-empty app-loading" }, el("span", { class: "app-panda", "aria-hidden": "true" }), t.loading)
          : el("p", { class: "app-empty", text: t.never_synced }),
      );
    } else {
      snapshotTrips = snapshot.trips;
      // A day chosen earlier may be gone since (a trip deleted, or someone else signed in).
      const exists = (pick) => pick && snapshot.trips.some((entry) => entry.id === pick.tripId && entry.days.some((d) => d.date === pick.date));
      if (!exists(chosen)) chosen = logic.chooseDay(snapshot, localDate());
      const trip = chosen && snapshot.trips.find((entry) => entry.id === chosen.tripId);
      const day = trip && trip.days.find((entry) => entry.date === chosen.date);
      if (day) {
        content.push(dayPlan(trip, day), journalSection(trip, day), placesSection(snapshot, day), packingSection(trip));
      } else {
        content.push(
          el(
            "div",
            { class: "app-title-bar" },
            el("h1", { class: "app-title", text: t.today }),
            el("span", { class: "app-head-actions" }, el("a", { class: "app-avatar", href: t.profile_url, "aria-label": t.profile }, personIcon())),
          ),
          emptyState("🧳", t.no_trip, t.new_trip_url, t.new_trip),
        );
      }
      content.push(nearMeSection(snapshot), pinSection(snapshot, trip ? trip.id : null));
    }
    root.replaceChildren(...content.filter(Boolean));
  }

  // If location is already allowed, the near-me list fills in by itself when the screen opens.
  // Otherwise it waits for a tap, so the app never asks for location unprompted.
  if (navigator.permissions && navigator.geolocation) {
    navigator.permissions
      .query({ name: "geolocation" })
      .then((status) => {
        if (status.state === "granted") locate();
      })
      .catch(() => {});
  }

  document.addEventListener("travel:updated", draw);
  window.addEventListener("online", draw);
  window.addEventListener("offline", draw);
  draw();
})();
