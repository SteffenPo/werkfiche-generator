"""
Geocoding via OpenStreetMap Nominatim (reverse geocoding).
Cache resultaten om rate-limit te vermijden.
"""
import time
import requests
from functools import lru_cache

_NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
_HEADERS = {"User-Agent": "FisheGenerator/1.0 (werkfiche-app)"}
_last_call = 0.0


def reverse_geocode(lat: float, lon: float) -> dict:
    """
    Geeft {'straat': ..., 'gemeente': ..., 'volledig': ...} terug.
    Respecteert de Nominatim 1 req/s policy.
    """
    global _last_call
    key = (round(lat, 5), round(lon, 5))
    return _cached_geocode(key[0], key[1])


@lru_cache(maxsize=2048)
def _cached_geocode(lat: float, lon: float) -> dict:
    global _last_call
    # Rate-limit: max 1 request per seconde
    elapsed = time.time() - _last_call
    if elapsed < 1.1:
        time.sleep(1.1 - elapsed)
    _last_call = time.time()

    try:
        resp = requests.get(
            _NOMINATIM_URL,
            params={"lat": lat, "lon": lon, "format": "jsonv2", "addressdetails": 1},
            headers=_HEADERS,
            timeout=10,
        )
        resp.raise_for_status()
        data = resp.json()
        addr = data.get("address", {})
        straat = addr.get("road") or addr.get("pedestrian") or addr.get("path") or ""
        huisnr = addr.get("house_number", "")
        gemeente = (
            addr.get("city")
            or addr.get("town")
            or addr.get("village")
            or addr.get("municipality")
            or ""
        )
        volledig = f"{straat} {huisnr}".strip() + (f", {gemeente}" if gemeente else "")
        return {"straat": f"{straat} {huisnr}".strip(), "gemeente": gemeente, "volledig": volledig}
    except Exception:
        return {"straat": "onbekend", "gemeente": "onbekend", "volledig": "onbekend"}
