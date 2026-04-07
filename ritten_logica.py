"""
Rittenlogica – zet Traccar-posities om naar een gestructureerde werkdag.

Begrippen:
  - TRANSPORT RIT : wagen rijdt van A naar B en zet motor af
  - STOP RIT      : wagen staat stil (motor uit) < 6 uur
  - NAAR WERF     : wagen rijdt en staat ≥ 1 uur in dezelfde gemeente
  - WERKEN        : alles vanaf het 1e moment dat wagen die gemeente inreed
  - STOP WERKDAG  : wagen staat > 6 uur stil → einde werkdag
"""

from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import List, Optional, Dict
import math

from geocoder import reverse_geocode

# drempelwaarden
WERF_GEMEENTE_MINUTEN = 60      # ≥ 60 min in zelfde gemeente = werf
STOP_WERKDAG_UREN = 6           # > 6 uur stilstand = stop werkdag
STILSTAND_SNELHEID_KMH = 2      # snelheid ≤ dit = stilstaand


@dataclass
class RitRegel:
    type: str          # TRANSPORT | STOP_RIT | NAAR_WERF | WERKEN | STOP_WERKDAG | START_DAG
    tijd: datetime
    km_stand: float
    straat: str = ""
    gemeente: str = ""
    bestuurder: str = ""
    wagen: str = ""
    extra: str = ""    # vrij veld voor opmerkingen


@dataclass
class WerkdagData:
    persoon: str
    datum: str
    start_uur: datetime
    wagen: str
    regels: List[RitRegel] = field(default_factory=list)


def _haversine_km(lat1, lon1, lat2, lon2) -> float:
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _parse_dt(s: str) -> datetime:
    """Parst ISO-8601 string naar UTC datetime."""
    s = s.replace("Z", "+00:00")
    return datetime.fromisoformat(s).astimezone(timezone.utc)


def _km(pos: dict) -> float:
    """Odometer in km uit Traccar-positie (attribs staan in meters)."""
    attrs = pos.get("attributes", {})
    odo = attrs.get("odometer") or attrs.get("totalDistance") or 0
    return round(odo / 1000.0, 1)


def _speed(pos: dict) -> float:
    return pos.get("speed", 0)  # km/h in Traccar


