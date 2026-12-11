// Run with: node --test "tests/js/*.test.js"
const test = require("node:test");
const assert = require("node:assert/strict");
const logic = require("../../static/js/travel-logic.js");

const snapshot = () => ({
  trips: [
    {
      id: 1,
      days: [
        { date: "2027-05-01", cities: ["Lisbon"], items: [] },
        {
          date: "2027-05-02",
          cities: ["Lisbon"],
          items: [{ id: 10, status: "planned", note: "", saved_place_id: 5, starts_at: "10:00", ends_at: "11:00" }],
        },
      ],
    },
    { id: 2, days: [{ date: "2027-08-10", cities: ["Porto"], items: [] }] },
  ],
  places: [
    { id: 5, status: "scheduled", locality: "Lisboa", note: "" },
    { id: 6, status: "want", locality: "Lisbon", note: "" },
    { id: 7, status: "visited", locality: "Lisbon", note: "" },
    { id: 8, status: "want", locality: "Porto", note: "" },
  ],
  pins: [],
});

test("opens on today when a trip covers it", () => {
  assert.deepEqual(logic.chooseDay(snapshot(), "2027-05-02"), { tripId: 1, date: "2027-05-02" });
});

test("opens on the next trip's first day otherwise", () => {
  assert.deepEqual(logic.chooseDay(snapshot(), "2027-06-01"), { tripId: 2, date: "2027-08-10" });
  assert.equal(logic.chooseDay({ trips: [] }, "2027-06-01"), null);
});

test("ticking a stop off shows it done and the place visited at once", () => {
  const data = logic.applyLocal(snapshot(), { kind: "item_done", item_id: 10, done: true });
  assert.equal(logic.findItem(data, 10).status, "done");
  assert.equal(data.places.find((p) => p.id === 5).status, "visited");
});

test("notes, times and statuses show at once", () => {
  let data = logic.applyLocal(snapshot(), { kind: "item_note", item_id: 10, note: "Early" });
  data = logic.applyLocal(data, { kind: "item_time", item_id: 10, starts_at: "09:30", ends_at: "10:30" });
  data = logic.applyLocal(data, { kind: "place_status", saved_id: 6, status: "visited" });
  const item = logic.findItem(data, 10);
  assert.deepEqual([item.note, item.starts_at, item.ends_at], ["Early", "09:30", "10:30"]);
  assert.equal(data.places.find((p) => p.id === 6).status, "visited");
});

test("pins appear and disappear at once, without repeats", () => {
  const pin = { kind: "pin_add", client_id: "a", kind_of_pin: "car", lat: 1, lon: 2 };
  let data = logic.applyLocal(snapshot(), pin);
  data = logic.applyLocal(data, pin);
  assert.equal(data.pins.length, 1);
  assert.equal(data.pins[0].kind, "car");
  data = logic.applyLocal(data, { kind: "pin_remove", client_id: "a" });
  assert.equal(data.pins.length, 0);
});

test("a pin moved or renamed on the map changes at once", () => {
  let data = logic.applyLocal(snapshot(), { kind: "pin_add", client_id: "a", kind_of_pin: "other", lat: 1, lon: 2, accuracy: 40 });
  data = logic.applyLocal(data, { kind: "pin_update", client_id: "a", lat: 3, lon: 4 });
  data = logic.applyLocal(data, { kind: "pin_update", client_id: "a", label: "Garage", kind_of_pin: "car" });
  assert.deepEqual([data.pins[0].lat, data.pins[0].lon, data.pins[0].accuracy], [3, 4, null]);
  assert.deepEqual([data.pins[0].label, data.pins[0].kind], ["Garage", "car"]);
});

