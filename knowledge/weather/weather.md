# weather reference

Run from the project root; args go as JSON in `TOOL_ARGS`, result prints
to stdout as JSON:

```bash
TOOL_ARGS='{"days": 3}' python3 tools/weather/weather.py
```

## Arguments

- `location` — optional place name (e.g. `"Berlin"`, `"Moscow"`); resolved
  through the Open-Meteo geocoding API. Absent — location is detected
  from the public IP via ipwho.is.
- `days` — forecast horizon in days, 1..7, default 3.
- `forecast` — boolean, default `true`. `false` returns only the
  `current` section without the `daily` array.

## Output

```json
{
  "location": {
    "source": "ip" | "name",
    "city": "...", "region": "...", "country": "...",
    "latitude": 0.0, "longitude": 0.0, "timezone": "..."
  },
  "current": {
    "time": "ISO-8601 local",
    "temperature_c": 0.0, "apparent_temperature_c": 0.0,
    "relative_humidity_pct": 0, "is_day": 0|1,
    "precipitation_mm": 0.0, "rain_mm": 0.0, "showers_mm": 0.0,
    "snowfall_cm": 0.0,
    "weather_code": 0, "weather_meaning": "...",
    "cloud_cover_pct": 0,
    "pressure_msl_hpa": 0.0, "surface_pressure_hpa": 0.0,
    "wind_speed_10m_kmh": 0.0, "wind_direction_10m_deg": 0,
    "wind_gusts_10m_kmh": 0.0
  },
  "daily": [
    {
      "date": "YYYY-MM-DD",
      "weather_code": 0, "weather_meaning": "...",
      "t_max_c": 0.0, "t_min_c": 0.0,
      "apparent_t_max_c": 0.0, "apparent_t_min_c": 0.0,
      "precipitation_sum_mm": 0.0,
      "precipitation_probability_max_pct": 0,
      "wind_speed_max_kmh": 0.0,
      "sunrise": "ISO-8601 local", "sunset": "ISO-8601 local"
    }
  ]
}
```

`daily` is omitted when `forecast` is `false`. `location.timezone` is the
timezone used for all local times; `location.source` tells whether the
place came from IP geolocation (`"ip"`) or a name lookup (`"name"`).

## Units

Metric throughout, in field names: temperatures `°C`, pressure `hPa`,
wind `km/h`, precipitation `mm` (snowfall `cm`), probability `%`,
cloud/humidity `%`, direction `°` (0 = north, clockwise).

## Errors

- Invalid arguments — `{"error": "invalid arguments: ..."}`, exit 1.
- Network or geocoding failure — `{"error": "..."}`, exit 1.

## Interpretation

- `apparent_temperature_c` is the felt temperature (wind chill / heat
  index); quote it when the user asks how it "feels".
- `is_day` is 1 during daylight, 0 at night — relevant for `weather_meaning`.
- `weather_code` is the WMO code; `weather_meaning` already maps it:
  0 clear sky, 1–3 mainly clear / partly cloudy / overcast,
  45–48 fog, 51–67 drizzle/rain/freezing variants, 71–77 snow,
  80–82 rain showers, 85–86 snow showers, 95–99 thunderstorms.
- For "will it rain" questions prefer `precipitation_probability_max_pct`
  plus `precipitation_sum_mm`; probability alone can be low while sum is
  high (or vice versa) — report both.
- `t_max_c`/`t_min_c` are daily extremes; `apparent_t_*` are the felt
  extremes — use apparent values for outdoor-comfort advice.