def bereken_werkdag(
    persoon: str,
    wagen_naam: str,
    posities: List[dict],
    drivers: List[dict],
) -> Optional[WerkdagData]:
    """
    Verwerkt een gesorteerde lijst van Traccar-posities naar een WerkdagData.
    """
    if not posities:
        return None

    posities = sorted(posities, key=lambda p: p["fixTime"])

    # Eerste inlog = start uur
    start_pos = posities[0]
    start_tijd = _parse_dt(start_pos["fixTime"])

    dag = WerkdagData(
        persoon=persoon,
        datum=start_tijd.strftime("%d/%m/%Y"),
        start_uur=start_tijd,
        wagen=wagen_naam,
    )

    # --- State machine ---
    # states: RIJDEND | STILSTAND | WERKEN
    state = "STILSTAND"
    huidige_bestuurder = _zoek_bestuurder(start_pos, drivers)

    stil_start: Optional[datetime] = None
    stil_pos: Optional[dict] = None

    # gemeente-tracking voor werf-detectie
    gemeente_entry_tijd: Optional[datetime] = None
    gemeente_entry_pos: Optional[dict] = None
    huidige_gemeente: str = ""
    op_werf: bool = False

    # Vertrekregistratie
    vorige_pos = start_pos

    # Start van de dag
    geo = reverse_geocode(start_pos["latitude"], start_pos["longitude"])
    dag.regels.append(RitRegel(
        type="START_DAG",
        tijd=start_tijd,
        km_stand=_km(start_pos),
        straat=geo["straat"],
        gemeente=geo["gemeente"],
        bestuurder=huidige_bestuurder,
        wagen=wagen_naam,
    ))

    i = 0
    while i < len(posities):
        pos = posities[i]
        tijd = _parse_dt(pos["fixTime"])
        snelheid = _speed(pos)
        bestuurder = _zoek_bestuurder(pos, drivers) or huidige_bestuurder
        if bestuurder:
            huidige_bestuurder = bestuurder

        rijdend = snelheid > STILSTAND_SNELHEID_KMH

        if state == "STILSTAND":
            if rijdend:
                # Wagen vertrekt
                state = "RIJDEND"
                stil_start = None
                geo_vertrek = reverse_geocode(pos["latitude"], pos["longitude"])
                dag.regels.append(RitRegel(
                    type="VERTREK",
                    tijd=tijd,
                    km_stand=_km(pos),
                    straat=geo_vertrek["straat"],
                    gemeente=geo_vertrek["gemeente"],
                    bestuurder=huidige_bestuurder,
                    wagen=wagen_naam,
                ))
                gemeente_entry_tijd = None
                gemeente_entry_pos = None
                huidige_gemeente = ""
                op_werf = False

        elif state == "RIJDEND":
            geo_nu = reverse_geocode(pos["latitude"], pos["longitude"])
            gem_nu = geo_nu["gemeente"]

            # Gemeente-tracking
            if gem_nu != huidige_gemeente:
                if huidige_gemeente and gemeente_entry_tijd:
                    duur = (tijd - gemeente_entry_tijd).total_seconds() / 60
                    if duur >= WERF_GEMEENTE_MINUTEN and not op_werf:
                        # Werf gevonden – retroactief registreren op het moment van instap
                        geo_werf = reverse_geocode(gemeente_entry_pos["latitude"], gemeente_entry_pos["longitude"])
                        dag.regels.append(RitRegel(
                            type="NAAR_WERF",
                            tijd=gemeente_entry_tijd,
                            km_stand=_km(gemeente_entry_pos),
                            straat=geo_werf["straat"],
                            gemeente=geo_werf["gemeente"],
                            bestuurder=huidige_bestuurder,
                            wagen=wagen_naam,
                        ))
                        dag.regels.append(RitRegel(
                            type="WERKEN",
                            tijd=gemeente_entry_tijd,
                            km_stand=_km(gemeente_entry_pos),
                            straat=geo_werf["straat"],
                            gemeente=geo_werf["gemeente"],
                            bestuurder=huidige_bestuurder,
                            wagen=wagen_naam,
                        ))
                        op_werf = True
                    elif not op_werf:
                        # Normale doorrit, geen werf
                        pass

                # Nieuwe gemeente binnengekomen
                if op_werf:
                    # Werk verlaten – nieuwe rit start
                    geo_weg = reverse_geocode(pos["latitude"], pos["longitude"])
                    dag.regels.append(RitRegel(
                        type="VERTREK_WERF",
                        tijd=tijd,
                        km_stand=_km(pos),
                        straat=geo_weg["straat"],
                        gemeente=geo_weg["gemeente"],
                        bestuurder=huidige_bestuurder,
                        wagen=wagen_naam,
                    ))
                    op_werf = False

                huidige_gemeente = gem_nu
                gemeente_entry_tijd = tijd
                gemeente_entry_pos = pos
            else:
                # Zelfde gemeente – check of we de 1e keer hier zijn
                if gemeente_entry_tijd is None:
                    gemeente_entry_tijd = tijd
                    gemeente_entry_pos = pos

            if not rijdend:
                # Wagen zet motor af
                state = "STILSTAND"
                stil_start = tijd
                stil_pos = pos

                # Check einde gemeente
                if gemeente_entry_tijd:
                    duur = (tijd - gemeente_entry_tijd).total_seconds() / 60
                    if duur >= WERF_GEMEENTE_MINUTEN and not op_werf:
                        geo_werf = reverse_geocode(gemeente_entry_pos["latitude"], gemeente_entry_pos["longitude"])
                        dag.regels.append(RitRegel(
                            type="NAAR_WERF",
                            tijd=gemeente_entry_tijd,
                            km_stand=_km(gemeente_entry_pos),
                            straat=geo_werf["straat"],
                            gemeente=geo_werf["gemeente"],
                            bestuurder=huidige_bestuurder,
                            wagen=wagen_naam,
                        ))
                        dag.regels.append(RitRegel(
                            type="WERKEN",
                            tijd=gemeente_entry_tijd,
                            km_stand=_km(gemeente_entry_pos),
                            straat=geo_werf["straat"],
                            gemeente=geo_werf["gemeente"],
                            bestuurder=huidige_bestuurder,
                            wagen=wagen_naam,
                        ))
                        op_werf = True

                geo_aankomst = reverse_geocode(pos["latitude"], pos["longitude"])

                if i + 1 < len(posities):
                    # Kijk hoelang hij stil staat
                    volgende_rij = next(
                        (p for p in posities[i + 1:] if _speed(p) > STILSTAND_SNELHEID_KMH),
                        None,
                    )
                    if volgende_rij:
                        stilte_min = (_parse_dt(volgende_rij["fixTime"]) - tijd).total_seconds() / 3600
                        if stilte_min > STOP_WERKDAG_UREN:
                            dag.regels.append(RitRegel(
                                type="STOP_WERKDAG",
                                tijd=tijd,
                                km_stand=_km(pos),
                                straat=geo_aankomst["straat"],
                                gemeente=geo_aankomst["gemeente"],
                                bestuurder=huidige_bestuurder,
                                wagen=wagen_naam,
                            ))
                        else:
                            rit_type = "AANKOMST_WERF" if op_werf else "STOP_RIT"
                            dag.regels.append(RitRegel(
                                type=rit_type,
                                tijd=tijd,
                                km_stand=_km(pos),
                                straat=geo_aankomst["straat"],
                                gemeente=geo_aankomst["gemeente"],
                                bestuurder=huidige_bestuurder,
                                wagen=wagen_naam,
                            ))
                    else:
                        # Geen verder rijden gevonden → einde dag
                        dag.regels.append(RitRegel(
                            type="STOP_WERKDAG",
                            tijd=tijd,
                            km_stand=_km(pos),
                            straat=geo_aankomst["straat"],
                            gemeente=geo_aankomst["gemeente"],
                            bestuurder=huidige_bestuurder,
                            wagen=wagen_naam,
                        ))
                gemeente_entry_tijd = None
                gemeente_entry_pos = None
                huidige_gemeente = ""

        i += 1

    dag.regels.sort(key=lambda r: r.tijd)
    return dag