test("map search finds pins and places by any words, names first", () => {
  const data = {
    pins: [{ client_id: "h", kind: "hotel", label: "", lat: 1, lon: 2 }],
    places: [
      { id: 1, name: "Museu de Marinha", locality: "Lisboa", category_label: "Museum", lat: 1, lon: 1 },
      { id: 2, name: "Pastéis de Belém", locality: "Lisboa", category_label: "Food", lat: 1, lon: 1 },
      { id: 3, name: "Belém Tower", locality: "Lisboa", category_label: "Sights", lat: 1, lon: 1 },
      { id: 4, name: "Belém Kiosk", locality: "Lisboa", category_label: "Food", lat: null, lon: null },
    ],
  };
  const names = (query) => logic.searchMap(data, query, { hotel: "Hotel" }).map((entry) => entry.name);
  assert.deepEqual(names("hotel"), ["Hotel"]);
  assert.deepEqual(names("BELEM"), ["Belém Tower", "Pastéis de Belém"]);
  assert.deepEqual(names("lisboa food"), ["Pastéis de Belém"]);
  assert.deepEqual(names(""), []);
});

test("typed coordinates are read, nonsense is not", () => {
  assert.deepEqual(logic.readCoordinates("38.7139, -9.1334"), { lat: 38.7139, lon: -9.1334 });
  assert.deepEqual(logic.readCoordinates("38.7 -9.1"), { lat: 38.7, lon: -9.1 });
  assert.equal(logic.readCoordinates("95, 10"), null);
  assert.equal(logic.readCoordinates("0, 0"), null);
  assert.equal(logic.readCoordinates("Lisbon"), null);
});

test("keeping mine resends the change on top of the newer version", () => {
  const op = { op_id: "old", kind: "item_note", item_id: 10, version: 1, note: "Mine" };
  assert.deepEqual(logic.retryOnTop(op, { version: 3 }, "new"), { ...op, op_id: "new", version: 3 });
});

test("places still to visit in the day's city, ignoring accents and case", () => {
  const found = logic.placesInCities(snapshot(), ["Lisbon", "LISBOA"]).map((p) => p.id);
  assert.deepEqual(found, [5, 6]);
});

test("the visited places in the city can be kept too, to show them ticked", () => {
  assert.deepEqual(logic.placesInCities(snapshot(), ["Lisbon", "Lisboa"]).map((p) => p.id), [5, 6]);
  assert.deepEqual(logic.placesInCities(snapshot(), ["Lisbon", "Lisboa"], true).map((p) => p.id), [5, 6, 7]);
});

test("distance and direction back to a pin", () => {
  const hotel = { lat: 38.7139, lon: -9.1334 };
  const here = { lat: 38.7105, lon: -9.1365 };
  const metres = logic.distanceMetres(here, hotel);
  assert.ok(metres > 400 && metres < 500, metres);
  assert.equal(logic.compassPoint(here, hotel), "ne");
  assert.equal(logic.compassPoint(hotel, here), "sw");
});

test("distances read naturally", () => {
  assert.equal(logic.formatDistance(347), "350 m");
  assert.equal(logic.formatDistance(1460, ","), "1,5 km");
});

test("skipping shows at once and puts a scheduled place back to want", () => {
  let data = logic.applyLocal(snapshot(), { kind: "item_skip", item_id: 10 });
  assert.equal(logic.findItem(data, 10).status, "skipped");
  assert.equal(data.places.find((p) => p.id === 5).status, "want");
  data = logic.applyLocal(data, { kind: "item_restore", item_id: 10 });
  assert.equal(logic.findItem(data, 10).status, "planned");
  assert.equal(data.places.find((p) => p.id === 5).status, "scheduled");
});

test("running late moves this and later planned stops", () => {
  const data = snapshot();
  data.trips[0].days[1].items.push(
    { id: 11, status: "planned", starts_at: "12:00", ends_at: "13:00" },
    { id: 12, status: "skipped", starts_at: "14:00", ends_at: "15:00" },
  );
  logic.applyLocal(data, { kind: "item_delay", item_id: 10, minutes: 30 });
  const times = data.trips[0].days[1].items.map((i) => i.starts_at);
  assert.deepEqual(times, ["10:30", "12:30", "14:00"]);
});

