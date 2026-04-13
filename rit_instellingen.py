"""
Rit-instellingen – alle aanpasbare parameters voor de rittenlogica.

Pas hier de waarden aan om het gedrag van de werkdag-berekening te wijzigen.
Je hoeft ritten_logica.py NIET aan te passen.
"""

# ── Debug ─────────────────────────────────────────────────────────────────────

# Zet op True om een debug_ritten.log te schrijven in de programmamap.
# Hierin zie je per positie: gemeente, snelheid, traag-timer, werf-status.
# Zet terug op False voor normaal gebruik (log kan groot worden).
DEBUG_MODE = False

# ── Werf-detectie ─────────────────────────────────────────────────────────────

# Hoeveel minuten moet de wagen aaneengesloten trager dan WERF_MAX_KMH rijden
# in dezelfde gemeente voordat dat als "werken" telt?
WERF_GEMEENTE_MINUTEN = 10

# Hoeveel minuten traag in een andere deelgemeente binnen de werf voordat
# er een "Verplaatsing" geregistreerd wordt?
WERF_DEEL_MINUTEN = 3

# Maximale snelheid (km/h) om als "traag / aan het werk" beschouwd te worden
WERF_MAX_KMH = 20

# ── Rijden / stilstaan ────────────────────────────────────────────────────────

# Minimale snelheid (km/h) om als "rijdend" te tellen (boven dit = VERTREK)
RIJDEND_KMH = 10

# Na hoeveel uur stilstaan wordt een werkdag afgesloten? (STOP_WERKDAG)
STOP_WERKDAG_UREN = 6

# ── Depot / garage ────────────────────────────────────────────────────────────

# Coördinaten van het depot (werf-regels worden onderdrukt binnen DEPOT_RADIUS_M)
DEPOT_LAT      = 50.95151
DEPOT_LON      = 5.08627
DEPOT_RADIUS_M = 100   # meter
