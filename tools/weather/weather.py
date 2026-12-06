#!/usr/bin/env python3
"""weather tool: current weather and forecast as a JSON report.

Arguments arrive as JSON in TOOL_ARGS, stdout is the tool result.
Location comes from IP geolocation (ipwho.is) unless `location` names a
place, which is resolved through the Open-Meteo geocoding API. Weather
data comes from the Open-Meteo forecast API. No API keys, stdlib only.
Errors print {"error": ...} and exit 1.
"""

import json
import os
import platform
import sys
import urllib.error
import urllib.parse
import urllib.request

if platform.system() == "Windows":
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

GEO_URL = "https://ipwho.is/"
GEOCODE_URL = "https://geocoding-api.open-meteo.com/v1/search"
FORECAST_URL = "https://api.open-meteo.com/v1/forecast"
HTTP_TIMEOUT = 15
DEFAULT_DAYS = 3
MIN_DAYS = 1
MAX_DAYS = 7

CURRENT_FIELDS = (
    "temperature_2m,apparent_temperature,relative_humidity_2m,is_day,"
    "precipitation,rain,showers,snowfall,weather_code,cloud_cover,"
    "pressure_msl,surface_pressure,wind_speed_10m,wind_direction_10m,"
    "wind_gusts_10m"
)
DAILY_FIELDS = (
    "weather_code,temperature_2m_max,temperature_2m_min,"
    "apparent_temperature_max,apparent_temperature_min,"
    "precipitation_sum,precipitation_probability_max,"
    "wind_speed_10m_max,sunrise,sunset"
)

# WMO weather interpretation codes -> human-readable label
WMO = {
    0: "clear sky",
    1: "mainly clear",
    2: "partly cloudy",
    3: "overcast",
    45: "fog",
    48: "depositing rime fog",
    51: "light drizzle",
    53: "moderate drizzle",
    55: "dense drizzle",
    56: "light freezing drizzle",
    57: "dense freezing drizzle",
    61: "slight rain",
    63: "moderate rain",
    65: "heavy rain",
    66: "light freezing rain",
    67: "heavy freezing rain",
    71: "slight snowfall",
    73: "moderate snowfall",
    75: "heavy snowfall",
    77: "snow grains",
    80: "slight rain showers",
    81: "moderate rain showers",
    82: "violent rain showers",
    85: "slight snow showers",
    86: "heavy snow showers",
    95: "thunderstorm",
    96: "thunderstorm with slight hail",
    99: "thunderstorm with heavy hail",
}


def _get_json(url, params=None):
    if params:
        url = f"{url}?{urllib.parse.urlencode(params)}"
    req = urllib.request.Request(url, headers={"User-Agent": "weather-skill/1.0"})
    with urllib.request.urlopen(req, timeout=HTTP_TIMEOUT) as resp:
        return json.load(resp)


def _location_ip():
    """Resolve the caller's location from its public IP via ipwho.is."""
    data = _get_json(GEO_URL)
    if not data.get("success"):
        raise ValueError(f"ip geolocation failed: {data.get('message', 'unknown')}")
    return {
        "source": "ip",
        "city": data.get("city"),
        "region": data.get("region"),
        "country": data.get("country"),
        "latitude": data.get("latitude"),
        "longitude": data.get("longitude"),
        "timezone": (data.get("timezone") or {}).get("id"),
    }


def _location_named(name):
    """Resolve a place name via the Open-Meteo geocoding API."""
    data = _get_json(GEOCODE_URL, {"name": name, "count": 1, "language": "en", "format": "json"})
    results = data.get("results") or []
    if not results:
        raise ValueError(f"location not found: {name!r}")
    hit = results[0]
    return {
        "source": "name",
        "city": hit.get("name"),
        "region": hit.get("admin1"),
        "country": hit.get("country"),
        "latitude": hit.get("latitude"),
        "longitude": hit.get("longitude"),
        "timezone": hit.get("timezone"),
    }


