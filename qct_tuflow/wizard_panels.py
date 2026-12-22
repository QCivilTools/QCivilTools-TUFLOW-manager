# -*- coding: utf-8 -*-
"""
wizard_panels.py - QCT TUFLOW Manager: the model builder.

New / Open / Save project, then eight steps: Project, Import DEM, GIS
Layers, CSV Files, Grid & Sim, Control Files, File Editor, Run & Log.
File writing is in core/file_generator.py, QGIS project helpers in
core/qgis_io.py and the TUFLOW run in core/runner.py.
"""

import os
import json
import re
import logging
from datetime import datetime

from qgis.PyQt.QtCore import Qt, pyqtSignal, QUrl, QVariant
from qgis.PyQt.QtGui import QFont, QColor, QTextCursor, QDesktopServices
from qgis.PyQt.QtWidgets import (
    QDialog, QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QLabel, QLineEdit, QPushButton, QFileDialog, QComboBox, QCheckBox,
    QSpinBox, QDoubleSpinBox, QGroupBox, QScrollArea, QFrame, QSizePolicy,
    QPlainTextEdit, QTableWidget, QTableWidgetItem, QHeaderView,
    QMessageBox, QProgressBar, QTabWidget, QApplication, QStackedWidget,
    QSplitter, QTreeWidget, QTreeWidgetItem,
)
from qgis.core import QgsProject, QgsCoordinateReferenceSystem, QgsField

try:
    from qgis.gui import QgsProjectionSelectionWidget
    HAS_PROJ_WIDGET = True
except ImportError:
    HAS_PROJ_WIDGET = False
    QgsProjectionSelectionWidget = None

from .core.file_generator import (
    MATERIAL_CATALOGUE, generate_project,
    write_tcf, write_tgc, write_tbc,
    write_flow_csv, write_wl_csv, write_rainfall_csv, write_bc_dbase,
    _check_dem_format,
)
from .core.qgis_io import (
    read_dbf_names as _read_dbf_names,
    apply_crs_to_qgis as _apply_crs_to_qgis,
    make_qgz as _make_qgz,
)
from .core.runner import TuflowRunner as _Runner

_LOGGER = logging.getLogger(__name__)

# ── Log tab and layer tracking (set by the main window) ──────────────────────
_HOOKS = {"log": None, "layer": None}


def set_hooks(log=None, layer=None):
    """The main window passes its Log writer and layer tracker here."""
    _HOOKS["log"] = log
    _HOOKS["layer"] = layer


def _log(message, level="INFO"):
    """Write one line to the Log tab (if the window is open)."""
    sink = _HOOKS["log"]
    if sink is not None:
        try:
            sink(str(message), level)
        except RuntimeError:
            _LOGGER.debug("Log tab already closed", exc_info=True)


def _track_layer(layer):
    """Remember a layer this window added, for Keep / Remove on close."""
    sink = _HOOKS["layer"]
    if sink is not None and layer is not None:
        sink(layer.id())


def _read_text(path):
    """Whole text file, closed again straight away."""
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read()


class _LoggedMessageBox:
    """QMessageBox.critical / warning / information that also write to the
    Log tab. Everything else is the normal QMessageBox."""

    def __getattr__(self, name):
        return getattr(QMessageBox, name)

    @staticmethod
    def _logged(level, title, text):
        msg = " ".join(str(text).split())
        _log(f"{title}: {msg}" if title else msg, level)

    def critical(self, parent, title, text, *args):
        self._logged("ERROR", title, text)
        return QMessageBox.critical(parent, title, text, *args)

    def warning(self, parent, title, text, *args):
        self._logged("WARNING", title, text)
        return QMessageBox.warning(parent, title, text, *args)

    def information(self, parent, title, text, *args):
        self._logged("INFO", title, text)
        return QMessageBox.information(parent, title, text, *args)


_MB = _LoggedMessageBox()


def _open_path(path):
    """Open a file or folder with the system's default program."""
    if path and os.path.exists(path):
        QDesktopServices.openUrl(QUrl.fromLocalFile(path))
        _log(f"Opened: {path}")


_FIELD_TYPES = {}


def _field_type(kind):
    """QgsField type for "String", "Integer" or "Double" on every QGIS
    version: QMetaType from QGIS 3.38, QVariant before that."""
    if kind in _FIELD_TYPES:
        return _FIELD_TYPES[kind]
    names = {"String": ("QString", QVariant.String),
             "Integer": ("Int", QVariant.Int),
             "Double": ("Double", QVariant.Double)}
    meta_name, old = names.get(kind, names["String"])
    try:
        from qgis.PyQt.QtCore import QMetaType
        value = getattr(QMetaType.Type, meta_name)
        QgsField("__qct_probe__", value)
    except (TypeError, ImportError, AttributeError):
        value = old
    _FIELD_TYPES[kind] = value
    return value


# ── Palette ───────────────────────────────────────────────────────────────────
NAVY = "#1A5276"
BLUE = "#2E86C1"
LBLUE = "#D6EAF8"
TEAL = "#148F77"
LTEAL = "#D5F5E3"
AMBER = "#F5B041"
RED = "#E74C3C"
GREEN = "#1E8449"
LGREEN = "#EAFAF1"
GREY = "#F4F6F7"
DGREY = "#626567"
WHITE = "#FFFFFF"
CODEBG = "#1E2D3D"
CODEFG = "#A8D8EA"

STYLE = ""  # Stripped — use native Qt theme


STEPS = [
    ("1", "Project", "Setup & GIS project"),
    ("2", "Import DEM", "Load terrain raster"),
    ("3", "GIS Layers", "Create shapefiles"),
    ("4", "CSV Files", "Materials & BCs"),
    ("5", "Grid & Sim", "Cell size & solver"),
    ("6", "Control Files", "TCF / TGC / TBC"),
    ("7", "File Editor", "Edit & save all files"),
    ("8", "Run & Log", "Generate & run TUFLOW"),
]

# Project file is now named <project_name>.tpmaker (set dynamically)
PROJECT_FILE = "tuflow_maker.json"  # fallback only

# ── Helpers ───────────────────────────────────────────────────────────────────


def _section(text):
    label = QLabel(f"<b>{text}</b>")
    return label


def _hint(text):
    label = QLabel(text)
    label.setWordWrap(True)
    return label


def _divider():
    f = QFrame()
    f.setFrameShape(QFrame.Shape.HLine)
    f.setStyleSheet("")
    return f


def _info_bar(text, kind="info"):
    K = {"info": (LBLUE, NAVY), "ok": (LTEAL, TEAL), "warn": ("#FEF9E7", "#856404"), "error": ("#FDEDEC", RED)}
    bg, fg = K.get(kind, K["info"])
    label = QLabel(text)
    label.setWordWrap(True)
    return label


def _scrollable(inner):
    sa = QScrollArea()
    sa.setWidgetResizable(True)
    sa.setFrameShape(QFrame.Shape.NoFrame)
    sa.setStyleSheet("")
    sa.setWidget(inner)
    return sa


def _make_panel():
    w = QWidget()
    w.setStyleSheet("")
    layout = QVBoxLayout(w)
    layout.setContentsMargins(22, 16, 22, 16)
    layout.setSpacing(10)
    return w, layout


def _code_editor():
    ed = QPlainTextEdit()
    ed.setStyleSheet(
        f"background:{CODEBG}; color:{CODEFG}; "
        f"font-family:Consolas,'Courier New',monospace; font-size:12px; "
        f"border:none; border-radius:0; padding:10px;"
    )
    return ed


# ══════════════════════════════════════════════════════════════════════════════
# Shared helper: open a QGIS .qgz / .qgs project file
# ══════════════════════════════════════════════════════════════════════════════

