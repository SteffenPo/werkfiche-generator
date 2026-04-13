"""
Belgische gemeentegrenzen – lokale point-in-polygon lookup via Shapely.

Werking:
  1. Op eerste gebruik: download via Overpass API alle Belgische
     gemeente-polygonen en sla op als 'gemeentes_be.geojson' naast dit script.
  2. Daarna: instant lokale PIP met shapely STRtree (geen internet).
  3. Fallback: als shapely niet beschikbaar is of download mislukt,
     dan leeg string teruggeven (gemeente onbekend).

Publieke functie:
  gemeente_van_punt(lat: float, lon: float) -> str
"""

import json
import time
import threading
from pathlib import Path
from typing import Callable, Optional

# Shapely wordt pas daadwerkelijk gebruikt na _bouw_tree;
# we importeren Point hier alvast zodat de functie-aanroep goedkoper is.
try:
    from shapely.geometry import Point as _Point
    _SHAPELY_IMPORT_OK = True
except ImportError:
    _SHAPELY_IMPORT_OK = False

CACHE_FILE = Path(__file__).parent / "gemeentes_be.geojson"

# Overpass API – alle relaties op admin_level 8 in België (= gemeenten)
# [out:geojson] geeft direct bruikbare GeoJSON terug
OVERPASS_URL = "https://overpass-api.de/api/interpreter"
OVERPASS_QUERY = """
[out:json][timeout:180];
area["ISO3166-1"="BE"][admin_level=2]->.be;
(
  rel[admin_level=8][boundary=administrative](area.be);
);
out geom qt;
""".strip()

_lock = threading.Lock()
_tree = None          # shapely STRtree
_shapes = None        # lijst van (naam, Polygon/MultiPolygon)
_geladen = False
_shapely_ok = True
_gem_cache: dict[str, str] = {}   # (lat4,lon4) → gemeente naam


# ─── interne laad/bouw functies ───────────────────────────────────────────────

def _bouw_tree():
    global _tree, _shapes, _geladen, _shapely_ok
    try:
        from shapely.geometry import shape, Point
        from shapely.strtree import STRtree
    except ImportError:
        _shapely_ok = False
        _geladen = True
        return

    if not CACHE_FILE.exists():
        return   # nog niet gedownload

    try:
        data = json.loads(CACHE_FILE.read_text(encoding="utf-8"))
    except Exception:
        _geladen = True
        return

    shapes_list = []
    names_list = []

    elements = data.get("elements", [])
    for el in elements:
        naam = (el.get("tags") or {}).get("name:nl") \
            or (el.get("tags") or {}).get("name:fr") \
            or (el.get("tags") or {}).get("name") or ""
        if not naam:
            continue

        geom = _overpass_element_naar_polygon(el)
        if geom is not None and not geom.is_empty:
            shapes_list.append(geom)
            names_list.append(naam)

    if shapes_list:
        from shapely.strtree import STRtree
        _tree = STRtree(shapes_list)
        _shapes = list(zip(names_list, shapes_list))

    _geladen = True


def _chain_ways(segments: list) -> list:
    """Ketent losse way-segmenten aaneen tot gesloten ringen.
    Elke ring is een lijst van (lon, lat) tuples."""
    remaining = [list(s) for s in segments]
    rings = []

    while remaining:
        current = remaining.pop(0)
        changed = True
        while changed:
            changed = False
            for i, seg in enumerate(remaining):
                c0 = current[0]; cn = current[-1]; s0 = seg[0]; sn = seg[-1]
                if _pt_eq(cn, s0):
                    current += seg[1:]; remaining.pop(i); changed = True; break
                elif _pt_eq(cn, sn):
                    current += seg[-2::-1]; remaining.pop(i); changed = True; break
                elif _pt_eq(c0, sn):
                    current = seg + current[1:]; remaining.pop(i); changed = True; break
                elif _pt_eq(c0, s0):
                    current = seg[::-1] + current[1:]; remaining.pop(i); changed = True; break

        if not _pt_eq(current[0], current[-1]):
            current.append(current[0])
        if len(current) >= 4:
            rings.append(current)

    return rings


def _pt_eq(a, b) -> bool:
    return abs(a[0] - b[0]) < 1e-7 and abs(a[1] - b[1]) < 1e-7