def _zoek_bestuurder(pos: dict, drivers: List[dict]) -> str:
    """Probeert de bestuurder te bepalen uit de driver-attribute van een positie."""
    attrs = pos.get("attributes", {})
    driver_uid = attrs.get("driverUniqueId") or attrs.get("driver_unique_id")
    if not driver_uid:
        return ""
    for d in drivers:
        if d.get("uniqueId") == driver_uid:
            return d.get("name", driver_uid)
    return driver_uid


def groepeer_per_persoon(
    devices: List[dict],
    alle_posities: Dict[int, List[dict]],
    drivers: List[dict],
) -> List[WerkdagData]:
    """
    Voor elke device + dag een WerkdagData aanmaken.
    """
    resultaten = []
    for device in devices:
        dev_id = device["id"]
        wagen_naam = device.get("name", str(dev_id))
        posities = alle_posities.get(dev_id, [])
        if not posities:
            continue

        # Groepeer per dag (lokale datum op basis van eerste positie)
        dagen: Dict[str, List[dict]] = {}
        for p in posities:
            dt = _parse_dt(p["fixTime"])
            dag_key = dt.strftime("%Y-%m-%d")
            dagen.setdefault(dag_key, []).append(p)

        for dag_key, dag_pos in sorted(dagen.items()):
            # Bestuurder = meest voorkomende driverUniqueId op die dag
            persoon = _meest_voorkomende_bestuurder(dag_pos, drivers) or wagen_naam
            wd = bereken_werkdag(persoon, wagen_naam, dag_pos, drivers)
            if wd:
                resultaten.append(wd)

    return resultaten


def _meest_voorkomende_bestuurder(posities: List[dict], drivers: List[dict]) -> str:
    teller: Dict[str, int] = {}
    for p in posities:
        naam = _zoek_bestuurder(p, drivers)
        if naam:
            teller[naam] = teller.get(naam, 0) + 1
    if not teller:
        return ""
    return max(teller, key=lambda k: teller[k])