def _meaning(code):
    return WMO.get(code, f"unknown (code {code})")


def collect(args):
    location = (
        _location_named(args["location"].strip())
        if args.get("location")
        else _location_ip()
    )
    days = int(args.get("days", DEFAULT_DAYS))
    params = {
        "latitude": location["latitude"],
        "longitude": location["longitude"],
        "current": CURRENT_FIELDS,
        "timezone": "auto",
        "forecast_days": days,
    }
    want_daily = bool(args.get("forecast", True))
    if want_daily:
        params["daily"] = DAILY_FIELDS

    data = _get_json(FORECAST_URL, params)
    report = {
        "location": location,
        "current": _current(data.get("current", {})),
    }
    if want_daily:
        report["daily"] = _daily(data.get("daily", {}))
    return report


def _current(raw):
    return {
        "time": raw.get("time"),
        "temperature_c": raw.get("temperature_2m"),
        "apparent_temperature_c": raw.get("apparent_temperature"),
        "relative_humidity_pct": raw.get("relative_humidity_2m"),
        "is_day": raw.get("is_day"),
        "precipitation_mm": raw.get("precipitation"),
        "rain_mm": raw.get("rain"),
        "showers_mm": raw.get("showers"),
        "snowfall_cm": raw.get("snowfall"),
        "weather_code": raw.get("weather_code"),
        "weather_meaning": _meaning(raw.get("weather_code")),
        "cloud_cover_pct": raw.get("cloud_cover"),
        "pressure_msl_hpa": raw.get("pressure_msl"),
        "surface_pressure_hpa": raw.get("surface_pressure"),
        "wind_speed_10m_kmh": raw.get("wind_speed_10m"),
        "wind_direction_10m_deg": raw.get("wind_direction_10m"),
        "wind_gusts_10m_kmh": raw.get("wind_gusts_10m"),
    }


def _daily(raw):
    cols = {k: raw.get(k) or [] for k in raw}
    out = []
    for i, date in enumerate(cols.get("time", [])):
        def col(name):
            vals = cols.get(name, [])
            return vals[i] if i < len(vals) else None

        out.append({
            "date": date,
            "weather_code": col("weather_code"),
            "weather_meaning": _meaning(col("weather_code")),
            "t_max_c": col("temperature_2m_max"),
            "t_min_c": col("temperature_2m_min"),
            "apparent_t_max_c": col("apparent_temperature_max"),
            "apparent_t_min_c": col("apparent_temperature_min"),
            "precipitation_sum_mm": col("precipitation_sum"),
            "precipitation_probability_max_pct": col("precipitation_probability_max"),
            "wind_speed_max_kmh": col("wind_speed_10m_max"),
            "sunrise": col("sunrise"),
            "sunset": col("sunset"),
        })
    return out


def main() -> int:
    try:
        args = json.loads(os.environ.get("TOOL_ARGS", "{}"))
        if not isinstance(args, dict):
            raise ValueError("TOOL_ARGS must be a JSON object")
        days = args.get("days", DEFAULT_DAYS)
        if isinstance(days, bool) or not isinstance(days, int):
            raise ValueError(f"days must be an integer, got {days!r}")
        if not MIN_DAYS <= days <= MAX_DAYS:
            raise ValueError(f"days must be {MIN_DAYS}..{MAX_DAYS}, got {days}")
        forecast = args.get("forecast", True)
        if not isinstance(forecast, bool):
            raise ValueError(f"forecast must be a boolean, got {forecast!r}")
        location = args.get("location")
        if location is not None and not isinstance(location, str):
            raise ValueError(f"location must be a string, got {location!r}")
    except (ValueError, TypeError) as e:
        print(json.dumps({"error": f"invalid arguments: {e}"}))
        return 1

    try:
        report = collect(args)
    except (urllib.error.URLError, ValueError, KeyError) as e:
        print(json.dumps({"error": str(e)}))
        return 1

    print(json.dumps(report, indent=2, ensure_ascii=False))
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
