// Saved places and pins on a map. Everything shown comes from the phone's own copy, so pins can
// be added, moved and renamed without a connection; only the map pictures need one.
(() => {
  "use strict";

  const holder = document.getElementById("map");
  if (!holder || !window.L) return;
  const store = window.travelStore;
  const sync = window.travelSync;
  const logic = window.travelLogic;
  const t = JSON.parse(document.getElementById("map-text").textContent);
  const sheet = document.getElementById("map-sheet");
  const filters = document.getElementById("map-filters");
  const searchForm = document.getElementById("map-search");
  const searchInput = document.getElementById("map-q");
  const searchClear = document.getElementById("map-clear");
  const results = document.getElementById("map-results");
  const cards = new Map(); // place id -> the card's HTML from the server, once loaded
  const PIN_KINDS = ["hotel", "car", "other"];
  const GLYPH = { hotel: "H", car: "P", other: "★", stay: "⌂" };

  let snapshot = null;
  let filter = "all";
  let selected = null; // { type: "pin", id } or { type: "place", id }
  let draft = null; // where a new pin will go
  let moving = false;
  let renaming = false;
  let fitted = false;
  let meMarker = null;
  let draftMarker = null; // where a new pin would go, until a kind is chosen
  let found = null; // a place found on OpenStreetMap, shown but not saved
  let adding = null; // a spot being saved as a place to visit: { lat, lng, name, category, ... }
  let foundMarker = null;
  let stayAt = null; // a spot being set as where the group stays: { lat, lng, name }
  let osmResults = null; // { query, view, results, error } from the last map search
  const markers = new Map();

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
  const fill = (template, values) =>
    template.replace(/%\((\w+)\)s/g, (_match, name) => (name in values ? values[name] : ""));
  const walkTo = (lat, lon) =>
    `https://www.google.com/maps/dir/?api=1&travelmode=walking&destination=${lat},${lon}`;

  const map = L.map(holder, { zoomControl: false, attributionControl: true }).setView(
    [37.9755, 23.7348],
    13,
  );
  map.attributionControl.setPrefix(false);
  drawBaseMap();

  // OpenFreeMap's free map, drawn on the phone, so street and place names can be in the app's
  // language: Greek or English where the map has them, otherwise the local name in Latin letters.
  // Phones that can't draw it (no WebGL) get OpenStreetMap's pictures, in the local language.
  function drawBaseMap() {
    const osm = '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>';
    if (!window.maplibregl || !L.maplibreGL || !canDraw()) {
      L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", { maxZoom: 19, attribution: osm }).addTo(map);
      holder.classList.add("is-pictures");
      return;
    }
    window.maplibregl.setWorkerUrl(holder.dataset.worker);
    const layer = L.maplibreGL({
      style: "https://tiles.openfreemap.org/styles/liberty",
      attribution: `<a href="https://openfreemap.org" rel="noopener" target="_blank">OpenFreeMap</a> &copy; <a href="https://www.openmaptiles.org/" rel="noopener" target="_blank">OpenMapTiles</a> ${osm}`,
    }).addTo(map);
    const glMap = layer.getMaplibreMap();
    glMap.on("style.load", () => {
      speakLanguage(glMap, t.language === "el" ? "el" : "en");
      glMap.triggerRepaint();
    });
  }

  function canDraw() {
    try {
      const canvas = document.createElement("canvas");
      return Boolean(canvas.getContext("webgl2") || canvas.getContext("webgl"));
    } catch {
      return false;
    }
  }

  // Every label that shows a name shows it in this language when the map has it.
  function speakLanguage(glMap, language) {
    const other = language === "el" ? "en" : "el";
    const name = [
      "coalesce",
      ["get", `name:${language}`],
      ...(language === "en" ? [["get", "name_en"]] : [["get", "name:en"]]),
      ["get", "name:latin"],
      ["get", `name:${other}`],
      ["get", "name"],
    ];
    for (const layer of glMap.getStyle().layers) {
      if (layer.type !== "symbol") continue;
      const field = glMap.getLayoutProperty(layer.id, "text-field");
      if (field && JSON.stringify(field).includes("name")) glMap.setLayoutProperty(layer.id, "text-field", name);
    }
  }

  // Marker drawings hold no data, only a fixed letter, so they can be HTML safely.
  const icon = (kind, chosen) =>
    L.divIcon({
      className: "",
      html: `<span class="app-marker app-marker-${kind}${chosen ? " is-chosen" : ""}">${GLYPH[kind] || ""}</span>`,
      iconSize: kind in GLYPH ? [30, 30] : [18, 18],
      iconAnchor: kind in GLYPH ? [15, 15] : [9, 9],
    });

  const pinLabel = (pin) => pin.label || t[pin.kind] || t.other;

  // Saved places, pins and stays as map pins: shaped like a drop, coloured by what they are, with
  // an icon, a badge for visited (✓), must-see (★) or planned (•), and the name once zoomed in.
  // Built as elements, so names are text and never read as HTML.
  const PIN_GLYPH = {
    eat: "🍴",
    see: "🏛️",
    museum: "🖼️",
    nature: "🌳",
    shop: "🛍️",
    other: "📍",
    hotel: "🛏️",
    car: "🅿️",
    pin: "⭐",
    stay: "🏠",
  };
  const LABEL_ZOOM = 15;
  const pinIcon = ({ look, glyph, badge = "", name = "", chosen = false, faded = false, ringed = false }) => {
    const labelled = name && map.getZoom() >= LABEL_ZOOM;
    const node = el(
      "span",
      { class: `app-pin-wrap${chosen ? " is-chosen" : ""}${faded ? " is-faded" : ""}${ringed ? " is-shared" : ""}` },
      el("span", { class: `app-pin app-pin-${look}` }, el("span", { class: "app-pin-glyph", text: glyph })),
      badge ? el("span", { class: `app-pin-badge app-pin-badge-${badge}`, text: { done: "✓", star: "★", planned: "•" }[badge] }) : null,
      labelled ? el("span", { class: "app-pin-label", text: name }) : null,
    );
    return L.divIcon({ className: "app-pin-icon", html: node, iconSize: [34, 42], iconAnchor: [17, 41] });
  };
  const placeIcon = (place, chosen) =>
    pinIcon({
      look: place.category || "other",
      glyph: PIN_GLYPH[place.category] || PIN_GLYPH.other,
      badge: place.status === "visited" ? "done" : place.must_see ? "star" : place.status === "scheduled" ? "planned" : "",
      name: place.name,
      chosen,
      faded: place.status === "visited",
      ringed: Boolean(place.shared_by),
    });

  // Where the group stays in each city of a trip, set from here or from the city's page.
  const stayKey = (trip, stay) => `${trip.id}:${stay.stop_id}`;
  const stayUrl = (tripId, stopId) => t.stay_url.replace("/0/cities/0/", `/${tripId}/cities/${stopId}/`);
  const stayTitle = (stay) => stay.name || fill(t.stay_of, { city: stay.city });
  const findStay = (id) => logic.stays(snapshot).find(({ stay, trip }) => stayKey(trip, stay) === id) || null;
  const decimal = t.decimal_separator || ".";
  const duration = (minutes) =>
    minutes < 60
      ? fill(t.minutes_short, { count: minutes })
      : fill(t.hours_minutes, { hours: Math.floor(minutes / 60), minutes: minutes % 60 });
  const placesShown = () =>
    (snapshot?.places || []).filter((place) => {
      if (place.lat === null || place.lon === null) return false;
      if (filter === "pins") return false;
      if (filter === "visited") return place.status === "visited";
      if (filter === "want") return place.status === "want" || place.status === "scheduled";
      return true;
    });
  const pinsShown = () => (filter === "all" || filter === "pins" ? snapshot?.pins || [] : []);

  function drawFilters() {
    const options = [
      ["all", t.all],
      ["pins", t.my_pins],
      ["want", t.to_visit],
      ["visited", t.visited],
    ];
    filters.replaceChildren(
      ...options.map(([key, label]) =>
        el("button", {
          type: "button",
          class: `app-chip${filter === key ? " is-on" : ""}`,
          "aria-pressed": filter === key ? "true" : "false",
          text: label,
          onclick: () => {
            filter = key;
            draw();
          },
        }),
      ),
    );
  }

  function drawMarkers() {
    const wanted = new Set();
    const put = (key, latlng, makeIcon, title, onpick, draggable, raised = false) => {
      wanted.add(key);
      const chosen = selected && `${selected.type}:${selected.id}` === key;
      let marker = markers.get(key);
      if (!marker) {
        marker = L.marker(latlng, { icon: makeIcon(chosen), title, alt: title, keyboard: true });
        marker.on("click", onpick);
        marker.addTo(map);
        markers.set(key, marker);
      } else {
        marker.setLatLng(latlng);
        marker.setIcon(makeIcon(chosen));
        marker.options.title = title;
      }
      marker.off("dragend");
      if (draggable) {
        marker.dragging.enable();
        marker.on("dragend", () => movePin(key.slice(4), marker.getLatLng()));
      } else if (marker.dragging) {
        marker.dragging.disable();
      }
      marker.setZIndexOffset(chosen ? 1000 : raised ? 500 : 0);
    };
    for (const place of placesShown()) {
      // Places someone else on the trip saved get a ring, so they read apart from your own.
      put(`place:${place.id}`, [place.lat, place.lon], (chosen) => placeIcon(place, chosen), place.name, () => pick({ type: "place", id: place.id }), false);
    }
    for (const { stay, trip } of logic.stays(snapshot)) {
      const key = stayKey(trip, stay);
      const title = stayTitle(stay);
      const makeIcon = (chosen) => pinIcon({ look: "stay", glyph: PIN_GLYPH.stay, name: title, chosen });
      put(`stay:${key}`, [stay.lat, stay.lon], makeIcon, title, () => pick({ type: "stay", id: key }), false, true);
    }
    for (const pin of pinsShown()) {
      const key = `pin:${pin.client_id}`;
      const isMoving = moving && selected && selected.type === "pin" && selected.id === pin.client_id;
      const title = pinLabel(pin);
      const look = PIN_KINDS.includes(pin.kind) ? `kind-${pin.kind}` : "kind-other";
      const glyph = pin.kind === "other" ? PIN_GLYPH.pin : PIN_GLYPH[pin.kind] || PIN_GLYPH.pin;
      const makeIcon = (chosen) => pinIcon({ look, glyph, name: title, chosen });
      put(key, [pin.lat, pin.lon], makeIcon, title, () => pick({ type: "pin", id: pin.client_id }), isMoving, true);
    }
    if (found) {
      if (!foundMarker) {
        foundMarker = L.marker([found.lat, found.lon], { icon: placeIcon(found, true), interactive: false, keyboard: false }).addTo(map);
      } else {
        foundMarker.setLatLng([found.lat, found.lon]);
        foundMarker.setIcon(placeIcon(found, true));
      }
      foundMarker.setZIndexOffset(1500);
    } else if (foundMarker) {
      foundMarker.remove();
      foundMarker = null;
    }
    const spot = draft || adding || stayAt;
    if (spot) {
      const spotKind = stayAt && !draft && !adding ? "stay" : "other";
      if (!draftMarker) {
        draftMarker = L.marker(spot, { icon: icon(spotKind, true), interactive: false, keyboard: false }).addTo(map);
      } else {
        draftMarker.setLatLng(spot);
        draftMarker.setIcon(icon(spotKind, true));
      }
      draftMarker.setZIndexOffset(2000);
    } else if (draftMarker) {
      draftMarker.remove();
      draftMarker = null;
    }
    for (const [key, marker] of markers) {
      if (!wanted.has(key)) {
        marker.remove();
        markers.delete(key);
      }
    }
  }

  function fitOnce() {
    if (fitted || !snapshot) return;
    // The cities of today's (or the next) trip day first, then everything.
    const chosen = logic.chooseDay(snapshot, new Date().toISOString().slice(0, 10));
    const trip = chosen && snapshot.trips.find((entry) => entry.id === chosen.tripId);
    const day = trip && trip.days.find((entry) => entry.date === chosen.date);
    let points = day ? logic.placesInCities(snapshot, day.cities).filter((p) => p.lat !== null) : [];
    if (!points.length) points = placesShown();
    points = points.map((p) => [p.lat, p.lon]).concat((snapshot.pins || []).filter((pin) => !day || pin.trip_id === trip.id).map((pin) => [pin.lat, pin.lon]));
    if (points.length) map.fitBounds(L.latLngBounds(points).pad(0.15), { maxZoom: 16 });
    fitted = true;
  }

  function pick(target) {
    window.appListen?.stop();
    selected = target;
    found = null;
    adding = null;
    draft = null;
    moving = false;
    renaming = false;
    draw().then(() => keepInView(target));
  }

  // The sheet covers the lower part of the map: move the chosen place into the part above it.
  function keepInView(target) {
    if (!target || sheet.hidden) return;
    const item =
      target.type === "found"
        ? found
        : target.type === "pin"
          ? (snapshot?.pins || []).find((p) => p.client_id === target.id)
          : (snapshot?.places || []).find((p) => p.id === target.id);
    if (!item) return;
    const point = map.latLngToContainerPoint([item.lat, item.lon]);
    const top = (document.querySelector(".app-map-top")?.getBoundingClientRect().bottom || 0) + 24;
    // A place's sheet grows once its photo and text arrive, up to a little over half the screen.
    const sheetTop = target.type === "place" ? Math.min(sheet.getBoundingClientRect().top, window.innerHeight * 0.42) : sheet.getBoundingClientRect().top;
    const bottom = sheetTop - 24;
    if (point.y >= top && point.y <= bottom && point.x > 20 && point.x < holder.clientWidth - 20) return;
    const goal = L.point(holder.clientWidth / 2, Math.max(top, (top + bottom) / 2));
    map.panBy(point.subtract(goal), { animate: true });
  }

  function movePin(clientId, latlng) {
    sync.record({ kind: "pin_update", client_id: clientId, lat: latlng.lat, lon: latlng.lng });
  }

  function button(text, onclick, kind = "secondary", extra = {}) {
    return el("button", { type: "button", class: `btn btn-${kind}`, text, onclick, ...extra });
  }

  // Nothing chosen: the map alone, as in Google Maps. Only a missing connection is mentioned.
  function sheetIdle() {
    if (navigator.onLine) return null;
    return [el("p", { class: "app-sheet-text", text: t.offline })];
  }

  // Where a pasted link or typed numbers point: numbers are read here, links by the server, which
  // can follow a phone's short link.
  async function post(url, fields) {
    const csrf = (document.cookie.match(/(?:^|;\s*)csrftoken=([^;]+)/) || [])[1] || "";
    const response = await fetch(url, {
      method: "POST",
      headers: { "Content-Type": "application/x-www-form-urlencoded", "X-CSRFToken": decodeURIComponent(csrf) },
      body: new URLSearchParams(fields),
      credentials: "same-origin",
    });
    if (!response.ok) throw new Error(navigator.onLine ? t.search_failed : t.offline);
    return response.json();
  }

  async function pointFrom(text) {
    const typed = logic.readCoordinates(text);
    if (typed) return { lat: typed.lat, lng: typed.lon };
    const data = await post(t.link_url, { text });
    if (data.error) throw new Error(data.error);
    return { lat: data.lat, lng: data.lon };
  }

  function linkForm(label, onpoint) {
    const input = el("input", { class: "form-control", id: "pin-link", inputmode: "url", autocomplete: "off", placeholder: "maps.app.goo.gl/…" });
    const note = el("p", { class: "small text-danger mt-1 mb-0", role: "alert" });
    return el(
      "form",
      {
        class: "app-pin-edit",
        onsubmit: async (event) => {
          event.preventDefault();
          if (!input.value.trim()) return;
          note.textContent = t.finding;
          note.className = "small text-body-secondary mt-1 mb-0";
          try {
            const point = await pointFrom(input.value.trim());
            map.setView(point, Math.max(map.getZoom(), 16));
            await onpoint(point);
          } catch (error) {
            note.className = "small text-danger mt-1 mb-0";
            note.textContent = error.message;
          }
        },
      },
      el("label", { class: "form-label small", for: "pin-link", text: t.paste }),
      el("div", { class: "d-flex gap-2" }, input, el("button", { type: "submit", class: "btn btn-outline-primary", text: label })),
      note,
    );
  }

  function sheetDraft() {
    return [
      el("p", { class: "app-sheet-title", text: t.new_pin }),
      el(
        "div",
        { class: "app-kind-grid" },
        PIN_KINDS.map((kind) =>
          el(
            "button",
            {
              type: "button",
              class: "app-kind",
              onclick: async () => {
                const clientId = crypto.randomUUID();
                const point = draft;
                draft = null;
                selected = { type: "pin", id: clientId };
                renaming = true;
                await sync.record({
                  kind: "pin_add",
                  client_id: clientId,
                  kind_of_pin: kind,
                  label: "",
                  lat: point.lat,
                  lon: point.lng,
                  saved_at: new Date().toISOString(),
                  trip_id: null,
                });
              },
            },
            el("span", { class: `app-marker app-marker-${kind}`, "aria-hidden": "true", text: GLYPH[kind] }),
            el("span", { text: t[kind] }),
          ),
        ),
      ),
      el(
        "button",
        { type: "button", class: "app-kind app-kind-wide", onclick: () => startAdding(draft, "") },
        el("span", { class: "app-marker app-marker-place-see", "aria-hidden": "true" }),
        el("span", { text: t.place_to_visit }),
      ),
      el(
        "button",
        { type: "button", class: "app-kind app-kind-wide", onclick: () => startStay(draft, "") },
        el("span", { class: "app-marker app-marker-stay", "aria-hidden": "true", text: GLYPH.stay }),
        el("span", { text: t.set_stay }),
      ),
      button(t.cancel, () => {
        draft = null;
        draw();
      }, "link"),
    ];
  }

  // Saving a spot as a place to visit. The map is asked what's there, to suggest its name; if the
  // name is kept, the map's own place is saved, with its hours, photo and description.
  function startAdding(point, name) {
    draft = null;
    selected = null;
    found = null;
    moving = false;
    adding = { lat: point.lat, lng: point.lng, name, suggested: "", category: "other", looking: navigator.onLine && !name };
    draw();
    if (!adding.looking) return;
    const asked = adding;
    fetch(`${t.whats_here_url}?${new URLSearchParams({ lat: point.lat, lon: point.lng })}`, { credentials: "same-origin" })
      .then((response) => (response.ok ? response.json() : {}))
      .catch(() => ({}))
      .then((data) => {
        if (adding !== asked) return;
        adding.looking = false;
        adding.redraw = true;
        if (data.name && !adding.name) {
          adding.name = data.name;
          adding.suggested = data.name;
          if (data.category) adding.category = data.category;
        }
        drawSheet();
      });
  }

  function sheetAdding() {
    const input = el("input", { class: "form-control", id: "place-name", maxlength: "200", autocomplete: "off", required: true });
    input.value = adding.name;
    input.addEventListener("input", () => {
      adding.name = input.value;
    });
    const note = el("p", { class: "small mt-2 mb-0", role: "status", text: adding.looking ? t.finding : "" });
    const chips = el(
      "div",
      { class: "app-chips mt-2", role: "group", "aria-label": t.category },
      t.categories.map(([value, label]) =>
        el("button", {
          type: "button",
          class: `app-chip${adding.category === value ? " is-on" : ""}`,
          "aria-pressed": adding.category === value ? "true" : "false",
          text: label,
          onclick: (event) => {
            adding.category = value;
            for (const chip of chips.children) {
              const on = chip === event.currentTarget;
              chip.classList.toggle("is-on", on);
              chip.setAttribute("aria-pressed", on ? "true" : "false");
            }
          },
        }),
      ),
    );
    return [
      el("p", { class: "app-sheet-title", text: t.save_as_place }),
      el(
        "form",
        {
          class: "app-pin-edit",
          onsubmit: async (event) => {
            event.preventDefault();
            const name = input.value.trim();
            if (!name) {
              input.focus();
              return;
            }
            const saveButton = event.target.querySelector('button[type="submit"]');
            saveButton.disabled = true;
            note.className = "small text-body-secondary mt-2 mb-0";
            note.textContent = t.saving;
            try {
              const data = await post(t.map_add_url, {
                lat: adding.lat,
                lon: adding.lng,
                name,
                category: adding.category,
                use_map: adding.suggested && name === adding.suggested ? "1" : "0",
              });
              if (data.error) throw new Error(data.error);
              await sync.syncNow();
              if (filter === "pins" || filter === "visited") filter = "all";
              pick({ type: "place", id: data.id });
            } catch (error) {
              saveButton.disabled = false;
              note.className = "small text-danger mt-2 mb-0";
              note.textContent = error.message || t.search_failed;
            }
          },
        },
        el("label", { class: "form-label small", for: "place-name", text: t.place_name }),
        input,
        chips,
        el("div", { class: "app-sheet-actions mt-2" },
          el("button", { type: "submit", class: "btn btn-primary", text: t.save_place }),
          button(t.cancel, () => {
            adding = null;
            draw();
          }),
        ),
        note,
      ),
    ];
  }

  function sheetPin(pin) {
    const header = el(
      "div",
      { class: "app-sheet-head" },
      el("span", { class: `app-marker app-marker-${pin.kind}`, "aria-hidden": "true", text: GLYPH[pin.kind] }),
      el("div", { class: "flex-fill text-break" },
        el("p", { class: "app-sheet-title", text: pinLabel(pin) }),
        el("p", { class: "app-sheet-text", text: `${t[pin.kind] || t.other} · ${t.my_pin}` }),
      ),
      stayToggle(pin),
      button("✕", () => pick(null), "light", { "aria-label": t.close, class: "btn app-sheet-close" }),
    );
    const parts = [header, stayPanel()];
    if (renaming) {
      const input = el("input", { class: "form-control", id: "pin-name", maxlength: "100", autocomplete: "off" });
      input.value = pin.label || "";
      parts.push(
        el(
          "form",
          {
            class: "app-pin-edit",
            onsubmit: async (event) => {
              event.preventDefault();
              renaming = false;
              await sync.record({ kind: "pin_update", client_id: pin.client_id, label: input.value.trim() });
            },
          },
          el("label", { class: "form-label small", for: "pin-name", text: t.name }),
          input,
          el(
            "div",
            { class: "app-chips mt-2", role: "group", "aria-label": t.kind },
            PIN_KINDS.map((kind) =>
              el("button", {
                type: "button",
                class: `app-chip${pin.kind === kind ? " is-on" : ""}`,
                "aria-pressed": pin.kind === kind ? "true" : "false",
                text: t[kind],
                onclick: () => sync.record({ kind: "pin_update", client_id: pin.client_id, kind_of_pin: kind }),
              }),
            ),
          ),
          el("button", { type: "submit", class: "btn btn-primary w-100 mt-2", text: t.save }),
        ),
      );
      setTimeout(() => input.focus(), 50);
      return parts;
    }
    if (moving) {
      parts.push(el("p", { class: "app-sheet-note", role: "status", text: t.moving }));
      parts.push(
        linkForm(t.move_there, async (point) => {
          moving = false;
          await movePin(pin.client_id, point);
        }),
      );
    }
    parts.push(
      el(
        "div",
        { class: "app-sheet-actions" },
        el("a", { class: "btn btn-primary", href: walkTo(pin.lat, pin.lon), rel: "noopener", target: "_blank", text: t.directions }),
        button(moving ? t.done : t.move, () => {
          moving = !moving;
          draw();
        }),
        button(t.name, () => {
          renaming = true;
          moving = false;
          draw();
        }),
        button(t.save_as_place, () => startAdding(L.latLng(pin.lat, pin.lon), pin.label || "")),
        button(t.set_stay, () => startStay(L.latLng(pin.lat, pin.lon), pin.label || "")),
        button(t.remove, async () => {
          if (!(await window.appAsk(t.remove_confirm, { ok: t.remove }))) return;
          selected = null;
          await sync.record({ kind: "pin_remove", client_id: pin.client_id });
        }, "outline-danger"),
      ),
    );
    return parts;
  }

  function sheetPlace(place) {
    return [
      el(
        "div",
        { class: "app-sheet-head" },
        el("span", { class: `app-marker app-marker-place-${place.category || "other"}`, "aria-hidden": "true" }),
        el("div", { class: "flex-fill text-break" },
          el("p", { class: "app-sheet-title", text: `${place.must_see ? "★ " : ""}${place.name}` }),
          el("p", { class: "app-sheet-text", text: [place.category_label, place.status_label].filter(Boolean).join(" · ") }),
        ),
        stayToggle(place),
        button("✕", () => pick(null), "light", { "aria-label": t.close, class: "btn app-sheet-close" }),
      ),
      stayPanel(),
      el(
        "div",
        { class: "app-sheet-actions" },
        el("a", { class: "btn btn-primary", href: place.directions_url, rel: "noopener", target: "_blank", text: t.directions }),
        place.url ? el("a", { class: "btn btn-secondary", href: place.url, text: t.open }) : null,
        button(t.set_stay, () => startStay(L.latLng(place.lat, place.lon), place.name)),
      ),
      placeCard(place),
    ];
  }

  // A place found on OpenStreetMap: go there, save it to your places, or drop a pin on it.
  function sheetFound(place) {
    const note = el("p", { class: "small text-danger mt-2 mb-0", role: "alert" });
    return [
      el(
        "div",
        { class: "app-sheet-head" },
        el("span", { class: `app-marker app-marker-place-${place.category || "other"}`, "aria-hidden": "true" }),
        el("div", { class: "flex-fill text-break" },
          el("p", { class: "app-sheet-title", text: place.name }),
          el("p", { class: "app-sheet-text", text: [place.category_label, place.address, place.locality].filter(Boolean).join(" · ") }),
        ),
        stayToggle(place),
        button("✕", () => {
          found = null;
          draw();
        }, "light", { "aria-label": t.close, class: "btn app-sheet-close" }),
      ),
      stayPanel(),
      el(
        "div",
        { class: "app-sheet-actions" },
        el("a", { class: "btn btn-primary", href: walkTo(place.lat, place.lon), rel: "noopener", target: "_blank", text: t.directions }),
        button(t.save_place, async (event) => {
          const saveButton = event.currentTarget;
          saveButton.disabled = true;
          note.className = "small text-body-secondary mt-2 mb-0";
          note.textContent = t.saving;
          try {
            const data = await post(t.map_save_url, {
              q: osmResults.query,
              ...osmResults.view,
              osm_type: place.osm_type,
              osm_id: place.osm_id,
            });
            if (data.error) throw new Error(data.error);
            await sync.syncNow();
            found = null;
            pick({ type: "place", id: data.id });
          } catch (error) {
            saveButton.disabled = false;
            note.className = "small text-danger mt-2 mb-0";
            note.textContent = error.message || t.no_location;
          }
        }),
        button(t.new_pin, () => {
          draft = L.latLng(place.lat, place.lon);
          found = null;
          draw();
        }),
        button(t.set_stay, () => startStay(L.latLng(place.lat, place.lon), place.name)),
      ),
      note,
    ];
  }

  // The ⌂ button on every place: how far it is from where you stay, and how long it takes.
  let stayPanelNode = null;
  function stayPanel() {
    stayPanelNode = el("div", { class: "app-stay-info", role: "status", hidden: true });
    return stayPanelNode;
  }
  function stayToggle(point) {
    return el("button", {
      type: "button",
      class: "btn app-stay-button",
      "aria-label": t.from_stay,
      "aria-expanded": "false",
      title: t.from_stay,
      text: GLYPH.stay,
      onclick: (event) => {
        const toggle = event.currentTarget;
        const panel = stayPanelNode;
        if (!panel) return;
        const opening = panel.hidden;
        panel.hidden = !opening;
        toggle.setAttribute("aria-expanded", opening ? "true" : "false");
        if (opening) panel.replaceChildren(...stayLines(point));
      },
    });
  }
  function stayLines(point) {
    const from = logic.fromStay(snapshot, point);
    if (!from) return [el("p", { class: "app-sheet-text mb-0", text: t.no_stay })];
    const route = `https://www.google.com/maps/dir/?api=1&travelmode=walking&origin=${from.stay.lat},${from.stay.lon}&destination=${point.lat},${point.lon}`;
    return [
      el("p", { class: "app-stay-title", text: fill(t.from_stay_in, { city: from.stay.city }) + (from.stay.name ? ` · ${from.stay.name}` : "") }),
      el(
        "ul",
        { class: "app-stay-times" },
        el("li", {}, el("strong", { text: logic.formatDistance(from.walk.metres, decimal) })),
        el("li", { text: `${duration(from.walk.minutes)} ${t.on_foot}` }),
        el("li", { text: `${duration(from.transit.minutes)} ${t.by_transit}` }),
        el("li", { text: `${duration(from.car.minutes)} ${t.by_car}` }),
      ),
      el("p", { class: "app-sheet-text mb-1", text: t.estimate_note }),
      el("a", { class: "small", href: route, rel: "noopener", target: "_blank", text: t.route_from_stay }),
    ];
  }

  // Choosing which city of which trip a spot is the stay for.
  function startStay(point, name) {
    draft = null;
    found = null;
    adding = null;
    selected = null;
    stayAt = { lat: point.lat, lng: point.lng, name: name || "" };
    draw();
  }

  function stayChoices() {
    const today = new Date().toLocaleDateString("sv");
    const choices = [];
    for (const trip of snapshot?.trips || []) {
      if (!trip.can_edit) continue;
      for (const stay of trip.stays || []) choices.push({ trip, stay, now: stay.starts_on <= today && today <= stay.ends_on });
    }
    // The city you're in today first, then in the order of the trips.
    return choices.sort((a, b) => b.now - a.now || a.stay.starts_on.localeCompare(b.stay.starts_on));
  }

  function sheetStayChoose() {
    const note = el("p", { class: "small text-danger mt-2 mb-0", role: "alert" });
    const name = el("input", { class: "form-control", id: "stay-name", maxlength: "200", autocomplete: "off" });
    name.value = stayAt.name;
    const choices = stayChoices();
    const cancel = button(t.cancel, () => {
      stayAt = null;
      draw();
    }, "link");
    if (!choices.length) return [el("p", { class: "app-sheet-title", text: t.set_stay }), el("p", { class: "app-sheet-text", text: t.stay_none_editable }), cancel];
    const dates = (stay) => `${stay.starts_on.slice(8)}/${stay.starts_on.slice(5, 7)} – ${stay.ends_on.slice(8)}/${stay.ends_on.slice(5, 7)}`;
    return [
      el("p", { class: "app-sheet-title", text: t.set_stay }),
      el("label", { class: "form-label small", for: "stay-name", text: t.name }),
      name,
      el("p", { class: "app-sheet-text mt-2 mb-1", text: t.stay_in }),
      el(
        "div",
        { class: "app-stay-choices" },
        choices.map(({ trip, stay }) =>
          el(
            "button",
            {
              type: "button",
              class: "app-choice-row",
              onclick: async (event) => {
                const chosen = event.currentTarget;
                chosen.disabled = true;
                note.className = "small text-body-secondary mt-2 mb-0";
                note.textContent = t.saving;
                try {
                  const data = await post(stayUrl(trip.id, stay.stop_id), { via: "map", name: name.value.trim(), lat: stayAt.lat, lon: stayAt.lng });
                  if (data.error) throw new Error(data.error);
                  stayAt = null;
                  await sync.syncNow();
                  pick({ type: "stay", id: stayKey(trip, stay) });
                } catch (error) {
                  chosen.disabled = false;
                  note.className = "small text-danger mt-2 mb-0";
                  note.textContent = error.message;
                }
              },
            },
            el("strong", { text: `${stay.city}${stay.lat !== null ? " ⌂" : ""}` }),
            el("span", { text: `${dates(stay)} · ${trip.name}` }),
          ),
        ),
      ),
      note,
      cancel,
    ];
  }

  function sheetStay({ stay, trip }) {
    const note = el("p", { class: "small text-danger mt-2 mb-0", role: "alert" });
    return [
      el(
        "div",
        { class: "app-sheet-head" },
        el("span", { class: "app-marker app-marker-stay", "aria-hidden": "true", text: GLYPH.stay }),
        el("div", { class: "flex-fill text-break" },
          el("p", { class: "app-sheet-title", text: stayTitle(stay) }),
          el("p", { class: "app-sheet-text", text: `${fill(t.stay_of, { city: stay.city })} · ${trip.name}` }),
        ),
        button("✕", () => pick(null), "light", { "aria-label": t.close, class: "btn app-sheet-close" }),
      ),
      el(
        "div",
        { class: "app-sheet-actions" },
        el("a", { class: "btn btn-primary", href: walkTo(stay.lat, stay.lon), rel: "noopener", target: "_blank", text: t.directions }),
        trip.can_edit
          ? button(t.stay_remove, async () => {
              if (!(await window.appAsk(t.stay_remove_confirm, { ok: t.stay_remove }))) return;
              try {
                const data = await post(stayUrl(trip.id, stay.stop_id), { via: "map", clear: "1" });
                if (data.error) throw new Error(data.error);
                selected = null;
                await sync.syncNow();
              } catch (error) {
                note.textContent = error.message;
              }
            }, "outline-danger")
          : null,
      ),
      note,
    ];
  }

  // Photo, rating, description and Listen, from the server: they need a connection anyway.
  function placeCard(place) {
    const holder = el("div", { class: "app-map-card" });
    if (!place.url || !navigator.onLine) return holder;
    const show = (html) => {
      holder.innerHTML = html; // the app's own template, with everything escaped there
      if (window.htmx) window.htmx.process(holder);
      window.appListen?.bindAll(holder);
    };
    if (cards.has(place.id)) {
      show(cards.get(place.id));
      return holder;
    }
    holder.append(el("p", { class: "app-sheet-text app-loading" }, el("span", { class: "app-panda", "aria-hidden": "true" }), t.loading));
    fetch(place.card_url || `${place.url}card/`, { credentials: "same-origin" })
      .then((response) => (response.ok ? response.text() : ""))
      .then((html) => {
        cards.set(place.id, html);
        if (selected?.type === "place" && selected.id === place.id) show(html);
      })
      .catch(() => holder.replaceChildren());
    return holder;
  }

  function drawSheet() {
    let parts;
    const pin = selected?.type === "pin" && (snapshot?.pins || []).find((p) => p.client_id === selected.id);
    const place = selected?.type === "place" && (snapshot?.places || []).find((p) => p.id === selected.id);
    const stayEntry = selected?.type === "stay" && findStay(selected.id);
    if (!snapshot) parts = [el("p", { class: "app-sheet-text", text: t.never_synced })];
    else if (adding) parts = sheetAdding();
    else if (draft) parts = sheetDraft();
    else if (stayAt) parts = sheetStayChoose();
    else if (found) parts = sheetFound(found);
    else if (pin) parts = sheetPin(pin);
    else if (place) parts = sheetPlace(place);
    else if (stayEntry) parts = sheetStay(stayEntry);
    else parts = sheetIdle();
    const open = Boolean(parts && parts.length);
    // Keep the open card in place while the phone's copy refreshes underneath it.
    // While a name is being typed, a refresh of the phone's copy mustn't redraw the form under it.
    if (adding && sheet.dataset.showing === "adding" && !adding.redraw) return;
    if (adding) adding.redraw = false;
    if (stayAt && !adding && !draft && sheet.dataset.showing === "stay") return;
    const showing = adding ? "adding" : stayAt && !draft ? "stay" : place && !draft && !found ? `place:${place.id}` : "";
    if (open && showing.startsWith("place:") && sheet.dataset.showing === showing) return;
    sheet.dataset.showing = showing;
    sheet.hidden = !open;
    document.body.classList.toggle("app-map-sheet-open", open);
    sheet.replaceChildren(...(open ? [el("span", { class: "app-sheet-grip", "aria-hidden": "true" }), ...parts] : []));
  }

  async function draw() {
    snapshot = await store.getSnapshot();
    drawFilters();
    drawMarkers();
    fitOnce();
    drawSheet();
  }

  // Search: your pins and places as you type; numbers or a Google Maps link go to that spot.
  function closeResults() {
    results.hidden = true;
    searchInput.setAttribute("aria-expanded", "false");
  }

  function resultRow(label, sub, onchoose, markerClass, glyph) {
    return el(
      "button",
      { type: "button", class: "app-map-result", onclick: onchoose },
      el("span", { class: `app-marker ${markerClass}`, "aria-hidden": "true", text: glyph || "" }),
      el("span", { class: "flex-fill text-break" }, el("span", { class: "d-block", text: label }), sub ? el("span", { class: "app-sheet-text d-block", text: sub }) : null),
    );
  }

  function goTo(entry) {
    found = null;
    closeResults();
    searchInput.blur();
    const item = entry.item;
    if (entry.type === "place" && filter === "pins") filter = "all";
    if (entry.type === "pin" && (filter === "want" || filter === "visited")) filter = "all";
    if (entry.type === "place" && filter === "visited" && item.status !== "visited") filter = "all";
    if (entry.type === "place" && filter === "want" && item.status === "visited") filter = "all";
    map.setView([item.lat, item.lon], Math.max(map.getZoom(), 16), { animate: false });
    pick({ type: entry.type, id: entry.type === "pin" ? item.client_id : item.id });
  }

  async function dropAt(text) {
    closeResults();
    searchInput.blur();
    try {
      const point = await pointFrom(text);
      map.setView(point, Math.max(map.getZoom(), 16));
      selected = null;
      moving = false;
      adding = null;
      found = null;
      draft = point;
      draw();
    } catch (error) {
      results.replaceChildren(el("p", { class: "app-map-results-note text-danger", role: "alert", text: error.message }));
      results.hidden = false;
    }
  }

  function drawResults() {
    const query = searchInput.value.trim();
    searchClear.hidden = !query;
    const rows = [];
    const point = logic.readCoordinates(query);
    const isLink = /^https?:\/\/|\bmaps\.app\.goo\.gl\/|google\.[a-z.]+\/maps/i.test(query);
    if (!query) {
      rows.push(el("p", { class: "app-map-results-note", text: t.tip }));
    } else if (point) {
      rows.push(resultRow(fill(t.go_here, { point: `${point.lat}, ${point.lon}` }), t.new_pin, () => dropAt(query), "app-marker-other", "★"));
    } else if (isLink) {
      rows.push(resultRow(t.open_link, t.new_pin, () => dropAt(query), "app-marker-other", "★"));
    } else {
      const mine = logic.searchMap(snapshot, query, t, osmResults && osmResults.query === query ? 3 : 8);
      for (const entry of mine) {
        if (entry.type === "pin") {
          rows.push(resultRow(entry.name, `${t[entry.item.kind] || t.other} · ${t.my_pin}`, () => goTo(entry), `app-marker-${entry.item.kind}`, GLYPH[entry.item.kind]));
        } else {
          const sub = [entry.item.category_label, entry.item.locality].filter(Boolean).join(" · ");
          rows.push(resultRow(entry.name, sub, () => goTo(entry), `app-marker-place-${entry.item.category || "other"}`));
        }
      }
      if (!mine.length && !(osmResults && osmResults.query === query)) rows.push(el("p", { class: "app-map-results-note", text: t.no_results }));
      if (osmResults && osmResults.query === query) {
        rows.push(el("p", { class: "app-map-results-head", text: t.on_osm }));
        if (osmResults.loading) rows.push(el("p", { class: "app-map-results-note", role: "status", text: t.searching }));
        else if (osmResults.error) rows.push(el("p", { class: "app-map-results-note text-danger", role: "alert", text: osmResults.error }));
        else if (!osmResults.results.length) rows.push(el("p", { class: "app-map-results-note", text: t.nothing_found }));
        for (const result of osmResults.results || []) {
          const sub = [result.category_label, result.saved_id ? t.in_your_places : result.locality].filter(Boolean).join(" · ");
          rows.push(resultRow(result.name, sub, () => showFound(result), `app-marker-place-${result.category || "other"}`));
        }
      } else {
        rows.push(
          el("button", { type: "button", class: "app-map-result app-map-result-more", onclick: () => searchOsm(query) },
            el("span", { class: "app-map-search-icon-small", "aria-hidden": "true", text: "⌕" }),
            el("span", { text: fill(t.search_map, { text: query }) }),
          ),
        );
      }
    }
    results.replaceChildren(...rows);
    results.hidden = false;
    searchInput.setAttribute("aria-expanded", "true");
  }

  // OpenStreetMap is asked only when the search is sent, never while typing: its rules ask that.
  async function searchOsm(query) {
    if (!navigator.onLine) {
      osmResults = { query, view: {}, results: [], error: t.offline };
      drawResults();
      return;
    }
    const bounds = map.getBounds();
    const view = { west: bounds.getWest(), south: bounds.getSouth(), east: bounds.getEast(), north: bounds.getNorth() };
    osmResults = { query, view, results: [], loading: true };
    drawResults();
    try {
      const response = await fetch(`${t.map_search_url}?${new URLSearchParams({ q: query, ...view })}`, { credentials: "same-origin" });
      if (!response.ok) throw new Error(t.search_failed);
      const data = await response.json();
      if (osmResults.query !== query) return;
      osmResults = { query, view, results: data.results || [], error: data.error };
    } catch (error) {
      osmResults = { query, view, results: [], error: error.message || t.search_failed };
    }
    if (searchInput.value.trim() === query) drawResults();
  }

  function showFound(result) {
    closeResults();
    searchInput.blur();
    if (result.saved_id && (snapshot?.places || []).some((p) => p.id === result.saved_id)) {
      if (filter !== "all") filter = "all";
      map.setView([result.lat, result.lon], Math.max(map.getZoom(), 16), { animate: false });
      pick({ type: "place", id: result.saved_id });
      return;
    }
    selected = null;
    draft = null;
    adding = null;
    moving = false;
    found = result;
    map.setView([result.lat, result.lon], Math.max(map.getZoom(), 16), { animate: false });
    draw().then(() => keepInView({ type: "found" }));
  }

  searchInput.addEventListener("input", drawResults);
  searchInput.addEventListener("focus", drawResults);
  searchInput.addEventListener("keydown", (event) => {
    if (event.key === "Escape") {
      closeResults();
      searchInput.blur();
    }
  });
  // Search (Enter): a link or numbers go there; anything else is looked up on OpenStreetMap.
  searchForm.addEventListener("submit", (event) => {
    event.preventDefault();
    const query = searchInput.value.trim();
    if (!query) return;
    const first = results.querySelector(".app-map-result");
    if (logic.readCoordinates(query) || /^https?:\/\//i.test(query)) {
      if (first) first.click();
      return;
    }
    searchOsm(query);
  });
  searchClear.addEventListener("click", () => {
    searchInput.value = "";
    searchClear.hidden = true;
    searchInput.focus();
    drawResults();
  });
  // Names appear on the pins once zoomed in close enough to read them, and go when zoomed out.
  let labelled = null;
  map.on("zoomend", () => {
    const now = map.getZoom() >= LABEL_ZOOM;
    if (now !== labelled) {
      labelled = now;
      drawMarkers();
    }
  });

  map.on("movestart", () => {
    if (document.activeElement !== searchInput) closeResults();
  });

  // Touch and hold (or right-click) an empty spot to add a pin there.
  map.on("contextmenu", (event) => {
    adding = null;
    found = null;
    selected = null;
    moving = false;
    draft = event.latlng;
    draw();
  });
  map.on("click", (event) => {
    if (!results.hidden) {
      closeResults();
      searchInput.blur();
      return;
    }
    if (moving && selected?.type === "pin") {
      movePin(selected.id, event.latlng);
      return;
    }
    if (adding) return; // a half-typed name isn't thrown away by a stray tap
    if (selected || draft || found) {
      selected = null;
      draft = null;
      found = null;
      draw();
    }
  });

  document.getElementById("map-me").addEventListener("click", () => {
    if (!navigator.geolocation) {
      window.appTell(t.no_location);
      return;
    }
    const found = (position) => {
      const latlng = [position.coords.latitude, position.coords.longitude];
      if (!meMarker) {
        meMarker = L.circleMarker(latlng, { radius: 8, color: "#ffffff", weight: 3, fillColor: "#1d4ed8", fillOpacity: 1 }).addTo(map);
        meMarker.bindTooltip(t.you_are_here);
      } else {
        meMarker.setLatLng(latlng);
      }
      map.setView(latlng, Math.max(map.getZoom(), 16));
    };
    navigator.geolocation.getCurrentPosition(
      found,
      (error) => {
        if (error && error.code === 1) {
          window.appTell(t.location_denied);
          return;
        }
        navigator.geolocation.getCurrentPosition(found, () => window.appTell(t.no_location), {
          enableHighAccuracy: false,
          timeout: 20000,
          maximumAge: 300000,
        });
      },
      { enableHighAccuracy: true, timeout: 10000, maximumAge: 30000 },
    );
  });

  document.addEventListener("travel:updated", draw);
  window.addEventListener("online", draw);
  window.addEventListener("offline", draw);
  draw();
})();
