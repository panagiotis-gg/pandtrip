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
  const decimal = t.decimal_separator || ".";
  let chosen = null;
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
  const link = (href, text) => el("a", { href, rel: "noopener", target: "_blank", text });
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

  function replanButtons(item) {
    const change = (kind, extra = {}) => () =>
      sync.record({ kind, item_id: item.id, version: item.version, name: item.name, ...extra });
    if (item.status === "skipped") {
      return el("div", { class: "app-replan" }, el("button", { class: "btn btn-sm btn-outline-secondary", type: "button", text: t.put_back, onclick: change("item_restore") }));
    }
    if (item.status !== "planned") return null;
    return el(
      "div",
      { class: "app-replan" },
      [15, 30].map((minutes) =>
        el("button", {
          class: "btn btn-sm btn-outline-secondary",
          type: "button",
          text: `+${minutes}′`,
          "aria-label": fill(t.later_label, { name: item.name, minutes }),
          onclick: change("item_delay", { minutes }),
        }),
      ),
      el("button", { class: "btn btn-sm btn-outline-secondary", type: "button", text: t.skip, onclick: change("item_skip") }),
    );
  }

  function itemRow(item, first) {
    const done = item.status === "done";
    const skipped = item.status === "skipped";
    const place = item.place;
    return el(
      "li",
      { class: `app-plan-item${done ? " is-done" : ""}${skipped ? " is-skipped" : ""}`, id: `item-${item.id}` },
      el("div", { class: "app-plan-time" }, item.starts_at, el("span", { text: item.ends_at })),
      el(
        "div",
        { class: "app-plan-body text-break" },
        el("span", { class: "app-row-title", text: item.name }),
        place && place.locality ? el("span", { class: "small text-body-secondary d-block", text: place.locality }) : null,
        skipped ? el("span", { class: "small text-body-secondary d-block", text: t.skipped }) : null,
        item.note ? el("span", { class: "small d-block", text: item.note }) : null,
        skipped ? null : item.warnings.map((warning) => el("span", { class: "app-warning", role: "note", text: `⚠ ${warning}` })),
        place && first ? link(place.directions_url, t.directions_here) : null,
        item.can_edit ? replanButtons(item) : null,
        item.can_edit ? noteEditor(item) : null,
      ),
      item.can_edit && !skipped
        ? el(
            "div",
            { class: "app-plan-check" },
            el("button", {
              type: "button",
              class: done ? "is-on" : "",
              "aria-label": fill(done ? t.undo_done : t.mark_done, { name: item.name }),
              text: done ? "✓" : "",
              onclick: () =>
                sync.record({ kind: "item_done", item_id: item.id, version: item.version, done: !done, name: item.name }),
            }),
          )
        : null,
    );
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
                  el("div", { class: "app-row-title", text: `${place.must_see ? "★ " : ""}${place.name}` }),
                  el("div", {
                    class: "small text-body-secondary",
                    text: `${logic.formatDistance(metres, decimal)}, ${t[`compass_${logic.compassPoint(here, place)}`]} · ${place.category_label}`,
                  }),
                  link(place.directions_url, t.directions),
                ),
                el("button", {
                  class: "btn btn-sm btn-outline-primary",
                  type: "button",
                  text: t.visited,
                  "aria-label": fill(t.mark_visited, { name: place.name }),
                  onclick: () =>
                    sync.record({ kind: "place_status", saved_id: place.id, version: place.version, status: "visited", name: place.name }),
                }),
              ),
            ),
          )
        : el("p", { class: "small text-body-secondary px-1", text: t.near_none }),
      el("button", { class: "btn btn-link px-1", type: "button", text: t.near_again, onclick: locate }),
    );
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
    return el(
      "section",
      {},
      el("p", { class: "small text-body-secondary mb-1 text-center", text: trip.name }),
      el(
        "div",
        { class: "app-day-nav" },
        index > 0
          ? el("button", { class: "btn btn-outline-secondary", type: "button", "aria-label": t.previous_day, text: "‹", onclick: go(-1) })
          : el("span"),
        el(
          "div",
          { class: "text-center" },
          el("h1", { class: "h4 mb-0", text: dayTitle(day.date) }),
          el("p", { class: "small text-body-secondary mb-0", text: day.cities.join(" → ") }),
        ),
        index < trip.days.length - 1
          ? el("button", { class: "btn btn-outline-secondary", type: "button", "aria-label": t.next_day, text: "›", onclick: go(1) })
          : el("span"),
      ),
      items.length
        ? el("ol", { class: "app-group app-plan" }, rows)
        : el("p", { class: "app-empty", text: t.nothing_planned }),
    );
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
      el(
        "div",
        { class: "app-pin-buttons" },
        ["hotel", "car", "other"].map((kind) =>
          el("button", {
            class: "btn btn-outline-primary",
            type: "button",
            text: fill(t.pin_here, { what: labels[kind] }),
            onclick: () => savePin(kind, "", tripId),
          }),
        ),
      ),
      pins.length
        ? el(
            "div",
            { class: "app-group mt-2" },
            pins.map((pin) => {
              const way = here
                ? `${logic.formatDistance(logic.distanceMetres(here, pin), decimal)}, ${t[`compass_${logic.compassPoint(here, pin)}`]}`
                : null;
              const directions = `https://www.google.com/maps/dir/?api=1&travelmode=walking&destination=${pin.lat},${pin.lon}`;
              return el(
                "div",
                { class: "app-result" },
                el(
                  "div",
                  { class: "text-break" },
                  el("div", { class: "app-row-title", text: pin.label || labels[pin.kind] || labels.other }),
                  el("div", { class: "small text-body-secondary", text: fill(t.pinned_at, { time: clock(pin.saved_at) }) }),
                  way ? el("div", { class: "small fw-semibold", text: way }) : null,
                  link(directions, t.walk_back),
                ),
                el("button", {
                  class: "btn btn-sm btn-outline-danger",
                  type: "button",
                  text: t.remove,
                  "aria-label": fill(t.remove_pin, { name: pin.label || labels[pin.kind] }),
                  onclick: () => sync.record({ kind: "pin_remove", client_id: pin.client_id }),
                }),
              );
            }),
          )
        : null,
      pins.length
        ? el("button", { class: "btn btn-link px-1", type: "button", text: t.how_far, onclick: locate })
        : null,
    );
  }

  // Saved places in the day's cities still waiting for a visit.
  function placesSection(snapshot, day) {
    const places = logic.placesInCities(snapshot, day.cities);
    if (!places.length) return null;
    return el(
      "section",
      { "aria-labelledby": "places-title" },
      el("h2", { class: "h6", id: "places-title", text: fill(t.places_here, { count: places.length }) }),
      el(
        "div",
        { class: "app-group" },
        places.map((place) =>
          el(
            "div",
            { class: "app-result" },
            el(
              "div",
              { class: "text-break" },
              el("div", { class: "app-row-title", text: `${place.must_see ? "★ " : ""}${place.name}` }),
              el("div", { class: "small text-body-secondary", text: [place.category_label, place.status === "scheduled" ? t.scheduled : ""].filter(Boolean).join(" · ") }),
              link(place.directions_url, t.directions),
            ),
            el("button", {
              class: "btn btn-sm btn-outline-primary",
              type: "button",
              text: t.visited,
              "aria-label": fill(t.mark_visited, { name: place.name }),
              onclick: () =>
                sync.record({ kind: "place_status", saved_id: place.id, version: place.version, status: "visited", name: place.name }),
            }),
          ),
        ),
      ),
    );
  }

  async function draw() {
    const [snapshot, waiting, conflicts] = await Promise.all([
      store.getSnapshot(),
      store.queued(),
      store.conflicts(),
    ]);
    const content = [statusBar(snapshot, waiting.length), conflictList(conflicts)];
    if (!snapshot) {
      content.push(el("p", { class: "app-empty", text: navigator.onLine ? t.loading : t.never_synced }));
    } else {
      chosen = chosen || logic.chooseDay(snapshot, localDate());
      const trip = chosen && snapshot.trips.find((entry) => entry.id === chosen.tripId);
      const day = trip && trip.days.find((entry) => entry.date === chosen.date);
      if (day) {
        content.push(dayPlan(trip, day), placesSection(snapshot, day));
      } else {
        content.push(el("p", { class: "app-empty", text: t.no_trip }));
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
