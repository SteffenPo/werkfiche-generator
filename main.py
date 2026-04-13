"""
Werkfiche Generator – Hoofd-applicatie (PyQt6)
"""
import sys
import json
import os
import csv
from datetime import datetime, timezone, timedelta
from zoneinfo import ZoneInfo
from pathlib import Path
from typing import List, Optional

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QDateEdit, QComboBox, QProgressBar,
    QTableWidget, QTableWidgetItem, QTabWidget, QGroupBox, QFileDialog,
    QMessageBox, QHeaderView, QSplitter, QListWidget, QListWidgetItem,
    QCheckBox, QSpinBox, QFormLayout, QDialog, QDialogButtonBox, QScrollArea,
    QStackedWidget, QFrame,
)
from PyQt6.QtCore import Qt, QDate, QThread, pyqtSignal, QSettings
from PyQt6.QtGui import QFont, QColor, QIcon

from traccar_client import TraccarClient
from ritten_logica import groepeer_per_bestuurder, WerkdagData, rit_secties
import gemeente_lookup



CONFIG_FILE = Path(__file__).parent / "config.json"

# ── iButton-data paden ────────────────────────────────────────────────────────────
CFG_DATA_DIR  = Path(__file__).parent / "data"
CFG_CACHE_FILE = CFG_DATA_DIR / "keypad_codes_cache.csv"


def convert_ibutton_code(code: str) -> str:
    """Keert de bytes van een 16-hex-teken iButton code om."""
    if code.lower().startswith("0x"):
        code = code[2:]
    if len(code) != 16:
        return "Fout: code moet 16 hex tekens zijn"
    try:
        bytes_list = [code[i:i+2] for i in range(0, 16, 2)]
        return "".join(bytes_list[::-1])
    except Exception as e:
        return f"Fout: {e}"


def extract_real_code(code: str) -> str:
    """Haalt de echte toetsenborcode op uit bytes 5-6 (big-endian) van de iButton hex code."""
    if code.lower().startswith("0x"):
        code = code[2:]
    if len(code) != 16:
        return ""
    try:
        raw = bytes.fromhex(code)
        return str(int.from_bytes(raw[5:7], byteorder="big"))
    except Exception:
        return ""

# ── Kleuren per type ─────────────────────────────────────────────────────────
TYPE_KLEUREN = {
    "START_DAG":           "#4cff38",
    "VERTREK":             "#58dafe",
    "MOTOR_UIT":           "#ff718b",
    "AANKOMST_WERF":       "#48f470",
    "WERF_VERPLAATSING":   "#82eaa8",
    "VERTREK_WERF":        "#5592fc",
    "WISSEL_VOERTUIG":     "#e8d5f5",
    "STOP_WERKDAG":        "#fa1c2e",
}

TYPE_LABELS = {
    "START_DAG":           "Start dag",
    "VERTREK":             "Vertrek",
    "MOTOR_UIT":           "Motor uit",
    "AANKOMST_WERF":       "Aankomst werf",
    "WERF_VERPLAATSING":   "Verplaatsing",
    "VERTREK_WERF":        "Vertrek werf",
    "WISSEL_VOERTUIG":     "Voertuigwissel",
    "STOP_WERKDAG":        "Einde werkdag",
}


def laad_config() -> dict:
    if CONFIG_FILE.exists():
        try:
            return json.loads(CONFIG_FILE.read_text(encoding="utf-8"))
        except Exception:
            pass
    return {}


def sla_config_op(cfg: dict):
    CONFIG_FILE.write_text(json.dumps(cfg, indent=2), encoding="utf-8")


# ════════════════════════════════════════════════════════════════════════════
# Achtergrond worker thread
# ════════════════════════════════════════════════════════════════════════════
class GemeenteDownloadWorker(QThread):
    voortgang = pyqtSignal(str)
    klaar     = pyqtSignal(bool)

    def run(self):
        ok = gemeente_lookup.download_gemeentes(
            voortgang_cb=self.voortgang.emit,
        )
        self.klaar.emit(ok)


