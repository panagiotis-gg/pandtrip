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

test("keeping mine resends the change on top of the newer version", () => {
  const op = { op_id: "old", kind: "item_note", item_id: 10, version: 1, note: "Mine" };
  assert.deepEqual(logic.retryOnTop(op, { version: 3 }, "new"), { ...op, op_id: "new", version: 3 });
});

test("places still to visit in the day's city, ignoring accents and case", () => {
  const found = logic.placesInCities(snapshot(), ["Lisbon", "LISBOA"]).map((p) => p.id);
  assert.deepEqual(found, [5, 6]);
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