def _open_qgis_project_file(qgz_path, parent_widget=None):
    """
    Open a QGIS project file (.qgz or .qgs) in the current QGIS session.

    Uses QgsProject.instance().read() — the stable QGIS API.
    Tells the user if the project cannot be opened.
    """
    if not qgz_path:
        return

    if not os.path.isfile(qgz_path):
        if parent_widget:
            _MB.information(
                parent_widget,
                "QGIS Project Not Found",
                f"The QGIS project file does not exist yet:\n{qgz_path}\n\n"
                "Generate the project first (Step 8 — Generate All Files)."
            )
        return

    # The current QGIS project is replaced: warn if it has unsaved changes.
    if QgsProject.instance().isDirty():
        answer = QMessageBox.question(
            parent_widget, "Open QGIS Project",
            "The current QGIS project has unsaved changes, which will be "
            "lost.\n\nOpen the TUFLOW model's QGIS project anyway?\n"
            f"{qgz_path}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            _log("Opening the QGIS project was cancelled (unsaved changes).")
            return

    # ── Try 1: QgsProject.instance().read() — loads into current session ──
    try:
        ok = QgsProject.instance().read(qgz_path)
        if ok:
            _log(f"QGIS project opened: {qgz_path}")
            # Also zoom to full extent
            try:
                from qgis.utils import iface
                iface.mapCanvas().zoomToFullExtent()
                iface.mapCanvas().refresh()
            except Exception:
                _LOGGER.debug("Ignored error", exc_info=True)
            return
    except Exception:
        _LOGGER.debug("Ignored error", exc_info=True)

    # ── Try 2: iface.addProject() — older QGIS API ────────────────────────
    try:
        from qgis.utils import iface as _iface
        if hasattr(_iface, "addProject"):
            _iface.addProject(qgz_path)
            return
    except Exception:
        _LOGGER.debug("Ignored error", exc_info=True)

    # ── Try 3: tell the user ──────────────────────────────────────────────
    if parent_widget:
        _MB.warning(
            parent_widget, "Cannot Open",
            f"Could not open QGIS project:\n{qgz_path}\n\n"
            "Try opening it manually from QGIS: Project → Open"
        )


# ══════════════════════════════════════════════════════════════════════════════
# _NewProjectDialog  — shown when "New Project" is clicked in the ribbon
# ══════════════════════════════════════════════════════════════════════════════
class _NewProjectDialog(QDialog):
    """
    Modal dialog for creating a new TUFLOW project.
    Collects: name, parent folder, CRS, IWL, EXE path.
    Returns config dict via .result_config after exec() == Accepted.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Create New TUFLOW Project")
        self.setMinimumWidth(580)
        self.result_config = None
        self._build()

    def _build(self):
        lay = QVBoxLayout(self)
        form = QFormLayout()
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)

        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Smith_St_Flood")
        self.name_edit.setToolTip("Spaces are replaced with underscores.")
        self.name_edit.textChanged.connect(self._refresh_preview)
        form.addRow("Project name:", self.name_edit)

        folder_row = QHBoxLayout()
        self.folder_edit = QLineEdit()
        self.folder_edit.setPlaceholderText("Folder the project folder is created in")
        self.folder_edit.textChanged.connect(self._refresh_preview)
        browse = QPushButton("Browse…")
        browse.clicked.connect(self._browse_folder)
        folder_row.addWidget(self.folder_edit, 1)
        folder_row.addWidget(browse)
        form.addRow("Save in:", folder_row)

        self.preview_lbl = QLabel()
        self.preview_lbl.setWordWrap(True)
        form.addRow("", self.preview_lbl)

        if HAS_PROJ_WIDGET:
            self.crs_widget = QgsProjectionSelectionWidget()
            try:
                crs = QgsProject.instance().crs()
                if crs.isValid():
                    self.crs_widget.setCrs(crs)
            except RuntimeError:
                _LOGGER.debug("Ignored error", exc_info=True)
            form.addRow("Model CRS:", self.crs_widget)
        else:
            self.crs_widget = QLineEdit("EPSG:2193")
            self.crs_name_lbl = QLabel()
            self.crs_widget.textChanged.connect(self._resolve_crs)
            form.addRow("Model CRS:", self.crs_widget)
            form.addRow("", self.crs_name_lbl)
            self._resolve_crs(self.crs_widget.text())

        iwl_row = QHBoxLayout()
        self.iwl_cb = QCheckBox("Set initial water level")
        self.iwl_spin = QDoubleSpinBox()
        self.iwl_spin.setRange(-100.0, 5000.0)
        self.iwl_spin.setDecimals(2)
        self.iwl_spin.setSuffix(" m RL")
        self.iwl_spin.setEnabled(False)
        self.iwl_cb.toggled.connect(self.iwl_spin.setEnabled)
        iwl_row.addWidget(self.iwl_cb)
        iwl_row.addWidget(self.iwl_spin)
        iwl_row.addStretch()
        form.addRow("Initial water level:", iwl_row)

        exe_row = QHBoxLayout()
        self.exe_edit = QLineEdit()
        self.exe_edit.setPlaceholderText(r"C:\TUFLOW\Releases\2025-0-AE\TUFLOW_iSP_w64.exe")
        self.exe_edit.textChanged.connect(self._check_exe)
        b_file = QPushButton("Browse EXE…")
        b_file.clicked.connect(self._browse_exe_file)
        b_dir = QPushButton("Search folder…")
        b_dir.setToolTip("Pick the TUFLOW Releases folder; the newest TUFLOW exe in it is used.")
        b_dir.clicked.connect(self._browse_exe_folder)
        exe_row.addWidget(self.exe_edit, 1)
        exe_row.addWidget(b_file)
        exe_row.addWidget(b_dir)
        form.addRow("TUFLOW exe:", exe_row)
        self.exe_lbl = QLabel()
        form.addRow("", self.exe_lbl)
        lay.addLayout(form)

        lay.addWidget(_hint(
            "Creates the project folder with runs, model/gis, model/grid, "
            "bc_dbase, results and check, a QGIS project (model/gis/<name>.qgz) "
            "and a settings file <name>.tpmaker. The TUFLOW exe can be set later."))

        buttons = QHBoxLayout()
        buttons.addStretch()
        ok = QPushButton("Create Project")
        ok.setDefault(True)
        ok.clicked.connect(self._on_create)
        cancel = QPushButton("Cancel")
        cancel.clicked.connect(self.reject)
        buttons.addWidget(ok)
        buttons.addWidget(cancel)
        lay.addLayout(buttons)

    def _browse_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Select Parent Folder")
        if d:
            self.folder_edit.setText(d)

    def _refresh_preview(self):
        n = self.name_edit.text().strip().replace(" ", "_")
        f = self.folder_edit.text().strip()
        if n and f:
            self.preview_lbl.setText(f"📁  {os.path.join(f, n)}")
        else:
            self.preview_lbl.clear()

    def _resolve_crs(self, txt):
        if not hasattr(self, "crs_name_lbl"):
            return
        try:
            epsg = int(txt.strip().upper().replace("EPSG:", ""))
            c = QgsCoordinateReferenceSystem(f"EPSG:{epsg}")
            if c.isValid():
                self.crs_name_lbl.setText(f"✓  {c.description()}")
                return
        except Exception:
            _LOGGER.debug("Ignored error", exc_info=True)
        self.crs_name_lbl.setText("")

    def _browse_exe_file(self):
        p, _ = QFileDialog.getOpenFileName(
            self, "Select TUFLOW Executable", "", "Executable (*.exe);;All Files (*)")
        if p:
            self.exe_edit.setText(p)

    def _browse_exe_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Select TUFLOW Releases Folder")
        if not d:
            return
        found = []
        for root, dirs, files in os.walk(d):
            for fn in files:
                if fn.lower().startswith("tuflow") and fn.lower().endswith(".exe"):
                    found.append(os.path.join(root, fn))
            dirs[:] = [x for x in dirs if not x.startswith(".")]
        if found:
            isp = [f for f in found if "isp" in f.lower() or "hpc" in f.lower()]
            self.exe_edit.setText((isp or found)[-1])

    def _check_exe(self, path=""):
        p = self.exe_edit.text().strip()
        if os.path.isfile(p):
            self.exe_lbl.setText(f"✓  {os.path.basename(p)}")
            self.exe_lbl.setStyleSheet("")
        elif p:
            self.exe_lbl.setText("⚠  File not found — can be set later")
            self.exe_lbl.setStyleSheet("")
        else:
            self.exe_lbl.setText("")

    def _get_crs(self):
        try:
            if HAS_PROJ_WIDGET and hasattr(self.crs_widget, "crs"):
                c = self.crs_widget.crs()
                if c and c.isValid() and c.authid().startswith("EPSG:"):
                    return int(c.authid().split(":")[1])
            else:
                txt = self.crs_widget.text().strip().upper().replace("EPSG:", "")
                if txt.isdigit():
                    return int(txt)
        except Exception:
            _LOGGER.debug("Ignored error", exc_info=True)
        return None

    def _on_create(self):
        name = self.name_edit.text().strip().replace(" ", "_")
        folder = self.folder_edit.text().strip()
        if not name:
            _MB.warning(self, "Required", "Enter a project name.")
            return
        if not folder:
            _MB.warning(self, "Required", "Choose a save location.")
            return
        root = os.path.join(folder, name)
        if os.path.exists(root):
            reply = QMessageBox.question(
                self, "Folder Exists",
                f"Project folder already exists:\n{root}\n\nContinue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No, QMessageBox.StandardButton.No)
            if reply != QMessageBox.StandardButton.Yes:
                return

        crs = self._get_crs()
        iwl = self.iwl_spin.value() if self.iwl_cb.isChecked() else ""
        exe = self.exe_edit.text().strip() or r"C:\TUFLOW\Releases\2025-0-AE\TUFLOW_iSP_w64.exe"

        self.result_config = {
            "project_name": name,
            "project_root": root,
            "crs_epsg": crs,
            "set_iwl": iwl,
            "tuflow_exe": exe,
        }
        self.accept()


# ══════════════════════════════════════════════════════════════════════════════
# PANEL 1 — Project Overview  (shown after project is loaded/created)
# ══════════════════════════════════════════════════════════════════════════════
class PanelProject(QWidget):
    """
    Displays active project info and quick actions.
    No longer contains New/Open — those are in the ribbon.
    """
    project_loaded = pyqtSignal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._project_root = ""

        inner, lay = _make_panel()

        lay.addWidget(_section("Active Project"))
        self.proj_bar = QLabel("No project open.\nUse  📄 New Project  or  📂 Open Project  in the toolbar above.")
        self.proj_bar.setWordWrap(True)
        self.proj_bar.setStyleSheet(
            "background:#0A1C2E; color:#A8D8EA; border-radius:5px; "
            "padding:12px 16px; font-size:13px; font-family:Consolas,monospace;")
        lay.addWidget(self.proj_bar)

        # Quick‐save
        sr = QHBoxLayout()
        self.save_btn = QPushButton("💾  Save Project State")
        self.save_btn
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self._save_project)
        self.qgz_btn = QPushButton("🗺  Open QGIS Project (.qgz)")
        self.qgz_btn
        self.qgz_btn.setEnabled(False)
        self.qgz_btn.clicked.connect(self._open_qgz)
        sr.addWidget(self.save_btn)
        sr.addWidget(self.qgz_btn)
        sr.addStretch()
        lay.addLayout(sr)

        # CRS section
        lay.addWidget(_divider())
        lay.addWidget(_section("Project CRS"))
        crs_row = QHBoxLayout()
        crs_row.setSpacing(8)
        self.crs_lbl = QLabel("Not set")
        self.crs_lbl.setStyleSheet("")
        self.crs_lbl.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        crs_row.addWidget(self.crs_lbl, 1)
        self.change_crs_btn = QPushButton("✏  Change CRS")
        self.change_crs_btn
        self.change_crs_btn.setEnabled(False)
        self.change_crs_btn.clicked.connect(self._change_crs)
        crs_row.addWidget(self.change_crs_btn)
        lay.addLayout(crs_row)
        self._project_name = ""
        self._cfg_ref = {}

        lay.addWidget(_divider())
        lay.addWidget(_section("Project Structure"))
        self.tree = QTreeWidget()
        self.tree.setHeaderLabels(["File / Folder", "Status"])
        self.tree.setColumnWidth(0, 320)
        self.tree.setAlternatingRowColors(True)
        self.tree.itemDoubleClicked.connect(self._open_tree_item)
        lay.addWidget(self.tree, 1)

        lay.addWidget(_divider())
        lay.addWidget(_section("TUFLOW EXE"))
        er = QHBoxLayout()
        er.setSpacing(6)
        self.exe_edit = QLineEdit()
        self.exe_edit.setPlaceholderText(r"C:\TUFLOW\Releases\2025-0-AE\TUFLOW_iSP_w64.exe")
        self.exe_edit.textChanged.connect(self._check_exe)
        ef = QPushButton("Browse EXE…")
        ef.setObjectName("small")
        ef.setFixedWidth(100)
        ef.clicked.connect(self._browse_exe_file)
        ed = QPushButton("Browse Folder…")
        ed.setObjectName("small")
        ed.setFixedWidth(110)
        ed.clicked.connect(self._browse_exe_folder)
        er.addWidget(self.exe_edit, 1)
        er.addWidget(ef)
        er.addWidget(ed)
        lay.addLayout(er)
        self.exe_lbl = QLabel()
        self.exe_lbl.setStyleSheet("")
        lay.addWidget(self.exe_lbl)

        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.addWidget(_scrollable(inner))

    # ── Public interface ──────────────────────────────────────────────────────

    def set_project(self, cfg):
        """Called after a project is created or opened."""
        root = cfg.get("project_root", "")
        name = cfg.get("project_name", "")
        crs = cfg.get("crs_epsg", "")
        self._project_root = root
        self._project_name = name
        self._cfg_ref = cfg
        self.proj_bar.setText(
            f"📁  {root}\n"
            f"    Name: {name}   CRS: EPSG:{crs}   "
            f"IWL: {cfg.get('set_iwl', '—')} m RL"
        )
        self.save_btn.setEnabled(True)
        self.change_crs_btn.setEnabled(True)
        # CRS widget
        self._update_crs_display(crs)
        qgz = os.path.join(root, "model", "gis", f"{name}.qgz")
        self.qgz_btn.setEnabled(os.path.isfile(qgz))
        exe = cfg.get("tuflow_exe", "")
        if exe:
            self.exe_edit.setText(exe)
        self._refresh_tree()
        self.project_loaded.emit(cfg)

    def _update_crs_display(self, epsg):
        if not hasattr(self, "crs_lbl"):
            return
        if epsg:
            try:
                from qgis.core import QgsCoordinateReferenceSystem
                c = QgsCoordinateReferenceSystem(f"EPSG:{epsg}")
                desc = c.description() if c.isValid() else f"EPSG:{epsg}"
                self.crs_lbl.setText(f"EPSG:{epsg}  —  {desc}")
                self.crs_lbl.setStyleSheet("")
            except Exception:
                self.crs_lbl.setText(f"EPSG:{epsg}")
        else:
            self.crs_lbl.setText("Not set")
            self.crs_lbl.setStyleSheet("")

    def get_exe(self):
        return self.exe_edit.text().strip()

    def _refresh_tree(self):
        self.tree.clear()
        if not self._project_root or not os.path.isdir(self._project_root):
            return
        self._add_tree_dir(self.tree.invisibleRootItem(), self._project_root, depth=0)
        self.tree.expandToDepth(1)

    def _add_tree_dir(self, parent, path, depth):
        if depth > 3:
            return
        try:
            entries = sorted(os.listdir(path))
        except Exception:
            return
        for entry in entries:
            full = os.path.join(path, entry)
            item = QTreeWidgetItem(parent)
            item.setText(0, entry)
            item.setData(0, Qt.ItemDataRole.UserRole, full)
            if os.path.isdir(full):
                item.setText(1, "folder")
                item.setForeground(0, QColor(NAVY))
                self._add_tree_dir(item, full, depth + 1)
            else:
                size = os.path.getsize(full)
                item.setText(1, f"{size / 1024:.1f} KB" if size >= 1024 else f"{size} B")
                ext = os.path.splitext(entry)[1].lower()
                col = {".tcf": BLUE, ".tgc": TEAL, ".tbc": GREEN,
                       ".csv": AMBER, ".bat": "#8E44AD", ".qgz": "#C0392B"}.get(ext, DGREY)
                item.setForeground(0, QColor(col))

    def _open_tree_item(self, item, col):
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if path and os.path.isfile(path):
            _open_path(path)

    # ── Save project state ────────────────────────────────────────────────────

    def _save_project(self):
        if not self._project_root:
            return
        # Collect full config from wizard parent
        wiz = self._get_wizard()
        if wiz:
            cfg = wiz._collect()
        else:
            return
        name = cfg.get("project_name", "") or os.path.basename(self._project_root)
        fname = f"{name}.tpmaker" if name else PROJECT_FILE
        path = os.path.join(self._project_root, fname)
        try:
            os.makedirs(self._project_root, exist_ok=True)
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
            _MB.information(self, "Saved", f"Project saved:\n{path}")
            self._refresh_tree()
        except Exception as e:
            _MB.critical(self, "Save Failed", str(e))

    def _get_wizard(self):
        p = self.parent()
        while p:
            if isinstance(p, ModelBuilder):
                return p
            p = p.parent() if hasattr(p, "parent") else None
        return None

    def _open_qgz(self):
        root = self._project_root
        name = os.path.basename(root)
        qgz = os.path.join(root, "model", "gis", f"{name}.qgz")
        _open_qgis_project_file(qgz, self)

    def _change_crs(self):
        """Open CRS picker and update project CRS."""
        from qgis.core import QgsCoordinateReferenceSystem
        new_epsg = None
        # Try QGIS projection dialog
        try:
            if HAS_PROJ_WIDGET and QgsProjectionSelectionWidget:
                from qgis.gui import QgsProjectionSelectionDialog
                dlg = QgsProjectionSelectionDialog(self)
                cur = self._cfg_ref.get("crs_epsg")
                if cur:
                    dlg.setCrs(QgsCoordinateReferenceSystem(f"EPSG:{cur}"))
                if dlg.exec():
                    c = dlg.crs()
                    if c.isValid() and c.authid().startswith("EPSG:"):
                        new_epsg = int(c.authid().split(":")[1])
            else:
                raise Exception("no proj widget")
        except Exception:
            # Fallback: simple input dialog
            from qgis.PyQt.QtWidgets import QInputDialog
            cur = str(self._cfg_ref.get("crs_epsg", ""))
            text, ok = QInputDialog.getText(self, "Change CRS",
                                            "Enter EPSG code:", text=cur)
            if ok and text.strip():
                try:
                    new_epsg = int(text.strip().upper().replace("EPSG:", ""))
                except ValueError:
                    _MB.warning(self, "Invalid", "Enter a numeric EPSG code.")
                    return

        if not new_epsg:
            return

        crs = QgsCoordinateReferenceSystem(f"EPSG:{new_epsg}")
        if not crs.isValid():
            _MB.warning(self, "Invalid CRS", f"EPSG:{new_epsg} is not recognised.")
            return

        # Update config
        self._cfg_ref["crs_epsg"] = new_epsg
        wiz = self._get_wizard()
        if wiz:
            wiz._cfg["crs_epsg"] = new_epsg

        # Update display
        self._update_crs_display(new_epsg)

        # Apply to QGIS session
        _apply_crs_to_qgis(new_epsg)

        # Update project bar
        self.proj_bar.setText(
            f"📁  {self._project_root}\n"
            f"    Name: {self._project_name}   CRS: EPSG:{new_epsg}   "
            f"IWL: {self._cfg_ref.get('set_iwl', '—')} m RL"
        )

        # Auto-save the updated CRS to project file
        if self._project_root and self._project_name:
            try:
                pname = self._project_name
                path = os.path.join(self._project_root, f"{pname}.tpmaker")
                with open(path, "w", encoding="utf-8") as fh:
                    json.dump(self._cfg_ref, fh, indent=2)
            except Exception:
                _LOGGER.debug("Ignored error", exc_info=True)

        _MB.information(self, "CRS Updated",
                        f"Project CRS changed to:\nEPSG:{new_epsg}  —  {crs.description()}\n\n"
                        f"QGIS project CRS updated.")

    # ── EXE ──────────────────────────────────────────────────────────────────

    def _browse_exe_file(self):
        p, _ = QFileDialog.getOpenFileName(
            self, "Select TUFLOW Executable", "", "Executable (*.exe);;All Files (*)")
        if p:
            self.exe_edit.setText(p)

    def _browse_exe_folder(self):
        d = QFileDialog.getExistingDirectory(self, "Select TUFLOW Releases Folder")
        if not d:
            return
        found = []
        for root, dirs, files in os.walk(d):
            for fn in files:
                if fn.lower().startswith("tuflow") and fn.lower().endswith(".exe"):
                    found.append(os.path.join(root, fn))
            dirs[:] = [x for x in dirs if not x.startswith(".")]
        if found:
            isp = [f for f in found if "isp" in f.lower() or "hpc" in f.lower()]
            self.exe_edit.setText((isp or found)[-1])

    def _check_exe(self, path=""):
        p = self.exe_edit.text().strip()
        if os.path.isfile(p):
            self.exe_lbl.setText(f"✓  {os.path.basename(p)}")
            self.exe_lbl.setStyleSheet("")
        elif p:
            self.exe_lbl.setText("⚠  File not found")
            self.exe_lbl.setStyleSheet("")
        else:
            self.exe_lbl.setText("")

    def validate(self):
        if not self._project_root:
            return False, "Create or open a project first (use toolbar buttons above)."
        return True, ""

    def get_config(self):
        return {
            "project_root": self._project_root,
            "project_name": os.path.basename(self._project_root),
            "tuflow_exe": self.exe_edit.text().strip() or
            r"C:\TUFLOW\Releases\2025-0-AE\TUFLOW_iSP_w64.exe",
        }


# ══════════════════════════════════════════════════════════════════════════════
# PANEL 2 — DEM
# ══════════════════════════════════════════════════════════════════════════════
class PanelDEM(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._project_root = ""
        self._loaded_layer = None
        inner, lay = _make_panel()
        lay.addWidget(_section("Select DEM / Terrain Raster"))
        lay.addWidget(_hint(
            r"Choose a GeoTIFF (.tif), ASCII grid (.asc) or other raster "
            r"with ground elevation. It will be copied into model\grid\ in your project."))
        fr = QHBoxLayout()
        self.path_edit = QLineEdit()
        self.path_edit.setPlaceholderText("Path to DEM file…")
        self.path_edit.textChanged.connect(self._on_path_changed)
        bb = QPushButton("Browse…")
        bb.setObjectName("small")
        bb.setFixedWidth(80)
        bb.clicked.connect(self._browse)
        fr.addWidget(self.path_edit)
        fr.addWidget(bb)
        lay.addLayout(fr)
        self.info_lbl = _info_bar("No file selected.", "info")
        lay.addWidget(self.info_lbl)
        lay.addWidget(_divider())
        lay.addWidget(_section("Actions"))
        br = QHBoxLayout()
        self.load_btn = QPushButton("⬆  Load DEM into QGIS Canvas")
        self.load_btn.setObjectName("teal")
        self.load_btn.setEnabled(False)
        self.load_btn.clicked.connect(self._load_to_qgis)
        self.zoom_btn = QPushButton("🔍  Zoom to DEM")
        self.zoom_btn.setObjectName("secondary")
        self.zoom_btn.setEnabled(False)
        self.zoom_btn.clicked.connect(self._zoom_to)
        br.addWidget(self.load_btn)
        br.addWidget(self.zoom_btn)
        br.addStretch()
        lay.addLayout(br)
        lay.addWidget(_divider())
        self.cb_skip = QCheckBox("Skip DEM — I will add the raster manually later")
        self.cb_skip.stateChanged.connect(self._on_skip)
        lay.addWidget(self.cb_skip)
        lay.addStretch()
        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.addWidget(_scrollable(inner))

    def set_project_root(self, root): self._project_root = root

    def _browse(self):
        p, _ = QFileDialog.getOpenFileName(self, "Select DEM", "",
                                           "Raster (*.tif *.tiff *.asc *.img *.flt *.dem);;All (*)")
        if p:
            self.path_edit.setText(p)

    def _on_path_changed(self, path):
        path = path.strip()
        self.load_btn.setEnabled(False)
        self.zoom_btn.setEnabled(False)
        if not path or not os.path.isfile(path):
            self.info_lbl.setText("No valid file selected.")
            self.info_lbl.setStyleSheet("")
            return
        size_mb = os.path.getsize(path) / 1024 / 1024
        ext = os.path.splitext(path)[1].upper()
        info = f"✓  {os.path.basename(path)}   ({size_mb:.1f} MB  |  {ext})"
        try:
            from qgis.core import QgsRasterLayer
            lyr = QgsRasterLayer(path, "_preview", "gdal")
            if lyr.isValid():
                e = lyr.extent()
                info += (f"\n    Extent:  ({e.xMinimum():.1f}, {e.yMinimum():.1f}) → "
                         f"({e.xMaximum():.1f}, {e.yMaximum():.1f})"
                         f"\n    CRS:     {lyr.crs().authid()}"
                         f"\n    Pixel:   {lyr.rasterUnitsPerPixelX():.3f} m")
        except Exception:
            _LOGGER.debug("Ignored error", exc_info=True)
        self.info_lbl.setText(info)
        self.info_lbl.setStyleSheet("")
        self.load_btn.setEnabled(True)
        # Warn about tiled TIF (TUFLOW ERROR 0635)
        try:
            tile_warn = _check_dem_format(path)
            if tile_warn:
                self.info_lbl.setText(info + "\n\n    ⚠  " + tile_warn.replace("\n", "\n    "))
                self.info_lbl.setStyleSheet("")
        except Exception:
            _LOGGER.debug("Ignored error", exc_info=True)

    def _load_to_qgis(self):
        path = self.path_edit.text().strip()
        if not path or not os.path.isfile(path):
            return
        try:
            from qgis.core import QgsRasterLayer
            name = os.path.splitext(os.path.basename(path))[0]
            for lyr in QgsProject.instance().mapLayers().values():
                if lyr.name() == name:
                    QgsProject.instance().removeMapLayer(lyr.id())
                    break
            lyr = QgsRasterLayer(path, name, "gdal")
            if lyr.isValid():
                QgsProject.instance().addMapLayer(lyr)
                _track_layer(lyr)
                _log(f"DEM added to the map: {path}")
                self._loaded_layer = lyr
                self.zoom_btn.setEnabled(True)
                self.info_lbl.setText(self.info_lbl.text() + "\n    ✅  Loaded into QGIS canvas")
        except Exception as e:
            _MB.critical(self, "Error", str(e))

    def _zoom_to(self):
        if self._loaded_layer and self._loaded_layer.isValid():
            try:
                from qgis.utils import iface
                iface.mapCanvas().setExtent(self._loaded_layer.extent())
                iface.mapCanvas().refresh()
            except Exception:
                _LOGGER.debug("Ignored error", exc_info=True)

    def _on_skip(self, state):
        on = (state == Qt.CheckState.Unchecked)
        self.path_edit.setEnabled(on)
        self.load_btn.setEnabled(on and bool(self.path_edit.text().strip()))

    def get_config(self):
        path = "" if self.cb_skip.isChecked() else self.path_edit.text().strip()
        dem_name = os.path.basename(path) if path else "DEM.tif"
        return {
            "dem_source_path": path,
            "dem_name": dem_name,
        }

    def load_from_config(self, data):
        p = data.get("dem_source_path", "")
        if p:
            self.path_edit.setText(p)


# ══════════════════════════════════════════════════════════════════════════════
# PANEL 3 — GIS Layers
# ══════════════════════════════════════════════════════════════════════════════
class PanelGIS(QWidget):
    LAYER_DEFS = [
        {"key": "2d_loc_L", "icon": "📍", "colour": AMBER, "geom": "LineString", "fields": [],
         "req": True,
         "purpose": "Grid origin line. Point 1=grid origin (SW corner). Point 2=point east (X-axis)."},
        {"key": "2d_code_R", "icon": "🟦", "colour": BLUE, "geom": "Polygon", "fields": [("Code", "Integer")],
         "req": True,
         "purpose": "Active cell polygons. Code=1=active, Code=0=always dry. Draw around entire study area."},
        {"key": "2d_mat_R", "icon": "🌿", "colour": TEAL, "geom": "Polygon", "fields": [("Mat_ID", "Integer")],
         "req": True,
         "purpose": "Manning's n zones. Mat_ID links to materials.csv. Draw background (Mat_ID=1) then overlay zones."},
        {"key": "2d_bc_L", "icon": "💧", "colour": RED, "geom": "LineString",
         "fields": [("Type", "String"), ("Name", "String")],
         "req": True,
         "purpose": "Boundary lines. Type=Q inflow / Type=H outflow. Name MUST match bc_dbase.csv Name exactly."},
        {"key": "2d_rf_R", "icon": "🌧", "colour": "#3498DB", "geom": "Polygon", "fields": [("Name", "String")],
         "req": False,
         "purpose": "Rainfall zone polygons. Name must match a rainfall BC in bc_dbase.csv (used with Read GIS RF in "
                    "TBC)."},
        {"key": "2d_po_P", "icon": "📊", "colour": "#8E44AD", "geom": "Point",
         "fields": [("Name", "String"), ("Type", "String")],
         "req": False,
         "purpose": "Optional point outputs. Type=h (level) d (depth) V (velocity). Name becomes CSV header."},
    ]

    def __init__(self, parent=None):
        super().__init__(parent)
        self._gis_dir = ""
        self._crs = None
        self._layer_status = {}
        self._project_name = ""
        tabs = QTabWidget()
        for ldef in self.LAYER_DEFS:
            tabs.addTab(self._make_tab(ldef),
                        f"{ldef['icon']}  {ldef['key']}" + ("  ✱" if ldef["req"] else "  (opt)"))
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        top = _info_bar("✱ = required.   Create → digitise in QGIS map → Save to Disk", "info")
        top.setStyleSheet(top.styleSheet() + "border-radius:0;border-bottom:1px solid #C8D6DF;padding:10px 20px;")
        outer.addWidget(top)
        outer.addWidget(tabs, 1)
        self._footer = _info_bar("No layers created yet.", "warn")
        self._footer.setStyleSheet(self._footer.styleSheet() +
                                   "border-radius:0;border-top:1px solid #C8D6DF;padding:8px 20px;")
        outer.addWidget(self._footer)

    def _make_tab(self, ldef):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(14, 12, 14, 12)
        lay.setSpacing(8)
        hdr = QFrame()
        hdr.setFixedHeight(38)
        hdr.setStyleSheet("")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(12, 0, 12, 0)
        hl.addWidget(QLabel(ldef["icon"]))
        hl.addWidget(QLabel(f"  {ldef['key']}"), 1)
        hl.addWidget(QLabel("REQUIRED" if ldef["req"] else "optional"))
        lay.addWidget(hdr)
        body = QHBoxLayout()
        body.setSpacing(10)
        left = QFrame()
        left.setStyleSheet("")
        ll = QVBoxLayout(left)
        ll.setContentsMargins(12, 10, 12, 10)
        ll.setSpacing(6)
        pl = QLabel("PURPOSE")
        pl.setStyleSheet(f"font-size:10px;font-weight:bold;color:{ldef['colour']};letter-spacing:1px;")
        ll.addWidget(pl)
        pt = QLabel(ldef["purpose"])
        pt.setWordWrap(True)
        pt.setStyleSheet("")
        ll.addWidget(pt)
        if ldef["fields"]:
            ll.addWidget(_divider())
            ll.addWidget(QLabel("FIELDS"))
            for fn, ft in ldef["fields"]:
                ll.addWidget(QLabel(f"  {fn}  ({ft})", styleSheet="font-size:12px;"))
        ll.addStretch()
        body.addWidget(left, 1)
        right = QFrame()
        right.setStyleSheet("")
        rl = QVBoxLayout(right)
        rl.setContentsMargins(14, 12, 14, 12)
        rl.setSpacing(8)
        status = QLabel("⬜  Not created yet")
        status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        status.setStyleSheet("")
        rl.addWidget(status)
        ldef["_status"] = status
        rl.addWidget(_divider())
        cb = QPushButton("＋  Create Layer in QGIS")
        cb
        cb.setStyleSheet("")
        cb.clicked.connect(lambda _, d=ldef: self._create(d))
        rl.addWidget(cb)
        eb = QPushButton("✏  Toggle Editing")
        eb
        eb.clicked.connect(lambda _, d=ldef: self._toggle_edit(d))
        rl.addWidget(eb)
        ldef["_edit_btn"] = eb
        zb = QPushButton("🔍  Zoom to Layer")
        zb
        zb.clicked.connect(lambda _, d=ldef: self._zoom(d))
        rl.addWidget(zb)
        rl.addWidget(_divider())
        sb = QPushButton("💾  Save Shapefile to Disk")
        sb
        sb.clicked.connect(lambda _, d=ldef: self._save(d))
        rl.addWidget(sb)
        rl.addStretch()
        body.addWidget(right, 1)
        lay.addLayout(body, 1)
        return w

    def set_context(self, gis_dir, crs, project_name=""):
        self._gis_dir = gis_dir
        self._crs = crs
        self._project_name = project_name
        self._proj_name = project_name   # used as prefix: <proj>_2d_loc_L.shp

    def _iface(self):
        try:
            from qgis.utils import iface
            return iface
        except Exception:
            return None

    def _layer_name(self, key):
        """Full layer name with project prefix."""
        return f"{self._project_name}_{key}" if self._project_name else key

    def _find(self, key):
        """Find layer by prefixed name, then bare name."""
        full = self._layer_name(key)
        for lyr in QgsProject.instance().mapLayers().values():
            if lyr.name() in (full, key):
                return lyr
        return None

    def _create(self, ldef):
        from qgis.core import QgsVectorLayer
        if not self._gis_dir:
            _MB.warning(self, "No Project", "Complete Step 1 first.")
            return
        os.makedirs(self._gis_dir, exist_ok=True)
        crs = self._crs or QgsProject.instance().crs()
        if not crs or not crs.isValid():
            crs = QgsCoordinateReferenceSystem("EPSG:4326")
        key = ldef["key"]
        lyr_name = self._layer_name(key)
        lyr_name = f"{self._proj_name}_{key}" if self._proj_name else key
        existing = self._find(lyr_name)
        if existing:
            if QMessageBox.question(self, "Replace?", f"Layer '{lyr_name}' exists. Replace?",
               QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No) != QMessageBox.StandardButton.Yes:
                return
            QgsProject.instance().removeMapLayer(existing.id())
        lyr = QgsVectorLayer(f"{ldef['geom']}?crs={crs.authid()}", lyr_name, "memory")
        if not lyr.isValid():
            _MB.critical(self, "Error", f"Could not create: {lyr_name}")
            return
        if ldef["fields"]:
            pr = lyr.dataProvider()
            pr.addAttributes([QgsField(fn, _field_type(ft)) for fn, ft in ldef["fields"]])
            lyr.updateFields()
        try:
            lyr.renderer().symbol().setColor(QColor(ldef["colour"]))
            lyr.renderer().symbol().setOpacity(0.65)
        except Exception:
            _LOGGER.debug("Ignored error", exc_info=True)
        QgsProject.instance().addMapLayer(lyr)
        _track_layer(lyr)
        _log(f"Layer created for digitising: {lyr_name}")
        iface = self._iface()
        if iface:
            iface.setActiveLayer(lyr)
            if not lyr.isEditable():
                lyr.startEditing()
        self._layer_status[key] = "created"
        ldef["_status"].setText(f"🟡  '{lyr_name}' created — digitise, then Save")
        ldef["_status"].setStyleSheet("")
        self._refresh_footer()

    def _toggle_edit(self, ldef):
        lyr = self._find(ldef["key"])
        if not lyr:
            _MB.information(self, "Not Found", f"Create '{ldef['key']}' first.")
            return
        iface = self._iface()
        if iface:
            iface.setActiveLayer(lyr)
        if lyr.isEditable():
            lyr.commitChanges()
            ldef["_edit_btn"].setText("✏  Toggle Editing")
        else:
            lyr.startEditing()
            ldef["_edit_btn"].setText("💾  Stop Editing")

    def _zoom(self, ldef):
        lyr = self._find(ldef["key"])
        if lyr:
            try:
                from qgis.utils import iface
                iface.mapCanvas().setExtent(lyr.extent())
                iface.mapCanvas().refresh()
            except Exception:
                _LOGGER.debug("Ignored error", exc_info=True)

    def _save(self, ldef):
        from qgis.core import QgsVectorFileWriter
        if not self._gis_dir:
            _MB.warning(self, "No Project", "Complete Step 1 first.")
            return
        os.makedirs(self._gis_dir, exist_ok=True)
        lyr = self._find(ldef["key"])
        if not lyr:
            _MB.warning(self, "Not Found", f"Create '{ldef['key']}' first.")
            return
        if lyr.isEditable():
            lyr.commitChanges()
        key = ldef["key"]
        shp_name = f"{self._proj_name}_{key}" if self._proj_name else key
        dest = os.path.join(self._gis_dir, f"{shp_name}.shp")

        # Build a clean subset with ONLY the required TUFLOW fields (no extra QGIS fields)
        # This prevents QGIS geometry measurement fields (f, d, td, a, b, Flags) from
        # appearing in the DBF, which clutter the TUFLOW log.
        required_fields = [fn for fn, ft in ldef.get("fields", [])]
        try:
            opts = QgsVectorFileWriter.SaveVectorOptions()
            opts.driverName = "ESRI Shapefile"
            opts.fileEncoding = "UTF-8"
            # Only include the fields we defined — skip any QGIS auto-added fields
            if required_fields:
                all_field_names = [f.name() for f in lyr.fields()]
                keep_indices = [i for i, n in enumerate(all_field_names)
                                if n.lower() in [r.lower() for r in required_fields]]
                if keep_indices:
                    opts.attributes = keep_indices
            # V3 from QGIS 3.20; V2 on 3.16 / 3.18.
            writer = (getattr(QgsVectorFileWriter, "writeAsVectorFormatV3", None)
                      or QgsVectorFileWriter.writeAsVectorFormatV2)
            result = writer(lyr, dest, QgsProject.instance().transformContext(), opts)
            err, msg = result[0], (result[1] if len(result) > 1 else "")
        except (RuntimeError, TypeError) as ex:
            err, msg = 1, str(ex)

        if err == QgsVectorFileWriter.WriterError.NoError:
            _log(f"Layer saved: {dest}")
            self._layer_status[ldef["key"]] = "saved"
            ldef["_status"].setText(f"✅  Saved → gis\\{shp_name}.shp")
            ldef["_status"].setStyleSheet("")
            self._refresh_footer()
        else:
            _MB.critical(self, "Save Error", f"Error {err}: {msg}")

    def _refresh_footer(self):
        req = [d["key"] for d in self.LAYER_DEFS if d["req"]]
        done = [k for k in req if self._layer_status.get(k) == "saved"]
        miss = [k for k in req if k not in done]
        if not miss:
            self._footer.setText("✅  All required layers saved.")
            self._footer.setStyleSheet("")
        else:
            self._footer.setText(f"⚠  Still needed: {', '.join(miss)}")
            self._footer.setStyleSheet("")

    def get_config(self): return {}


# ══════════════════════════════════════════════════════════════════════════════
# PANEL 4 — CSV Files
# ══════════════════════════════════════════════════════════════════════════════
class PanelCSV(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._project_root = ""
        tabs = QTabWidget()
        tabs.addTab(self._make_mat_tab(), "📋  Materials (Manning's n)")
        tabs.addTab(self._make_bc_tab(), "💧  Boundary Conditions")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.addWidget(tabs)

    def _make_mat_tab(self):
        w, lay = _make_panel()
        lay.addWidget(_section("Select Land-Use Types"))
        lay.addWidget(_hint("Tick every land-use type in your model area. Edit the n value in each row."))
        br = QHBoxLayout()
        sa = QPushButton("Select All")
        sa.setObjectName("small")
        sa.clicked.connect(self._mat_all)
        sc = QPushButton("Clear All")
        sc.setObjectName("small")
        sc.clicked.connect(self._mat_none)
        self._mat_count = QLabel()
        self._mat_count.setStyleSheet("")
        br.addWidget(sa)
        br.addWidget(sc)
        br.addStretch()
        br.addWidget(self._mat_count)
        lay.addLayout(br)
        sw = QWidget()
        sw.setStyleSheet("")
        from qgis.PyQt.QtWidgets import QGridLayout
        grid = QGridLayout(sw)
        grid.setContentsMargins(4, 4, 4, 4)
        grid.setSpacing(4)
        self._mat_cbs = {}
        self._mat_ns = {}
        for i, (mid, (name, n, desc)) in enumerate(sorted(MATERIAL_CATALOGUE.items())):
            row, col = divmod(i, 2)
            card = QFrame()
            card.setStyleSheet("")
            cl = QHBoxLayout(card)
            cl.setContentsMargins(8, 5, 8, 5)
            cl.setSpacing(6)
            cb = QCheckBox()
            cb.setChecked(mid in [1, 3, 4, 5])
            cb.stateChanged.connect(self._update_mat_count)
            self._mat_cbs[mid] = cb
            id_l = QLabel(str(mid))
            id_l.setFixedWidth(20)
            id_l.setAlignment(Qt.AlignmentFlag.AlignCenter)
            id_l.setStyleSheet("")
            n_e = QLineEdit(f"{n:.3f}")
            n_e.setFixedWidth(55)
            n_e.setAlignment(Qt.AlignmentFlag.AlignRight)
            n_e.setStyleSheet("font-family:Consolas,monospace;font-size:12px;")
            self._mat_ns[mid] = n_e
            nl = QLabel(name)
            nl.setStyleSheet("font-size:12px;")
            nl.setWordWrap(True)
            cl.addWidget(cb)
            cl.addWidget(id_l)
            cl.addWidget(n_e)
            cl.addWidget(nl, 1)
            grid.addWidget(card, row, col)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        lay.addWidget(_scrollable(sw), 1)
        self._update_mat_count()
        lay.addWidget(_divider())
        pr = QHBoxLayout()
        pb = QPushButton("👁  Preview materials.csv")
        pb.setObjectName("secondary")
        pb.clicked.connect(self._preview_mat)
        sb = QPushButton("💾  Save materials.csv")
        sb.setObjectName("teal")
        sb.clicked.connect(self._save_mat)
        pr.addWidget(pb)
        pr.addWidget(sb)
        pr.addStretch()
        lay.addLayout(pr)
        return w

    def _mat_all(self):
        for cb in self._mat_cbs.values():
            cb.setChecked(True)

    def _mat_none(self):
        for cb in self._mat_cbs.values():
            cb.setChecked(False)

    def _update_mat_count(self):
        n = sum(1 for cb in self._mat_cbs.values() if cb.isChecked())
        self._mat_count.setText(f"{n} selected")

    def _mat_text(self):
        lines = ["Material ID,Manning's n,Rainfall Losses,Land Use Hazard ID,! Description"]
        for mid, cb in sorted(self._mat_cbs.items()):
            if cb.isChecked():
                name, _, _ = MATERIAL_CATALOGUE[mid]
                try:
                    n_val = float(self._mat_ns[mid].text())
                except BaseException:
                    n_val = MATERIAL_CATALOGUE[mid][1]
                lines.append(f"{mid},{n_val:.3f},,,!{name}")
        return "\n".join(lines)

    def _preview_mat(self): _PreviewDialog("materials.csv", self._mat_text(), self).exec()

    def _save_mat(self):
        if not self._project_root:
            _MB.warning(self, "No Project", "Complete Step 1 first.")
            return
        dest = os.path.join(self._project_root, "model", "materials.csv")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            f.write(self._mat_text())
        _MB.information(self, "Saved", f"Saved:\n{dest}")

    def _make_bc_tab(self):
        w, lay = _make_panel()
        lay.addWidget(_section("Boundary Conditions"))
        lay.addWidget(_hint("Name must match exactly the Name attribute in your 2d_bc_L.shp layer (saved in Step 3)."))
        lay.addWidget(
            _info_bar(
                "flow (Q) = discharge inflow  |  wl (H) = water level outflow  |  rainfall = spatially uniform "
                "rainfall",
                "info"))
        self.bc_tbl = QTableWidget(0, 5)
        self.bc_tbl.setHorizontalHeaderLabels(["Name", "Type", "Peak Value", "Unit", "Duration (hr)"])
        hh = self.bc_tbl.horizontalHeader()
        hh.setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        for i in range(1, 5):
            hh.setSectionResizeMode(i, QHeaderView.ResizeMode.ResizeToContents)
        self.bc_tbl.setAlternatingRowColors(True)
        self.bc_tbl.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.bc_tbl.verticalHeader().setVisible(False)
        lay.addWidget(self.bc_tbl, 1)
        tr = QHBoxLayout()
        ab = QPushButton("＋  Add Row")
        ab.setObjectName("small")
        ab.clicked.connect(self._bc_add)
        db = QPushButton("✕  Delete Selected")
        db.setObjectName("small")
        db.clicked.connect(self._bc_del)
        tr.addWidget(ab)
        tr.addWidget(db)
        tr.addStretch()
        lay.addLayout(tr)
        self._bc_add("Inflow_01", "flow (Q inflow)", "10.0", "m³/s", "3")
        self._bc_add("Outlet_01", "wl (H water level)", "2.500", "m RL", "3")

        # Rainfall losses
        lay.addWidget(_divider())
        lay.addWidget(_section("Rainfall Losses (applied to all rainfall BCs)"))
        rf_row = QHBoxLayout()
        rf_row.setSpacing(12)
        rf_row.addWidget(QLabel("Initial Loss (mm):"))
        self.rf_il = QDoubleSpinBox()
        self.rf_il.setRange(0, 500)
        self.rf_il.setValue(0)
        self.rf_il.setSuffix(" mm")
        self.rf_il.setFixedWidth(100)
        rf_row.addWidget(self.rf_il)
        rf_row.addWidget(QLabel("Continuing Loss (mm/hr):"))
        self.rf_cl = QDoubleSpinBox()
        self.rf_cl.setRange(0, 100)
        self.rf_cl.setValue(0)
        self.rf_cl.setSuffix(" mm/hr")
        self.rf_cl.setFixedWidth(120)
        rf_row.addWidget(self.rf_cl)
        rf_row.addStretch()
        lay.addLayout(rf_row)
        lay.addWidget(
            _hint(
                "Initial loss = depth absorbed before runoff begins. Continuing loss = ongoing losses during event. "
                "Set to 0 if not used. These are written to the TBC as 'Global Rainfall Initial Loss' and 'Global "
                "Rainfall Continuing Loss'."))

        lay.addWidget(_divider())
        br = QHBoxLayout()
        pb = QPushButton("👁  Preview bc_dbase.csv")
        pb.setObjectName("secondary")
        pb.clicked.connect(self._bc_preview)
        sb = QPushButton("💾  Save All BC Files")
        sb.setObjectName("teal")
        sb.clicked.connect(self._bc_save)
        br.addWidget(pb)
        br.addWidget(sb)
        br.addStretch()
        lay.addLayout(br)
        return w

    def _bc_add(self, name="BC_01", bc_type="flow (Q inflow)", peak="10.0", unit="m³/s", duration="3"):
        r = self.bc_tbl.rowCount()
        self.bc_tbl.insertRow(r)
        self.bc_tbl.setRowHeight(r, 32)
        self.bc_tbl.setItem(r, 0, QTableWidgetItem(name))
        cb = QComboBox()
        cb.addItems(["flow (Q inflow)", "wl (H water level)", "rainfall (mm/hr)"])
        cb.setCurrentIndex({"flow (Q inflow)": 0, "wl (H water level)": 1, "rainfall (mm/hr)": 2}.get(bc_type, 0))
        cb.currentIndexChanged.connect(lambda i, row=r: self._bc_unit(row, i))
        self.bc_tbl.setCellWidget(r, 1, cb)
        self.bc_tbl.setItem(r, 2, QTableWidgetItem(str(peak)))
        self.bc_tbl.setItem(r, 3, QTableWidgetItem(unit))
        self.bc_tbl.setItem(r, 4, QTableWidgetItem(str(duration)))

    def _bc_unit(self, row, idx):
        item = self.bc_tbl.item(row, 3)
        if item:
            item.setText(["m³/s", "m RL", "mm/hr"][idx])

    def _bc_del(self):
        for r in sorted({i.row() for i in self.bc_tbl.selectedItems()}, reverse=True):
            self.bc_tbl.removeRow(r)

    def _bc_entries(self):
        tmap = {0: "flow", 1: "wl", 2: "rainfall"}
        out = []
        for r in range(self.bc_tbl.rowCount()):
            ni = self.bc_tbl.item(r, 0)
            cb = self.bc_tbl.cellWidget(r, 1)
            pi = self.bc_tbl.item(r, 2)
            di = self.bc_tbl.item(r, 4)
            if not ni:
                continue
            t = tmap.get(cb.currentIndex() if cb else 0, "flow")
            try:
                pk = float(pi.text()) if pi else 10.0
            except BaseException:
                pk = 10.0
            try:
                dur = float(di.text()) if di else 3.0
            except BaseException:
                dur = 3.0
            out.append({"name": ni.text().strip(), "bc_type": t,
                        "peak_flow": pk if t == "flow" else 10.0,
                        "wl_value": pk if t == "wl" else 0.5,
                        "peak_intensity": pk if t == "rainfall" else 20.0,
                        "duration_hr": dur})
        return out

    def _bc_text(self, entries):
        lines = ["Name,Source,Column 1,Column 2,Add Col 1,Mult Col 2,Add Col 2,Column 3,Column 4"]
        c2 = {"wl": "Water Level (m RL)"}
        for e in entries:
            col2 = c2.get(e["bc_type"], e["name"])
            lines.append(f"{e['name']},{e['name']}.csv,inflow_time_hr,{col2},,,,,")
        return "\n".join(lines)

    def _bc_preview(self): _PreviewDialog("bc_dbase.csv", self._bc_text(self._bc_entries()), self).exec()

    def _bc_save(self):
        if not self._project_root:
            _MB.warning(self, "No Project", "Complete Step 1 first.")
            return
        entries = self._bc_entries()
        saved = []
        for e in entries:
            dur_s = int(e.get("duration_hr", 3) * 3600)
            if e["bc_type"] == "flow":
                p = write_flow_csv(self._project_root, e["name"], dur_s, e["peak_flow"])
            elif e["bc_type"] == "wl":
                p = write_wl_csv(self._project_root, e["name"], e["wl_value"])
            else:
                p = write_rainfall_csv(self._project_root, e["name"], dur_s, e["peak_intensity"])
            saved.append(os.path.basename(p))
        c2 = {"wl": "Water Level (m RL)"}
        rows = [{"name": e["name"], "source": f"{e['name']}.csv", "col1": "inflow_time_hr",
                 "col2": c2.get(e["bc_type"], e["name"])} for e in entries]
        write_bc_dbase(self._project_root, rows)
        saved.append("bc_dbase.csv")
        _MB.information(self, "Saved", f"Saved {len(saved)} files\n\n" + "\n".join(saved))

    def set_project_root(self, root): self._project_root = root

    def get_config(self):
        sel = [mid for mid, cb in self._mat_cbs.items() if cb.isChecked()] or [1]
        n_ov = {}
        for mid, edit in self._mat_ns.items():
            try:
                n_ov[mid] = float(edit.text())
            except BaseException:
                _LOGGER.debug("Ignored error", exc_info=True)
        il = getattr(self, 'rf_il', None)
        cl = getattr(self, 'rf_cl', None)
        return {
            "material_ids": sel,
            "n_overrides": n_ov,
            "bc_entries": self._bc_entries(),
            "rf_initial_loss": float(il.value()) if il else 0.0,
            "rf_continuing_loss": float(cl.value()) if cl else 0.0,
        }

    def load_from_config(self, data):
        mat_ids = data.get("material_ids", [])
        if mat_ids:
            for mid, cb in self._mat_cbs.items():
                cb.setChecked(mid in mat_ids)
        for mid, n in data.get("n_overrides", {}).items():
            if mid in self._mat_ns:
                self._mat_ns[mid].setText(f"{n:.3f}")
        bc = data.get("bc_entries", [])
        if bc:
            while self.bc_tbl.rowCount():
                self.bc_tbl.removeRow(0)
            tmap = {"flow": "flow (Q inflow)", "wl": "wl (H water level)", "rainfall": "rainfall (mm/hr)"}
            for e in bc:
                self._bc_add(
                    e.get(
                        "name", "BC"), tmap.get(
                        e.get(
                            "bc_type", "flow"), "flow (Q inflow)"), str(
                        e.get(
                            "peak_flow", e.get(
                                "wl_value", e.get(
                                    "peak_intensity", 10.0)))), "", str(
                        e.get(
                            "duration_hr", 3.0)))
        if hasattr(self, "rf_il") and "rf_initial_loss" in data:
            self.rf_il.setValue(float(data["rf_initial_loss"]))
        if hasattr(self, "rf_cl") and "rf_continuing_loss" in data:
            self.rf_cl.setValue(float(data["rf_continuing_loss"]))


# ══════════════════════════════════════════════════════════════════════════════
# PANEL 5 — Grid & Simulation
# ══════════════════════════════════════════════════════════════════════════════
class PanelGrid(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        inner, lay = _make_panel()
        g1 = QGroupBox("Simulation")
        f1 = QFormLayout(g1)
        f1.setSpacing(10)
        f1.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.cb_demo = QCheckBox("Tutorial Model == ON  (free, no licence needed)")
        self.cb_demo.setChecked(True)
        self.cb_demo.setStyleSheet("")
        f1.addRow("", self.cb_demo)
        self.end_s = QDoubleSpinBox()
        self.end_s.setRange(0.1, 9999)
        self.end_s.setValue(3.0)
        self.end_s.setDecimals(1)
        self.end_s.setSuffix("  hr")
        self.dur_l = QLabel("= 3 h 0 m")
        self.dur_l.setStyleSheet("")
        self.end_s.valueChanged.connect(self._dur)
        dw = QWidget()
        dl = QHBoxLayout(dw)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.addWidget(self.end_s)
        dl.addWidget(self.dur_l)
        dl.addStretch()
        f1.addRow("End Time", dw)
        self.scheme = QComboBox()
        self.scheme.addItems(["HPC  (recommended)", "Classic 2D"])
        sw = QWidget()
        sl = QHBoxLayout(sw)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.addWidget(self.scheme)
        sl.addStretch()
        f1.addRow("Solution Scheme", sw)
        self.dt = QDoubleSpinBox()
        self.dt.setRange(0.1, 300)
        self.dt.setValue(1.0)
        self.dt.setSuffix("  s")
        self.dt.setFixedWidth(100)
        f1.addRow("Timestep", self.dt)
        self.dt_max = QDoubleSpinBox()
        self.dt_max.setRange(0.1, 300)
        self.dt_max.setValue(2.5)
        self.dt_max.setSuffix("  s")
        self.dt_max.setFixedWidth(100)
        f1.addRow("Timestep Maximum", self.dt_max)
        self.hw = QComboBox()
        self.hw.addItems(["CPU", "GPU  (if available)"])
        hw_w = QWidget()
        hl = QHBoxLayout(hw_w)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.addWidget(self.hw)
        hl.addStretch()
        f1.addRow("Hardware", hw_w)
        lay.addWidget(g1)
        g2 = QGroupBox("Grid Configuration")
        f2 = QFormLayout(g2)
        f2.setSpacing(10)
        f2.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.cs = QDoubleSpinBox()
        self.cs.setRange(0.25, 1000)
        self.cs.setValue(5.0)
        self.cs.setSuffix("  m")
        self.cs.setFixedWidth(110)
        f2.addRow("Cell Size", self.cs)
        self.gx = QSpinBox()
        self.gx.setRange(10, 999999)
        self.gx.setValue(1000)
        self.gx.setSuffix("  m")
        self.gy = QSpinBox()
        self.gy.setRange(10, 999999)
        self.gy.setValue(1000)
        self.gy.setSuffix("  m")
        ex_w = QWidget()
        el = QHBoxLayout(ex_w)
        el.setContentsMargins(0, 0, 0, 0)
        el.addWidget(QLabel("X:"))
        el.addWidget(self.gx)
        el.addSpacing(12)
        el.addWidget(QLabel("Y:"))
        el.addWidget(self.gy)
        el.addStretch()
        f2.addRow("Grid Extent", ex_w)
        self.cell_l = QLabel()
        self._cells()
        for w in [self.cs, self.gx, self.gy]:
            w.valueChanged.connect(self._cells)
        f2.addRow("Est. Cells", self.cell_l)
        lay.addWidget(g2)
        g3 = QGroupBox("Outputs")
        f3 = QFormLayout(g3)
        f3.setSpacing(8)
        f3.setLabelAlignment(Qt.AlignmentFlag.AlignRight)
        self.cb_h = QCheckBox("h (Water Level)")
        self.cb_h.setChecked(True)
        self.cb_V = QCheckBox("V (Velocity)")
        self.cb_V.setChecked(True)
        self.cb_d = QCheckBox("d (Depth)")
        self.cb_d.setChecked(True)
        self.cb_z = QCheckBox("z0 (Bed elev)")
        self.cb_z.setChecked(True)
        self.cb_t = QCheckBox("TIF max grids")
        self.cb_t.setChecked(True)
        self.cb_p = QCheckBox("Point outputs (2d_po_P)")
        tw = QWidget()
        tl2 = QHBoxLayout(tw)
        tl2.setContentsMargins(0, 0, 0, 0)
        for w in [self.cb_h, self.cb_V, self.cb_d, self.cb_z, self.cb_t, self.cb_p]:
            tl2.addWidget(w)
        tl2.addStretch()
        f3.addRow("Types", tw)
        self.interval = QSpinBox()
        self.interval.setRange(1, 99999)
        self.interval.setValue(300)
        self.interval.setSuffix("  s")
        self.interval.setFixedWidth(110)
        f3.addRow("Map Interval", self.interval)
        lay.addWidget(g3)
        lay.addStretch()
        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.addWidget(_scrollable(inner))

    def _dur(self, v):
        h = int(v)
        m = int((v - h) * 60)
        self.dur_l.setText(f"= {h} h {m} m")

    def _cells(self):
        try:
            n = int(self.gx.value() / self.cs.value()) * int(self.gy.value() / self.cs.value())
            c = GREEN if n <= 30000 else (AMBER if n <= 100000 else RED)
            note = ("  ✓ OK" if n <= 30000 else "  ⚠ may exceed limit" if n <= 100000 else "  ✗ over demo limit")
            self.cell_l.setText(f"≈ {n:,}{note}")
            self.cell_l.setStyleSheet(f"color:{c};font-size:12px;font-weight:bold;")
        except ZeroDivisionError:
            _LOGGER.debug("Ignored error", exc_info=True)

    def get_config(self):
        types = [k for k, cb in [("h", self.cb_h), ("V", self.cb_V), ("d", self.cb_d),
                                 ("z0", self.cb_z)] if cb.isChecked()]
        map_types = " ".join(types) if types else "h V d z0"
        return {
            "demo_mode": self.cb_demo.isChecked(), "start_time": 0, "end_time": self.end_s.value(),
            "solution_scheme": "HPC" if self.scheme.currentIndex() == 0 else "Classic 2D",
            "hardware": "CPU" if self.hw.currentIndex() == 0 else "GPU",
            "sgs": True, "sgs_sample_target_distance": 0.5,
            "timestep": self.dt.value(), "timestep_maximum": self.dt_max.value(),
            "cell_size": self.cs.value(), "grid_x": self.gx.value(), "grid_y": self.gy.value(),
            "map_output_types": map_types, "map_output_interval": self.interval.value(),
            "tif_output_types": "h", "write_check_files": True, "point_output": self.cb_p.isChecked(),
        }

    def load_from_config(self, data):
        self.cb_demo.setChecked(data.get("demo_mode", True))
        self.end_s.setValue(float(data.get("end_time", 3.0)))
        self.dt.setValue(float(data.get("timestep", 1.0)))
        self.dt_max.setValue(float(data.get("timestep_maximum", 2.5)))
        self.cs.setValue(float(data.get("cell_size", 5.0)))
        self.gx.setValue(int(data.get("grid_x", 1000)))
        self.gy.setValue(int(data.get("grid_y", 1000)))
        self.interval.setValue(int(data.get("map_output_interval", 300)))
        self.hw.setCurrentIndex(1 if "GPU" in data.get("hardware", "CPU") else 0)


# ══════════════════════════════════════════════════════════════════════════════
# PANEL 6 — Control Files  (preview + quick-save TCF/TGC/TBC)
# ══════════════════════════════════════════════════════════════════════════════
class PanelControlFiles(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._root = ""
        self._name = ""
        self._cfg = {}
        tabs = QTabWidget()
        self._tcf = _code_editor()
        self._tgc = _code_editor()
        self._tbc = _code_editor()
        tabs.addTab(self._tab(self._tcf, "TCF"), "📄  .tcf")
        tabs.addTab(self._tab(self._tgc, "TGC"), "📐  .tgc")
        tabs.addTab(self._tab(self._tbc, "TBC"), "💧  .tbc")
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        top = _info_bar(
            "Preview control files. Click Refresh to regenerate from settings, Save to write to disk.",
            "info")
        top.setStyleSheet(top.styleSheet() + "border-radius:0;border-bottom:1px solid #C8D6DF;padding:10px 20px;")
        lay.addWidget(top)
        lay.addWidget(tabs, 1)

    def _tab(self, editor, label):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        bar = QWidget()
        bar.setStyleSheet("")
        bl = QHBoxLayout(bar)
        bl.setContentsMargins(10, 6, 10, 6)
        bl.setSpacing(8)
        rb = QPushButton("🔄  Refresh")
        rb.setObjectName("small")
        rb.clicked.connect(self._refresh)
        sb = QPushButton(f"💾  Save {label}")
        sb
        sb.clicked.connect(lambda _, e=editor, lb=label: self._save(e, lb))
        ob = QPushButton("📂  Open in Editor")
        ob
        ob.clicked.connect(lambda _, lb=label: self._open(lb))
        bl.addWidget(rb)
        bl.addWidget(sb)
        bl.addWidget(ob)
        bl.addStretch()
        lay.addWidget(bar)
        lay.addWidget(editor, 1)
        return w

    def set_context(self, root, name, cfg):
        self._root = root
        self._name = name
        self._cfg = cfg
        self._refresh()

    def _refresh(self):
        if not self._root or not self._cfg:
            return
        import tempfile
        try:
            with tempfile.TemporaryDirectory() as tmp:
                for d in ["runs", "model", "bc_dbase"]:
                    os.makedirs(os.path.join(tmp, d))
                self._tcf.setPlainText(_read_text(write_tcf(tmp, self._name, self._cfg)))
                self._tgc.setPlainText(_read_text(write_tgc(tmp, self._name, self._cfg)))
                self._tbc.setPlainText(_read_text(write_tbc(tmp, self._name, self._cfg.get("bc_entries", []))))
        except Exception as e:
            self._tcf.setPlainText(f"! Preview error:\n! {e}")

    def _save(self, editor, label):
        if not self._root:
            _MB.warning(self, "No Project", "Complete Step 1 first.")
            return
        fm = {"TCF": ("runs", ".tcf"), "TGC": ("model", ".tgc"), "TBC": ("model", ".tbc")}
        sub, ext = fm.get(label, ("runs", ".tcf"))
        dest = os.path.join(self._root, sub, f"{self._name}{ext}")
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        with open(dest, "w", encoding="utf-8") as f:
            f.write(editor.toPlainText())
        _MB.information(self, "Saved", f"Saved:\n{dest}")

    def _open(self, label):
        fm = {"TCF": ("runs", ".tcf"), "TGC": ("model", ".tgc"), "TBC": ("model", ".tbc")}
        sub, ext = fm.get(label, ("runs", ".tcf"))
        p = os.path.join(self._root, sub, f"{self._name}{ext}")
        if os.path.isfile(p):
            _open_path(p)
        else:
            _MB.information(self, "Not Found", f"Save the file first:\n{p}")


# ══════════════════════════════════════════════════════════════════════════════
# PANEL 7 — File Editor  (edit & save all project files)
# ══════════════════════════════════════════════════════════════════════════════
class PanelFileEditor(QWidget):
    """
    Full file editor for all project files:
    TCF, TGC, TBC, BAT, materials.csv, bc_dbase.csv, time-series CSVs.
    Left: file tree. Right: editor with save/open-external buttons.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._root = ""
        self._name = ""
        self._current_path = ""

        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        # Top bar
        top = QWidget()
        top.setStyleSheet("")
        tl = QHBoxLayout(top)
        tl.setContentsMargins(12, 8, 12, 8)
        tl.setSpacing(8)
        self.file_lbl = QLabel("Select a file on the left to edit it.")
        self.file_lbl.setStyleSheet("")
        tl.addWidget(self.file_lbl, 1)
        self.save_btn = QPushButton("💾  Save File")
        self.save_btn
        self.save_btn.setEnabled(False)
        self.save_btn.clicked.connect(self._save_current)
        self.open_ext_btn = QPushButton("📂  Open in Editor")
        self.open_ext_btn
        self.open_ext_btn.setEnabled(False)
        self.open_ext_btn.clicked.connect(self._open_external)
        self.reload_btn = QPushButton("🔄  Reload")
        self.reload_btn
        self.reload_btn.setEnabled(False)
        self.reload_btn.clicked.connect(self._reload_current)
        tl.addWidget(self.reload_btn)
        tl.addWidget(self.open_ext_btn)
        tl.addWidget(self.save_btn)
        lay.addWidget(top)

        # Splitter: tree | editor
        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setStyleSheet("")

        # Left: file tree
        left = QWidget()
        left.setStyleSheet("")
        left.setFixedWidth(240)
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        ll.setSpacing(0)
        lt_bar = QWidget()
        lt_bar.setStyleSheet("")
        lb = QHBoxLayout(lt_bar)
        lb.setContentsMargins(10, 6, 10, 6)
        lb.addWidget(QLabel("Project Files"))
        refresh_btn = QPushButton("🔄")
        refresh_btn
        refresh_btn.setFixedWidth(28)
        refresh_btn.setFixedHeight(24)
        refresh_btn.setStyleSheet("")
        refresh_btn.clicked.connect(self._refresh_tree)
        lb.addWidget(refresh_btn)
        ll.addWidget(lt_bar)
        self.file_tree = QTreeWidget()
        self.file_tree.setHeaderHidden(True)
        self.file_tree.setStyleSheet("")
        self.file_tree.itemClicked.connect(self._on_tree_click)
        ll.addWidget(self.file_tree, 1)
        splitter.addWidget(left)

        # Right: editor
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)

        # Validation bar (shown for tcf/tgc/tbc)
        self.val_bar = QLabel()
        self.val_bar.setWordWrap(True)
        self.val_bar.setStyleSheet("")
        self.val_bar.hide()
        rl.addWidget(self.val_bar)

        self.editor = QPlainTextEdit()
        self.editor.setStyleSheet(
            f"background:{CODEBG};color:{CODEFG};"
            f"font-family:Consolas,'Courier New',monospace;font-size:13px;"
            f"border:none;padding:12px;"
        )
        self.editor.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.editor.textChanged.connect(self._on_text_changed)
        rl.addWidget(self.editor, 1)

        # Status bar
        self.status_bar = QLabel()
        self.status_bar.setStyleSheet("")
        rl.addWidget(self.status_bar)
        splitter.addWidget(right)

        splitter.setSizes([240, 900])
        lay.addWidget(splitter, 1)

        self._modified = False

    # ── Public interface ──────────────────────────────────────────────────────

    def set_context(self, root, name, cfg):
        self._root = root
        self._name = name
        self._cfg = cfg
        self._refresh_tree()

    # ── File tree ─────────────────────────────────────────────────────────────

    def _refresh_tree(self):
        self.file_tree.clear()
        if not self._root or not os.path.isdir(self._root):
            return
        # Curated list: show only editable project files
        categories = [
            ("Control Files", [
                os.path.join(self._root, "runs", f"{self._name}.tcf"),
                os.path.join(self._root, "model", f"{self._name}.tgc"),
                os.path.join(self._root, "model", f"{self._name}.tbc"),
            ]),
            ("Run Script", [
                os.path.join(self._root, "runs", "_run_model.bat"),
            ]),
            ("CSV Files", self._find_csv_files()),
            ("GIS Shapefiles", self._find_gis_files()),
        ]
        for cat_name, files in categories:
            cat = QTreeWidgetItem(self.file_tree)
            cat.setText(0, cat_name)
            cat.setFont(0, QFont("Segoe UI", 10, QFont.Weight.Bold))
            cat.setForeground(0, QColor(NAVY))
            cat.setExpanded(True)
            for fp in files:
                if not fp:
                    continue
                item = QTreeWidgetItem(cat)
                fn = os.path.basename(fp)
                exists = os.path.isfile(fp)
                item.setText(0, fn + ("" if exists else "  (not yet)"))
                item.setData(0, Qt.ItemDataRole.UserRole, fp)
                ext = os.path.splitext(fn)[1].lower()
                col = {".tcf": BLUE, ".tgc": TEAL, ".tbc": GREEN, ".csv": AMBER, ".bat": "#8E44AD"}.get(ext, DGREY)
                item.setForeground(0, QColor(col if exists else "#BDC3C7"))
                item.setToolTip(0, fp)

    def _find_csv_files(self):
        files = []
        mat = os.path.join(self._root, "model", "materials.csv")
        if os.path.isfile(mat):
            files.append(mat)
        bc_dir = os.path.join(self._root, "bc_dbase")
        if os.path.isdir(bc_dir):
            files += sorted(os.path.join(bc_dir, f) for f in os.listdir(bc_dir) if f.endswith(".csv"))
        return files

    def _find_gis_files(self):
        gis_dir = os.path.join(self._root, "model", "gis")
        if not os.path.isdir(gis_dir):
            return []
        # Only list .shp files (not .dbf/.prj/.shx)
        return sorted(os.path.join(gis_dir, f) for f in os.listdir(gis_dir) if f.endswith(".shp"))

    def _on_tree_click(self, item, col):
        path = item.data(0, Qt.ItemDataRole.UserRole)
        if not path:
            return
        if not os.path.isfile(path):
            _MB.information(self, "File Not Found",
                            f"This file doesn't exist yet:\n{path}\n\nGenerate the project first (Step 8).")
            return
        if self._modified:
            reply = QMessageBox.question(
                self,
                "Unsaved Changes",
                "You have unsaved changes. Discard them?",
                QMessageBox.StandardButton.Discard | QMessageBox.StandardButton.Cancel,
                QMessageBox.StandardButton.Cancel)
            if reply != QMessageBox.StandardButton.Discard:
                return
        self._load_file(path)

    def _load_file(self, path):
        ext = os.path.splitext(path)[1].lower()
        # GIS shapefiles are not text-editable
        if ext in (".shp", ".dbf", ".shx", ".prj"):
            self.editor.setPlainText(f"! GIS shapefile — not text-editable here.\n! Open in QGIS to edit: {path}")
            self.save_btn.setEnabled(False)
            self.open_ext_btn.setEnabled(True)
            self._current_path = path
            self.file_lbl.setText(f"  {os.path.basename(path)}")
            return
        try:
            with open(path, "r", encoding="utf-8", errors="replace") as f:
                content = f.read()
        except Exception as e:
            self.editor.setPlainText(f"! Cannot read file:\n! {e}")
            return
        self._current_path = path
        self.editor.setPlainText(content)
        self._modified = False
        self.save_btn.setEnabled(True)
        self.open_ext_btn.setEnabled(True)
        self.reload_btn.setEnabled(True)
        self.file_lbl.setText(f"  {os.path.relpath(path, self._root)}")
        self.status_bar.setText(f"{path}   |   {len(content.splitlines())} lines  |  {os.path.getsize(path)} bytes")
        # Show validation hint for control files
        self._validate_file(path, content, ext)

    def _validate_file(self, path, content, ext):
        """Quick check for common TUFLOW command mistakes."""
        self.val_bar.hide()
        issues = []
        if ext == ".tcf":
            # Check key commands exist
            for cmd in ["Tutorial Model", "Solution Scheme", "Geometry Control File",
                        "BC Control File", "BC Database", "Read Materials File",
                        "Output Folder", "Map Output Format"]:
                if cmd.lower() not in content.lower():
                    issues.append(f"Missing: {cmd}")
            # Check quotes around Simulation Title
            m = re.search(r'Simulation Title\s*==\s*"', content)
            if m:
                issues.append("Simulation Title has quotes — remove them (causes ERROR 2131)")
            # Check Output Folder trailing backslash
            m = re.search(r'Output Folder\s*==\s*(.+)', content)
            if m:
                val = m.group(1).strip().rstrip()
                if not val.endswith("\\") and not val.endswith("/"):
                    issues.append("Output Folder missing trailing backslash \\")
        elif ext == ".tgc":
            for cmd in ["Read GIS Location", "Cell Size", "Grid Size", "Set Code",
                        "Read GIS Code", "Set Zpts", "Read GRID Zpts", "Set Mat", "Read GIS Mat"]:
                if cmd.lower() not in content.lower():
                    issues.append(f"Missing: {cmd}")
            if "Origin ==" in content or "Orientation ==" in content:
                issues.append("Use 'Read GIS Location' not Origin/Orientation")
        elif ext == ".tbc":
            if "Read GIS BC" not in content:
                issues.append("Missing: Read GIS BC")
            if "BC Database ==" in content:
                issues.append("BC Database belongs in TCF, not TBC")
            if "BC Headers ==" in content:
                issues.append("BC Headers does not exist in TUFLOW — remove it")
        if issues:
            self.val_bar.setText("⚠  " + "   |   ".join(issues))
            self.val_bar.setStyleSheet("")
            self.val_bar.show()
        else:
            if ext in (".tcf", ".tgc", ".tbc"):
                self.val_bar.setText("✅  No command issues detected")
                self.val_bar.setStyleSheet("")
                self.val_bar.show()

    def _on_text_changed(self):
        if self._current_path and not self._modified:
            self._modified = True
            self.file_lbl.setText(self.file_lbl.text() + "  ●")
            self.status_bar.setText(self.status_bar.text().split("|")[0] + " | ● unsaved changes")

    def _save_current(self):
        if not self._current_path:
            return
        ext = os.path.splitext(self._current_path)[1].lower()
        if ext in (".shp", ".dbf", ".shx"):
            _MB.information(self, "Cannot Save", "GIS shapefiles cannot be saved as text.")
            return
        content = self.editor.toPlainText()
        # Re-validate before saving
        self._validate_file(self._current_path, content, ext)
        try:
            os.makedirs(os.path.dirname(self._current_path), exist_ok=True)
            with open(self._current_path, "w", encoding="utf-8") as f:
                f.write(content)
            self._modified = False
            lbl = self.file_lbl.text().replace("  ●", "")
            self.file_lbl.setText(lbl)
            size = os.path.getsize(self._current_path)
            self.status_bar.setText(
                f"{self._current_path}   |   {len(content.splitlines())} lines  |  {size} bytes  |  ✅ saved")
            self._refresh_tree()
        except Exception as e:
            _MB.critical(self, "Save Failed", str(e))

    def _reload_current(self):
        if self._current_path and os.path.isfile(self._current_path):
            self._load_file(self._current_path)

    def _open_external(self):
        if self._current_path and os.path.isfile(self._current_path):
            _open_path(self._current_path)


