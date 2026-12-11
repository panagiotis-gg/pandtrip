// Pure helpers for the travel-day screen: no page, storage or network, so Node can test them.
(function (root) {
  "use strict";

  const EARTH_METRES = 6371000;
  const COMPASS = ["n", "ne", "e", "se", "s", "sw", "w", "nw"];

  function toRadians(degrees) {
    return (degrees * Math.PI) / 180;
  }

  function distanceMetres(a, b) {
    const phi1 = toRadians(a.lat);
    const phi2 = toRadians(b.lat);
    const dPhi = toRadians(b.lat - a.lat);
    const dLambda = toRadians(b.lon - a.lon);
    const h =
      Math.sin(dPhi / 2) ** 2 + Math.cos(phi1) * Math.cos(phi2) * Math.sin(dLambda / 2) ** 2;
    return 2 * EARTH_METRES * Math.asin(Math.sqrt(h));
  }

  // Which way to head from a to b: one of eight compass points.
  function compassPoint(a, b) {
    const phi1 = toRadians(a.lat);
    const phi2 = toRadians(b.lat);
    const dLambda = toRadians(b.lon - a.lon);
    const y = Math.sin(dLambda) * Math.cos(phi2);
    const x = Math.cos(phi1) * Math.sin(phi2) - Math.sin(phi1) * Math.cos(phi2) * Math.cos(dLambda);
    const bearing = ((Math.atan2(y, x) * 180) / Math.PI + 360) % 360;
    return COMPASS[Math.round(bearing / 45) % 8];
  }

  function formatDistance(metres, decimalSeparator) {
    if (metres < 1000) return `${Math.round(metres / 10) * 10} m`;
    return `${(metres / 1000).toFixed(1).replace(".", decimalSeparator || ".")} km`;
  }

  // The day to open on: today if a trip covers it, otherwise the next trip's first day.
  function chooseDay(snapshot, todayIso) {
    const trips = (snapshot && snapshot.trips) || [];
    for (const trip of trips) {
      const index = trip.days.findIndex((day) => day.date === todayIso);
      if (index >= 0) return { tripId: trip.id, date: todayIso };
    }
    const upcoming = trips
      .filter((trip) => trip.days.length && trip.days[0].date > todayIso)
      .sort((a, b) => (a.days[0].date < b.days[0].date ? -1 : 1));
    if (upcoming.length) return { tripId: upcoming[0].id, date: upcoming[0].days[0].date };
    if (trips.length && trips[0].days.length) {
      return { tripId: trips[0].id, date: trips[0].days[0].date };
    }
    return null;
  }

  function findItem(snapshot, itemId) {
    for (const trip of snapshot.trips || []) {
      for (const day of trip.days) {
        const item = day.items.find((entry) => entry.id === itemId);
        if (item) return item;
      }
    }
    return null;
  }

  // Show a change straight away on the phone, before the server has it.
  function applyLocal(snapshot, op) {
    if (op.kind === "item_done") {
      const item = findItem(snapshot, op.item_id);
      if (item) item.status = op.done ? "done" : "planned";
      if (item && item.saved_place_id) {
        const saved = (snapshot.places || []).find((p) => p.id === item.saved_place_id);
        if (saved && op.done) saved.status = "visited";
      }
    } else if (op.kind === "item_note") {
      const item = findItem(snapshot, op.item_id);
      if (item) item.note = op.note;
    } else if (op.kind === "item_time") {
      const item = findItem(snapshot, op.item_id);
      if (item) {
        item.starts_at = op.starts_at;
        item.ends_at = op.ends_at;
      }
    } else if (op.kind === "item_skip" || op.kind === "item_restore") {
      const item = findItem(snapshot, op.item_id);
      if (item) item.status = op.kind === "item_skip" ? "skipped" : "planned";
      const saved = item && (snapshot.places || []).find((p) => p.id === item.saved_place_id);
      if (saved && op.kind === "item_skip" && saved.status === "scheduled") saved.status = "want";
      if (saved && op.kind === "item_restore" && saved.status === "want") saved.status = "scheduled";
    } else if (op.kind === "item_delay") {
      delayLocal(snapshot, op.item_id, op.minutes);
    } else if (op.kind === "place_status" || op.kind === "place_note") {
      const saved = (snapshot.places || []).find((p) => p.id === op.saved_id);
      if (saved && op.kind === "place_status") saved.status = op.status;
      if (saved && op.kind === "place_note") saved.note = op.note;
    } else if (op.kind === "pin_add") {
      snapshot.pins = (snapshot.pins || []).filter((pin) => pin.client_id !== op.client_id);
      snapshot.pins.unshift({
        client_id: op.client_id,
        kind: op.kind_of_pin,
        label: op.label,
        lat: op.lat,
        lon: op.lon,
        accuracy: op.accuracy,
        saved_at: op.saved_at,
        trip_id: op.trip_id,
      });
    } else if (op.kind === "pin_update") {
      const pin = (snapshot.pins || []).find((entry) => entry.client_id === op.client_id);
      if (pin) {
        if ("lat" in op) {
          pin.lat = op.lat;
          pin.lon = op.lon;
          pin.accuracy = null;
        }
        if ("label" in op) pin.label = op.label;
        if (op.kind_of_pin) pin.kind = op.kind_of_pin;
      }
    } else if (op.kind === "pin_remove") {
      snapshot.pins = (snapshot.pins || []).filter((pin) => pin.client_id !== op.client_id);
    } else if (op.kind === "journal") {
      const trip = (snapshot.trips || []).find((entry) => entry.id === op.trip_id);
      const day = trip && trip.days.find((entry) => entry.date === op.date);
      if (day) day.journal = op.text.trim();
    } else if (op.kind === "packing_add" || op.kind === "packing_toggle") {
      const trip = (snapshot.trips || []).find((entry) => entry.id === op.trip_id);
      if (trip) {
        trip.packing = trip.packing || [];
        const thing = trip.packing.find(
          (entry) => (op.item_id != null && entry.id === op.item_id) || (op.client_id && entry.client_id === op.client_id),
        );
        if (op.kind === "packing_toggle" && thing) thing.packed = Boolean(op.packed);
        if (op.kind === "packing_add" && !thing) {
          trip.packing.push({ id: null, client_id: op.client_id, text: op.text, packed: false });
        }
      }
    }
    return snapshot;
  }

  function shiftClock(hhmm, minutes) {
    const [hours, mins] = hhmm.split(":").map(Number);
    const total = (((hours * 60 + mins + minutes) % 1440) + 1440) % 1440;
    return `${String(Math.floor(total / 60)).padStart(2, "0")}:${String(total % 60).padStart(2, "0")}`;
  }

  // Running late: this stop and every later planned stop that day move by the same amount.
  function delayLocal(snapshot, itemId, minutes) {
    for (const trip of snapshot.trips || []) {
      for (const day of trip.days) {
        const item = day.items.find((entry) => entry.id === itemId);
        if (!item) continue;
        for (const other of day.items) {
          const later =
            other === item ||
            (other.status === "planned" &&
              (other.starts_at > item.starts_at || (other.starts_at === item.starts_at && other.id > item.id)));
          if (later) {
            other.starts_at = shiftClock(other.starts_at, minutes);
            other.ends_at = shiftClock(other.ends_at, minutes);
          }
        }
        return snapshot;
      }
    }
    return snapshot;
  }

  // Saved places still to visit within reach of where the person stands, nearest first.
  function nearby(snapshot, here, withinMetres, limit) {
    return (snapshot.places || [])
      .filter((place) => (place.status === "want" || place.status === "scheduled") && place.lat !== null && place.lon !== null)
      .map((place) => ({ place, metres: distanceMetres(here, place) }))
      .filter((entry) => entry.metres <= withinMetres)
      .sort((a, b) => (b.place.must_see - a.place.must_see) || a.metres - b.metres)
      .slice(0, limit);
  }

  // The same change again, starting from the version the server has now: "keep mine".
  // The journal has no version: "keep mine" starts from the text that's there now.
  function retryOnTop(op, current, newOpId) {
    if (op.kind === "journal") return Object.assign({}, op, { op_id: newOpId, base: current.text });
    return Object.assign({}, op, { op_id: newOpId, version: current.version });
  }

  // Lower case without accents, so "Lisboa", "LISBOA" and "Lisbóa" compare equal.
  function plain(text) {
    return (text || "")
      .normalize("NFD")
      .replace(/[̀-ͯ]/g, "")
      .toLowerCase()
      .trim();
  }

  // "37.9715, 23.7257" typed or pasted: the point, or null.
  function readCoordinates(text) {
    const match = /^\s*(-?\d{1,2}(?:\.\d+)?)\s*[,;\s]\s*(-?\d{1,3}(?:\.\d+)?)\s*$/.exec(text || "");
    if (!match) return null;
    const lat = Number(match[1]);
    const lon = Number(match[2]);
    if (Math.abs(lat) > 90 || Math.abs(lon) > 180 || (lat === 0 && lon === 0)) return null;
    return { lat, lon };
  }

  // Pins and saved places whose name (or city, or kind) holds every word typed, best first:
  // names that start with the text, then names that hold it, then the rest.
  function searchMap(snapshot, query, labels = {}, limit = 8) {
    const words = plain(query).split(/\s+/).filter(Boolean);
    if (!words.length) return [];
    const found = [];
    const consider = (type, item, name, extra) => {
      const haystack = plain([name, extra].join(" "));
      if (!words.every((word) => haystack.includes(word))) return;
      const title = plain(name);
      const whole = plain(query);
      const rank = title.startsWith(whole) ? 0 : title.includes(whole) ? 1 : 2;
      found.push({ type, item, name, rank });
    };
    for (const pin of snapshot?.pins || []) {
      const kind = labels[pin.kind] || "";
      consider("pin", pin, pin.label || kind, kind);
    }
    for (const place of snapshot?.places || []) {
      if (place.lat === null || place.lon === null) continue;
      consider("place", place, place.name, [place.locality, place.category_label].join(" "));
    }
    found.sort((a, b) => a.rank - b.rank || (a.type === b.type ? 0 : a.type === "pin" ? -1 : 1) || a.name.localeCompare(b.name));
    return found.slice(0, limit);
  }

  // Saved places in the day's cities that are still to visit.
  // withVisited keeps the ones already visited too, so they can show ticked.
  function placesInCities(snapshot, cities, withVisited = false) {
    const names = cities.map(plain).filter(Boolean);
    return (snapshot.places || []).filter((place) => {
      const open = place.status === "want" || place.status === "scheduled";
      if (!open && !(withVisited && place.status === "visited")) return false;
      const locality = plain(place.locality);
      return locality && names.some((name) => name.includes(locality) || locality.includes(name));
    });
  }

  // Rough door-to-door times in a city, the same figures the server uses (apps/trips/routing.py):
  // metres per minute, how much longer streets are than a straight line, and minutes before moving.
  const SPEEDS = {
    walk: { perMinute: 75, detour: 1.3, overhead: 0 },
    transit: { perMinute: 300, detour: 1.4, overhead: 8 },
    car: { perMinute: 400, detour: 1.4, overhead: 5 },
  };

  function travelEstimate(mode, a, b) {
    const speed = SPEEDS[mode];
    const metres = distanceMetres(a, b) * speed.detour;
    let minutes = metres / speed.perMinute;
    if (minutes >= 1) minutes += speed.overhead;
    return { minutes: Math.round(minutes), metres: Math.round(metres) };
  }

  // Every stay with a position, in all the phone's trips: { stay, trip }.
  function stays(snapshot) {
    const found = [];
    for (const trip of snapshot?.trips || []) {
      for (const stay of trip.stays || []) {
        if (stay.lat !== null && stay.lat !== undefined && stay.lon !== null && stay.lon !== undefined) {
          found.push({ stay, trip });
        }
      }
    }
    return found;
  }

  // How far a spot is from the nearest stay, and how long getting there takes each way. The
  // nearest is the right one: it's in the same city as the spot. null without any stay.
  function fromStay(snapshot, point) {
    let best = null;
    for (const entry of stays(snapshot)) {
      const metres = distanceMetres(entry.stay, point);
      if (!best || metres < best.metres) best = { ...entry, metres };
    }
    if (!best) return null;
    return {
      stay: best.stay,
      trip: best.trip,
      walk: travelEstimate("walk", best.stay, point),
      transit: travelEstimate("transit", best.stay, point),
      car: travelEstimate("car", best.stay, point),
    };
  }

  const api = {
    fromStay,
    stays,
    travelEstimate,
    applyLocal,
    chooseDay,
    compassPoint,
    distanceMetres,
    findItem,
    formatDistance,
    nearby,
    shiftClock,
    placesInCities,
    plain,
    readCoordinates,
    retryOnTop,
    searchMap,
  };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  } else {
    root.travelLogic = api;
  }
})(typeof self !== "undefined" ? self : this);
