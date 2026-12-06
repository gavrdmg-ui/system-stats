---
name: weather
description: Get current weather and forecast for the user's location (IP-based by default, or a named place) via the read-only tools/weather/weather.py backed by Open-Meteo. Use when asked about weather, temperature, rain, wind, forecast or "how's the weather".
---

# weather

1. For a generic "what's the weather" request run the tool with defaults
   (`{"days": 3}`); it detects the location from the public IP.
2. Pass `location` only when the user names a place, `forecast: false`
   for current conditions only, `days` up to 7 for a longer forecast.
3. Answer in one line per area: location, current conditions
   (temperature, feels-like, conditions, wind), then the forecast days.

Interface (arguments, output fields, units and interpretation rules):
`knowledge/weather/weather.md`.
