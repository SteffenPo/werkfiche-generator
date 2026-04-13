"""
Traccar API client – haalt devices, positions en reports op.
"""
import requests
from datetime import datetime, timezone
from typing import List, Dict, Optional


class TraccarClient:
    def __init__(self, base_url: str, username: str, password: str):
        self.base_url = base_url.rstrip("/")
        self.session = requests.Session()
        self.session.auth = (username, password)
        self.session.headers.update({"Accept": "application/json"})

    def _get(self, path: str, params: dict = None) -> list | dict:
        url = f"{self.base_url}/api/{path}"
        resp = self.session.get(url, params=params, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def get_devices(self) -> List[Dict]:
        """Geeft alle devices terug."""
        return self._get("devices")

    def get_groups(self) -> List[Dict]:
        """Geeft alle groepen terug."""
        return self._get("groups")

    def get_drivers(self) -> List[Dict]:
        """Geeft alle bestuurders (drivers) terug."""
        try:
            return self._get("drivers")
        except Exception:
            return []

    def get_positions(self, device_id: int, date_from: datetime, date_to: datetime) -> List[Dict]:
        """Haalt alle posities op voor een device binnen een tijdsbereik."""
        params = {
            "deviceId": device_id,
            "from": date_from.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "to": date_to.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        return self._get("positions", params=params)

    def get_trips(self, device_id: int, date_from: datetime, date_to: datetime) -> List[Dict]:
        """Haalt trips report op vanuit Traccar."""
        params = {
            "deviceId": device_id,
            "from": date_from.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "to": date_to.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "type": "trips",
        }
        try:
            return self._get("reports/trips", params=params)
        except Exception:
            return []

    def get_stops(self, device_id: int, date_from: datetime, date_to: datetime) -> List[Dict]:
        """Haalt stops report op vanuit Traccar."""
        params = {
            "deviceId": device_id,
            "from": date_from.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "to": date_to.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "type": "stops",
        }
        try:
            return self._get("reports/stops", params=params)
        except Exception:
            return []

    def get_events(self, device_id: int, date_from: datetime, date_to: datetime,
                   event_types: List[str] = None) -> List[Dict]:
        """
        Haalt events op voor een device (bijv. driverChanged).
        event_types: lijst van Traccar event-types om te filteren,
                     bijv. ['driverChanged']. Leeg = alle events.
        """
        params = {
            "deviceId": device_id,
            "from": date_from.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "to": date_to.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        if event_types:
            # Traccar verwacht meerdere 'type' params
            params["type"] = event_types
        try:
            url = f"{self.base_url}/api/reports/events"
            resp = self.session.get(url, params=params, timeout=30)
            resp.raise_for_status()
            return resp.json()
        except Exception:
            return []

    def test_connection(self) -> bool:
        try:
            self._get("server")
            return True
        except Exception:
            return False

    def create_driver(self, naam: str, unique_id: str) -> Dict:
        """Maakt een nieuwe bestuurder aan in Traccar."""
        url = f"{self.base_url}/api/drivers"
        resp = self.session.post(url, json={"name": naam, "uniqueId": unique_id}, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def delete_driver(self, driver_id: int) -> None:
        """Verwijdert een bestuurder uit Traccar."""
        url = f"{self.base_url}/api/drivers/{driver_id}"
        resp = self.session.delete(url, timeout=30)
        resp.raise_for_status()
