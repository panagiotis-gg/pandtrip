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
  const PIN_KINDS = ["hotel", "car", "other"];
  const GLYPH = { hotel: "H", car: "P", other: "★" };

  let snapshot = null;
  let filter = "all";
  let selected = null; // { type: "pin", id } or { type: "place", id }
  let draft = null; // where a new pin will go
  let moving = false;
  let renaming = false;
  let fitted = false;
  let meMarker = null;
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
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 19,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);
  map.attributionControl.setPrefix(false);

  // Marker drawings hold no data, only a fixed letter, so they can be HTML safely.
  const icon = (kind, chosen) =>
    L.divIcon({
      className: "",
      html: `<span class="app-marker app-marker-${kind}${chosen ? " is-chosen" : ""}">${GLYPH[kind] || ""}</span>`,
      iconSize: [34, 34],
      iconAnchor: [17, 17],
    });

  const pinLabel = (pin) => pin.label || t[pin.kind] || t.other;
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
    const put = (key, latlng, kind, title, onpick, draggable) => {
      wanted.add(key);
      const chosen = selected && `${selected.type}:${selected.id}` === key;
      let marker = markers.get(key);
      if (!marker) {
        marker = L.marker(latlng, { icon: icon(kind, chosen), title, alt: title, keyboard: true });
        marker.on("click", onpick);
        marker.addTo(map);
        markers.set(key, marker);
      } else {
        marker.setLatLng(latlng);
        marker.setIcon(icon(kind, chosen));
        marker.options.title = title;
      }
      marker.off("dragend");
      if (draggable) {
        marker.dragging.enable();
        marker.on("dragend", () => movePin(key.slice(4), marker.getLatLng()));
      } else if (marker.dragging) {
        marker.dragging.disable();
      }
      marker.setZIndexOffset(chosen ? 1000 : kind in GLYPH ? 500 : 0);
    };
    for (const place of placesShown()) {
      put(`place:${place.id}`, [place.lat, place.lon], `place-${place.category || "other"}`, place.name, () => pick({ type: "place", id: place.id }), false);
    }
    for (const pin of pinsShown()) {
      const key = `pin:${pin.client_id}`;
      const isMoving = moving && selected && selected.type === "pin" && selected.id === pin.client_id;
      put(key, [pin.lat, pin.lon], pin.kind, pinLabel(pin), () => pick({ type: "pin", id: pin.client_id }), isMoving);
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
    selected = target;
    draft = null;
    moving = false;
    renaming = false;
    draw();
  }

  function movePin(clientId, latlng) {
    sync.record({ kind: "pin_update", client_id: clientId, lat: latlng.lat, lon: latlng.lng });
  }

  function button(text, onclick, kind = "secondary", extra = {}) {
    return el("button", { type: "button", class: `btn btn-${kind}`, text, onclick, ...extra });
  }

  function sheetIdle() {
    const count = placesShown().length + pinsShown().length;
    return [
      el("p", { class: "app-sheet-title", text: fill(t.count, { count }) }),
      el("p", { class: "app-sheet-text", text: navigator.onLine ? t.hint : t.offline }),
    ];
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
      button(t.cancel, () => {
        draft = null;
        draw();
      }, "link"),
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
      button("✕", () => pick(null), "light", { "aria-label": t.close, class: "btn app-sheet-close" }),
    );
    const parts = [header];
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
    if (moving) parts.push(el("p", { class: "app-sheet-note", role: "status", text: t.moving }));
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
        button(t.remove, async () => {
          if (!window.confirm(t.remove_confirm)) return;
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
        button("✕", () => pick(null), "light", { "aria-label": t.close, class: "btn app-sheet-close" }),
      ),
      el(
        "div",
        { class: "app-sheet-actions" },
        el("a", { class: "btn btn-primary", href: place.directions_url, rel: "noopener", target: "_blank", text: t.directions }),
        place.url ? el("a", { class: "btn btn-secondary", href: place.url, text: t.open }) : null,
      ),
    ];
  }

  function drawSheet() {
    let parts;
    const pin = selected?.type === "pin" && (snapshot?.pins || []).find((p) => p.client_id === selected.id);
    const place = selected?.type === "place" && (snapshot?.places || []).find((p) => p.id === selected.id);
    if (!snapshot) parts = [el("p", { class: "app-sheet-text", text: t.never_synced })];
    else if (draft) parts = sheetDraft();
    else if (pin) parts = sheetPin(pin);
    else if (place) parts = sheetPlace(place);
    else parts = sheetIdle();
    sheet.replaceChildren(el("span", { class: "app-sheet-grip", "aria-hidden": "true" }), ...parts);
  }

  async function draw() {
    snapshot = await store.getSnapshot();
    drawFilters();
    drawMarkers();
    fitOnce();
    drawSheet();
  }

  // Touch and hold (or right-click) an empty spot to add a pin there.
  map.on("contextmenu", (event) => {
    selected = null;
    moving = false;
    draft = event.latlng;
    draw();
  });
  map.on("click", (event) => {
    if (moving && selected?.type === "pin") {
      movePin(selected.id, event.latlng);
      return;
    }
    if (selected || draft) {
      selected = null;
      draft = null;
      draw();
    }
  });

  document.getElementById("map-me").addEventListener("click", () => {
    if (!navigator.geolocation) {
      window.alert(t.no_location);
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
          window.alert(t.location_denied);
          return;
        }
        navigator.geolocation.getCurrentPosition(found, () => window.alert(t.no_location), {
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