# ══════════════════════════════════════════════════════════════════════════════
# PANEL 8 — Generate & Run
# ══════════════════════════════════════════════════════════════════════════════
class PanelGenerate(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._bat = ""
        self._runner = None
        self._cfg = {}
        self._root = ""
        self._name = ""
        self._err_count = 0
        self._warn_count = 0
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        top = QWidget()
        top.setStyleSheet("")
        tl = QVBoxLayout(top)
        tl.setContentsMargins(18, 12, 18, 12)
        tl.setSpacing(8)
        self.summary_l = QLabel("Complete Steps 1–7 then click Generate.")
        self.summary_l.setWordWrap(True)
        self.summary_l.setStyleSheet("")
        tl.addWidget(self.summary_l)
        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress.setFixedHeight(12)
        tl.addWidget(self.progress)

        # Row 1: Generate + folder + QGIS
        r1 = QHBoxLayout()
        r1.setSpacing(8)
        self.gen_btn = QPushButton("⚡  Generate All Project Files")
        self.gen_btn.setObjectName("green")
        self.gen_btn.clicked.connect(self._generate)
        self.open_btn = QPushButton("📂  Open Folder")
        self.open_btn.setObjectName("secondary")
        self.open_btn.setEnabled(False)
        self.open_btn.clicked.connect(self._open_folder)
        self.open_qgis_btn = QPushButton("🗺  Open QGIS Project")
        self.open_qgis_btn.setObjectName("teal")
        self.open_qgis_btn.setEnabled(False)
        self.open_qgis_btn.clicked.connect(self._open_qgis_project)
        r1.addWidget(self.gen_btn)
        r1.addWidget(self.open_btn)
        r1.addWidget(self.open_qgis_btn)
        r1.addStretch()
        tl.addLayout(r1)

        # Row 2: Run
        r2 = QHBoxLayout()
        r2.setSpacing(8)
        self.test_btn = QPushButton("🔍  Test Mode (-t)")
        self.test_btn.setObjectName("secondary")
        self.test_btn.setEnabled(False)
        self.test_btn.clicked.connect(self._run_test)
        self.run_btn = QPushButton("▶  Run Full Simulation")
        self.run_btn.setObjectName("amber")
        self.run_btn.setEnabled(False)
        self.run_btn.clicked.connect(self._run_bat)
        self.stop_btn = QPushButton("⏹  Stop")
        self.stop_btn.setObjectName("red")
        self.stop_btn.setEnabled(False)
        self.stop_btn.clicked.connect(self._stop)
        self.view_tlf_btn = QPushButton("📋  View .tlf Log")
        self.view_tlf_btn.setObjectName("secondary")
        self.view_tlf_btn.setEnabled(False)
        self.view_tlf_btn.clicked.connect(self._view_tlf)
        cl = QPushButton("🗑  Clear")
        cl.setObjectName("small")
        cl.clicked.connect(self._clear)
        r2.addWidget(self.test_btn)
        r2.addWidget(self.run_btn)
        r2.addWidget(self.stop_btn)
        r2.addSpacing(12)
        r2.addWidget(self.view_tlf_btn)
        r2.addWidget(cl)
        r2.addStretch()
        tl.addLayout(r2)
        lay.addWidget(top)

        lh = QWidget()
        lh.setStyleSheet("")
        lhl = QHBoxLayout(lh)
        lhl.setContentsMargins(12, 6, 12, 6)
        lhl.addWidget(QLabel("📋  Output Log"))
        lhl.addStretch()
        self.err_count_lbl = QLabel()
        self.err_count_lbl.setStyleSheet("")
        self.log_status = QLabel("Ready")
        self.log_status.setStyleSheet("")
        lhl.addWidget(self.err_count_lbl)
        lhl.addWidget(self.log_status)
        lay.addWidget(lh)
        self.log = QPlainTextEdit()
        self.log.setObjectName("log")
        self.log.setReadOnly(True)
        lay.addWidget(self.log, 1)

    def setup(self, cfg, root, name):
        self._cfg = cfg
        self._root = root
        self._name = name
        self._bat = os.path.join(root, "runs", "_run_model.bat")

        bcs = cfg.get("bc_entries", [])
        mats = cfg.get("material_ids", [])
        end = cfg.get("end_time", 3)

        self.summary_l.setText(
            f"Project:  {name}    Folder: {root}\n"
            f"Grid: {cfg.get('cell_size', 5)} m  |  "
            f"{cfg.get('grid_x', 1000)} \u00d7 {cfg.get('grid_y', 1000)} m  |  "
            f"End: {end} hr  |  Demo: {'ON' if cfg.get('demo_mode') else 'OFF'}  |  "
            f"{len(mats)} material(s)  |  {len(bcs)} BC(s)"
        )

        bat_exists = os.path.isfile(self._bat)
        self.test_btn.setEnabled(bat_exists)
        self.run_btn.setEnabled(bat_exists)
        self.view_tlf_btn.setEnabled(bat_exists)
        self.open_btn.setEnabled(os.path.isdir(root) if root else False)

        qgz = os.path.join(root, "model", "gis", f"{name}.qgz") if root else ""
        self.open_qgis_btn.setEnabled(os.path.isfile(qgz) if qgz else False)

        if bat_exists:
            self._log(
                f"\n  \u2713  Project: {name}\n"
                f"  \u2713  Bat file found: {self._bat}\n"
                f"  \u279c  Click '\U0001f50d Test Mode' to validate, then '\u25b6 Run Full Simulation'.",
                TEAL
            )

    def _log(self, text, col=None, mirror=True):
        """Write to the run output box; also to the Log tab unless it is a
        plain line of TUFLOW output (mirror=False)."""
        if mirror:
            plain = str(text).strip(" \n=-")
            if plain:
                level = ("ERROR" if col == RED else
                         "WARNING" if col == AMBER else "INFO")
                _log(plain.replace("\n", " ").strip(), level)
        cur = self.log.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.End)
        if col:
            fmt = cur.charFormat()
            fmt.setForeground(QColor(col))
            cur.setCharFormat(fmt)
        cur.insertText(text + "\n")
        self.log.setTextCursor(cur)
        self.log.ensureCursorVisible()

    def _clear(self):
        self.log.clear()
        self._err_count = 0
        self._warn_count = 0
        self.err_count_lbl.setText("")
        self.log_status.setText("Cleared")

    def _update_err_count(self):
        parts = []
        if self._err_count:
            parts.append(f"❌ {self._err_count} error{'s' if self._err_count > 1 else ''}")
        if self._warn_count:
            parts.append(f"⚠ {self._warn_count} warning{'s' if self._warn_count > 1 else ''}")
        self.err_count_lbl.setText("  ".join(parts))

    def _generate(self):
        if not self._cfg:
            _MB.warning(self, "Not Ready", "Complete Steps 1–7 first.")
            return
        exe = ""
        wiz = self._get_wizard()
        if wiz:
            exe = wiz._p_project.get_exe()
        if exe:
            self._cfg["tuflow_exe"] = exe
        self.gen_btn.setEnabled(False)
        self.progress.setRange(0, 0)
        self._log("=" * 62, CODEFG)
        self._log(f"  Generating: {self._name}", "#7DBBE8")
        self._log(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", CODEFG)
        self._log("=" * 62, CODEFG)
        QApplication.processEvents()
        result = generate_project(self._cfg)
        self.progress.setRange(0, 100)
        if result["success"]:
            self.progress.setValue(100)
            self._log(f"\n✅  Generated {len(result['files'])} items\n", "#5DADE2")
            for label, path in result["files"]:
                rel = os.path.relpath(path, self._root) if os.path.exists(path) else path
                self._log(f"  ✓  {label:<30}  {rel}", TEAL)
            self.open_btn.setEnabled(True)
            self.test_btn.setEnabled(True)
            self.run_btn.setEnabled(True)
            self.view_tlf_btn.setEnabled(True)
            # Refresh bat path immediately after generate
            self._bat = os.path.join(self._root, "runs", "_run_model.bat")
            self.log_status.setText(f"✅  Generated  {datetime.now().strftime('%H:%M:%S')}")
            # Create QGIS project
            qgz = self._create_qgis_project()
            if qgz:
                self._log(f"\n  QGIS project: {os.path.relpath(qgz, self._root)}", TEAL)
                self.open_qgis_btn.setEnabled(True)
            # Notify project panel
            if wiz:
                wiz._p_project._refresh_tree()
                wiz._p_file_editor.set_context(self._root, self._name, self._cfg)
            self._log("\n" + "-" * 62, CODEFG)
            self._log("  NEXT: Click '🔍 Test Mode' to validate, then '▶ Run Full Simulation'.", CODEFG)
        # Show warnings (e.g. tiled TIF) even on success
        if result.get("errors"):
            for w in result["errors"]:
                self._log(f"\n⚠  WARNING: {w}", AMBER)
        if not result["success"]:
            self.progress.setValue(0)
            self._log("\n❌  Generation failed:\n", RED)
            self.log_status.setText("❌  Failed")
        self.gen_btn.setEnabled(True)

    def _get_wizard(self):
        # Walk up the widget hierarchy to find the ModelBuilder.
        # QStackedWidget adds extra levels so we need to go further.
        p = self.parent()
        depth = 0
        while p and depth < 20:
            if isinstance(p, ModelBuilder):
                return p
            try:
                p = p.parent()
            except Exception:
                break
            depth += 1
        return None

    def _create_qgis_project(self):
        """Create a .qgz QGIS project file with all shapefiles and DEM."""
        gis_dir = os.path.join(self._root, "model", "gis")
        qgz_path = os.path.join(gis_dir, f"{self._name}.qgz")
        return _make_qgz(qgz_path, self._root, self._name, self._cfg)

    def _open_qgis_project(self):
        qgz = os.path.join(self._root, "model", "gis", f"{self._name}.qgz")
        _open_qgis_project_file(qgz, self)

    def _pre_run_check(self):
        """
        Pre-run diagnostic: checks files/names before launching TUFLOW.
        Returns (ok: bool, messages: list[str])
        """
        import re as _re
        issues = []
        ok = True

        tcf = os.path.join(self._root, "runs", f"{self._name}.tcf")
        if not os.path.isfile(tcf):
            return False, ["ERROR: TCF not found. Click 'Generate All Project Files' first."]

        # Read TCF
        try:
            tcf_text = _read_text(tcf)
        except Exception:
            return False, ["ERROR: Cannot read TCF."]

        # Check TIF Projection DEM exists (warning only — TUFLOW can still run)
        m = _re.search(r'TIF Projection\s*==\s*([^!\n]+)', tcf_text)
        if m:
            tif_ref = m.group(1).strip()
            tif_abs = os.path.normpath(os.path.join(self._root, "runs", tif_ref))
            if not os.path.isfile(tif_abs):
                issues.append(f"WARNING: TIF Projection DEM not found: {tif_abs}")
                issues.append("  TUFLOW can still run — max grids (TIF output) may be skipped.")
                # Do NOT set ok = False — this is just a warning

        # Check materials.csv exists (warning only)
        m = _re.search(r'Read Materials File\s*==\s*([^!\n]+)', tcf_text)
        if m:
            mat_ref = m.group(1).strip()
            mat_abs = os.path.normpath(os.path.join(self._root, "runs", mat_ref))
            if not os.path.isfile(mat_abs):
                issues.append(f"WARNING: materials.csv not found: {mat_abs}")
                issues.append("  Fix: Save materials.csv from Step 4 or Generate All Files.")
                # Do NOT set ok = False here — let TUFLOW report it

        # Check bc_dbase.csv Name vs 2d_bc_L Name attribute
        bc_dbase_path = os.path.join(self._root, "bc_dbase", "bc_dbase.csv")
        if not os.path.isfile(bc_dbase_path):
            issues.append("WARNING: bc_dbase.csv not found.")
            ok = False
        else:
            dbase_names = set()
            try:
                lines_csv = _read_text(bc_dbase_path).splitlines(keepends=True)
                for row in lines_csv[1:]:
                    parts = row.strip().split(",")
                    if parts and parts[0].strip():
                        dbase_names.add(parts[0].strip())
            except Exception:
                _LOGGER.debug("Ignored error", exc_info=True)

            # Find 2d_bc shapefile (case-insensitive)
            gis_dir = os.path.join(self._root, "model", "gis")
            shp_path = None
            if os.path.isdir(gis_dir):
                for fn in os.listdir(gis_dir):
                    if fn.lower() == "2d_bc_l.shp":
                        shp_path = os.path.join(gis_dir, fn)
                        break

            if shp_path:
                shp_names = _read_dbf_names(shp_path)
                if shp_names and dbase_names:
                    missing = shp_names - dbase_names
                    if missing:
                        ok = False
                        issues.append("ERROR: BC Name mismatch!")
                        issues.append("  Names in 2d_bc_L.shp NOT found in bc_dbase.csv:")
                        for nm in sorted(missing):
                            issues.append(f"    '{nm}'")
                        issues.append(f"  bc_dbase.csv names: {sorted(dbase_names)}")
                        issues.append("  The Name attribute in GIS must EXACTLY match bc_dbase.csv (case-sensitive).")

        return ok, issues

    def _run_test(self):
        wiz = self._get_wizard()
        exe = wiz._p_project.get_exe() if wiz else self._cfg.get("tuflow_exe", "")
        tcf = os.path.join(self._root, "runs", f"{self._name}.tcf")
        if not exe:
            _MB.warning(self, "No EXE", "Set TUFLOW executable in Step 1.")
            return
        if not os.path.isfile(tcf):
            _MB.warning(self, "No TCF", "Generate project first.")
            return
        # Clean up any finished runner before starting a new one
        if self._runner and self._runner.isRunning():
            _MB.warning(self, "Already Running",
                        "A simulation is already running.\nClick ⏹ Stop to cancel it first.")
            return
        self._runner = None

        # Pre-run diagnostic checks
        ok, check_msgs = self._pre_run_check()
        if check_msgs:
            self._log("\n--- Pre-run Checks ---", "#7DBBE8")
            for msg in check_msgs:
                col = RED if msg.startswith("ERROR") else AMBER if msg.startswith("WARNING") else CODEFG
                self._log(f"  {msg}", col)
            self._log("", CODEFG)
            if not ok:
                self._log("  Fix the issues above before running TUFLOW.\n", RED)
                return
            self._log("  All checks passed.\n", TEAL)

        test_bat = os.path.join(self._root, "runs", "_test_mode.bat")
        with open(test_bat, "w", encoding="utf-8") as f:
            f.write("@echo off\n")
            f.write('cd /d "%~dp0"\n')
            f.write(f'"{exe}" -t "{self._name}.tcf"\n')
            f.write("set TUFLOW_EXIT=%errorlevel%\n")
            f.write("echo.\n")
            f.write("echo TUFLOW test exit code: %TUFLOW_EXIT%\n")
            f.write("echo   0 = clean (no warnings, no errors)\n")
            f.write("echo   1 = warnings only (no errors - model is runnable)\n")
            f.write("echo   2+ = errors (must fix before running)\n")
            f.write("exit /b %TUFLOW_EXIT%\n")
        self._err_count = 0
        self._warn_count = 0
        self._update_err_count()
        self._log("\n" + "=" * 62, CODEFG)
        self._log(f"  TEST MODE: {self._name}.tcf", "#7DBBE8")
        self._log(f"  EXE: {exe}", CODEFG)
        self._log(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", CODEFG)
        self._log("=" * 62, CODEFG)
        self._start_runner(test_bat)

    def _run_bat(self):
        # Refresh bat path in case generate was just done
        if self._root and self._name:
            self._bat = os.path.join(self._root, "runs", "_run_model.bat")

        if not os.path.isfile(self._bat):
            _MB.warning(self, "Bat File Not Found",
                        f"Run script not found:\n{self._bat}\n\n"
                        "Click '⚡ Generate All Project Files' first.")
            return

        if self._runner and self._runner.isRunning():
            _MB.warning(self, "Already Running",
                        "A simulation is already running.\nClick ⏹ Stop to cancel it first.")
            return
        self._runner = None

        wiz = self._get_wizard()
        exe = wiz._p_project.get_exe() if wiz else ""
        if not exe:
            exe = self._cfg.get("tuflow_exe", "")
        if not exe:
            _MB.warning(self, "No TUFLOW Executable",
                        "TUFLOW executable is not set.\n\n"
                        "Go to Step 1 and set the path to TUFLOW_iSP_w64.exe.")
            return

        exe = wiz._p_project.get_exe() if wiz else self._cfg.get("tuflow_exe", "")
        if exe:
            try:
                with open(self._bat, "r", encoding="utf-8", errors="replace") as f:
                    c = f.read()
                c = re.sub(r'^set EXE=.*$', f'set EXE="{exe}"', c, flags=re.MULTILINE)
                with open(self._bat, "w", encoding="utf-8") as f:
                    f.write(c)
            except Exception:
                _LOGGER.debug("Ignored error", exc_info=True)
        self._err_count = 0
        self._warn_count = 0
        self._update_err_count()
        self._log("\n" + "=" * 62, CODEFG)
        self._log(f"  FULL RUN: {self._bat}", "#7DBBE8")
        self._log(f"  {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}", CODEFG)
        self._log("=" * 62, CODEFG)
        self._start_runner(self._bat)

    def _start_runner(self, bat):
        self.test_btn.setEnabled(False)
        self.run_btn.setEnabled(False)
        self.stop_btn.setEnabled(True)
        self.progress.setRange(0, 0)
        self.log_status.setText("⏳  Running…")
        # Pass the expected .tlf path — the runner tails it from scratch.
        # Do NOT pre-delete the .tlf: TUFLOW will overwrite it at start,
        # and the runner detects the new file by watching for it to appear/grow.
        tlf_path = os.path.join(self._root, "runs", "log", f"{self._name}.tlf")
        self._runner = _Runner(bat, tlf_path=tlf_path)
        self._runner.line.connect(self._on_line)
        self._runner.done.connect(self._on_done)
        self._runner.start()

    def _on_line(self, line):
        lower = line.lower()
        stripped = line.strip()
        # Count actual TUFLOW ERRORs (not in path strings or comments)
        if "error" in lower and not stripped.startswith("!") and not stripped.startswith("rem"):
            col = RED
            self._err_count += 1
            self._update_err_count()
        elif "warning" in lower and not stripped.startswith("!"):
            col = AMBER
            self._warn_count += 1
            self._update_err_count()
        elif "test complete" in lower and "exit: 1" in lower:
            # Exit 1 = warnings only — show as amber, not red
            col = AMBER
        elif "test complete" in lower and "exit: 0" in lower:
            col = "#5DADE2"
        elif any(k in lower for k in ["success", "complete", "passed", "finished", "simulation started"]):
            col = "#5DADE2"
        elif stripped.startswith(">>"):
            col = "#A8D8EA"    # TUFLOW progress lines
        elif stripped.startswith("tcf>>") or stripped.startswith("   <<"):
            col = "#7FB3D3"   # TCF command echo lines — distinct colour
        else:
            col = CODEFG
        # TUFLOW's own lines stay in the run output; errors and warnings
        # are also written to the Log tab.
        self._log(f"  {line}", col, mirror=col in (RED, AMBER))

    def _on_done(self, code):
        self.progress.setRange(0, 100)
        self.progress.setValue(100 if code < 2 else 0)
        self.test_btn.setEnabled(True)
        self.run_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.view_tlf_btn.setEnabled(True)
        ts = datetime.now().strftime("%H:%M:%S")
        if code == 0:
            self._log("\n✅  Finished clean  (exit 0 — no warnings, no errors)\n", "#5DADE2")
            self.log_status.setText(f"✅  Clean  {ts}")
        elif code == 1:
            # TUFLOW exit 1 = WARNINGS only (no errors) — model CAN still be run
            self._log("\n⚠  Finished with WARNINGS  (exit 1 — warnings present, no errors)\n", AMBER)
            self._log("  The model has warnings but NO errors — you can still run the full simulation.\n", "#A8D8EA")
            self._log("  Click '📋 View .tlf Log' to review the warnings.", CODEFG)
            self.log_status.setText(f"⚠  Warnings  {ts}")
        else:
            # code 2+ = ERRORS — must fix before running
            msg = f"Exit {code}"
            if self._err_count:
                msg += f"  |  {self._err_count} ERROR(s) found"
            self._log(f"\n❌  ERRORS found  ({msg})\n", RED)
            self._log("  Fix all ERROR messages before running the full simulation.", CODEFG)
            self._log("  Click '📋 View .tlf Log' for details.", CODEFG)
            self.log_status.setText(f"❌  Errors  {ts}")

    def _stop(self):
        if self._runner and self._runner.isRunning():
            self._runner.stop()
            self._log("\n⏹  Stopped by user", AMBER)
            self.log_status.setText("⏹  Stopped")
        self._runner = None
        self.test_btn.setEnabled(True)
        self.run_btn.setEnabled(True)
        self.stop_btn.setEnabled(False)
        self.progress.setRange(0, 100)
        self.progress.setValue(0)

    def _view_tlf(self):
        search_dirs = [os.path.join(self._root, "log"), os.path.join(self._root, "runs"),
                       os.path.join(self._root, "results", self._name), self._root]
        tlf_files = []
        for d in search_dirs:
            if os.path.isdir(d):
                tlf_files += [os.path.join(d, f) for f in os.listdir(d) if f.lower().endswith(".tlf")]
        if not tlf_files:
            reply = QMessageBox.question(
                self,
                "No .tlf Found",
                "No TUFLOW log (.tlf) found.\nRun simulation first.\n\nOpen log folder?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if reply == QMessageBox.StandardButton.Yes:
                d = os.path.join(self._root, "log")
                os.makedirs(d, exist_ok=True)
                _open_path(d)
            return
        tlf_files.sort(key=os.path.getmtime, reverse=True)
        log_path = tlf_files[0]
        try:
            with open(log_path, "r", errors="replace") as f:
                content = f.read()
        except Exception as e:
            _MB.warning(self, "Cannot Open", str(e))
            return
        lines = content.splitlines()
        errs = sum(1 for ln in lines if "ERROR" in ln.upper())
        warns = sum(1 for ln in lines if "WARNING" in ln.upper())
        title = f"TUFLOW Log: {os.path.basename(log_path)}"
        if errs:
            title += f"  |  {errs} ERROR(s)"
        if warns:
            title += f"  |  {warns} WARNING(s)"
        _TlfDialog(title, content, log_path, self).exec()

    def _open_folder(self):
        if self._root and os.path.isdir(self._root):
            _open_path(self._root)


# ══════════════════════════════════════════════════════════════════════════════
# Helper: create QGIS .qgz project file
# ══════════════════════════════════════════════════════════════════════════════
# ══════════════════════════════════════════════════════════════════════════════
# TLF Log Viewer
# ══════════════════════════════════════════════════════════════════════════════
class _TlfDialog(QDialog):
    def __init__(self, title, content, log_path, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(980, 640)
        self.setStyleSheet(STYLE)
        self._log_path = log_path
        lay = QVBoxLayout(self)
        lay.setSpacing(6)
        lay.setContentsMargins(10, 10, 10, 10)
        hdr = QWidget()
        hdr.setStyleSheet("")
        hl = QHBoxLayout(hdr)
        hl.setContentsMargins(10, 6, 10, 6)
        hl.setSpacing(8)
        hl.addWidget(QLabel(f"📋  {os.path.basename(log_path)}"))
        hl.addStretch()
        lines = content.splitlines()
        self._errors = [i for i, l in enumerate(lines) if "ERROR" in l.upper()]
        self._warns = [i for i, l in enumerate(lines) if "WARNING" in l.upper()]
        self._err_idx = 0
        self._wrn_idx = 0
        if self._errors:
            eb = QPushButton(f"❌  {len(self._errors)} Error(s) — Jump")
            eb.setObjectName("red")
            eb.setFixedWidth(200)
            eb.clicked.connect(self._next_error)
            hl.addWidget(eb)
        if self._warns:
            wb = QPushButton(f"⚠  {len(self._warns)} Warning(s) — Jump")
            wb.setObjectName("amber")
            wb.setFixedWidth(210)
            wb.clicked.connect(self._next_warn)
            hl.addWidget(wb)
        ob = QPushButton("📂  Open in Editor")
        ob.setObjectName("small")
        ob.clicked.connect(self._open_ext)
        hl.addWidget(ob)
        lay.addWidget(hdr)
        self.ed = QPlainTextEdit()
        self.ed.setReadOnly(True)
        self.ed.setStyleSheet("")
        for line in lines:
            upper = line.upper()
            col = ("#FF6B6B" if "ERROR" in upper else
                   "#F5B041" if "WARNING" in upper else
                   "#95E4C4" if ("READING" in upper or "WRITING" in upper) else
                   "#5DADE2" if any(k in upper for k in ["PASSED", "SUCCESS", "COMPLETE"]) else
                   "#A8D8EA" if line.strip().startswith(">>") else CODEFG)
            cur = self.ed.textCursor()
            cur.movePosition(QTextCursor.MoveOperation.End)
            fmt = cur.charFormat()
            fmt.setForeground(QColor(col))
            cur.setCharFormat(fmt)
            cur.insertText(line + "\n")
        lay.addWidget(self.ed, 1)
        br = QHBoxLayout()
        br.addStretch()
        cb = QPushButton("Close")
        cb.setObjectName("secondary")
        cb.clicked.connect(self.accept)
        br.addWidget(cb)
        lay.addLayout(br)

    def _goto_line(self, n):
        cur = self.ed.textCursor()
        cur.movePosition(QTextCursor.MoveOperation.Start)
        for _ in range(n):
            cur.movePosition(QTextCursor.MoveOperation.Down)
        self.ed.setTextCursor(cur)
        self.ed.ensureCursorVisible()

    def _next_error(self):
        if self._errors:
            self._goto_line(self._errors[self._err_idx % len(self._errors)])
            self._err_idx += 1

    def _next_warn(self):
        if self._warns:
            self._goto_line(self._warns[self._wrn_idx % len(self._warns)])
            self._wrn_idx += 1

    def _open_ext(self):
        _open_path(self._log_path)


# ══════════════════════════════════════════════════════════════════════════════
# Preview dialog
# ══════════════════════════════════════════════════════════════════════════════
class _PreviewDialog(QDialog):
    def __init__(self, title, text, parent=None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.resize(720, 500)
        self.setStyleSheet(STYLE)
        lay = QVBoxLayout(self)
        ed = QPlainTextEdit()
        ed.setPlainText(text)
        ed.setStyleSheet("")
        lay.addWidget(ed)
        cb = QPushButton("Close")
        cb.setObjectName("secondary")
        cb.clicked.connect(self.accept)
        br = QHBoxLayout()
        br.addStretch()
        br.addWidget(cb)
        lay.addLayout(br)


# ══════════════════════════════════════════════════════════════════════════════
# Sidebar step button
# ══════════════════════════════════════════════════════════════════════════════
class _StepBtn(QWidget):
    clicked = pyqtSignal()

    def __init__(self, num, label, desc, parent=None):
        super().__init__(parent)
        self._num = num
        self._label = label
        self._desc = desc
        self._active = False
        self._done = False
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setMinimumHeight(48)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        lay = QHBoxLayout(self)
        lay.setContentsMargins(14, 6, 10, 6)
        lay.setSpacing(8)
        self._num_lbl = QLabel(num)
        self._num_lbl.setFixedWidth(18)
        self._num_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._num_lbl.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
        lay.addWidget(self._num_lbl)
        tc = QVBoxLayout()
        tc.setContentsMargins(0, 0, 0, 0)
        tc.setSpacing(1)
        self._lbl = QLabel(label)
        self._lbl.setFont(QFont("Segoe UI", 11, QFont.Weight.Bold))
        self._sub = QLabel(desc)
        self._sub.setFont(QFont("Segoe UI", 8))
        tc.addWidget(self._lbl)
        tc.addWidget(self._sub)
        lay.addLayout(tc, 1)
        self._refresh()

    def _refresh(self):
        # Native theme colours: the active step uses the highlight colour.
        self.setAutoFillBackground(self._active)
        style = "color: palette(highlighted-text);" if self._active else ""
        for label in (self._num_lbl, self._lbl, self._sub):
            label.setStyleSheet(style)
        self.setStyleSheet("_StepBtn { background: palette(highlight); }" if self._active else "")
        self._lbl.setText(self._label + ("  ✓" if self._done else ""))

    def set_active(self, v):
        self._active = v
        self._refresh()

    def set_done(self, v):
        self._done = v
        self._refresh()

    def paintEvent(self, event):
        # Lets the style sheet paint this plain QWidget's background.
        from qgis.PyQt.QtWidgets import QStyle, QStyleOption
        from qgis.PyQt.QtGui import QPainter
        opt = QStyleOption()
        opt.initFrom(self)
        painter = QPainter(self)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, opt, painter, self)
        painter.end()
        super().paintEvent(event)

    def mousePressEvent(self, e):
        if e.button() == Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(e)


# ══════════════════════════════════════════════════════════════════════════════
# MAIN DIALOG
# ══════════════════════════════════════════════════════════════════════════════
class ModelBuilder(QWidget):
    """The model builder: ribbon (New / Open / Save), step list on the
    left and one panel per step. Lives in the first tab of the main window."""

    step_changed = pyqtSignal(int)
    project_changed = pyqtSignal(str)

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self._cur = 0
        self._cfg = {}
        self._build()

    def _build(self):
        root_lay = QVBoxLayout(self)
        root_lay.setContentsMargins(0, 0, 0, 0)
        root_lay.setSpacing(0)

        # ── TOP RIBBON ────────────────────────────────────────────────────────
        ribbon = QWidget()
        ribbon.setFixedHeight(52)
        ribbon.setStyleSheet(
            "background:qlineargradient(x1:0,y1:0,x2:1,y2:0,"
            "stop:0 #0A1C2E,stop:0.4 #0D2137,stop:1 #1A3A5C);"
            "border-bottom:2px solid #1E3A52;"
        )
        rl = QHBoxLayout(ribbon)
        rl.setContentsMargins(12, 0, 16, 0)
        rl.setSpacing(10)

        # Logo
        logo_l = QLabel("TUFLOW model")
        logo_l.setStyleSheet("color:white;font-size:15px;font-weight:bold;letter-spacing:1px;padding-right:20px;")
        rl.addWidget(logo_l)

        # Separator
        sep = QFrame()
        sep.setFrameShape(QFrame.Shape.VLine)
        sep.setStyleSheet("color:rgba(255,255,255,0.15);")
        rl.addWidget(sep)

        # New / Open buttons
        self.ribbon_new_btn = QPushButton("📄  New Project")
        self.ribbon_new_btn
        self.ribbon_new_btn.clicked.connect(self._on_new_project)
        self.ribbon_open_btn = QPushButton("📂  Open Project")
        self.ribbon_open_btn
        self.ribbon_open_btn.clicked.connect(self._on_open_project)
        rl.addWidget(self.ribbon_new_btn)
        rl.addWidget(self.ribbon_open_btn)

        rl.addStretch()

        # Active project indicator in ribbon
        self.ribbon_proj_lbl = QLabel("No project open")
        self.ribbon_proj_lbl.setStyleSheet(
            "color:rgba(255,255,255,0.45); font-size:11px; "
            "padding:4px 10px; background:rgba(0,0,0,0.15); border-radius:4px;")
        rl.addWidget(self.ribbon_proj_lbl)

        # Save
        self.ribbon_save_btn = QPushButton("💾  Save")
        self.ribbon_save_btn
        self.ribbon_save_btn.setEnabled(False)
        self.ribbon_save_btn.clicked.connect(self._on_save_project)
        rl.addWidget(self.ribbon_save_btn)

        root_lay.addWidget(ribbon)

        # ── BODY (sidebar + content) ──────────────────────────────────────────
        body = QWidget()
        body_lay = QHBoxLayout(body)
        body_lay.setContentsMargins(0, 0, 0, 0)
        body_lay.setSpacing(0)

        # Sidebar
        sb = QWidget()
        sb.setObjectName("sidebar")
        sb.setFixedWidth(180)
        sl = QVBoxLayout(sb)
        sl.setContentsMargins(0, 0, 0, 0)
        sl.setSpacing(0)
        self._step_btns = []
        for num, label, desc in STEPS:
            btn = _StepBtn(num, label, desc)
            btn.clicked.connect(lambda n=int(num) - 1: self._try_goto(n))
            self._step_btns.append(btn)
            sl.addWidget(btn)
        sl.addStretch()
        body_lay.addWidget(sb)

        # Right content
        right = QVBoxLayout()
        right.setContentsMargins(0, 0, 0, 0)
        right.setSpacing(0)

        # Page header
        ph = QWidget()
        ph.setFixedHeight(48)
        ph.setStyleSheet("")
        phl = QHBoxLayout(ph)
        phl.setContentsMargins(20, 0, 20, 0)
        self._ph_title = QLabel()
        self._ph_title.setStyleSheet("")
        self._ph_sub = QLabel()
        self._ph_sub.setStyleSheet("")
        phl.addWidget(self._ph_title)
        phl.addWidget(self._ph_sub)
        phl.addStretch()
        right.addWidget(ph)

        # Panel stack
        self._stack = QStackedWidget()
        self._p_project = PanelProject()
        self._p_dem = PanelDEM()
        self._p_gis = PanelGIS()
        self._p_csv = PanelCSV()
        self._p_grid = PanelGrid()
        self._p_ctrl = PanelControlFiles()
        self._p_file_editor = PanelFileEditor()
        self._p_gen = PanelGenerate()

        self._panels = [self._p_project, self._p_dem, self._p_gis, self._p_csv,
                        self._p_grid, self._p_ctrl, self._p_file_editor, self._p_gen]
        for p in self._panels:
            self._stack.addWidget(p)
        right.addWidget(self._stack, 1)

        # Nav bar
        nav = QWidget()
        nav.setFixedHeight(52)
        nav.setStyleSheet("")
        nl = QHBoxLayout(nav)
        nl.setContentsMargins(16, 0, 16, 0)
        nl.setSpacing(8)
        nl.addStretch()
        self.btn_back = QPushButton("◀  Back")
        self.btn_back
        self.btn_back.setFixedWidth(92)
        self.btn_back.setEnabled(False)
        self.btn_back.clicked.connect(self._prev)
        nl.addWidget(self.btn_back)
        self.btn_next = QPushButton("Next  ▶")
        self.btn_next
        self.btn_next.setFixedWidth(92)
        self.btn_next.clicked.connect(self._next)
        nl.addWidget(self.btn_next)
        right.addWidget(nav)

        rw = QWidget()
        rw.setLayout(right)
        body_lay.addWidget(rw, 1)
        root_lay.addWidget(body, 1)

        self._goto(0)

    # ── Ribbon actions ────────────────────────────────────────────────────────

    def _on_new_project(self):
        """Open the New Project dialog. On accept, create folder + .qgz."""
        if self._cfg.get("project_root"):
            reply = QMessageBox.question(
                self,
                "New Project",
                "This will clear current project settings. Continue?",
                QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                QMessageBox.StandardButton.No)
            if reply != QMessageBox.StandardButton.Yes:
                return

        dlg = _NewProjectDialog(self)
        if dlg.exec() != QDialog.DialogCode.Accepted:
            return
        cfg = dlg.result_config

        # Create folder structure immediately
        try:
            from .core.file_generator import create_folder_structure
            create_folder_structure(cfg["project_root"])
        except Exception as e:
            _MB.critical(self, "Error", f"Could not create folders:\n{e}")
            return

        # Set project in all panels
        self._apply_project_config(cfg)

        # Create initial empty .qgz (will be updated after generate)
        gis_dir = os.path.join(cfg["project_root"], "model", "gis")
        os.makedirs(gis_dir, exist_ok=True)
        qgz_path = os.path.join(gis_dir, f"{cfg['project_name']}.qgz")
        _make_qgz(qgz_path, cfg["project_root"], cfg["project_name"], cfg)

        # Save initial project state as <name>.tpmaker
        try:
            pname = cfg["project_name"]
            path = os.path.join(cfg["project_root"], f"{pname}.tpmaker")
            with open(path, "w", encoding="utf-8") as f:
                json.dump(cfg, f, indent=2)
        except Exception:
            _LOGGER.debug("Ignored error", exc_info=True)

        _MB.information(self, "Project Created",
                        f"Project created:\n{cfg['project_root']}\n\n"
                        f"A QGIS project file (.qgz) has been created in model/gis/\n\n"
                        f"Now proceed through the steps to set up your model.")
        self._goto(0)

    def _on_open_project(self):
        """Open an existing .tpmaker project file."""
        path, _ = QFileDialog.getOpenFileName(
            self, "Open TUFLOW Maker Project", "",
            "TUFLOW Project (*.tpmaker);;JSON (*.json);;All Files (*)")
        if not path or not os.path.isfile(path):
            return
        try:
            with open(path, "r", encoding="utf-8") as f:
                data = json.load(f)
        except Exception as e:
            _MB.critical(self, "Open Failed", f"Could not read project file:\n{e}")
            return

        root = data.get("project_root", "")
        if root and not os.path.isdir(root):
            reply = QMessageBox.question(self, "Folder Not Found",
                                         f"Project folder not found:\n{root}\n\nLocate it manually?",
                                         QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No)
            if reply == QMessageBox.StandardButton.Yes:
                d = QFileDialog.getExistingDirectory(self, "Locate Project Folder")
                if d:
                    data["project_root"] = d
                    data["project_name"] = os.path.basename(d)
            else:
                return

        self._apply_project_config(data)
        self._goto(0)

    def _on_save_project(self):
        if not self.has_project():
            _MB.warning(self, "No Project", "Create or open a project first.")
            return
        try:
            path = self.save_project_state()
            _MB.information(self, "Saved", f"Project saved:\n{path}")
        except OSError as e:
            _MB.critical(self, "Save Failed", str(e))

    def _apply_project_config(self, cfg):
        """Load config into all panels and update ribbon indicator."""
        root = cfg.get("project_root", "")
        name = cfg.get("project_name", os.path.basename(root) if root else "")
        self._cfg = cfg

        # Update ribbon
        self.ribbon_proj_lbl.setText(f"📁  {name}")
        self.ribbon_proj_lbl.setStyleSheet(
            "color:rgba(168,216,234,0.9); font-size:11px; "
            "padding:4px 10px; background:rgba(0,0,0,0.25); border-radius:4px;")
        self.ribbon_save_btn.setEnabled(True)

        # Update panels
        self._p_project.set_project(cfg)
        self._p_dem.set_project_root(root)
        self._p_csv.set_project_root(root)
        gis_dir = os.path.join(root, "model", "gis") if root else ""
        crs = None
        try:
            ep = cfg.get("crs_epsg")
            if ep:
                crs = QgsCoordinateReferenceSystem(f"EPSG:{ep}")
        except Exception:
            _LOGGER.debug("Ignored error", exc_info=True)
        self._p_gis.set_context(gis_dir, crs, name)
        if hasattr(self._p_dem, "load_from_config"):
            self._p_dem.load_from_config(cfg)
        if hasattr(self._p_csv, "load_from_config"):
            self._p_csv.load_from_config(cfg)
        if hasattr(self._p_grid, "load_from_config"):
            self._p_grid.load_from_config(cfg)

        # Apply CRS to QGIS session
        _apply_crs_to_qgis(cfg.get("crs_epsg"))
        _log(f"Project open: {name} ({root})")
        self.project_changed.emit(name)

    # ── Navigation ────────────────────────────────────────────────────────────

    def _goto(self, idx):
        self._cur = idx
        # _stack is aliased to self.tabs; setCurrentIndex switches the tab
        if hasattr(self, "_stack"):
            self._stack.setCurrentIndex(idx)
        for i, btn in enumerate(self._step_btns):
            btn.set_active(i == idx)
        self.btn_back.setEnabled(idx > 0)
        self.btn_next.setVisible(idx < len(STEPS) - 1)
        self._push_context(idx)
        self.step_changed.emit(idx)

    def _push_context(self, idx):
        cfg = self._collect()
        root = cfg.get("project_root", "")
        name = cfg.get("project_name", "")
        crs = None
        try:
            ep = cfg.get("crs_epsg")
            if ep:
                crs = QgsCoordinateReferenceSystem(f"EPSG:{ep}")
        except Exception:
            _LOGGER.debug("Ignored error", exc_info=True)
        gis_dir = os.path.join(root, "model", "gis") if root else ""
        if idx == 1:
            self._p_dem.set_project_root(root)
        elif idx == 2:
            self._p_gis.set_context(gis_dir, crs, name)
        elif idx == 3:
            self._p_csv.set_project_root(root)
        elif idx == 5:
            self._p_ctrl.set_context(root, name, cfg)
        elif idx == 6:
            self._p_file_editor.set_context(root, name, cfg)
        elif idx == 7:
            self._p_gen.setup(cfg, root, name)

    def _try_goto(self, idx):
        if idx <= self._cur:
            self._goto(idx)
        elif idx == self._cur + 1:
            self._next()

    def _prev(self):
        if self._cur > 0:
            self._goto(self._cur - 1)

    def _next(self):
        panel = self._panels[self._cur]
        if hasattr(panel, "validate"):
            ok, msg = panel.validate()
            if not ok:
                if msg:
                    _MB.warning(self, "Required", msg)
                return
        self._step_btns[self._cur].set_done(True)
        if self._cur < len(STEPS) - 1:
            self._goto(self._cur + 1)

    def _collect(self):
        cfg = {}
        for p in [self._p_project, self._p_dem, self._p_gis, self._p_csv, self._p_grid]:
            if hasattr(p, "get_config"):
                cfg.update(p.get_config())
        # Merge stored cfg (preserves crs_epsg, set_iwl from project creation)
        for k, v in self._cfg.items():
            if k not in cfg:
                cfg[k] = v
        self._cfg = cfg
        return cfg

    def has_project(self):
        return bool(self._cfg.get("project_root"))

    def project_file(self):
        """Path of the project's .tpmaker settings file, or ""."""
        root = self._cfg.get("project_root", "")
        if not root:
            return ""
        name = self._cfg.get("project_name", "") or os.path.basename(root)
        return os.path.join(root, f"{name}.tpmaker")

    def save_project_state(self):
        """Save the current settings to <name>.tpmaker. Returns the path."""
        cfg = self._collect()
        path = self.project_file()
        if not path:
            return ""
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2)
        _log(f"Project settings saved: {path}")
        return path

    def is_running(self):
        runner = self._p_gen._runner
        return bool(runner and runner.isRunning())

    def stop_run(self):
        if self.is_running():
            self._p_gen._stop()
