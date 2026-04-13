"""
Rittenlogica - zet Traccar-posities om naar een gestructureerde werkdag.

Begrippen:
  - VERTREK       : wagen start motor en vertrekt
  - STOP_RIT      : wagen staat stil (motor uit) < 6 uur tijdens rit
  - NAAR_WERF     : rijdend en >= 1 uur in dezelfde gemeente
  - WERKEN        : vanaf het 1e moment dat wagen die gemeente inreed
  - VERTREK_WERF  : vertrekt uit werf-gemeente
  - STOP_WERKDAG  : wagen staat > 6 uur stil, einde werkdag

Groepering per BESTUURDER (niet per voertuig).
- Posities worden gefilterd op driverUniqueId.
- Startpunt = het eerste driverChanged-event van die dag.
- Voertuig per RitRegel = device waarop die positie geregistreerd was.
"""

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from typing import List, Optional, Dict, Callable

from gemeente_lookup import gemeente_van_punt
from geocoder import reverse_geocode  # enkel nog voor straatnamen in export
from rit_instellingen import (
    WERF_GEMEENTE_MINUTEN, WERF_DEEL_MINUTEN, WERF_MAX_KMH,
    STOP_WERKDAG_UREN, RIJDEND_KMH,
    DEPOT_LAT, DEPOT_LON, DEPOT_RADIUS_M,
    DEBUG_MODE,
)

_TZ_BEL = ZoneInfo("Europe/Brussels")  # UTC+1 winter / UTC+2 zomer (CEST)

# (constanten staan nu in rit_instellingen.py – pas ze daar aan)

# ── Debug logger ──────────────────────────────────────────────────────────────
from pathlib import Path as _Path
_LOG_FILE = _Path(__file__).parent / "debug_ritten.log"

def _dbg(msg: str):
    """Schrijf debug-regel naar log als DEBUG_MODE aan staat."""
    if DEBUG_MODE:
        with open(_LOG_FILE, "a", encoding="utf-8") as f:
            f.write(msg + "\n")


@dataclass
class RitRegel:
    type: str
    tijd: datetime
    km_stand: float
    straat: str = ""
    gemeente: str = ""
    fusiegemeente: str = ""   # admin_level=8 naam (bv. "Hasselt" ipv "Kermt")
    wagen: str = ""


@dataclass
class WerkdagData:
    persoon: str
    datum: str
    start_uur: datetime
    wagen: str          # eerste voertuig van die dag
    regels: List[RitRegel] = field(default_factory=list)


def _parse_dt(s: str) -> datetime:
    """Parse ISO-tijdstring, geeft Belgische lokale tijd terug."""
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(_TZ_BEL)


def _km(pos: dict) -> float:
    attrs = pos.get("attributes", {})
    odo = attrs.get("odometer") or attrs.get("totalDistance") or 0
    return round(odo / 1000.0, 1)


def _speed(pos: dict) -> float:
    return pos.get("speed", 0)


def _driver_uid(pos: dict) -> str:
    attrs = pos.get("attributes", {})
    return attrs.get("driverUniqueId") or attrs.get("driver_unique_id") or ""


def _geo(pos: dict) -> dict:
    return reverse_geocode(pos["latitude"], pos["longitude"])


def _gemeente(pos: dict, snelheid: float = 999.0) -> str:
    """Geeft de fusiegemeente terug via STRIKTE lokale GeoJSON (alleen echte PIP).
    Geeft '' als het punt niet in een bekende polygoon valt — geen nearest fallback.
    Zo worden valse werven langs wegen tussen gemeenten vermeden."""
    return gemeente_van_punt(pos["latitude"], pos["longitude"], nearest_fallback=False)


