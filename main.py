"""
Werkfiche Generator – Hoofd-applicatie (PyQt6)
"""
import sys
import json
import os
from datetime import datetime, timezone, timedelta
from pathlib import Path
from typing import List, Optional

from PyQt6.QtWidgets import (
    QApplication, QMainWindow, QWidget, QVBoxLayout, QHBoxLayout,
    QLabel, QLineEdit, QPushButton, QDateEdit, QComboBox, QProgressBar,
    QTableWidget, QTableWidgetItem, QTabWidget, QGroupBox, QFileDialog,
    QMessageBox, QHeaderView, QSplitter, QListWidget, QListWidgetItem,
    QCheckBox, QSpinBox, QFormLayout, QDialog, QDialogButtonBox, QScrollArea,
)
from PyQt6.QtCore import Qt, QDate, QThread, pyqtSignal, QSettings
from PyQt6.QtGui import QFont, QColor, QIcon

from traccar_client import TraccarClient
from ritten_logica import groepeer_per_persoon, WerkdagData

CONFIG_FILE = Path(__file__).parent / "config.json"

# ── Kleuren per type ─────────────────────────────────────────────────────────
TYPE_KLEUREN = {
    "START_DAG":     "#e0e0e0",
    "VERTREK":       "#cce5ff",
    "STOP_RIT":      "#ffffff",
    "NAAR_WERF":     "#fff3cd",
    "WERKEN":        "#d4edda",
    "AANKOMST_WERF": "#d4edda",
    "VERTREK_WERF":  "#cce5ff",
    "STOP_WERKDAG":  "#f8d7da",
}