class LaadWorker(QThread):
    voortgang = pyqtSignal(str)
    klaar     = pyqtSignal(list)
    fout      = pyqtSignal(str)

    def __init__(self, client: TraccarClient, driver_uids: List[str],
                 datum_van: datetime, datum_tot: datetime):
        super().__init__()
        self.client      = client
        self.driver_uids = driver_uids
        self.datum_van   = datum_van
        self.datum_tot   = datum_tot
        self._stop       = False

    def annuleer(self):
        self._stop = True

    def run(self):
        try:
            self.voortgang.emit("Bestuurders ophalen…")
            drivers = self.client.get_drivers()

            self.voortgang.emit("Alle voertuigen ophalen…")
            alle_devices = self.client.get_devices()

            alle_posities = {}
            alle_events   = {}
            for i, dev in enumerate(alle_devices):
                if self._stop:
                    return
                self.voortgang.emit(f"Posities laden: {dev['name']} ({i+1}/{len(alle_devices)})…")
                alle_posities[dev["id"]] = self.client.get_positions(
                    dev["id"], self.datum_van, self.datum_tot)
                self.voortgang.emit(f"Events laden: {dev['name']}…")
                alle_events[dev["id"]] = self.client.get_events(
                    dev["id"], self.datum_van, self.datum_tot,
                    event_types=["driverChanged"])

            self.voortgang.emit("Werkdagen berekenen…")
            resultaten = groepeer_per_bestuurder(
                alle_devices, alle_posities, drivers,
                geselecteerde_uids=self.driver_uids,
                alle_events=alle_events,
                voortgang_cb=self.voortgang.emit,
                geannuleerd=lambda: self._stop,
            )
            if not self._stop:
                self.klaar.emit(resultaten)
        except Exception as e:
            self.fout.emit(str(e))


