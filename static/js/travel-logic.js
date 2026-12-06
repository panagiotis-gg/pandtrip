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
    } else if (op.kind === "pin_remove") {
      snapshot.pins = (snapshot.pins || []).filter((pin) => pin.client_id !== op.client_id);
    }
    return snapshot;
  }

  // The same change again, starting from the version the server has now: "keep mine".
  function retryOnTop(op, current, newOpId) {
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

  // Saved places in the day's cities that are still to visit.
  function placesInCities(snapshot, cities) {
    const names = cities.map(plain).filter(Boolean);
    return (snapshot.places || []).filter((place) => {
      if (place.status !== "want" && place.status !== "scheduled") return false;
      const locality = plain(place.locality);
      return locality && names.some((name) => name.includes(locality) || locality.includes(name));
    });
  }

  const api = {
    applyLocal,
    chooseDay,
    compassPoint,
    distanceMetres,
    findItem,
    formatDistance,
    placesInCities,
    plain,
    retryOnTop,
  };
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  } else {
    root.travelLogic = api;
  }
})(typeof self !== "undefined" ? self : this);
