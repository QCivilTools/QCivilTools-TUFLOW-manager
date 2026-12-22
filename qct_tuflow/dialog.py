# -*- coding: utf-8 -*-
"""
dialog.py - QCT TUFLOW Manager main window.

Tabs: Model Builder (the eight-step model builder), Log, About.
A Help panel on the right follows the selected tab (and, on Model Builder,
the selected step). Non-modal, so the map stays usable. On close it asks
whether to keep or remove the layers it added, then deletes itself, so
the next open starts fresh.
"""

import logging
from datetime import datetime

from qgis.core import QgsProject
from qgis.PyQt.QtCore import QSettings, Qt
from qgis.PyQt.QtGui import QTextCursor
from qgis.PyQt.QtWidgets import (
    QApplication, QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel,
    QMessageBox, QPlainTextEdit, QPushButton, QSizeGrip, QSplitter,
    QTabWidget, QTextBrowser, QVBoxLayout, QWidget,
)

from . import wizard_panels
from .about_tab import AboutTabMixin
from .wizard_panels import ModelBuilder

_LOG = logging.getLogger(__name__)
TITLE = "QCT TUFLOW Manager"
HELP_SETTING = "QCTTuflowManager/help_panel"

_HELP_CSS = """
<style>
 body{font-family:"Segoe UI",Arial,sans-serif;font-size:10pt;margin:4px;}
 h2{color:#1a5276;font-size:12pt;margin:2px 0 6px;}
 h3{color:#1a5276;font-size:10pt;margin:10px 0 2px;}
 p,li{margin:3px 0;}
 code{background:#eaecee;}
 .note{background:#fef9e7;padding:4px 6px;}
</style>
"""

