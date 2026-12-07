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
  const GLYPH = { hotel: "H", car: "P", other: "★" };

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
  // OpenStreetMap's free map, toned down in CSS (.app-map .leaflet-tile-pane) so places stand out.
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
      iconSize: kind in GLYPH ? [30, 30] : [18, 18],
      iconAnchor: kind in GLYPH ? [15, 15] : [9, 9],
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
      // Places someone else on the trip saved get a ring, so they read apart from your own.
      const kind = `place-${place.category || "other"}${place.shared_by ? " app-marker-shared" : ""}`;
      put(`place:${place.id}`, [place.lat, place.lon], kind, place.name, () => pick({ type: "place", id: place.id }), false);
    }
    for (const pin of pinsShown()) {
      const key = `pin:${pin.client_id}`;
      const isMoving = moving && selected && selected.type === "pin" && selected.id === pin.client_id;
      put(key, [pin.lat, pin.lon], pin.kind, pinLabel(pin), () => pick({ type: "pin", id: pin.client_id }), isMoving);
    }
    if (found) {
      if (!foundMarker) {
        foundMarker = L.marker([found.lat, found.lon], { icon: icon(`place-${found.category || "other"}`, true), interactive: false, keyboard: false }).addTo(map);
      } else {
        foundMarker.setLatLng([found.lat, found.lon]);
        foundMarker.setIcon(icon(`place-${found.category || "other"}`, true));
      }
      foundMarker.setZIndexOffset(1500);
    } else if (foundMarker) {
      foundMarker.remove();
      foundMarker = null;
    }
    const spot = draft || adding;
    if (spot) {
      if (!draftMarker) {
        draftMarker = L.marker(spot, { icon: icon("other", true), interactive: false, keyboard: false }).addTo(map);
      } else {
        draftMarker.setLatLng(spot);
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
        button("✕", () => {
          found = null;
          draw();
        }, "light", { "aria-label": t.close, class: "btn app-sheet-close" }),
      ),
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
    if (!snapshot) parts = [el("p", { class: "app-sheet-text", text: t.never_synced })];
    else if (adding) parts = sheetAdding();
    else if (draft) parts = sheetDraft();
    else if (found) parts = sheetFound(found);
    else if (pin) parts = sheetPin(pin);
    else if (place) parts = sheetPlace(place);
    else parts = sheetIdle();
    const open = Boolean(parts && parts.length);
    // Keep the open card in place while the phone's copy refreshes underneath it.
    // While a name is being typed, a refresh of the phone's copy mustn't redraw the form under it.
    if (adding && sheet.dataset.showing === "adding" && !adding.redraw) return;
    if (adding) adding.redraw = false;
    const showing = adding ? "adding" : place && !draft && !found ? `place:${place.id}` : "";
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
