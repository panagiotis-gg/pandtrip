// The travel map: a dot for each city visited, bigger the more places were seen there. Uses the
// plain OpenStreetMap pictures, which are enough at country scale.
(() => {
  "use strict";

  const holder = document.getElementById("travel-map");
  const data = document.getElementById("travel-points");
  if (!holder || !data || !window.L) return;
  const points = JSON.parse(data.textContent);
  const map = L.map(holder, { zoomControl: false, attributionControl: true, scrollWheelZoom: false });
  map.attributionControl.setPrefix(false);
  L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
    maxZoom: 12,
    attribution: '&copy; <a href="https://www.openstreetmap.org/copyright">OpenStreetMap</a>',
  }).addTo(map);
  const style = getComputedStyle(document.documentElement);
  const accent = style.getPropertyValue("--app-accent").trim() || "#0a84ff";
  const bounds = [];
  for (const point of points) {
    const radius = 6 + Math.min(14, Math.sqrt(point.count || 0) * 3);
    L.circleMarker([point.lat, point.lon], { radius, color: "#fff", weight: 2, fillColor: accent, fillOpacity: 0.85 })
      // As text, never as HTML: city names are typed by people.
      .bindTooltip(Object.assign(document.createElement("span"), { textContent: point.name }))
      .addTo(map);
    bounds.push([point.lat, point.lon]);
  }
  if (bounds.length === 1) map.setView(bounds[0], 6);
  else map.fitBounds(L.latLngBounds(bounds).pad(0.3), { maxZoom: 8 });
})();
