// The forecast for a day of the trip, from Open-Meteo: free, no key, and only up to about two weeks
// ahead, so days further away show nothing. Answers are kept on the phone for three hours, and the
// last one is shown without a connection.
(() => {
  "use strict";

  const KEEP_MS = 3 * 60 * 60 * 1000;
  const FORECAST = "https://api.open-meteo.com/v1/forecast";
  const GEOCODE = "https://geocoding-api.open-meteo.com/v1/search";

  const read = (key) => {
    try {
      return JSON.parse(localStorage.getItem(key) || "null");
    } catch {
      return null;
    }
  };
  const write = (key, value) => {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch {
      // A full or blocked store only means asking again next time.
    }
  };

  // A city without a place or stay yet: its name, looked up once and remembered.
  async function locate(spot) {
    if (spot.lat != null && spot.lon != null) return spot;
    if (!spot.place) return null;
    const key = `geo:${spot.place.toLowerCase()}`;
    const known = read(key);
    if (known) return known;
    const [name, country] = spot.place.split(", ");
    const response = await fetch(`${GEOCODE}?${new URLSearchParams({ name, count: "5", format: "json" })}`);
    if (!response.ok) return null;
    const { results = [] } = await response.json();
    const found = results.find((r) => !country || (r.country || "").toLowerCase() === country.toLowerCase()) || results[0];
    if (!found) return null;
    const point = { lat: Math.round(found.latitude * 100) / 100, lon: Math.round(found.longitude * 100) / 100 };
    write(key, point);
    return point;
  }

  const pending = new Map();
  async function forecast(point) {
    const key = `weather:${point.lat},${point.lon}`;
    const kept = read(key);
    if (kept && Date.now() - kept.at < KEEP_MS) return kept.days;
    if (!pending.has(key)) {
      const params = new URLSearchParams({
        latitude: point.lat,
        longitude: point.lon,
        daily: "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max",
        timezone: "auto",
        forecast_days: "16",
      });
      pending.set(
        key,
        fetch(`${FORECAST}?${params}`)
          .then((response) => (response.ok ? response.json() : Promise.reject(new Error("weather"))))
          .then(({ daily }) => {
            const days = {};
            daily.time.forEach((date, i) => {
              days[date] = {
                code: daily.weather_code[i],
                max: daily.temperature_2m_max[i],
                min: daily.temperature_2m_min[i],
                rain: daily.precipitation_probability_max[i],
              };
            });
            write(key, { at: Date.now(), days });
            return days;
          })
          .catch(() => (kept ? kept.days : null))
          .finally(() => pending.delete(key)),
      );
    }
    return pending.get(key);
  }

  // WMO weather codes, grouped the way people talk about the weather.
  const kind = (code) => {
    if (code === 0) return ["clear", "☀️"];
    if (code <= 2) return ["partly", "⛅"];
    if (code === 3) return ["cloudy", "☁️"];
    if (code <= 48) return ["fog", "🌫️"];
    if (code <= 57) return ["drizzle", "🌦️"];
    if (code <= 67) return ["rain", "🌧️"];
    if (code <= 77) return ["snow", "🌨️"];
    if (code <= 82) return ["showers", "🌦️"];
    if (code <= 86) return ["snow", "🌨️"];
    return ["storm", "⛈️"];
  };

  // Turned off in Profile, on this phone: nothing is asked or shown.
  const off = () => read("weather-off") === 1;

  async function day(spot, date) {
    if (off()) return null;
    try {
      const point = await locate(spot);
      if (!point) return null;
      const days = await forecast(point);
      return (days && days[date]) || null;
    } catch {
      return null;
    }
  }

  const textFor = () => {
    const holder = document.getElementById("weather-text") || document.getElementById("today-text");
    try {
      const all = JSON.parse(holder.textContent);
      return all.weather_text || all;
    } catch {
      return {};
    }
  };

  // Fills a line: "☀️ 24° / 16° · Sunny · 30% chance of rain", and the outdoor warning under it.
  function render(node, found, { outdoor = false, short = false } = {}) {
    const t = textFor();
    node.replaceChildren();
    if (!found) {
      node.hidden = true;
      return;
    }
    const [name, glyph] = kind(found.code);
    const parts = [`${Math.round(found.max)}° / ${Math.round(found.min)}°`];
    if (!short) parts.push(t[name] || "");
    if (found.rain >= 30 && !short) parts.push((t.rain_chance || "%(chance)s%").replace("%(chance)s", found.rain).replace("%%", "%"));
    const line = document.createElement("span");
    line.className = "app-weather-line";
    const icon = document.createElement("span");
    icon.setAttribute("aria-hidden", "true");
    icon.textContent = `${glyph} `;
    const label = document.createElement("span");
    label.textContent = parts.filter(Boolean).join(" · ");
    if (short) label.setAttribute("aria-label", `${t[name] || ""}, ${parts[0]}`);
    line.append(icon, label);
    node.append(line);
    if (outdoor && found.rain >= 60 && !short) {
      const warn = document.createElement("span");
      warn.className = "app-warning";
      warn.setAttribute("role", "note");
      warn.textContent = `☂ ${t.outdoor_rain}`;
      node.append(warn);
    }
    node.hidden = false;
  }

  async function fill(node) {
    const spot = {
      lat: node.dataset.lat ? Number(node.dataset.lat) : null,
      lon: node.dataset.lon ? Number(node.dataset.lon) : null,
      place: node.dataset.place || "",
    };
    render(node, await day(spot, node.dataset.weather), {
      outdoor: node.dataset.outdoor === "1",
      short: node.hasAttribute("data-weather-short"),
    });
  }

  window.appWeather = { day, render, fill };
  const start = () => document.querySelectorAll("[data-weather]").forEach(fill);
  if (document.readyState === "loading") document.addEventListener("DOMContentLoaded", start);
  else start();
})();