def _overpass_element_naar_polygon(el: dict):
    """Zet een Overpass relatie-element om naar een Shapely Polygon/MultiPolygon."""
    try:
        from shapely.geometry import Polygon, MultiPolygon
        from shapely.ops import unary_union

        members = el.get("members", [])
        outer_segs = []
        inner_segs = []

        for m in members:
            if m.get("type") != "way":
                continue
            coords = [(g["lon"], g["lat"]) for g in m.get("geometry", [])]
            if len(coords) < 2:
                continue
            role = m.get("role", "outer")
            if role == "inner":
                inner_segs.append(coords)
            else:
                outer_segs.append(coords)

        if not outer_segs:
            return None

        outer_rings = _chain_ways(outer_segs)
        inner_rings = _chain_ways(inner_segs)

        if not outer_rings:
            return None

        outer_polys = []
        for ring in outer_rings:
            try:
                p = Polygon(ring)
                if p.is_valid and not p.is_empty:
                    outer_polys.append(p)
            except Exception:
                pass

        if not outer_polys:
            return None

        result = unary_union(outer_polys)

        if inner_rings:
            inner_polys = []
            for ring in inner_rings:
                try:
                    p = Polygon(ring)
                    if p.is_valid and not p.is_empty:
                        inner_polys.append(p)
                except Exception:
                    pass
            if inner_polys:
                result = result.difference(unary_union(inner_polys))

        return result
    except Exception:
        return None


# ─── download ─────────────────────────────────────────────────────────────────

def download_gemeentes(
    voortgang_cb: Optional[Callable[[str], None]] = None,
    geannuleerd: Optional[Callable[[], bool]] = None,
) -> bool:
    """
    Download alle Belgische gemeente-grenzen via Overpass API.
    Slaat op als CACHE_FILE. Geeft True terug bij succes.
    """
    import requests

    if voortgang_cb:
        voortgang_cb("Gemeentedata downloaden van OpenStreetMap (Overpass API)…\n"
                     "Dit duurt de eerste keer 1-2 minuten, daarna nooit meer.")
    try:
        resp = requests.post(
            OVERPASS_URL,
            data={"data": OVERPASS_QUERY},
            timeout=240,
            headers={"User-Agent": "FisheGenerator/1.0"},
        )
        resp.raise_for_status()
        data = resp.json()
        if not data.get("elements"):
            return False
        CACHE_FILE.write_text(json.dumps(data), encoding="utf-8")

        if voortgang_cb:
            voortgang_cb(f"Gemeentedata opgeslagen ({len(data['elements'])} gemeenten).")

        # Direct inladen in memory
        with _lock:
            global _geladen
            _geladen = False
            _bouw_tree()

        return True
    except Exception as e:
        if voortgang_cb:
            voortgang_cb(f"Download mislukt: {e}")
        return False


def is_gedownload() -> bool:
    return CACHE_FILE.exists()


def is_klaar() -> bool:
    """True als de tree ingeladen is en bruikbaar is."""
    return _geladen and _shapely_ok and _tree is not None


# ─── publieke lookup ──────────────────────────────────────────────────────────

def laad_als_nodig():
    global _geladen
    with _lock:
        if not _geladen:
            _bouw_tree()


def is_bekende_gemeente(naam: str) -> bool:
    """
    Geeft True als 'naam' een bekende Belgische fusiegemeente is (admin_level 8)
    in de lokaal gecachte GeoJSON data.
    """
    laad_als_nodig()
    if not is_klaar() or not _shapes:
        return False
    naam_lower = naam.lower().strip()
    return any(n.lower().strip() == naam_lower for n, _ in _shapes)


def gemeente_van_punt(lat: float, lon: float, nearest_fallback: bool = False) -> str:
    """
    Geeft de naam van de Belgische gemeente terug voor de gegeven coördinaat.
    
    nearest_fallback=False (standaard): alleen exacte point-in-polygon.
        Geeft '' als het punt niet in een bekende polygoon valt.
        Gebruik dit voor werf-detectie om valse positieven te vermijden.
    
    nearest_fallback=True: als geen polygoon gevonden, geef dichtstbijzijnde.
        Gebruik dit alleen voor adresweergave.
    """
    laad_als_nodig()

    if not is_klaar():
        return ""

    key = f"{round(lat, 4)},{round(lon, 4)}"
    # Cache slaat het exacte PIP-resultaat op (zonder nearest fallback)
    if key in _gem_cache:
        cached = _gem_cache[key]
        # Als nearest_fallback gevraagd en cache leeg: probeer nearest
        if not cached and nearest_fallback:
            try:
                punt = _Point(lon, lat)
                idx_nearest = _tree.nearest(punt)
                return _shapes[idx_nearest][0] if idx_nearest is not None else ""
            except Exception:
                return ""
        return cached

    try:
        punt = _Point(lon, lat)
        kandidaten = _tree.query(punt)
        for idx in kandidaten:
            naam, poly = _shapes[idx]
            if poly.contains(punt):
                _gem_cache[key] = naam
                return naam
        # Punt niet in een polygoon
        _gem_cache[key] = ""  # sla '' op zodat PIP niet herhaald wordt
        if nearest_fallback:
            idx_nearest = _tree.nearest(punt)
            return _shapes[idx_nearest][0] if idx_nearest is not None else ""
        return ""
    except Exception:
        return ""