test("clock shifts wrap around midnight", () => {
  assert.equal(logic.shiftClock("23:45", 30), "00:15");
  assert.equal(logic.shiftClock("00:10", -15), "23:55");
});

test("near me lists places to visit within reach, must-sees first", () => {
  const data = {
    places: [
      { id: 1, status: "want", lat: 38.7105, lon: -9.1360, must_see: false },
      { id: 2, status: "want", lat: 38.7139, lon: -9.1334, must_see: true },
      { id: 3, status: "visited", lat: 38.7106, lon: -9.1365, must_see: false },
      { id: 4, status: "want", lat: 38.80, lon: -9.10, must_see: false },
      { id: 5, status: "want", lat: null, lon: null, must_see: false },
    ],
  };
  const found = logic.nearby(data, { lat: 38.7105, lon: -9.1365 }, 1500, 8).map((e) => e.place.id);
  assert.deepEqual(found, [2, 1]);
});

const withStays = () => ({
  trips: [
    {
      id: 1,
      stays: [
        { stop_id: 1, city: "Lisbon", name: "Alfama flat", lat: 38.7117, lon: -9.1300 },
        { stop_id: 2, city: "Porto", name: "", lat: 41.1456, lon: -8.6108 },
        { stop_id: 3, city: "Sintra", name: "", lat: null, lon: null },
      ],
    },
  ],
});

test("times from the stay use the nearest one, in the same city", () => {
  const nearBelem = { lat: 38.6975, lon: -9.2063 };
  const found = logic.fromStay(withStays(), nearBelem);

  assert.equal(found.stay.name, "Alfama flat");
  // About 6.8 km in a straight line: longer on foot, faster by car.
  assert.ok(found.walk.metres > 8000 && found.walk.metres < 9500);
  assert.ok(found.walk.minutes > found.transit.minutes);
  assert.ok(found.transit.minutes > found.car.minutes);
});

test("the estimates match the server's", () => {
  // routing.estimate("walk", ...) for 1 km straight: 1300 m, 17 min.
  const a = { lat: 0, lon: 0 };
  const b = { lat: 0.008993, lon: 0 };
  assert.deepEqual(logic.travelEstimate("walk", a, b), { minutes: 17, metres: 1300 });
  assert.deepEqual(logic.travelEstimate("car", a, b), { minutes: 8, metres: 1400 });
  assert.deepEqual(logic.travelEstimate("transit", a, a), { minutes: 0, metres: 0 });
});

test("no stay with a position means no times", () => {
  assert.equal(logic.fromStay({ trips: [{ id: 1, stays: [{ lat: null, lon: null }] }] }, { lat: 1, lon: 1 }), null);
  assert.equal(logic.fromStay(null, { lat: 1, lon: 1 }), null);
});

test("the journal and the packing list change at once, offline", () => {
  let data = logic.applyLocal(snapshot(), { kind: "journal", trip_id: 1, date: "2027-05-02", text: " Sunset " });
  assert.equal(data.trips[0].days[1].journal, "Sunset");
  const add = { kind: "packing_add", trip_id: 1, client_id: "c1", text: "Passport" };
  data = logic.applyLocal(data, add);
  data = logic.applyLocal(data, add);
  assert.equal(data.trips[0].packing.length, 1);
  data = logic.applyLocal(data, { kind: "packing_toggle", trip_id: 1, client_id: "c1", packed: true });
  assert.equal(data.trips[0].packing[0].packed, true);
});

test("keeping my journal starts from the text that's there now", () => {
  const op = { kind: "journal", op_id: "a", trip_id: 1, date: "2027-05-02", text: "Mine", base: "" };
  const again = logic.retryOnTop(op, { text: "Theirs" }, "b");
  assert.deepEqual([again.op_id, again.base, again.text], ["b", "Theirs", "Mine"]);
});