# ════════════════════════════════════════════════════════════════════════════
# Instellingen-dialoog
# ════════════════════════════════════════════════════════════════════════════
class InstellingenDlg(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Instellingen – Traccar verbinding")
        self.setMinimumWidth(420)
        cfg = laad_config()

        form = QFormLayout()
        self.url_edit = QLineEdit(cfg.get("url", "http://167.172.34.37:8082/"))
        self.user_edit = QLineEdit(cfg.get("username", ""))
        self.pass_edit = QLineEdit(cfg.get("password", ""))
        self.pass_edit.setEchoMode(QLineEdit.EchoMode.Password)

        form.addRow("Server URL:", self.url_edit)
        form.addRow("Gebruikersnaam:", self.user_edit)
        form.addRow("Wachtwoord:", self.pass_edit)

        btn_test = QPushButton("Verbinding testen")
        btn_test.clicked.connect(self._test)

        btns = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        btns.accepted.connect(self._opslaan)
        btns.rejected.connect(self.reject)

        lay = QVBoxLayout()
        lay.addLayout(form)
        lay.addWidget(btn_test)
        lay.addWidget(btns)
        self.setLayout(lay)

    def _test(self):
        client = TraccarClient(self.url_edit.text(), self.user_edit.text(), self.pass_edit.text())
        ok = client.test_connection()
        if ok:
            QMessageBox.information(self, "Verbinding", "Verbinding geslaagd!")
        else:
            QMessageBox.critical(self, "Verbinding", "Verbinding mislukt. Controleer de gegevens.")

    def _opslaan(self):
        cfg = laad_config()
        cfg["url"] = self.url_edit.text()
        cfg["username"] = self.user_edit.text()
        cfg["password"] = self.pass_edit.text()
        sla_config_op(cfg)
        self.accept()


# ════════════════════════════════════════════════════════════════════════════
# Hoofd-venster
# ════════════════════════════════════════════════════════════════════════════
class HoofdVenster(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("TraciTrack")
        self.setMinimumSize(1100, 700)
        self.werkdagen: List[WerkdagData] = []
        self.worker: Optional[LaadWorker] = None
        self.gem_worker: Optional[GemeenteDownloadWorker] = None
        self._bouw_ui()
        # Gemeentedata inladen als die al gedownload is
        gemeente_lookup.laad_als_nodig()
        self._laad_bestuurders()

    # ── UI opbouw ────────────────────────────────────────────────────────────
    def _bouw_ui(self):
        self.stack = QStackedWidget()
        self.setCentralWidget(self.stack)
        self.stack.addWidget(self._bouw_home_pagina())    # index 0
        self.stack.addWidget(self._bouw_fiche_pagina())   # index 1
        self.stack.addWidget(self._bouw_config_pagina())  # index 2
        self.stack.setCurrentIndex(0)

    # ── Home pagina ───────────────────────────────────────────────────────────
    def _bouw_home_pagina(self) -> QWidget:
        pagina = QWidget()
        lay = QVBoxLayout(pagina)
        lay.setContentsMargins(32, 32, 32, 32)

        # Bovenste balk: titel + Traccar knop
        top = QHBoxLayout()
        titel = QLabel("TraciTrack")
        titel.setFont(QFont("Segoe UI", 22, QFont.Weight.Bold))
        top.addWidget(titel)
        top.addStretch()
        btn_traccar = QPushButton("🔗  Koppelen met Traccar")
        btn_traccar.setMinimumHeight(38)
        btn_traccar.setMinimumWidth(210)
        btn_traccar.clicked.connect(self._open_instellingen)
        top.addWidget(btn_traccar)
        lay.addLayout(top)

        lay.addStretch()

        # Twee grote vierkante knoppen
        knoppen_lay = QHBoxLayout()
        knoppen_lay.setSpacing(48)
        knoppen_lay.addStretch()
        knoppen_lay.addWidget(self._maak_home_knop(
            "⚙", "Code\nConfigurator", "#2c3e50", "#3d5166",
            lambda: self.stack.setCurrentIndex(2)
        ))
        knoppen_lay.addWidget(self._maak_home_knop(
            "📄", "Fiche\nGenerator", "#1a5276", "#2471a3",
            lambda: self.stack.setCurrentIndex(1)
        ))
        knoppen_lay.addStretch()
        lay.addLayout(knoppen_lay)

        lay.addStretch()
        return pagina

    def _maak_home_knop(self, icon: str, tekst: str, kleur: str, hover_kleur: str, callback) -> QFrame:
        frame = QFrame()
        frame.setFixedSize(220, 220)
        frame.setCursor(Qt.CursorShape.PointingHandCursor)
        frame.setAttribute(Qt.WidgetAttribute.WA_Hover)
        frame.setStyleSheet(f"""
            QFrame {{
                background-color: {kleur};
                border-radius: 18px;
            }}
            QFrame:hover {{
                background-color: {hover_kleur};
            }}
        """)
        lay = QVBoxLayout(frame)
        lay.setAlignment(Qt.AlignmentFlag.AlignCenter)
        lay.setSpacing(10)
        lay.setContentsMargins(12, 20, 12, 20)

        icon_lbl = QLabel(icon)
        icon_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        icon_lbl.setFont(QFont("Segoe UI Emoji", 44))
        icon_lbl.setStyleSheet("background: transparent; color: white;")

        tekst_lbl = QLabel(tekst)
        tekst_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        tekst_lbl.setFont(QFont("Segoe UI", 13, QFont.Weight.Bold))
        tekst_lbl.setStyleSheet("background: transparent; color: white;")

        lay.addWidget(icon_lbl)
        lay.addWidget(tekst_lbl)
        frame.mousePressEvent = lambda e: callback()
        return frame

    # ── Fiche Generator pagina ────────────────────────────────────────────────
    def _bouw_fiche_pagina(self) -> QWidget:
        central = QWidget()
        hoofd_lay = QVBoxLayout(central)
        hoofd_lay.setContentsMargins(12, 12, 12, 12)

        # ── Toolbar bovenaan ──
        toolbar = QHBoxLayout()
        btn_terug = QPushButton("← Terug")
        btn_terug.setMinimumHeight(34)
        btn_terug.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        toolbar.addWidget(btn_terug)
        lbl = QLabel("Fiche Generator")
        lbl.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        toolbar.addWidget(lbl)
        toolbar.addStretch()
        btn_ver = QPushButton("🔄 Verbind & laad werknemers")
        btn_ver.clicked.connect(self._laad_bestuurders)
        self.btn_gem = QPushButton("🗺  Gemeentedata downloaden")
        self.btn_gem.clicked.connect(self._download_gemeentes)
        self._update_gemeente_knop()
        toolbar.addWidget(btn_ver)
        toolbar.addWidget(self.btn_gem)
        hoofd_lay.addLayout(toolbar)

        # ── Splitter: links filters, rechts resultaten ──
        splitter = QSplitter(Qt.Orientation.Horizontal)

        # LINKS – filter paneel
        left = QWidget()
        left.setMaximumWidth(300)
        left_lay = QVBoxLayout(left)
        left_lay.setContentsMargins(0, 0, 8, 0)

        grp_datum = QGroupBox("Datum bereik")
        datum_lay = QFormLayout()
        self.datum_van = QDateEdit(QDate.currentDate())
        self.datum_tot = QDateEdit(QDate.currentDate())
        self.datum_van.setCalendarPopup(True)
        self.datum_tot.setCalendarPopup(True)
        self.datum_van.setDisplayFormat("dd/MM/yyyy")
        self.datum_tot.setDisplayFormat("dd/MM/yyyy")
        datum_lay.addRow("Van:", self.datum_van)
        datum_lay.addRow("Tot:", self.datum_tot)
        grp_datum.setLayout(datum_lay)
        left_lay.addWidget(grp_datum)

        grp_dev = QGroupBox("Werknemers")
        dev_lay = QVBoxLayout()
        btn_sel_all = QPushButton("Alles selecteren")
        btn_sel_none = QPushButton("Niets selecteren")
        btn_sel_all.clicked.connect(lambda: self._selecteer_devices(True))
        btn_sel_none.clicked.connect(lambda: self._selecteer_devices(False))
        sel_btns = QHBoxLayout()
        sel_btns.addWidget(btn_sel_all)
        sel_btns.addWidget(btn_sel_none)
        dev_lay.addLayout(sel_btns)
        self.device_lijst = QListWidget()
        self.device_lijst.setSelectionMode(QListWidget.SelectionMode.MultiSelection)
        dev_lay.addWidget(self.device_lijst)
        grp_dev.setLayout(dev_lay)
        left_lay.addWidget(grp_dev)

        btn_laden = QPushButton("▶  Werkdagen ophalen")
        btn_laden.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        btn_laden.setMinimumHeight(40)
        btn_laden.clicked.connect(self._ophalen)
        left_lay.addWidget(btn_laden)

        self.btn_cancel = QPushButton("⏹  Annuleren")
        self.btn_cancel.setVisible(False)
        self.btn_cancel.clicked.connect(self._annuleer)
        left_lay.addWidget(self.btn_cancel)

        self.voortgang_label = QLabel("")
        self.voortgang_label.setWordWrap(True)
        self.voortgang_bar = QProgressBar()
        self.voortgang_bar.setRange(0, 0)
        self.voortgang_bar.setVisible(False)
        left_lay.addWidget(self.voortgang_label)
        left_lay.addWidget(self.voortgang_bar)
        left_lay.addStretch()

        # Export knoppen
        grp_export = QGroupBox("Exporteren")
        export_lay = QVBoxLayout()
        btn_pdf = QPushButton("📄  Exporteer PDF")
        btn_xl  = QPushButton("📊  Exporteer Excel")
        btn_pdf.clicked.connect(self._export_pdf)
        btn_xl.clicked.connect(self._export_excel)
        export_lay.addWidget(btn_pdf)
        export_lay.addWidget(btn_xl)
        grp_export.setLayout(export_lay)
        left_lay.addWidget(grp_export)

        splitter.addWidget(left)

        # RECHTS – resultaten
        right = QWidget()
        right_lay = QVBoxLayout(right)
        right_lay.setContentsMargins(8, 0, 0, 0)

        self.tabs = QTabWidget()
        right_lay.addWidget(self.tabs)

        splitter.addWidget(right)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)

        hoofd_lay.addWidget(splitter)

        # Status bar
        self.statusBar().showMessage("Klaar")
        return central

    # ── Code Configurator pagina ──────────────────────────────────────────────
    def _bouw_config_pagina(self) -> QWidget:
        pagina = QWidget()
        lay = QVBoxLayout(pagina)
        lay.setContentsMargins(24, 24, 24, 24)
        lay.setSpacing(12)

        # Bovenste balk
        top = QHBoxLayout()
        btn_terug = QPushButton("← Terug")
        btn_terug.setMinimumHeight(34)
        btn_terug.clicked.connect(lambda: self.stack.setCurrentIndex(0))
        top.addWidget(btn_terug)
        lbl = QLabel("Code Configurator")
        lbl.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        top.addWidget(lbl)
        top.addStretch()
        btn_refresh = QPushButton("🔄 Laden van Traccar")
        btn_refresh.setMinimumHeight(34)
        btn_refresh.clicked.connect(self._cfg_laad_van_traccar)
        top.addWidget(btn_refresh)
        lay.addLayout(top)

        # Invoerformulier
        form = QHBoxLayout()
        form.addWidget(QLabel("Naam:"))
        self.cfg_naam_edit = QLineEdit()
        self.cfg_naam_edit.setFixedWidth(180)
        self.cfg_naam_edit.setPlaceholderText("Naam persoon")
        form.addWidget(self.cfg_naam_edit)
        form.addSpacing(16)
        form.addWidget(QLabel("Ruwe code:"))
        self.cfg_code_edit = QLineEdit()
        self.cfg_code_edit.setFixedWidth(280)
        self.cfg_code_edit.setPlaceholderText("16 hex tekens (bv. 990000000007E401)")
        form.addWidget(self.cfg_code_edit)
        btn_add = QPushButton("Toevoegen")
        btn_add.setMinimumHeight(30)
        btn_add.clicked.connect(self._cfg_add_entry)
        form.addWidget(btn_add)
        form.addStretch()
        lay.addLayout(form)

        # Tabel
        self.cfg_table = QTableWidget(0, 3)
        self.cfg_table.setHorizontalHeaderLabels(["Naam", "Identifier (Traccar)", "Code"])
        self.cfg_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.cfg_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.Stretch)
        self.cfg_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.cfg_table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.cfg_table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.cfg_table.verticalHeader().setVisible(False)
        self.cfg_table.setAlternatingRowColors(True)
        lay.addWidget(self.cfg_table)

        # Knoppen onderin
        btn_lay = QHBoxLayout()
        btn_verwijder = QPushButton("Verwijderen")
        btn_verwijder.setMinimumHeight(34)
        btn_verwijder.clicked.connect(self._cfg_remove_entry)
        btn_export = QPushButton("💾 Export CSV voor Teltonika")
        btn_export.setMinimumHeight(34)
        btn_export.clicked.connect(self._cfg_export_csv)
        btn_lay.addWidget(btn_verwijder)
        btn_lay.addStretch()
        btn_lay.addWidget(btn_export)
        lay.addLayout(btn_lay)

        # Data
        self._cfg_data: List[dict] = []
        self._cfg_laad_van_traccar()
        return pagina

    # ── Code Configurator helpers ──────────────────────────────────────────────
    def _cfg_laad_van_traccar(self):
        client = self._maak_client()
        if not client:
            self._cfg_update_table()
            return
        try:
            drivers = client.get_drivers()
            self._cfg_data.clear()
            for d in drivers:
                naam       = d.get("name", d.get("uniqueId", "?"))
                identifier = d.get("uniqueId", "")
                echte      = extract_real_code(identifier) if identifier else ""
                self._cfg_data.append({
                    "id":         d.get("id"),
                    "naam":       naam,
                    "identifier": identifier,
                    "echte_code": echte,
                })
            self._cfg_update_table()
        except Exception as e:
            QMessageBox.critical(self, "Fout", f"Laden mislukt: {e}")

    def _cfg_add_entry(self):
        naam = self.cfg_naam_edit.text().strip()
        code = self.cfg_code_edit.text().strip()
        if not naam or not code:
            QMessageBox.warning(self, "Leeg veld", "Vul zowel naam als ruwe code in!")
            return
        code_clean = code.lower().replace("0x", "").replace(" ", "")
        if len(code_clean) != 16:
            QMessageBox.critical(self, "Foutieve code", "Code moet exact 16 hex tekens zijn.")
            return
        try:
            bytes.fromhex(code_clean)
        except ValueError:
            QMessageBox.critical(self, "Foutieve code", "Ongeldige hex code.")
            return
        identifier = convert_ibutton_code(code_clean).upper()
        if identifier.startswith("FOUT"):
            QMessageBox.critical(self, "Foutieve code", identifier)
            return
        # Dubbele naam?
        for item in self._cfg_data:
            if item["naam"].lower() == naam.lower():
                QMessageBox.warning(self, "Bestaat al", f"Persoon '{naam}' bestaat al in Traccar.")
                return
        # Dubbele code?
        for item in self._cfg_data:
            if item["identifier"].upper() == identifier:
                QMessageBox.critical(self, "Code bestaat al",
                    f"Deze code is al in gebruik door '{item['naam']}'.")
                return
        client = self._maak_client()
        if not client:
            QMessageBox.warning(self, "Traccar", "Geen verbinding met Traccar.")
            return
        try:
            client.create_driver(naam, identifier)
            self.cfg_naam_edit.clear()
            self.cfg_code_edit.clear()
            self._cfg_laad_van_traccar()
        except Exception as e:
            QMessageBox.critical(self, "Fout", f"Toevoegen mislukt: {e}")

    def _cfg_remove_entry(self):
        row = self.cfg_table.currentRow()
        if row < 0:
            QMessageBox.information(self, "Selectie", "Selecteer een regel om te verwijderen.")
            return
        naam       = self._cfg_data[row]["naam"]
        driver_id  = self._cfg_data[row].get("id")
        antwoord = QMessageBox.question(
            self, "Verwijderen", f"Wil je '{naam}' verwijderen uit Traccar?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
        )
        if antwoord != QMessageBox.StandardButton.Yes:
            return
        client = self._maak_client()
        if not client:
            QMessageBox.warning(self, "Traccar", "Geen verbinding met Traccar.")
            return
        try:
            client.delete_driver(driver_id)
            self._cfg_laad_van_traccar()
        except Exception as e:
            QMessageBox.critical(self, "Fout", f"Verwijderen mislukt: {e}")

    def _cfg_update_table(self):
        self.cfg_table.setRowCount(0)
        for i, item in enumerate(self._cfg_data):
            row = self.cfg_table.rowCount()
            self.cfg_table.insertRow(row)
            self.cfg_table.setItem(row, 0, QTableWidgetItem(item["naam"]))
            self.cfg_table.setItem(row, 1, QTableWidgetItem(item["identifier"]))
            btn = QPushButton("Check Code")
            btn.clicked.connect(lambda checked, idx=i: self._cfg_toon_code(idx))
            self.cfg_table.setCellWidget(row, 2, btn)

    def _cfg_toon_code(self, idx: int):
        item = self._cfg_data[idx]
        QMessageBox.information(self, f"Code – {item['naam']}",
            f"Toetsenborcode: {item['echte_code']}")

    def _cfg_export_csv(self):
        if not self._cfg_data:
            QMessageBox.warning(self, "Export", "Geen data om te exporteren. Laad eerst van Traccar.")
            return
        pad, _ = QFileDialog.getSaveFileName(
            self, "Export opslaan als CSV", "authorized_codes.csv",
            "CSV bestanden (*.csv)"
        )
        if not pad:
            return
        try:
            with open(pad, "w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                for item in self._cfg_data:
                    writer.writerow([item["identifier"]])
            QMessageBox.information(self, "Export", f"CSV opgeslagen:\n{pad}")
        except Exception as e:
            QMessageBox.critical(self, "Export fout", str(e))

    # ── Helpers ──────────────────────────────────────────────────────────────
    def _maak_client(self) -> Optional[TraccarClient]:
        cfg = laad_config()
        if not cfg.get("url") or not cfg.get("username"):
            return None
        return TraccarClient(cfg["url"], cfg["username"], cfg.get("password", ""))

    def _open_instellingen(self):
        dlg = InstellingenDlg(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._laad_bestuurders()

    def _laad_bestuurders(self):
        client = self._maak_client()
        if not client:
            self.statusBar().showMessage("Stel eerst de Traccar-verbinding in.")
            return
        try:
            drivers = client.get_drivers()
            self.device_lijst.clear()
            if not drivers:
                self.statusBar().showMessage(
                    "Geen werknemers gevonden in Traccar. "
                    "Voeg bestuurders toe via Traccar → Beheer → Bestuurders.")
                return
            for d in drivers:
                naam = d.get("name", d.get("uniqueId", str(d.get("id", "?"))))
                item = QListWidgetItem(naam)
                item.setData(Qt.ItemDataRole.UserRole, d["uniqueId"])
                self.device_lijst.addItem(item)
            self.statusBar().showMessage(f"{len(drivers)} werknemers geladen.")
        except Exception as e:
            self.statusBar().showMessage(f"Laden mislukt: {e}")

    def _selecteer_devices(self, selecteer: bool):
        for i in range(self.device_lijst.count()):
            self.device_lijst.item(i).setSelected(selecteer)

    def _geselecteerde_driver_uids(self) -> List[str]:
        return [item.data(Qt.ItemDataRole.UserRole)
                for item in self.device_lijst.selectedItems()]

    # ── Gemeentedata ─────────────────────────────────────────────────────────
    def _update_gemeente_knop(self):
        if gemeente_lookup.is_gedownload():
            self.btn_gem.setText("✅  Gemeentedata aanwezig")
            self.btn_gem.setStyleSheet("color: green;")
        else:
            self.btn_gem.setText("🗺  Gemeentedata downloaden (1x vereist)")
            self.btn_gem.setStyleSheet("color: orange; font-weight: bold;")

    def _download_gemeentes(self):
        if gemeente_lookup.is_gedownload():
            antw = QMessageBox.question(
                self, "Gemeentedata",
                "Gemeentedata is al aanwezig.\nOpnieuw downloaden (vervangt bestaande data)?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if antw != QMessageBox.StandardButton.Yes:
                return

        self.btn_gem.setEnabled(False)
        self.voortgang_bar.setVisible(True)
        self.voortgang_label.setText("Gemeentedata downloaden…")

        self.gem_worker = GemeenteDownloadWorker()
        self.gem_worker.voortgang.connect(self.voortgang_label.setText)
        self.gem_worker.klaar.connect(self._gemeente_download_klaar)
        self.gem_worker.start()

    def _gemeente_download_klaar(self, ok: bool):
        self.voortgang_bar.setVisible(False)
        self.btn_gem.setEnabled(True)
        if ok:
            self.voortgang_label.setText("Gemeentedata succesvol geladen.")
            self._update_gemeente_knop()
            QMessageBox.information(self, "Gemeentedata",
                "Belgische gemeentegrenzen zijn gedownload en ingeladen.\n"
                "Gemeente-detectie verloopt nu instant (geen internet nodig).")
        else:
            self.voortgang_label.setText("Download mislukt. Zie statusbalk.")
            QMessageBox.warning(self, "Gemeentedata",
                "Download mislukt. Controleer uw internetverbinding.\n"
                "Het programma werkt ook zonder, maar gemeentenaam kan leeg zijn.")

    # ── Ophalen ──────────────────────────────────────────────────────────────
    def _ophalen(self):
        if not gemeente_lookup.is_gedownload():
            antw = QMessageBox.question(
                self, "Gemeentedata ontbreekt",
                "De Belgische gemeentegrenzen zijn nog niet gedownload.\n"
                "Wil je ze nu downloaden? (eenmalig, ~1-2 minuten)\n\n"
                "Zonder gemeentedata werkt alles nog, maar werf-detectie\n"
                "gebruikt dan Nominatim (trager bij de eerste run).",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            )
            if antw == QMessageBox.StandardButton.Yes:
                self._download_gemeentes()
                return  # na download herbegint gebruiker

        client = self._maak_client()
        if not client:
            QMessageBox.warning(self, "Fout", "Stel eerst de verbindingsgegevens in via Instellingen.")
            return
        uids = self._geselecteerde_driver_uids()
        if not uids:
            QMessageBox.warning(self, "Fout", "Selecteer minstens één werknemer.")
            return

        van_qd = self.datum_van.date()
        tot_qd = self.datum_tot.date()
        _tz_bel = ZoneInfo("Europe/Brussels")
        datum_van = datetime(van_qd.year(), van_qd.month(), van_qd.day(), 0, 0, 0, tzinfo=_tz_bel)
        datum_tot = datetime(tot_qd.year(), tot_qd.month(), tot_qd.day(), 23, 59, 59, tzinfo=_tz_bel)

        self.voortgang_bar.setVisible(True)
        self.btn_cancel.setVisible(True)
        self.voortgang_label.setText("Bezig met laden…")
        self.werkdagen = []
        self.tabs.clear()

        self.worker = LaadWorker(client, uids, datum_van, datum_tot)
        self.worker.voortgang.connect(self.voortgang_label.setText)
        self.worker.klaar.connect(self._toon_resultaten)
        self.worker.fout.connect(self._toon_fout)
        self.worker.start()

    def _annuleer(self):
        if self.worker and self.worker.isRunning():
            self.worker.annuleer()
            self.voortgang_label.setText("Geannuleerd.")
            self.voortgang_bar.setVisible(False)
            self.btn_cancel.setVisible(False)
            self.statusBar().showMessage("Geannuleerd.")

    def _toon_fout(self, msg: str):
        self.voortgang_bar.setVisible(False)
        self.btn_cancel.setVisible(False)
        self.voortgang_label.setText("")
        QMessageBox.critical(self, "Fout bij ophalen", msg)
        self.statusBar().showMessage(f"Fout: {msg}")

    def _toon_resultaten(self, werkdagen: List[WerkdagData]):
        self.voortgang_bar.setVisible(False)
        self.btn_cancel.setVisible(False)
        self.voortgang_label.setText("")
        self.werkdagen = werkdagen
        self.tabs.clear()

        if not werkdagen:
            self.statusBar().showMessage("Geen gegevens gevonden voor deze periode.")
            return

        for wd in werkdagen:
            tab = self._maak_werkdag_tab(wd)
            tab_naam = f"{wd.persoon[:15]} – {wd.datum}"
            self.tabs.addTab(tab, tab_naam)

        self.statusBar().showMessage(f"{len(werkdagen)} werkdag(en) geladen.")

    def _maak_werkdag_tab(self, wd: WerkdagData) -> QWidget:
        widget = QWidget()
        lay = QVBoxLayout(widget)
        lay.setContentsMargins(8, 8, 8, 8)

        # Titel-sectie
        naam_lbl = QLabel(wd.persoon)
        naam_lbl.setFont(QFont("Segoe UI", 22, QFont.Weight.Bold))
        datum_lbl = QLabel(wd.datum)
        datum_lbl.setFont(QFont("Segoe UI", 14))
        info_lbl = QLabel(f"Start uur: {wd.start_uur.strftime('%H:%M')}   |   Eerst op: {wd.wagen}")
        info_lbl.setFont(QFont("Segoe UI", 10))

        secties = rit_secties(wd.regels)
        werkplaatsen = list(dict.fromkeys(
            t.replace("Werken in ", "") for t, _ in secties if t.startswith("Werken in ")
        ))
        werken_lbl = QLabel("Werken in: " + (", ".join(werkplaatsen) if werkplaatsen else "–"))
        werken_lbl.setFont(QFont("Segoe UI", 10))

        lay.addWidget(naam_lbl)
        lay.addWidget(datum_lbl)
        lay.addWidget(info_lbl)
        lay.addWidget(werken_lbl)

        # Tabel met sectie-titels
        n_rijen = sum(1 + len(bloc) for _, bloc in secties)  # +1 titelrij per sectie
        headers = ["Type", "Tijd", "KM-stand", "Voertuig", "Straat", "Gemeente"]
        ncols = len(headers)
        tbl = QTableWidget(n_rijen, ncols)
        tbl.setHorizontalHeaderLabels(headers)
        tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        tbl.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeMode.Stretch)
        tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tbl.setAlternatingRowColors(False)
        tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        tbl.verticalHeader().setVisible(False)

        rij = 0
        for titel, bloc in secties:
            # Sectie-titelrij (spans alle kolommen)
            tbl.setSpan(rij, 0, 1, ncols)
            hdr = QTableWidgetItem(f"  {titel}")
            hdr.setFlags(Qt.ItemFlag.ItemIsEnabled)
            hdr.setBackground(QColor("#1a3b5c"))
            hdr.setForeground(QColor("#ffffff"))
            hdr.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            tbl.setItem(rij, 0, hdr)
            tbl.setRowHeight(rij, 24)
            rij += 1

            for r in bloc:
                waarden = [
                    TYPE_LABELS.get(r.type, r.type),
                    r.tijd.strftime("%H:%M"),
                    f"{r.km_stand:.1f} km",
                    r.wagen,
                    r.straat,
                    r.gemeente,
                ]
                for col, val in enumerate(waarden):
                    item = QTableWidgetItem(str(val))
                    item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                    kleur = TYPE_KLEUREN.get(r.type, "#ffffff")
                    item.setBackground(QColor(kleur))
                    tbl.setItem(rij, col, item)
                rij += 1

        lay.addWidget(tbl)
        return widget

    # ── Export ───────────────────────────────────────────────────────────────
    def _export_pdf(self):
        if not self.werkdagen:
            QMessageBox.warning(self, "Export", "Eerst gegevens ophalen.")
            return
        pad, _ = QFileDialog.getSaveFileName(self, "Opslaan als PDF", "", "PDF bestanden (*.pdf)")
        if not pad:
            return
        try:
            from export import exporteer_pdf
            exporteer_pdf(self.werkdagen, pad)
            QMessageBox.information(self, "Export", f"PDF opgeslagen:\n{pad}")
        except Exception as e:
            QMessageBox.critical(self, "Export fout", str(e))

    def _export_excel(self):
        if not self.werkdagen:
            QMessageBox.warning(self, "Export", "Eerst gegevens ophalen.")
            return
        pad, _ = QFileDialog.getSaveFileName(self, "Opslaan als Excel", "", "Excel bestanden (*.xlsx)")
        if not pad:
            return
        try:
            from export import exporteer_excel
            exporteer_excel(self.werkdagen, pad)
            QMessageBox.information(self, "Export", f"Excel opgeslagen:\n{pad}")
        except Exception as e:
            QMessageBox.critical(self, "Export fout", str(e))


# ════════════════════════════════════════════════════════════════════════════
# Entrypoint
# ════════════════════════════════════════════════════════════════════════════
def main():
    app = QApplication(sys.argv)
    app.setStyle("Fusion")
    venster = HoofdVenster()
    venster.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
