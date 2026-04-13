"""
Geocoding via OpenStreetMap Nominatim (reverse geocoding).

- Gebruikt een persistente SQLite-cache (geocache.db naast dit script).
  Na de eerste keer is elke locatie instant beschikbaar, ook na herstart.
- Rounding op 4 decimalen (~10m) voor straat-lookups.
- reverse_geocode_gemeente bestaat alleen als compat-alias; de gemeente
  wordt nu afgehandeld door gemeente_lookup.py (lokale PIP, geen API).
"""

import sqlite3
import time
import threading
import atexit
from pathlib import Path

import requests

_NOMINATIM_URL = "https://nominatim.openstreetmap.org/reverse"
_HEADERS = {"User-Agent": "FisheGenerator/1.0 (werkfiche-app)"}
_DB_PATH = Path(__file__).parent / "geocache.db"
_last_call = 0.0
_rate_lock = threading.Lock()


# ── SQLite cache ──────────────────────────────────────────────────────────────

def _get_conn() -> sqlite3.Connection:
    conn = sqlite3.connect(_DB_PATH, check_same_thread=False)
    conn.execute(
        "CREATE TABLE IF NOT EXISTS geocache "
        "(key TEXT PRIMARY KEY, straat TEXT, gemeente TEXT, volledig TEXT)"
    )
    # Migratie: voeg municipality-kolom toe als die nog niet bestaat
    try:
        conn.execute("ALTER TABLE geocache ADD COLUMN municipality TEXT DEFAULT ''")
    except Exception:
        pass  # kolom bestaat al
    conn.commit()
    return conn


_conn: sqlite3.Connection | None = None
_conn_lock = threading.RLock()  # RLock: reentrant, zodat _cache_set _conn_get() kan aanroepen

# In-memory cache: snelle eerste laag zodat SQLite niet bij elke positie bevraagd wordt
_mem_cache: dict[str, dict] = {}
_pending_writes: list[tuple] = []   # batch-commit buffer
_BATCH_SIZE = 50                    # commit elke N writes

atexit.register(lambda: _flush_cache())


def _conn_get() -> sqlite3.Connection:
    global _conn
    with _conn_lock:
        if _conn is None:
            _conn = _get_conn()
        return _conn


def _preload_cache():
    """Laad de volledige SQLite-cache in memory bij opstarten (eenmalig)."""
    try:
        rows = _conn_get().execute(
            "SELECT key, straat, gemeente, volledig, municipality FROM geocache"
        ).fetchall()
        for row in rows:
            _mem_cache[row[0]] = {
                "straat": row[1], "gemeente": row[2],
                "volledig": row[3], "municipality": row[4] or ""
            }
    except Exception:
        pass


_preload_cache()


def _cache_get(key: str) -> dict | None:
    if key in _mem_cache:
        return _mem_cache[key]
    row = _conn_get().execute(
        "SELECT straat, gemeente, volledig, municipality FROM geocache WHERE key=?", (key,)
    ).fetchone()
    if row:
        entry = {"straat": row[0], "gemeente": row[1], "volledig": row[2],
                "municipality": row[3] or ""}
        _mem_cache[key] = entry
        return entry
    return None


def _cache_set(key: str, result: dict):
    global _pending_writes
    _mem_cache[key] = result
    with _conn_lock:
        _pending_writes.append(
            (key, result["straat"], result["gemeente"], result["volledig"],
             result.get("municipality", ""))
        )
        if len(_pending_writes) >= _BATCH_SIZE:
            _flush_cache()


def _flush_cache():
    """Schrijft alle gebufferde entries tegelijk naar SQLite. Thread-safe."""
    global _pending_writes
    with _conn_lock:
        if not _pending_writes:
            return
        _conn_get().executemany(
            "INSERT OR REPLACE INTO geocache(key, straat, gemeente, volledig, municipality) VALUES (?,?,?,?,?)",
            _pending_writes,
        )
        _conn_get().commit()
        _pending_writes = []


# ── Nominatim aanroep ─────────────────────────────────────────────────────────

def _nominatim_call(lat: float, lon: float) -> dict:
    global _last_call
    with _rate_lock:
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
        # municipality = de officiële fusiegemeente (admin-niveau boven deelgemeente)
        municipality = addr.get("municipality") or ""
        volledig = f"{straat} {huisnr}".strip() + (f", {gemeente}" if gemeente else "")
        return {"straat": f"{straat} {huisnr}".strip(), "gemeente": gemeente,
                "volledig": volledig, "municipality": municipality}
    except Exception:
        return {"straat": "onbekend", "gemeente": "onbekend", "volledig": "onbekend",
                "municipality": ""}


# ── Publieke functies ─────────────────────────────────────────────────────────

def reverse_geocode(lat: float, lon: float) -> dict:
    """
    Geeft {'straat': ..., 'gemeente': ..., 'volledig': ..., 'municipality': ...} terug.
    Gebruikt persistent SQLite-cache; belt Nominatim alleen bij cache-miss.
    """
    key = f"{round(lat, 4)},{round(lon, 4)}"
    cached = _cache_get(key)
    if cached:
        return cached
    result = _nominatim_call(lat, lon)
    _cache_set(key, result)
    return result


def reverse_geocode_fresh(lat: float, lon: float) -> dict:
    """
    Zelfde als reverse_geocode maar forceert een nieuwe Nominatim-aanroep
    als het municipality-veld nog leeg is in de cache.
    Wordt enkel aangeroepen vanuit _gemeente() als GeoJSON leeg geeft.
    """
    key = f"{round(lat, 4)},{round(lon, 4)}"
    cached = _cache_get(key)
    if cached and cached.get("municipality"):
        return cached
    result = _nominatim_call(lat, lon)
    _cache_set(key, result)
    return result


def get_municipality(lat: float, lon: float) -> str:
    """Geeft enkel de fusiegemeente terug, herlaadt cache indien leeg."""
    return reverse_geocode_fresh(lat, lon).get("municipality", "")