TYPE_LABELS = {
    "START_DAG":     "Start dag",
    "VERTREK":       "Vertrek",
    "TRANSPORT":     "Transport rit",
    "STOP_RIT":      "Stop",
    "NAAR_WERF":     "Rijden naar werf",
    "WERKEN":        "Werken",
    "AANKOMST_WERF": "Aankomst werf",
    "VERTREK_WERF":  "Vertrek werf",
    "STOP_WERKDAG":  "Einde werkdag",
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
class LaadWorker(QThread):
    voortgang = pyqtSignal(str)
    klaar = pyqtSignal(list)
    fout = pyqtSignal(str)

    def __init__(self, client: TraccarClient, device_ids: List[int], datum_van: datetime, datum_tot: datetime):
        super().__init__()
        self.client = client
        self.device_ids = device_ids
        self.datum_van = datum_van
        self.datum_tot = datum_tot

    def run(self):
        try:
            self.voortgang.emit("Bestuurders ophalen…")
            drivers = self.client.get_drivers()

            self.voortgang.emit("Devices ophalen…")
            alle_devices = self.client.get_devices()
            devices = [d for d in alle_devices if d["id"] in self.device_ids]

            alle_posities = {}
            for i, dev in enumerate(devices):
                self.voortgang.emit(f"Posities laden: {dev['name']} ({i+1}/{len(devices)})…")
                posities = self.client.get_positions(dev["id"], self.datum_van, self.datum_tot)
                alle_posities[dev["id"]] = posities

            self.voortgang.emit("Werkdagen berekenen…")
            resultaten = groepeer_per_persoon(devices, alle_posities, drivers)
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
        self.setWindowTitle("Werkfiche Generator – Teltonika / Traccar")
        self.setMinimumSize(1100, 700)
        self.werkdagen: List[WerkdagData] = []
        self.worker: Optional[LaadWorker] = None
        self._bouw_ui()
        self._laad_devices_als_verbonden()

    # ── UI opbouw ────────────────────────────────────────────────────────────
    def _bouw_ui(self):
        central = QWidget()
        self.setCentralWidget(central)
        hoofd_lay = QVBoxLayout(central)
        hoofd_lay.setContentsMargins(12, 12, 12, 12)

        # ── Toolbar bovenaan ──
        toolbar = QHBoxLayout()
        lbl = QLabel("Werkfiche Generator")
        lbl.setFont(QFont("Segoe UI", 16, QFont.Weight.Bold))
        toolbar.addWidget(lbl)
        toolbar.addStretch()

        btn_inst = QPushButton("⚙ Instellingen")
        btn_inst.clicked.connect(self._open_instellingen)
        btn_ver = QPushButton("🔄 Verbind & laad devices")
        btn_ver.clicked.connect(self._laad_devices_als_verbonden)
        toolbar.addWidget(btn_inst)
        toolbar.addWidget(btn_ver)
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

        grp_dev = QGroupBox("Voertuigen")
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

        self.voortgang_label = QLabel("")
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

    # ── Helpers ──────────────────────────────────────────────────────────────
    def _maak_client(self) -> Optional[TraccarClient]:
        cfg = laad_config()
        if not cfg.get("url") or not cfg.get("username"):
            return None
        return TraccarClient(cfg["url"], cfg["username"], cfg.get("password", ""))

    def _open_instellingen(self):
        dlg = InstellingenDlg(self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            self._laad_devices_als_verbonden()

    def _laad_devices_als_verbonden(self):
        client = self._maak_client()
        if not client:
            self.statusBar().showMessage("Stel eerst de Traccar-verbinding in.")
            return
        try:
            devices = client.get_devices()
            self.device_lijst.clear()
            for d in devices:
                item = QListWidgetItem(d["name"])
                item.setData(Qt.ItemDataRole.UserRole, d["id"])
                self.device_lijst.addItem(item)
                item.setSelected(True)
            self.statusBar().showMessage(f"{len(devices)} voertuigen geladen.")
        except Exception as e:
            self.statusBar().showMessage(f"Laden mislukt: {e}")

    def _selecteer_devices(self, selecteer: bool):
        for i in range(self.device_lijst.count()):
            self.device_lijst.item(i).setSelected(selecteer)

    def _geselecteerde_device_ids(self) -> List[int]:
        ids = []
        for item in self.device_lijst.selectedItems():
            ids.append(item.data(Qt.ItemDataRole.UserRole))
        return ids

    # ── Ophalen ──────────────────────────────────────────────────────────────
    def _ophalen(self):
        client = self._maak_client()
        if not client:
            QMessageBox.warning(self, "Fout", "Stel eerst de verbindingsgegevens in via Instellingen.")
            return
        ids = self._geselecteerde_device_ids()
        if not ids:
            QMessageBox.warning(self, "Fout", "Selecteer minstens één voertuig.")
            return

        van_qd = self.datum_van.date()
        tot_qd = self.datum_tot.date()
        datum_van = datetime(van_qd.year(), van_qd.month(), van_qd.day(), 0, 0, 0, tzinfo=timezone.utc)
        datum_tot = datetime(tot_qd.year(), tot_qd.month(), tot_qd.day(), 23, 59, 59, tzinfo=timezone.utc)

        self.voortgang_bar.setVisible(True)
        self.voortgang_label.setText("Bezig met laden…")
        self.werkdagen = []
        self.tabs.clear()

        self.worker = LaadWorker(client, ids, datum_van, datum_tot)
        self.worker.voortgang.connect(self.voortgang_label.setText)
        self.worker.klaar.connect(self._toon_resultaten)
        self.worker.fout.connect(self._toon_fout)
        self.worker.start()

    def _toon_fout(self, msg: str):
        self.voortgang_bar.setVisible(False)
        self.voortgang_label.setText("")
        QMessageBox.critical(self, "Fout bij ophalen", msg)
        self.statusBar().showMessage(f"Fout: {msg}")

    def _toon_resultaten(self, werkdagen: List[WerkdagData]):
        self.voortgang_bar.setVisible(False)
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
        info_lbl = QLabel(f"Wagen: {wd.wagen}   |   Start uur: {wd.start_uur.strftime('%H:%M')}")
        info_lbl.setFont(QFont("Segoe UI", 10))
        lay.addWidget(naam_lbl)
        lay.addWidget(datum_lbl)
        lay.addWidget(info_lbl)

        # Tabel
        headers = ["Type", "Tijd", "KM-stand", "Straat", "Gemeente", "Bestuurder"]
        tbl = QTableWidget(len(wd.regels), len(headers))
        tbl.setHorizontalHeaderLabels(headers)
        tbl.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        tbl.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        tbl.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        tbl.setAlternatingRowColors(False)
        tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        tbl.verticalHeader().setVisible(False)

        for row, r in enumerate(wd.regels):
            waarden = [
                TYPE_LABELS.get(r.type, r.type),
                r.tijd.strftime("%H:%M"),
                f"{r.km_stand:.1f} km",
                r.straat,
                r.gemeente,
                r.bestuurder,
            ]
            for col, val in enumerate(waarden):
                item = QTableWidgetItem(str(val))
                item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
                kleur = TYPE_KLEUREN.get(r.type, "#ffffff")
                item.setBackground(QColor(kleur))
                tbl.setItem(row, col, item)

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