def _bij_depot(pos: dict) -> bool:
    """True als pos binnen DEPOT_RADIUS_M meter van het depot ligt."""
    R = 6_371_000.0
    lat1, lon1 = math.radians(DEPOT_LAT), math.radians(DEPOT_LON)
    lat2, lon2 = math.radians(pos["latitude"]), math.radians(pos["longitude"])
    dlat, dlon = lat2 - lat1, lon2 - lon1
    a = math.sin(dlat / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin(dlon / 2) ** 2
    return R * 2 * math.asin(math.sqrt(a)) <= DEPOT_RADIUS_M


def bereken_werkdag(
    persoon: str,
    posities: List[dict],            # al gefilterd op driver+dag, verrijkt met _device_naam
    start_event_pos: Optional[dict], # positie bij eerste driverChanged-event (of None)
    voortgang_cb: Optional[Callable[[str], None]] = None,
    geannuleerd: Optional[Callable[[], bool]] = None,
) -> Optional[WerkdagData]:
    """
    Regels die gegenereerd worden:
      START_DAG       – eerste login/positie van de dag
      VERTREK         – eerste beweging van de dag
      AANKOMST_WERF   – moment van binnenkomen in de werf-gemeente (retroactief bevestigd
                        na >= 60 min, maar tijdstip/locatie = moment van binnenkomen)
      MOTOR_UIT       – contact af, korte stop (< 6 uur), einde van een transport-rit
      VERTREK_WERF    – voertuig verlaat de werf-gemeente
      WISSEL_VOERTUIG – bestuurder stapt over op ander voertuig
      STOP_WERKDAG    – contact af gevolgd door >= 6 uur geen beweging
    """
    if not posities:
        return None

    posities = sorted(posities, key=lambda p: p["fixTime"])

    start_pos     = start_event_pos if start_event_pos is not None else posities[0]
    start_dt      = _parse_dt(start_pos["fixTime"])
    huidige_wagen = start_pos.get("_device_naam", "")

    dag = WerkdagData(
        persoon=persoon,
        datum=start_dt.strftime("%d/%m/%Y"),
        start_uur=start_dt,
        wagen=huidige_wagen,
    )

    if voortgang_cb:
        voortgang_cb(f"{persoon}: startpunt adres ophalen...")
    geo_start = _geo(start_pos)
    dag.regels.append(RitRegel(
        type="START_DAG", tijd=start_dt, km_stand=_km(start_pos),
        straat=geo_start["straat"], gemeente=geo_start["gemeente"],
        wagen=huidige_wagen,
    ))

    # ── Tracking-variabelen ────────────────────────────────────────────────
    huidige_gemeente = _gemeente(start_pos)
    gem_entry_dt     = start_dt
    gem_entry_pos    = start_pos
    gem_entry_wagen  = huidige_wagen
    werf_bevestigd      = False   # huidige gemeente is AANKOMST_WERF bevestigd
    werf_bij_depot      = False   # was de bevestigde werf bij het depot?
    werf_deelgemeente   = ""      # huidige Nominatim-gemeente binnen de werf
    werf_deel_dt        = None    # begin traag-segment in nieuwe deelgemeente
    werf_deel_pos       = None    # positie op dat moment
    rit_gestart         = False   # VERTREK al uitgegeven voor huidig rit-segment
    force_vertrek       = False   # afdwingen VERTREK na VERTREK_WERF
    was_rijdend         = _speed(start_pos) > RIJDEND_KMH
    # Traag-timer: aaneengesloten tijd < WERF_MAX_KMH in huidige gemeente
    traag_start_dt   = start_dt if _speed(start_pos) < WERF_MAX_KMH else None
    traag_start_pos  = start_pos if _speed(start_pos) < WERF_MAX_KMH else None

    # Als de wagen al rijdt bij de eerste positie: meteen een VERTREK aanmaken
    # anders wordt de conditie `not was_rijdend` nooit True en mist de hele dag VERTREK
    if was_rijdend:
        if voortgang_cb:
            voortgang_cb(f"{persoon}: vertrek (al rijdend bij start) adres ophalen...")
        geo_v0 = _geo(start_pos)
        dag.regels.append(RitRegel(
            type="VERTREK", tijd=start_dt, km_stand=_km(start_pos),
            straat=geo_v0["straat"], gemeente=geo_v0["gemeente"],
            wagen=huidige_wagen,
        ))
        rit_gestart = True

    n = len(posities)
    _dbg(f"\n=== {persoon} | {start_dt.strftime('%Y-%m-%d')} | {n} posities ===")

    for i, pos in enumerate(posities):
        if geannuleerd and geannuleerd():
            return None
        if voortgang_cb and i % 100 == 0:
            voortgang_cb(f"{persoon}: positie {i+1}/{n}...")

        wagen_nu = pos.get("_device_naam", "") or huidige_wagen
        tijd     = _parse_dt(pos["fixTime"])
        rijdend  = _speed(pos) > RIJDEND_KMH
        gem_nu   = _gemeente(pos, _speed(pos))

        _dbg(
            f"  {tijd.strftime('%H:%M:%S')} | spd={_speed(pos):.1f} | "
            f"gem={gem_nu!r} (huidig={huidige_gemeente!r}) | "
            f"werf={werf_bevestigd} | "
            f"traag_dt={traag_start_dt.strftime('%H:%M:%S') if traag_start_dt else 'None'} | "
            f"traag_min={(tijd - traag_start_dt).total_seconds()/60:.1f}" if traag_start_dt else
            f"  {tijd.strftime('%H:%M:%S')} | spd={_speed(pos):.1f} | "
            f"gem={gem_nu!r} (huidig={huidige_gemeente!r}) | "
            f"werf={werf_bevestigd} | traag_dt=None"
        )

        # ── 1. Voertuigwissel ──────────────────────────────────────────────
        if wagen_nu != huidige_wagen:
            if voortgang_cb:
                voortgang_cb(f"{persoon}: voertuigwissel adres ophalen...")
            geo_w = _geo(pos)
            dag.regels.append(RitRegel(
                type="WISSEL_VOERTUIG", tijd=tijd, km_stand=_km(pos),
                straat=geo_w["straat"], gemeente=geo_w["gemeente"],
                wagen=wagen_nu,
            ))
            huidige_wagen = wagen_nu

        # ── 2. Gemeente gewisseld ──────────────────────────────────────────
        if gem_nu and gem_nu != huidige_gemeente:
            if werf_bevestigd:
                if not werf_bij_depot:  # enkel tonen als AANKOMST_WERF ook getoond was
                    if voortgang_cb:
                        voortgang_cb(f"{persoon}: vertrek werf adres ophalen...")
                    geo_vw = _geo(pos)
                    dag.regels.append(RitRegel(
                        type="VERTREK_WERF", tijd=tijd, km_stand=_km(pos),
                        straat=geo_vw["straat"], gemeente=geo_vw["gemeente"],
                        wagen=huidige_wagen,
                    ))
                werf_bevestigd    = False
                werf_bij_depot    = False
                werf_deelgemeente = ""
                werf_deel_dt      = None
                werf_deel_pos     = None
                rit_gestart = False  # na vertrek werf → nieuw VERTREK bij volgende beweging
                force_vertrek = True  # ook afdwingen als wagen al rijdend was
            huidige_gemeente = gem_nu
            gem_entry_dt     = tijd
            gem_entry_pos    = pos
            gem_entry_wagen  = huidige_wagen
            # Reset traag-timer bij gemeente-wissel
            snelheid_nu = _speed(pos)
            traag_start_dt  = tijd if snelheid_nu < WERF_MAX_KMH else None
            traag_start_pos = pos  if snelheid_nu < WERF_MAX_KMH else None

        # ── 3. Werf-drempel: >= 10 min aaneengesloten onder 30 km/h ───────
        snelheid = _speed(pos)
        if not werf_bevestigd:
            if snelheid < WERF_MAX_KMH:
                # Start traag-timer als die nog niet liep
                if traag_start_dt is None:
                    traag_start_dt  = tijd
                    traag_start_pos = pos
                # Check drempel
                duur_min = (tijd - traag_start_dt).total_seconds() / 60
                if duur_min >= WERF_GEMEENTE_MINUTEN:
                    werf_bevestigd = True
                    werf_bij_depot = _bij_depot(traag_start_pos)
                    if not werf_bij_depot:
                        if voortgang_cb:
                            voortgang_cb(f"{persoon}: aankomst werf adres ophalen...")
                        geo_aw = _geo(traag_start_pos)
                        werf_deelgemeente = geo_aw["gemeente"]
                        dag.regels.append(RitRegel(
                            type="AANKOMST_WERF", tijd=traag_start_dt, km_stand=_km(traag_start_pos),
                            straat=geo_aw["straat"], gemeente=geo_aw["gemeente"],
                            fusiegemeente=huidige_gemeente,
                            wagen=traag_start_pos.get("_device_naam", huidige_wagen),
                        ))
            else:
                # Boven 30 km/h → reset traag-timer
                traag_start_dt  = None
                traag_start_pos = None

        elif werf_bevestigd and not werf_bij_depot:
            # ── 3b. Verplaatsing binnen werf: volg deelgemeente ─────────────
            if snelheid < WERF_MAX_KMH:
                if werf_deel_dt is None:
                    werf_deel_dt  = tijd
                    werf_deel_pos = pos
                else:
                    duur_min = (tijd - werf_deel_dt).total_seconds() / 60
                    if duur_min >= WERF_DEEL_MINUTEN:
                        geo_d    = _geo(werf_deel_pos)
                        deel_gem = geo_d["gemeente"]
                        # Bepaal fusiegemeente via lokale GeoJSON (altijd ingevuld)
                        deel_fusiegem = _gemeente(werf_deel_pos)
                        andere_fusiegemeente = (
                            deel_fusiegem
                            and deel_fusiegem.lower() != huidige_gemeente.lower()
                        )
                        if andere_fusiegemeente:
                            # Echte gemeentewisseling → sluit werf af als VERTREK_WERF
                            if voortgang_cb:
                                voortgang_cb(f"{persoon}: vertrek werf (andere gemeente) adres ophalen...")
                            dag.regels.append(RitRegel(
                                type="VERTREK_WERF", tijd=werf_deel_dt,
                                km_stand=_km(werf_deel_pos),
                                straat=geo_d["straat"], gemeente=deel_fusiegem or deel_gem,
                                wagen=huidige_wagen,
                            ))
                            huidige_gemeente  = deel_fusiegem
                            werf_bevestigd    = False
                            werf_bij_depot    = False
                            werf_deelgemeente = ""
                            werf_deel_dt      = None
                            werf_deel_pos     = None
                            traag_start_dt    = None
                            traag_start_pos   = None
                            rit_gestart       = False
                            force_vertrek     = True
                        elif deel_gem and deel_gem != werf_deelgemeente:
                            # Zelfde fusiegemeente, andere deelgemeente → WERF_VERPLAATSING
                            if voortgang_cb:
                                voortgang_cb(f"{persoon}: verplaatsing binnen werf...")
                            dag.regels.append(RitRegel(
                                type="WERF_VERPLAATSING", tijd=werf_deel_dt,
                                km_stand=_km(werf_deel_pos),
                                straat=geo_d["straat"], gemeente=deel_gem,
                                fusiegemeente=huidige_gemeente,
                                wagen=huidige_wagen,
                            ))
                            werf_deelgemeente = deel_gem
                            werf_deel_dt  = None
                            werf_deel_pos = None
                        else:
                            werf_deel_dt  = None
                            werf_deel_pos = None
            else:
                # Snel rijden: reset deelgemeente-timer
                werf_deel_dt  = None
                werf_deel_pos = None

        # ── 4. Beweging hervatten of starten → VERTREK ──────────────────
        if rijdend and ((not was_rijdend and not rit_gestart) or force_vertrek):
            force_vertrek = False
            if voortgang_cb:
                voortgang_cb(f"{persoon}: vertrek adres ophalen...")
            geo_v = _geo(pos)
            dag.regels.append(RitRegel(
                type="VERTREK", tijd=tijd, km_stand=_km(pos),
                straat=geo_v["straat"], gemeente=geo_v["gemeente"],
                wagen=huidige_wagen,
            ))
            rit_gestart = True

        # ── 5. Contact af ─────────────────────────────────────────────────
        if not rijdend and was_rijdend:
            volgende = next(
                (p for p in posities[i + 1:] if _speed(p) > RIJDEND_KMH), None
            )
            if not volgende:
                # Werf nog actief? → sluit werf af voor STOP_WERKDAG
                if werf_bevestigd and not werf_bij_depot:
                    # Zoek het begin van de terugrit: eerste positie na laatste AANKOMST_WERF-bevestiging
                    # waarbij snelheid > 30 km/h (werf verlaten)
                    terugrit_pos = next(
                        (p for p in reversed(posities[:i+1]) if _speed(p) > WERF_MAX_KMH), None
                    )
                    if terugrit_pos and not rit_gestart:
                        # VERTREK voor het beginuur van de terugrit
                        if voortgang_cb:
                            voortgang_cb(f"{persoon}: vertrek (terugrit) adres ophalen...")
                        geo_tr = _geo(terugrit_pos)
                        tr_tijd = _parse_dt(terugrit_pos["fixTime"])
                        dag.regels.append(RitRegel(
                            type="VERTREK", tijd=tr_tijd, km_stand=_km(terugrit_pos),
                            straat=geo_tr["straat"], gemeente=geo_tr["gemeente"],
                            wagen=huidige_wagen,
                        ))
                    # VERTREK_WERF: gebruik terugrit-positie voor het juiste vertrekuur
                    vw_ref  = terugrit_pos if terugrit_pos else pos
                    vw_tijd = _parse_dt(vw_ref["fixTime"]) if terugrit_pos else tijd
                    if voortgang_cb:
                        voortgang_cb(f"{persoon}: vertrek werf (einde dag) adres ophalen...")
                    geo_vw = _geo(vw_ref)
                    dag.regels.append(RitRegel(
                        type="VERTREK_WERF", tijd=vw_tijd, km_stand=_km(vw_ref),
                        straat=geo_vw["straat"], gemeente=geo_vw["gemeente"],
                        wagen=huidige_wagen,
                    ))
                    werf_bevestigd = False
                if voortgang_cb:
                    voortgang_cb(f"{persoon}: einde adres ophalen...")
                geo_a = _geo(pos)
                dag.regels.append(RitRegel(
                    type="STOP_WERKDAG", tijd=tijd, km_stand=_km(pos),
                    straat=geo_a["straat"], gemeente=geo_a["gemeente"],
                    wagen=huidige_wagen,
                ))
                break
            else:
                stil_uren = (_parse_dt(volgende["fixTime"]) - tijd).total_seconds() / 3600
                if stil_uren >= STOP_WERKDAG_UREN:
                    if werf_bevestigd and not werf_bij_depot:
                        terugrit_pos = next(
                            (p for p in reversed(posities[:i+1]) if _speed(p) > WERF_MAX_KMH), None
                        )
                        if terugrit_pos and not rit_gestart:
                            if voortgang_cb:
                                voortgang_cb(f"{persoon}: vertrek (terugrit) adres ophalen...")
                            geo_tr = _geo(terugrit_pos)
                            tr_tijd = _parse_dt(terugrit_pos["fixTime"])
                            dag.regels.append(RitRegel(
                                type="VERTREK", tijd=tr_tijd, km_stand=_km(terugrit_pos),
                                straat=geo_tr["straat"], gemeente=geo_tr["gemeente"],
                                wagen=huidige_wagen,
                            ))
                        # VERTREK_WERF: gebruik terugrit-positie voor het juiste vertrekuur
                        vw_ref  = terugrit_pos if terugrit_pos else pos
                        vw_tijd = _parse_dt(vw_ref["fixTime"]) if terugrit_pos else tijd
                        if voortgang_cb:
                            voortgang_cb(f"{persoon}: vertrek werf (lang stop) adres ophalen...")
                        geo_vw = _geo(vw_ref)
                        dag.regels.append(RitRegel(
                            type="VERTREK_WERF", tijd=vw_tijd, km_stand=_km(vw_ref),
                            straat=geo_vw["straat"], gemeente=geo_vw["gemeente"],
                            wagen=huidige_wagen,
                        ))
                        werf_bevestigd = False
                    if voortgang_cb:
                        voortgang_cb(f"{persoon}: einde adres ophalen...")
                    geo_a = _geo(pos)
                    dag.regels.append(RitRegel(
                        type="STOP_WERKDAG", tijd=tijd, km_stand=_km(pos),
                        straat=geo_a["straat"], gemeente=geo_a["gemeente"],
                        wagen=huidige_wagen,
                    ))
                    break
                else:
                    # Korte stop: geen MOTOR_UIT, rit_gestart NIET resetten
                    # (anders krijgen we een VERTREK bij elk stoplicht)
                    pass

        was_rijdend = rijdend

    # Fallback: geen STOP_WERKDAG → gebruik laatste positie
    if not any(r.type == "STOP_WERKDAG" for r in dag.regels):
        last_pos = posities[-1]
        if voortgang_cb:
            voortgang_cb(f"{persoon}: einde adres ophalen...")
        geo_l = _geo(last_pos)
        dag.regels.append(RitRegel(
            type="STOP_WERKDAG", tijd=_parse_dt(last_pos["fixTime"]),
            km_stand=_km(last_pos),
            straat=geo_l["straat"], gemeente=geo_l["gemeente"],
            wagen=huidige_wagen,
        ))

    dag.regels.sort(key=lambda r: r.tijd)
    return dag


def groepeer_per_bestuurder(
    devices: List[dict],
    alle_posities: Dict[int, List[dict]],
    drivers: List[dict],
    geselecteerde_uids: List[str],          # geselecteerde driverUniqueId's
    alle_events: Dict[int, List[dict]] = None,
    voortgang_cb: Optional[Callable[[str], None]] = None,
    geannuleerd: Optional[Callable[[], bool]] = None,
) -> List[WerkdagData]:
    """
    Groepeert posities per bestuurder (driverUniqueId) per dag.
    Elke RitRegel bevat het voertuig waarop die positie was geregistreerd.
    """
    device_map = {d["id"]: d.get("name", str(d["id"])) for d in devices}
    driver_map = {d["uniqueId"]: d["name"] for d in drivers if "uniqueId" in d and "name" in d}

    # ── Stap 1: driverChanged events per uid (cross-device aware) ──────────
    # Probleem met naïeve carry-forward: als bestuurder van voertuig A naar B
    # wisselt, blijft voertuig A (geparkeerd, GPS actief) posities genereren
    # die ook aan die bestuurder worden toegewezen → constant WISSEL_VOERTUIG.
    # Oplossing: per uid bijhouden op welk voertuig hij het MEEST RECENT
    # is ingelogd. Alleen posities op dát voertuig worden toegewezen.
    # {uid: [(login_dt, dev_id)]} gesorteerd op tijd
    uid_login_tijdlijn: Dict[str, list] = {}
    if alle_events:
        for dev_id, events in alle_events.items():
            for ev in events:
                if ev.get("type") != "driverChanged":
                    continue
                uid = (ev.get("attributes") or {}).get("driverUniqueId", "")
                if not uid:
                    continue
                ev_dt = _parse_dt(ev["eventTime"])
                uid_login_tijdlijn.setdefault(uid, []).append((ev_dt, dev_id))
    for uid in uid_login_tijdlijn:
        uid_login_tijdlijn[uid].sort(key=lambda x: x[0])

    def _uid_op_tijdstip(dev_id: int, pos_dt: datetime) -> str:
        """Welke uid rijdt op dev_id op pos_dt?
        Een uid is actief op dev_id als zijn meest recente login vóór pos_dt
        op dát dev_id is (en niet op een ander voertuig nadien).
        Carry-forward stopt aan middernacht: een login van een andere dag
        telt NIET mee voor vandaag (anders krijgen stilstaande voertuigen
        posities toegewezen op dagen dat de bestuurder niet reed).
        """
        pos_dag = pos_dt.astimezone(_TZ_BEL).date()
        best_uid = ""
        best_dt  = None
        for uid, logins in uid_login_tijdlijn.items():
            last_dt  = None
            last_dev = None
            for login_dt, login_dev in logins:
                if login_dt <= pos_dt:
                    # Alleen meenemen als de login op dezelfde kalenderdag valt
                    if login_dt.astimezone(_TZ_BEL).date() == pos_dag:
                        last_dt  = login_dt
                        last_dev = login_dev
                else:
                    break
            if last_dev == dev_id:
                if best_dt is None or last_dt > best_dt:
                    best_uid = uid
                    best_dt  = last_dt
        return best_uid

    # ── Stap 2: posities groeperen per (driverUid, datum) ──────────────────
    # {uid: {datum: [pos_enriched]}}
    driver_dag_pos: Dict[str, Dict[str, list]] = {}

    for dev in devices:
        dev_id   = dev["id"]
        dev_naam = device_map[dev_id]
        pos_gesorteerd = sorted(alle_posities.get(dev_id, []), key=lambda p: p["fixTime"])
        for pos in pos_gesorteerd:
            pos_dt = _parse_dt(pos["fixTime"])
            # Eerst carry-forward proberen, dan positie-attribuut als fallback
            uid = _uid_op_tijdstip(dev_id, pos_dt) or _driver_uid(pos)
            if not uid or uid not in geselecteerde_uids:
                continue
            dag_key = pos_dt.strftime("%Y-%m-%d")
            enriched = dict(pos)
            enriched["_device_naam"] = dev_naam
            driver_dag_pos.setdefault(uid, {}).setdefault(dag_key, []).append(enriched)

    # ── Stap 3: driverChanged events groeperen per (driverUid, datum) ───────
    # {uid: {datum: [event_enriched]}}
    driver_dag_events: Dict[str, Dict[str, list]] = {}

    if alle_events:
        for dev_id, events in alle_events.items():
            dev_naam = device_map.get(dev_id, str(dev_id))
            for ev in events:
                if ev.get("type") != "driverChanged":
                    continue
                uid = (ev.get("attributes") or {}).get("driverUniqueId", "")
                if not uid or uid not in geselecteerde_uids:
                    continue
                dag_key = _parse_dt(ev["eventTime"]).strftime("%Y-%m-%d")
                enriched = dict(ev)
                enriched["_device_naam"] = dev_naam
                driver_dag_events.setdefault(uid, {}).setdefault(dag_key, []).append(enriched)

    # ── Stap 4: per bestuurder + dag een werkdag berekenen ──────────────────
    resultaten = []
    for uid in geselecteerde_uids:
        if geannuleerd and geannuleerd():
            break
        persoon = driver_map.get(uid, uid)
        dagen   = driver_dag_pos.get(uid, {})

        for dag_key, dag_pos in sorted(dagen.items()):
            if geannuleerd and geannuleerd():
                break

            # Zoek de positie behorend bij het eerste driverChanged-event van die dag
            dag_events = sorted(
                driver_dag_events.get(uid, {}).get(dag_key, []),
                key=lambda e: e.get("eventTime", ""),
            )
            start_event_pos = None
            if dag_events:
                first_ev_dt = _parse_dt(dag_events[0]["eventTime"])
                pos_sorted  = sorted(dag_pos, key=lambda p: p["fixTime"])
                # Eerste positie >= event tijd
                for p in pos_sorted:
                    if _parse_dt(p["fixTime"]) >= first_ev_dt:
                        start_event_pos = p
                        break
                if start_event_pos is None:
                    start_event_pos = pos_sorted[0] if pos_sorted else None

            wd = bereken_werkdag(
                persoon, dag_pos, start_event_pos,
                voortgang_cb=voortgang_cb,
                geannuleerd=geannuleerd,
            )
            if wd:
                resultaten.append(wd)

    return resultaten


def rit_secties(regels):
    """
    Groepeert RitRegels in logische secties voor weergave en export.
    Geeft [(titel: str, [RitRegel])] terug.
    """
    secties = []
    i = 0
    n = len(regels)
    vorige_werf_gemeente = ""

    while i < n:
        r = regels[i]

        if r.type == "START_DAG":
            secties.append(("Start dag", [r]))
            i += 1

        elif r.type == "VERTREK":
            stop_bij = {"AANKOMST_WERF", "MOTOR_UIT", "STOP_WERKDAG"}
            bloc = [r]
            j = i + 1
            while j < n and regels[j].type not in stop_bij:
                bloc.append(regels[j])
                j += 1
            if j < n and regels[j].type == "AANKOMST_WERF":
                dest = regels[j].fusiegemeente or regels[j].gemeente
                if dest and dest == vorige_werf_gemeente:
                    titel = f"Verplaatsing binnen {dest}"
                else:
                    titel = f"Rit naar {dest}" if dest else "Rit naar werf"
            elif j < n and regels[j].type == "MOTOR_UIT":
                dest = regels[j].fusiegemeente or regels[j].gemeente
                titel = f"Transport naar {dest}" if dest else "Transport rit"
            else:
                titel = "Einde rit"
            secties.append((titel, bloc))
            i = j

        elif r.type == "MOTOR_UIT":
            secties.append(("Stop", [r]))
            i += 1

        elif r.type == "AANKOMST_WERF":
            bloc = [r]
            j = i + 1
            while j < n and regels[j].type not in {"VERTREK_WERF", "STOP_WERKDAG"}:
                bloc.append(regels[j])
                j += 1
            if j < n and regels[j].type == "VERTREK_WERF":
                bloc.append(regels[j])
                j += 1
            naam = r.fusiegemeente or r.gemeente
            titel = f"Werken in {naam}" if naam else "Werken"
            vorige_werf_gemeente = naam
            secties.append((titel, bloc))
            i = j

        elif r.type == "VERTREK_WERF":
            stop_bij = {"AANKOMST_WERF", "STOP_WERKDAG"}
            bloc = [r]
            j = i + 1
            while j < n and regels[j].type not in stop_bij:
                bloc.append(regels[j])
                j += 1
            if j < n and regels[j].type == "AANKOMST_WERF":
                dest = regels[j].fusiegemeente or regels[j].gemeente
                titel = f"Rit naar {dest}" if dest else "Rit naar werf"
            else:
                dest = r.gemeente
                titel = f"Rit naar {dest}" if dest else "Rit terug"
            secties.append((titel, bloc))
            i = j

        elif r.type == "STOP_WERKDAG":
            secties.append(("Einde werkdag", [r]))
            i += 1

        else:
            if secties:
                secties[-1][1].append(r)
                secties[-1][1].sort(key=lambda x: x.tijd)
            else:
                secties.append(("", [r]))
            i += 1

    # Samenvoegen: Werken in X + Verplaatsing binnen X + Werken in X → één blok
    gewijzigd = True
    while gewijzigd:
        gewijzigd = False
        for k in range(len(secties) - 2):
            t0, b0 = secties[k]
            t1, b1 = secties[k + 1]
            t2, b2 = secties[k + 2]
            if (t0.startswith("Werken in ")
                    and t1.startswith("Verplaatsing binnen ")
                    and t2.startswith("Werken in ")
                    and t0 == t2):
                secties[k] = (t0, b0 + b1 + b2)
                del secties[k + 1]
                del secties[k + 1]
                gewijzigd = True
                break

    return secties


# Achterwaartse compatibiliteit
def groepeer_per_persoon(devices, alle_posities, drivers, alle_events=None,
                         voortgang_cb=None, geannuleerd=None):
    """Oud toegangspunt - niet meer gebruikt, staat hier voor compatibiliteit."""
    return groepeer_per_bestuurder(
        devices, alle_posities, drivers,
        geselecteerde_uids=[d["uniqueId"] for d in drivers if "uniqueId" in d],
        alle_events=alle_events,
        voortgang_cb=voortgang_cb,
        geannuleerd=geannuleerd,
    )