_STEP_HELP = [
    # 1 Project
    """<h2>Step 1 - Project</h2>
<p>Start here. Use <b>New Project</b> in the bar at the top to create a
TUFLOW project, or <b>Open Project</b> to continue one (a
<code>&lt;name&gt;.tpmaker</code> file in the project folder).</p>
<p><b>New Project</b> asks for a name, the folder to create it in, the model
CRS, an optional initial water level and the TUFLOW exe. It creates:</p>
<ul>
<li><code>runs/</code> control files and run scripts, <code>runs/log/</code></li>
<li><code>model/gis/</code> TUFLOW layers and the QGIS project
<code>&lt;name&gt;.qgz</code></li>
<li><code>model/grid/</code> the DEM</li>
<li><code>bc_dbase/</code> boundary condition files</li>
<li><code>results/</code> and <code>check/</code></li></ul>
<p>This page shows the active project, its CRS (<b>Change CRS</b>), the folder
tree (double-click a file to open it) and the <b>TUFLOW EXE</b>. Use
<b>Browse Folder</b> to pick a TUFLOW Releases folder; the newest TUFLOW exe
in it is used.</p>
<p><b>Save</b> (top bar) or <b>Save Project State</b> writes all settings
to the .tpmaker file. Then click <b>Next</b>.</p>""",
    # 2 DEM
    """<h2>Step 2 - Import DEM</h2>
<p>Pick the terrain as a GeoTIFF. The DEM is copied to
<code>model/grid/</code> when the project files are generated.</p>
<ul><li><b>Load into QGIS</b> adds it to the map, <b>Zoom</b> zooms to it.</li>
<li>Tick <b>Skip</b> if the DEM is already in <code>model/grid/</code>.</li></ul>
<p class="note">TUFLOW cannot read some tiled or compressed GeoTIFFs (TUFLOW
error 0635). A warning is shown when the file looks like one; save it again as
a plain GeoTIFF (Raster &gt; Conversion &gt; Translate) if needed.</p>""",
    # 3 GIS
    """<h2>Step 3 - GIS Layers</h2>
<p>Each sub-tab makes one TUFLOW layer in the project CRS:</p>
<ul>
<li><b>2d_loc_L</b> grid location line: point 1 is the grid origin, point 2
sets the X direction.</li>
<li><b>2d_code_R</b> active area: Code 1 = active, 0 = always dry.</li>
<li><b>2d_mat_R</b> Manning's n zones: Mat_ID links to materials.csv.</li>
<li><b>2d_bc_L</b> boundary lines: Type Q (inflow) or H (water level). The
Name must match bc_dbase.csv exactly (case matters).</li>
<li><b>2d_rf_R</b> rainfall zones (optional).</li>
<li><b>2d_po_P</b> plot output points (optional): Type h, d or V.</li></ul>
<p><b>Create</b> adds an editable layer to the map: digitise in QGIS, then
<b>Save</b> writes it to <code>model/gis/</code> as a shapefile with only the
TUFLOW fields. The four required layers must be saved before running.</p>""",
    # 4 CSV
    """<h2>Step 4 - CSV Files</h2>
<p><b>Materials</b>: tick the land uses in the model and edit their Manning's
n. Mat_ID values must match the 2d_mat_R layer. <b>Preview</b> shows the
file, <b>Save</b> writes <code>materials.csv</code>.</p>
<p><b>Boundary conditions</b>: one row per boundary: name, type (flow,
water level or rainfall), peak value and duration. Simple time series are
written for each, plus <code>bc_dbase.csv</code>. Names must match the Name
attribute of the 2d_bc_L (or 2d_rf_R) features.</p>""",
    # 5 Grid
    """<h2>Step 5 - Grid &amp; Sim</h2>
<ul>
<li><b>Tutorial Model</b>: runs without a TUFLOW licence (small tutorial
models only).</li>
<li><b>End Time</b> in hours, <b>Solution Scheme</b>, <b>Timestep</b> and
<b>Timestep Maximum</b>, <b>Hardware</b> (CPU or GPU).</li>
<li><b>Cell Size</b> and <b>Grid Extent</b>; the estimated number of cells is
shown. Smaller cells give more detail but run longer.</li>
<li><b>Map output</b> types (water level, velocity, depth, bed level, max
grids, point outputs) and the <b>Map Interval</b> in seconds.</li></ul>""",
    # 6 Control files
    """<h2>Step 6 - Control Files</h2>
<p>Preview of the three TUFLOW control files made from your settings:</p>
<ul><li><code>.tcf</code> run control</li>
<li><code>.tgc</code> geometry control</li>
<li><code>.tbc</code> boundary control</li></ul>
<p>You can edit the text and <b>Save</b> it, or <b>Open</b> the file in your
text editor. Note: <b>Generate All Project Files</b> in step 8 writes these
files again from the settings.</p>""",
    # 7 File editor
    """<h2>Step 7 - File Editor</h2>
<p>Every project file in one place: control files, run scripts,
materials.csv, bc_dbase.csv and the time series files. Click a file in the
list to open it, edit it, then <b>Save</b>. <b>Reload</b> discards your edits,
<b>Open externally</b> uses your default program. Simple checks are shown for
CSV and control files.</p>""",
    # 8 Run
    """<h2>Step 8 - Run &amp; Log</h2>
<ol>
<li><b>Generate All Project Files</b> writes the folders, DEM copy, control
files, CSV files, run script and the QGIS project.</li>
<li><b>Test Mode (-t)</b> checks the model without running it. Exit 0 =
clean, 1 = warnings only (the model can run), 2 or more = errors to fix.</li>
<li><b>Run Full Simulation</b> runs TUFLOW. The output and the TUFLOW log
(.tlf) are shown live; errors are red, warnings amber.</li></ol>
<p>Before a run the tool checks the control files, materials.csv and that the
boundary names in 2d_bc_L match bc_dbase.csv. <b>Stop</b> ends the run.
<b>View .tlf Log</b> opens the newest TUFLOW log with jumps to errors and
warnings. <b>Open QGIS Project</b> opens the model's .qgz (the current QGIS
project is replaced; you are warned if it has unsaved changes).</p>
<p class="note">TUFLOW must be installed and licensed separately (TUFLOW
Products). Runs use Windows batch files, so running needs Windows.</p>""",
]

_LOG_HELP = """<h2>Log</h2>
<p>Everything the tool does is listed here with the time and a level:
INFO, WARNING or ERROR. This includes projects opened and saved, files
generated, layers created and saved, run start and finish, and every error
or warning message shown.</p>
<p>TUFLOW's own output stays in the box on step 8; only its error and warning
lines are copied here.</p>
<ul><li><b>Clear</b> empties the Log.</li>
<li><b>Copy</b> copies it, e.g. to paste into a bug report.</li>
<li><b>Save</b> writes it to a text file.</li></ul>"""

_ABOUT_HELP = """<h2>About</h2>
<p>QCivilTools is a free, open-source set of QGIS tools for civil and
hydraulic engineering design. This tab lists all of them with the version
you have and the newest one.</p>
<ul><li><b>Check for updates</b> reads the newest list (done the first time
the tab opens).</li>
<li><b>Install</b> / <b>Update</b> download a tool from its QCivilTools page on
GitHub, after asking you. The copy it replaces is kept in the
<code>qct_plugin_backups</code> folder next to your QGIS plugins folder.</li>
<li><b>Include test versions</b> also offers newer versions that are still
being tested.</li></ul>
<p>Updating this tool takes effect after restarting QGIS.</p>"""

_GENERAL_HELP = """<h3>Closing the window</h3>
<p>If the tool added layers to the map, you choose to keep or remove them.
If a project is open you can save its settings first. A running TUFLOW
simulation must be stopped first. The next time you open the tool it starts
fresh: use <b>Open Project</b> to continue.</p>
<p>Remembered between sessions: the Help panel tick box and the Include test
versions choice. <i>QCT TUFLOW Manager __VERSION__</i></p>"""


class TuflowManagerDialog(AboutTabMixin, QDialog):
    """Main window of QCT TUFLOW Manager."""

    def __init__(self, iface, parent=None):
        super().__init__(parent)
        self.iface = iface
        self._layer_ids = []
        self._last_log_msg = None
        self._closing_done = False
        self.setWindowTitle(f"{TITLE} {self._read_plugin_version()}".strip())
        self.setWindowFlags(
            Qt.WindowType.Window | Qt.WindowType.WindowTitleHint
            | Qt.WindowType.WindowSystemMenuHint
            | Qt.WindowType.WindowMinimizeButtonHint
            | Qt.WindowType.WindowMaximizeButtonHint
            | Qt.WindowType.WindowCloseButtonHint)
        # Deleted on close, so the next open is a fresh window at defaults.
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        self.setMinimumSize(900, 600)
        self._fit_to_screen()
        self._build_ui()
        wizard_panels.set_hooks(log=self.append_log, layer=self._track_layer)
        self.append_log(f"{TITLE} {self._read_plugin_version()} started.")

    # ------------------------------------------------------------------ UI
    def _build_ui(self):
        main = QVBoxLayout(self)
        main.setContentsMargins(6, 6, 6, 4)

        splitter = QSplitter(Qt.Orientation.Horizontal)
        splitter.setChildrenCollapsible(False)

        self.tabs = QTabWidget()
        self.builder = ModelBuilder(self.iface, self)
        self.tabs.addTab(self.builder, "Model Builder")
        self.tabs.addTab(self._build_log_tab(), "Log")
        self.about_tab = self._build_about_tab()
        self.tabs.addTab(self.about_tab, "About")
        splitter.addWidget(self.tabs)

        help_panel = QWidget()
        hl = QVBoxLayout(help_panel)
        hl.setContentsMargins(4, 0, 0, 0)
        hl.addWidget(QLabel("<b>Help</b>"))
        self._help_browser = QTextBrowser()
        self._help_browser.setOpenExternalLinks(True)
        hl.addWidget(self._help_browser)
        help_panel.setMinimumWidth(220)
        splitter.addWidget(help_panel)
        splitter.setStretchFactor(0, 1)
        splitter.setStretchFactor(1, 0)
        splitter.setSizes([820, 300])
        self._help_panel = help_panel
        main.addWidget(splitter, 1)

        bottom = QHBoxLayout()
        self.help_toggle = QCheckBox("Help panel")
        self.help_toggle.setToolTip("Show or hide the Help panel (remembered).")
        shown = str(QSettings().value(HELP_SETTING, True)).lower() not in ("false", "0")
        self.help_toggle.setChecked(shown)
        help_panel.setVisible(shown)
        self.help_toggle.toggled.connect(self._help_toggled)
        bottom.addWidget(self.help_toggle)
        bottom.addStretch(1)
        btn_close = QPushButton("Close")
        btn_close.setAutoDefault(False)
        btn_close.clicked.connect(self.close)
        bottom.addWidget(btn_close)
        bottom.addWidget(QSizeGrip(self))
        main.addLayout(bottom)

        self.tabs.currentChanged.connect(self._on_tab_changed)
        self.builder.step_changed.connect(self._on_step_changed)
        self._update_help_panel()

    def _build_log_tab(self):
        w = QWidget()
        v = QVBoxLayout(w)
        self.log_text = QPlainTextEdit()
        self.log_text.setReadOnly(True)
        self.log_text.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        v.addWidget(self.log_text, 1)
        row = QHBoxLayout()
        for text, slot in (("Clear", self.log_text.clear),
                           ("Copy", self._copy_log),
                           ("Save…", self._save_log)):
            b = QPushButton(text)
            b.setAutoDefault(False)
            b.clicked.connect(lambda _checked=False, f=slot: f())
            row.addWidget(b)
        row.addStretch(1)
        v.addLayout(row)
        return w

    def _fit_to_screen(self):
        """Default size that fits the screen the window opens on."""
        screen = QApplication.primaryScreen()
        if screen is None:
            self.resize(1200, 760)
            return
        area = screen.availableGeometry()
        self.resize(min(1320, int(area.width() * 0.9)),
                    min(820, int(area.height() * 0.9)))

    # ---------------------------------------------------------------- help
    def _help_toggled(self, on):
        self._help_panel.setVisible(on)
        QSettings().setValue(HELP_SETTING, bool(on))

    def _on_tab_changed(self, index):
        self._update_help_panel()
        self._about_tab_changed(index)

    def _on_step_changed(self, _step):
        self._update_help_panel()

    def _update_help_panel(self):
        index = self.tabs.currentIndex()
        if index == 0:
            step = max(0, min(self.builder._cur, len(_STEP_HELP) - 1))
            page = _STEP_HELP[step]
        elif index == 1:
            page = _LOG_HELP
        else:
            page = _ABOUT_HELP
        html = _HELP_CSS + page + _GENERAL_HELP
        self._help_browser.setHtml(
            html.replace("__VERSION__", self._read_plugin_version()))

    # ----------------------------------------------------------------- log
    def append_log(self, message, level="INFO"):
        """One Log line: time, level, message. Never logs secrets."""
        level = {"SUCCESS": "INFO"}.get(level, level)
        ts = datetime.now().strftime("%H:%M:%S")
        self._last_log_msg = message
        self.log_text.appendPlainText(f"[{ts}] {level:<7} {message}")
        cursor = self.log_text.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.log_text.setTextCursor(cursor)

    def _copy_log(self):
        QApplication.clipboard().setText(self.log_text.toPlainText())

    def _save_log(self):
        stamp = datetime.now().strftime("%Y%m%d_%H%M")
        path, _ = QFileDialog.getSaveFileName(
            self, "Save Log", f"QCT_TUFLOW_Manager_log_{stamp}.txt",
            "Text files (*.txt);;All files (*)")
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(self.log_text.toPlainText() + "\n")
            self.append_log(f"Log saved: {path}")
        except OSError as e:
            self.append_log(f"Could not save the Log: {e}", "ERROR")

    # -------------------------------------------------------------- layers
    def _track_layer(self, layer_id):
        if layer_id and layer_id not in self._layer_ids:
            self._layer_ids.append(layer_id)

    def _alive_layers(self):
        project = QgsProject.instance()
        return [i for i in self._layer_ids if project.mapLayer(i) is not None]

    # --------------------------------------------------------------- close
    def closeEvent(self, event):
        """Stop the run if the user agrees, offer to save the project
        settings, ask Keep / Remove for the layers this window added, then
        let the window delete itself so it reopens at defaults."""
        if self._closing_done:
            super().closeEvent(event)
            return
        if not self._confirm_stop_run():
            event.ignore()
            return
        if not self._offer_save_project():
            event.ignore()
            return
        remove = self._ask_keep_or_remove()
        if remove is None:
            event.ignore()
            return
        self._cleanup(remove_layers=remove)
        self._closing_done = True
        super().closeEvent(event)

    def _confirm_stop_run(self):
        if not self.builder.is_running():
            return True
        answer = QMessageBox.question(
            self, TITLE,
            "A TUFLOW run is still going.\n\nStop the run and close the window?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No)
        if answer != QMessageBox.StandardButton.Yes:
            return False
        self.builder.stop_run()
        self.append_log("TUFLOW run stopped because the window was closed.", "WARNING")
        return True

    def _offer_save_project(self):
        """True to go on closing, False to stay open."""
        if not self.builder.has_project():
            return True
        answer = QMessageBox.question(
            self, TITLE,
            "Save the project settings before closing?\n"
            f"{self.builder.project_file()}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No
            | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Yes)
        if answer == QMessageBox.StandardButton.Cancel:
            return False
        if answer == QMessageBox.StandardButton.Yes:
            try:
                self.builder.save_project_state()
            except OSError as e:
                QMessageBox.critical(self, TITLE, f"Could not save the project settings:\n{e}")
                return False
        return True

    def _ask_keep_or_remove(self):
        """True = remove, False = keep, None = cancel closing."""
        alive = self._alive_layers()
        if not alive:
            return False
        box = QMessageBox(self)
        box.setWindowTitle(f"Close {TITLE}")
        box.setIcon(QMessageBox.Icon.Question)
        box.setText(
            f"This window added {len(alive)} layer(s) to the map.\n\n"
            "Keep them in the project, or remove them?\n"
            "(Saved shapefiles stay on disk; unsaved edits in layers that are "
            "removed are lost.)")
        btn_keep = box.addButton("Keep layers", QMessageBox.ButtonRole.AcceptRole)
        btn_remove = box.addButton("Remove layers", QMessageBox.ButtonRole.DestructiveRole)
        box.addButton(QMessageBox.StandardButton.Cancel)
        box.setDefaultButton(btn_keep)
        box.exec()
        clicked = box.clickedButton()
        if clicked is btn_keep:
            return False
        if clicked is btn_remove:
            return True
        return None

    def _cleanup(self, remove_layers):
        """Remove (or forget) the layers this window added and detach from
        the model builder, so nothing is kept for the next open."""
        if remove_layers:
            project = QgsProject.instance()
            for layer_id in self._alive_layers():
                layer = project.mapLayer(layer_id)
                if layer is not None and layer.isEditable():
                    layer.rollBack()
                project.removeMapLayer(layer_id)
        self._layer_ids.clear()
        wizard_panels.set_hooks(None, None)
