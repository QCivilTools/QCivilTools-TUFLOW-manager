# -*- coding: utf-8 -*-
"""
TUFLOW Project Maker — file_generator.py
All folder creation, control file writing, CSV generation,
GIS layer scripting, and batch file logic.

Every command verified against official TUFLOW tutorial source files
EG00-EG18 (tcf.zip, tbc_tgc.zip, csv.zip).
"""

import logging
import os
import shutil
from datetime import datetime

_LOG = logging.getLogger(__name__)

# ─────────────────────────────────────────────────────────────────────────────
# FOLDER STRUCTURE
# ─────────────────────────────────────────────────────────────────────────────

FOLDER_TREE = [
    "runs",
    "runs/log",        # TUFLOW Log Folder == log resolves to runs\log\ (relative to TCF in runs\)
    "model",
    "model/gis",
    "model/grid",
    "bc_dbase",
    "results",
    "results/grids",
    "check",
]

# ─────────────────────────────────────────────────────────────────────────────
# MATERIAL CATALOGUE
# Manning's n values representative of typical land-use types.
# ─────────────────────────────────────────────────────────────────────────────

MATERIAL_CATALOGUE = {
    1: ("Urban / Sealed Road", 0.014, "Asphalt or concrete"),
    2: ("Gravel Road / Carpark", 0.025, "Compacted gravel surface"),
    3: ("Short Grass / Lawn", 0.030, "Maintained turf or lawn"),
    4: ("Pasture / Farmland", 0.035, "Typical rural ground cover"),
    5: ("Natural Gravel Channel", 0.040, "Waterway bed, gravel and cobble"),
    6: ("Sand Channel", 0.028, "Sandy stream or river bed"),
    7: ("Light Brush / Scrub", 0.060, "Low vegetation, moderate resistance"),
    8: ("Dense Vegetation / Reeds", 0.100, "Heavy scrub or dense emergent reeds"),
    9: ("Forest / Native Bush", 0.120, "Dense canopy, high resistance"),
    10: ("Building Footprint", 0.500, "Structures, very high resistance"),
    11: ("Concrete Lined Channel", 0.013, "Smooth lined drainage channel"),
    12: ("Rock / Bare Earth", 0.030, "Exposed bedrock or bare compacted soil"),
    13: ("Swamp / Wetland", 0.150, "Standing water with dense vegetation"),
    14: ("Beach / Coastal Sand", 0.020, "Flat fine-grained sand"),
    15: ("Custom Material 1", 0.035, "User-defined"),
    16: ("Custom Material 2", 0.050, "User-defined"),
}

# ─────────────────────────────────────────────────────────────────────────────
# GIS LAYER SPECIFICATIONS
# ─────────────────────────────────────────────────────────────────────────────

GIS_LAYER_SPECS = {
    # key = TUFLOW prefix + suffix (used to build filename: <project>_<key>.shp)
    "2d_loc_L": {
        "geom": "LineString",
        "fields": [],
        "colour": (255, 165, 0),
        "req": True,
        "purpose": "Grid origin line. Point 1 = grid origin. Point 2 = east direction (X-axis).",
        "notes": "No attribute fields needed. TUFLOW reads the two endpoint coordinates directly.",
    },
    "2d_code_R": {
        "geom": "Polygon",
        "fields": [("Code", "Integer")],
        "colour": (46, 134, 193),
        "req": True,
        "purpose": "Active cell polygons. Code=1 = active (wet), Code=0 = permanently inactive.",
        "notes": "Draw around the entire study area. Code=1.",
    },
    "2d_mat_R": {
        "geom": "Polygon",
        "fields": [("Mat_ID", "Integer")],
        "colour": (20, 143, 119),
        "req": True,
        "purpose": "Roughness zones. Mat_ID links to Manning's n in materials.csv.",
        "notes": "Draw background polygon first (Mat_ID=1), then overlay specific zones.",
    },
    "2d_bc_L": {
        "geom": "LineString",
        "fields": [
            ("Type", "String"),   # Q inflow, H water level, RF rainfall
            ("Name", "String"),   # Must match bc_dbase.csv Name exactly
            ("f", "Double"),   # Multiplier (0 = default)
            ("d", "Double"),   # Offset (0 = default)
            ("td", "Double"),   # Time delay hours (0 = none)
            ("a", "Double"),   # Parameter a
            ("b", "Double"),   # Parameter b
            ("Flags", "String"),   # Optional flags
        ],
        "colour": (203, 67, 53),
        "req": True,
        "purpose": "Boundary condition lines. Type=Q inflow, Type=H outflow.",
        "notes": "Name MUST exactly match a Name in bc_dbase.csv.",
    },
    "2d_rf_R": {
        "geom": "Polygon",
        "fields": [("Name", "String")],
        "colour": (52, 152, 219),
        "req": False,
        "purpose": "Rainfall zone polygons. Each polygon applies a named rainfall BC from bc_dbase.csv.",
        "notes": "Name must match a rainfall BC in bc_dbase.csv. Used with Read GIS RF in TBC.",
    },
    "2d_po_P": {
        "geom": "Point",
        "fields": [("Name", "String"), ("Type", "String")],
        "colour": (142, 68, 173),
        "req": False,
        "purpose": "Optional point output locations. TUFLOW writes a time-series CSV at each point.",
        "notes": "Type=h (level), d (depth), V (velocity). Name becomes the CSV column header.",
    },
}


# ─────────────────────────────────────────────────────────────────────────────
# FOLDER CREATION
# ─────────────────────────────────────────────────────────────────────────────

def create_folder_structure(project_root):
    for rel in FOLDER_TREE:
        os.makedirs(os.path.join(project_root, rel.replace("/", os.sep)), exist_ok=True)


# ─────────────────────────────────────────────────────────────────────────────
# DEM IMPORT
# ─────────────────────────────────────────────────────────────────────────────

def _check_dem_format(tif_path):
    """
    Check if a GeoTIFF is tiled (not supported by older TUFLOW builds).
    Returns a warning string or None.
    ERROR 0635: TUFLOW does not currently support TIF tile format.
    Solution: convert to stripped TIF using GDAL:
      gdal_translate -co TILED=NO -co COMPRESS=NONE input.tif output.tif
    """
    try:
        # Only check GeoTIFF
        ext = os.path.splitext(tif_path)[1].lower()
        if ext not in (".tif", ".tiff"):
            return None
        # Read TileWidth tag (0x0142 = 322) — if present, file is tiled
        # Simple heuristic: check for TIFF magic and scan first 8KB for tile tag
        import struct
        with open(tif_path, "rb") as f:
            magic = f.read(4)
            if magic[:2] not in (b"II", b"MM"):
                return None
            little_endian = magic[:2] == b"II"
            bo = "<" if little_endian else ">"
            f.seek(4)
            ifd_offset = struct.unpack(bo + "I", f.read(4))[0]
            f.seek(ifd_offset)
            n_entries = struct.unpack(bo + "H", f.read(2))[0]
            for _ in range(n_entries):
                entry = f.read(12)
                if len(entry) < 12:
                    break
                tag = struct.unpack(bo + "H", entry[:2])[0]
                if tag == 322:  # TileWidth — file is tiled
                    return ("TIF is tiled format — TUFLOW (older builds) requires stripped TIF.\n"
                            "Convert using QGIS Raster → Convert → Translate, or GDAL:\n"
                            "  gdal_translate -co TILED=NO -co COMPRESS=NONE input.tif output.tif")
        return None
    except Exception:
        return None


def import_dem(source_path, project_root):
    """
    Copy DEM into model/grid/.

    Handles Windows file lock (WinError 32) when the DEM is open in QGIS.
    Tries four strategies in order: shutil → GDAL → chunk-read → QGIS provider.
    If all fail, raises PermissionError with clear instructions.
    """
    dest_dir = os.path.join(project_root, "model", "grid")
    dest_name = os.path.basename(source_path)
    dest_path = os.path.join(dest_dir, dest_name)
    os.makedirs(dest_dir, exist_ok=True)

    # Already in the right place — skip copy
    try:
        if os.path.abspath(source_path) == os.path.abspath(dest_path):
            warning = _check_dem_format(dest_path)
            return dest_path, dest_name, warning
    except Exception:
        _LOG.debug("Ignored error", exc_info=True)

    # ── Strategy 1: shutil.copy2 (works when file not locked) ────────────────
    try:
        shutil.copy2(source_path, dest_path)
        warning = _check_dem_format(dest_path)
        return dest_path, dest_name, warning
    except shutil.SameFileError:
        # Source and destination are the same file (different path forms)
        warning = _check_dem_format(dest_path)
        return dest_path, dest_name, warning
    except (PermissionError, OSError):
        pass  # file is locked — try next strategy

    # ── Strategy 2: GDAL translate (shares the OS read lock) ─────────────────
    try:
        from osgeo import gdal
        gdal.UseExceptions()
        opts = gdal.TranslateOptions(
            format="GTiff",
            creationOptions=["TILED=NO", "COMPRESS=NONE", "BIGTIFF=IF_SAFER"],
        )
        ds = gdal.Translate(dest_path, source_path, options=opts)
        if ds:
            ds = None
            warning = _check_dem_format(dest_path)
            return dest_path, dest_name, warning
    except Exception:
        _LOG.debug("Ignored error", exc_info=True)

    # ── Strategy 3: Binary chunk copy (4 MB blocks) ───────────────────────────
    try:
        chunk = 4 * 1024 * 1024
        with open(source_path, "rb") as sf, open(dest_path, "wb") as df:
            while True:
                data = sf.read(chunk)
                if not data:
                    break
                df.write(data)
        try:
            shutil.copystat(source_path, dest_path)
        except Exception:
            _LOG.debug("Ignored error", exc_info=True)
        warning = _check_dem_format(dest_path)
        return dest_path, dest_name, warning
    except Exception:
        _LOG.debug("Ignored error", exc_info=True)

    # ── Strategy 4: QGIS raster provider ─────────────────────────────────────
    try:
        from qgis.core import QgsRasterLayer, QgsRasterFileWriter, QgsRasterPipe
        lyr = QgsRasterLayer(source_path, "_dem_copy", "gdal")
        if lyr.isValid():
            pipe = QgsRasterPipe()
            pipe.set(lyr.dataProvider().clone())
            writer = QgsRasterFileWriter(dest_path)
            writer.writeRaster(
                pipe, lyr.width(), lyr.height(), lyr.extent(), lyr.crs()
            )
            warning = _check_dem_format(dest_path)
            return dest_path, dest_name, warning
    except Exception:
        _LOG.debug("Ignored error", exc_info=True)

    # ── All strategies failed ─────────────────────────────────────────────────
    raise PermissionError(
        f"Cannot copy DEM — file is locked (likely open in QGIS):\n"
        f"  {source_path}\n\n"
        f"Fix options:\n"
        f"  1. Remove the DEM from the QGIS Layers panel, then Generate again.\n"
        f"  2. Copy the file manually to: {dest_path}\n"
        f"  3. Use a renamed copy of the DEM as your source."
    )


def _unload_qgis_raster(file_path):
    """
    Remove all QGIS raster layers that reference file_path.
    Returns list of (layer_name, source_path) so they can be reloaded.
    """
    removed = []
    try:
        from qgis.core import QgsProject, QgsRasterLayer
        norm = os.path.normcase(os.path.abspath(file_path))
        for lid, lyr in list(QgsProject.instance().mapLayers().items()):
            if not isinstance(lyr, QgsRasterLayer):
                continue
            src = lyr.source()
            if os.path.normcase(os.path.abspath(src)) == norm:
                removed.append((lyr.name(), src))
                QgsProject.instance().removeMapLayer(lid)
    except Exception:
        _LOG.debug("Ignored error", exc_info=True)
    return removed


def _reload_qgis_rasters(layer_list, new_path):
    """Reload previously-removed raster layers from new_path."""
    try:
        from qgis.core import QgsProject, QgsRasterLayer
        for name, _old_src in layer_list:
            lyr = QgsRasterLayer(new_path, name, "gdal")
            if lyr.isValid():
                QgsProject.instance().addMapLayer(lyr)
    except Exception:
        _LOG.debug("Ignored error", exc_info=True)


# ─────────────────────────────────────────────────────────────────────────────
# MATERIALS.CSV
#
# VERIFIED format from Materials.csv (official TUFLOW tutorial):
#   Header:  Material ID,Manning's n,Rainfall Losses,Land Use Hazard ID,! Description
#   Data:    1,0.06,,,!Pasture
#
# IMPORTANT:
#   - Header uses "Material ID" (with space, no !)
#   - Comma-separated, no spaces around commas
#   - Description column starts with ! (it is the comment indicator)
#   - Rainfall Losses and Land Use Hazard ID left blank (,,,) when not used
# ─────────────────────────────────────────────────────────────────────────────

def write_materials_csv(project_root, mat_ids, n_overrides=None):
    path = os.path.join(project_root, "model", "materials.csv")
    n_overrides = n_overrides or {}
    with open(path, "w", newline="", encoding="utf-8") as f:
        # Exact header from official Materials.csv
        f.write("Material ID,Manning's n,Rainfall Losses,Land Use Hazard ID,! Description\n")
        for mid in sorted(mat_ids):
            if mid in MATERIAL_CATALOGUE:
                name, n_default, desc = MATERIAL_CATALOGUE[mid]
                n = n_overrides.get(mid, n_default)
                f.write(f"{mid},{n:.3f},,,!{name}\n")
    return path


# ─────────────────────────────────────────────────────────────────────────────
# TIME-SERIES CSV FILES
#
# VERIFIED formats from official tutorial CSVs:
#
# Flow (QT):         inflow_time_hr,<bc_name>
#                    0.000,0
#                    0.083,0.84
#   - Time in HOURS (floating point)
#   - No header comment rows
#
# Water Level (HT):  inflow_time_hr,Water Level (m RL)
#                    0,46
#   - Time in HOURS
#   - Column 2 header includes units: "Water Level (m RL)"
#
# Rainfall (RF):     ,mm vs time          <- optional descriptor row (ignored by TUFLOW)
#                    inflow_time_hr,inflow_RF
#                    0,0
#   - Time in HOURS
#   - Intensity in mm (per time step, NOT mm/hr for the column name)
#
# bc_dbase.csv links these via Column 1 and Column 2 headers — must match exactly.
# ─────────────────────────────────────────────────────────────────────────────

def write_flow_csv(project_root, bc_name, duration_s, peak_flow):
    """
    Triangular flow hydrograph.
    Time in HOURS (matching real tutorial files).
    Column headers: inflow_time_hr, <bc_name>
    """
    path = os.path.join(project_root, "bc_dbase", f"{bc_name}.csv")
    peak_t = duration_s / 2.0
    step_s = max(duration_s / 12.0, 300.0)  # ~12 points minimum, min 5-minute steps

    with open(path, "w", newline="", encoding="utf-8") as f:
        # Headers match what bc_dbase.csv Column 1 and Column 2 reference
        f.write(f"inflow_time_hr,{bc_name}\n")
        t = 0.0
        while t <= duration_s + step_s * 0.01:
            t_hr = round(t / 3600.0, 6)
            if t <= peak_t:
                q = peak_flow * t / peak_t if peak_t > 0 else 0.0
            else:
                remaining = duration_s - peak_t
                q = peak_flow * (duration_s - t) / remaining if remaining > 0 else 0.0
            f.write(f"{t_hr},{round(max(q, 0.0), 3)}\n")
            t += step_s
        # Ensure final zero at end time
        t_hr = round(duration_s / 3600.0, 6)
        f.write(f"{t_hr},0.0\n")
    return path


def write_wl_csv(project_root, bc_name, wl_value):
    """
    Constant water level boundary.
    Time in HOURS. Column 2 header: 'Water Level (m RL)' — matches real EG03_002.csv.
    bc_dbase must reference Column 2 as: Water Level (m RL)
    """
    path = os.path.join(project_root, "bc_dbase", f"{bc_name}.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        f.write("inflow_time_hr,Water Level (m RL)\n")
        f.write(f"0,{wl_value}\n")
        f.write(f"9999,{wl_value}\n")
    return path


def write_rainfall_csv(project_root, bc_name, duration_s, peak_intensity_mm_per_interval):
    """
    Triangular rainfall profile.
    Time in HOURS. Descriptor row matches real EG03_005.csv format.
    Column headers: inflow_time_hr, <bc_name>
    bc_dbase Column 2 must reference the bc_name exactly.
    """
    path = os.path.join(project_root, "bc_dbase", f"{bc_name}.csv")
    peak_t = duration_s / 3.0
    step_s = max(duration_s / 12.0, 300.0)

    with open(path, "w", newline="", encoding="utf-8") as f:
        # Descriptor row (first column blank, second = units label) — matches real files
        f.write(",mm vs time\n")
        f.write(f"inflow_time_hr,{bc_name}\n")
        t = 0.0
        while t <= duration_s + step_s * 0.01:
            t_hr = round(t / 3600.0, 6)
            if t <= peak_t:
                r = peak_intensity_mm_per_interval * t / peak_t if peak_t > 0 else 0.0
            else:
                remaining = duration_s - peak_t
                r = peak_intensity_mm_per_interval * (duration_s - t) / remaining if remaining > 0 else 0.0
            f.write(f"{t_hr},{round(max(r, 0.0), 3)}\n")
            t += step_s
        t_hr = round(duration_s / 3600.0, 6)
        f.write(f"{t_hr},0.0\n")
    return path


# ─────────────────────────────────────────────────────────────────────────────
# BC_DBASE.CSV
#
# VERIFIED format from bc_dbase_EG00_001.csv:
#   Header:  Name,Source,Column 1,Column 2,Add Col 1,Mult Col 2,Add Col 2,Column 3,Column 4
#   Data:    FC01,EG00_001.csv,inflow_time_hr,inflow_FC01,,,,,
#
# IMPORTANT:
#   - Full 9-column header — no spaces around commas
#   - Source path is RELATIVE to bc_dbase.csv location (just the filename or relative path)
#   - Column 1 and Column 2 must EXACTLY match headers in the source CSV
# ─────────────────────────────────────────────────────────────────────────────

def write_bc_dbase(project_root, entries):
    """
    entries: list of dicts with keys:
        name    — BC name (matches 2d_bc GIS layer Name attribute)
        source  — source CSV filename (relative to bc_dbase folder)
        col1    — Column 1 header (time column name in source CSV)
        col2    — Column 2 header (value column name in source CSV)
    """
    path = os.path.join(project_root, "bc_dbase", "bc_dbase.csv")
    with open(path, "w", newline="", encoding="utf-8") as f:
        # Exact 9-column header from official tutorial bc_dbase files
        f.write("Name,Source,Column 1,Column 2,Add Col 1,Mult Col 2,Add Col 2,Column 3,Column 4\n")
        for e in entries:
            # Five trailing empty columns (Add Col 1 through Column 4)
            f.write(f"{e['name']},{e['source']},{e['col1']},{e['col2']},,,,,\n")
    return path


# ─────────────────────────────────────────────────────────────────────────────
# TCF — TUFLOW Master Control File
#
# VERIFIED commands from EG00_001.tcf:
#   Tutorial Model == ON              (NOT "Demo Model")
#   GIS Format == SHP
#   Solution Scheme == HPC
#   Hardware == GPU
#   SGS == ON
#   SGS Sample Target Distance == 0.5
#   Geometry Control File == ..\model\EG00_001.tgc
#   BC Control File == ..\model\EG00_001.tbc
#   BC Database == ..\bc_dbase\bc_dbase_EG00_001.csv
#   Read Materials File == ..\model\materials.csv
#   Set IWL == 36.5
#   Timestep == 1
#   Timestep Maximum == 2.5
#   Start Time == 0
#   End Time == 3
#   Log Folder == log
#   Output Folder == ..\results\EG00\         (NOT "Output Directory")
#   Write Check Files == ..\check\EG00\
#   Map Output Format == XMDF TIF             (always both)
#   Map Output Data Types == h V d z0
#   TIF Map Output Data Types == h            (NOT "Grid Output Data Types")
#   Map Output Interval == 300
#   TIF Map Output Interval == 0             (NOT "Grid Output Interval")
# ─────────────────────────────────────────────────────────────────────────────


def _find_shp_projection(project_root, project_name=""):
    """
    Return the .prj filename to use for SHP Projection in the TCF.

    TUFLOW reads CRS from the .prj sidecar of the referenced file.
    Convention (from real tutorial files):
        SHP Projection == ..\\model\\gis\\<name>_2d_loc_L.prj

    Search order:
      1. <project_name>_2d_loc_L.prj  (exact project-prefix match)
      2. Any *2d_loc*_L.prj with valid WKT
      3. Any other valid .prj in gis/ (2d_bc, 2d_code, 2d_mat)
      4. Fallback: projection.prj  (placeholder — must be replaced by user)
    """
    gis_dir = os.path.join(project_root, "model", "gis")
    if not os.path.isdir(gis_dir):
        return f"{project_name}_2d_loc_L.prj" if project_name else "projection.prj"

    try:
        all_files = os.listdir(gis_dir)
    except Exception:
        return "projection.prj"

    def _valid_wkt(fname):
        try:
            with open(os.path.join(gis_dir, fname), "r", errors="replace") as fh:
                head = fh.read(30).strip()
            return head.startswith(("PROJCS", "GEOGCS", "VERTCS", "LOCAL_CS", "COMPD_CS"))
        except Exception:
            return False

    # 1. Exact project-name prefix + 2d_loc + _L
    if project_name:
        exact = f"{project_name}_2d_loc_L.prj"
        if exact in all_files and _valid_wkt(exact):
            return exact
        exact_lc = f"{project_name.lower()}_2d_loc_l.prj"
        for f in all_files:
            if f.lower() == exact_lc and _valid_wkt(f):
                return f

    # 2. Any valid 2d_loc *_L.prj
    for f in sorted(all_files):
        fl = f.lower()
        if "2d_loc" in fl and fl.endswith(".prj") and "_l." in fl:
            if _valid_wkt(f):
                return f

    # 3. Any valid .prj from other layers
    for stem in ["2d_bc", "2d_code", "2d_mat", "2d_rf"]:
        for f in sorted(all_files):
            if stem in f.lower() and f.lower().endswith(".prj") and _valid_wkt(f):
                return f

    # 4. Fallback placeholder
    return "projection.prj"


def _find_prj(project_root, project_name=""):
    """Alias kept for backward compatibility."""
    return _find_shp_projection(project_root, project_name)


def write_tcf(project_root, project_name, cfg):
    path = os.path.join(project_root, "runs", f"{project_name}.tcf")
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")

    demo = cfg.get("demo_mode", True)
    scheme = cfg.get("solution_scheme", "HPC")
    hw = cfg.get("hardware", "CPU")
    dt = cfg.get("timestep", 1)
    dt_max = cfg.get("timestep_maximum", 2.5)
    t0 = cfg.get("start_time", 0)
    t1 = cfg.get("end_time", 3)
    iwl = cfg.get("set_iwl", "")
    out_types = cfg.get("map_output_types", "h V d z0")
    out_int = cfg.get("map_output_interval", 300)
    tif_types = cfg.get("tif_output_types", "h")
    check = cfg.get("write_check_files", True)
    pt_out = cfg.get("point_output", False)
    sgs = cfg.get("sgs", True)
    sgs_dist = cfg.get("sgs_sample_target_distance", 0.5)
    log_folder = cfg.get("log_folder", "log")

    lines = [
        "! TUFLOW CONTROL FILE (.TCF) defines the model simulation parameters and directs input from other data "
        "sources",
        f"! Project : {project_name}",
        f"! Created : {ts}",
        "!",
        "",
        "! MODEL INITIALISATION",
    ]

    # Tutorial Model — exact command from real files
    if demo:
        lines.append(
            "Tutorial Model == ON                                ! This command allows for this model to be simulated "
            "without a TUFLOW licence")
    else:
        lines.append(
            "! Tutorial Model == ON                              ! Uncomment to run without a licence (limited cells "
            "and run time)")

    # SHP Projection: point to a real saved .shp so TUFLOW reads CRS from it.
    # If no shapefiles saved yet, falls back to projection.prj (placeholder — must be replaced).
    shp_prj_ref = _find_shp_projection(project_root, project_name)
    dem_name_for_proj = cfg.get("dem_name", "DEM.tif")

    lines += ["GIS Format == SHP                                       ! Specify SHP as the output format for all GIS "
              "files",
              f"SHP Projection == ..\\model\\gis\\{shp_prj_ref}  ! Sets the GIS projection — TUFLOW reads CRS from "
              "this file",
              f"TIF Projection == ..\\model\\grid\\{dem_name_for_proj}  ! Sets the GIS projection for TIF output grids",
              "! NOTE: If ERROR 0635 'TIF tile format not supported' — convert DEM with: gdalwarp -co TILED=NO "
              "input.tif output.tif",
              "",
              "! SOLUTION SCHEME",
              f"Solution Scheme == {scheme}                             ! Heavily Parallelised Compute, uses adaptive "
              "timestepping",
              f"Hardware == {hw}                                        ! Comment out if GPU card is not available or "
              "replace with \"Hardware == CPU\"",
              ]

    if sgs:
        lines += [
            "SGS == ON                                               ! Switches on Sub-Grid Sampling",
            f"SGS Sample Target Distance == {sgs_dist}               ! Sets SGS Sample Target Distance",
        ]

    lines += ["",
              "! MODEL INPUTS",
              f"Geometry Control File == ..\\model\\{project_name}.tgc    ! Reference the TUFLOW Geometry Control File",
              f"BC Control File == ..\\model\\{project_name}.tbc          ! Reference the TUFLOW Boundary Conditions "
              "Control File",
              "BC Database == ..\\bc_dbase\\bc_dbase.csv                 ! Reference the Boundary Conditions Database",
              "Read Materials File == ..\\model\\materials.csv           ! Reference the Materials Definition File",
              ]

    if iwl != "":
        lines.append(
            f"Set IWL == {iwl}                                        ! Define an initial 2D water level at start of "
            "simulation")

    lines += ["",
              "! TIME CONTROL",
              f"Timestep == {dt}                                        ! Specifies the first 2D computational "
              "timestep in seconds",
              f"Timestep Maximum == {dt_max}                            ! Specifies a maximum 2D computational "
              "timestep in seconds",
              f"Start Time == {t0}                                      ! Specifies a simulation start time in hours",
              f"End Time == {t1}                                        ! Specifies a simulation end time in hours",
              "",
              "! OUTPUT FOLDERS",
              f"Log Folder == {log_folder}                              ! Redirects log output files to log folder",
              f"Output Folder == ..\\results\\{project_name}\\           ! Specifies the location of the 2D result "
              "files",
              ]

    if check:
        lines.append(
            f"Write Check Files == ..\\check\\{project_name}\\       ! Specifies the location of the 2D check files")

    lines += [
        "",
        "! OUTPUT SETTINGS",
        "Map Output Format == XMDF TIF                          ! Result file types",
        f"Map Output Data Types == {out_types}                   ! Specify the output data types",
        f"TIF Map Output Data Types == {tif_types}               ! Specify the output data types for TIF Format",
        f"Map Output Interval == {out_int}                       ! Outputs map data every {out_int} seconds",
        "TIF Map Output Interval == 0                           ! Outputs only maximums for TIF grids",
    ]

    if pt_out:
        lines += [
            "",
            "! TIME SERIES PLOT OUTPUT",
            f"Read GIS PO == ..\\model\\gis\\{project_name}_2d_po_P.shp  ! Reads in plot output points",
            "Time Series Output Interval == 60                      ! Outputs time series data every 60 seconds",
        ]

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


# ─────────────────────────────────────────────────────────────────────────────
# TGC — TUFLOW Geometry Control File
#
# VERIFIED commands from EG00_001.tgc:
#   Read GIS Location == gis\2d_loc_EG00_001_L.shp    (NOT Origin/Orientation)
#   Cell Size == 5
#   Grid Size (X,Y) == 850, 1000
#   Set Code == 0
#   Read GIS Code == gis\2d_code_EG00_001_R.shp
#   Set Zpts == 100
#   Read GRID Zpts == grid\DEM_SI_Unit_01.tif
#   Set Mat == 1
#   Read GIS Mat == gis\2d_mat_EG00_001_R.shp
#
# CRITICAL: TGC uses Read GIS Location, NOT Origin/Orientation.
# Origin/Orientation do NOT appear in any real TGC source file.
# ─────────────────────────────────────────────────────────────────────────────

def write_tgc(project_root, project_name, cfg):
    path = os.path.join(project_root, "model", f"{project_name}.tgc")
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")

    cs = cfg.get("cell_size", 5)
    gx = cfg.get("grid_x", 1000)
    gy = cfg.get("grid_y", 1000)
    dem = cfg.get("dem_name", "DEM.tif")
    pname = project_name

    lines = [
        "! GEOMETRY CONTROL FILE (.TGC) controls the 2D grid, cell size, elevations and material categories",
        f"! Project : {pname}",
        f"! Created : {ts}",
        "!",
        "",
        "! 2D DOMAIN",
        f"Read GIS Location == gis\\{pname}_2d_loc_L.shp           ! GIS layer defining the origin and location of the "
        "2D domain",
        f"Cell Size == {cs}                                    ! 2D cell size in metres",
        f"Grid Size (X,Y) == {gx}, {gy}                       ! 2D grid extent dimensions in metres",
        "",
        "! MODEL GRID",
        "Set Code == 0                                        ! Sets all cells to inactive",
        f"Read GIS Code == gis\\{pname}_2d_code_R.shp             ! Sets cell codes according to attributes in the GIS "
        "layer",
        "",
        "! TOPOGRAPHY",
        "Set Zpts == 100                                      ! Sets every 2D elevation zpt to 100 metres",
        f"Read GRID Zpts == grid\\{dem}                        ! Assigns the elevation of zpts from the grid",
        "",
        "! MATERIALS",
        "Set Mat == 1                                         ! Sets all cells to a material ID of 1 as defined within "
        "the Materials Definition file",
        f"Read GIS Mat == gis\\{pname}_2d_mat_R.shp               ! Sets material values according to attributes in "
        "the GIS layer",
    ]

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


# ─────────────────────────────────────────────────────────────────────────────
# TBC — TUFLOW Boundary Condition Control File
#
# VERIFIED commands from EG00_001.tbc:
#   Read GIS BC == gis\2d_bc_EG00_001_L.shp
#
# CRITICAL:
#   - "BC Database" is in the TCF, NOT in the TBC
#   - "BC Headers" does NOT appear in any real TBC file
#   - TBC only contains: Read GIS BC (and optionally Global Rainfall BC, Read GIS RF, Read GIS SA)
# ─────────────────────────────────────────────────────────────────────────────

def write_tbc(project_root, project_name, bc_entries):
    path = os.path.join(project_root, "model", f"{project_name}.tbc")
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")
    pname = project_name

    has_rainfall = any(bc.get("bc_type") == "rainfall" for bc in bc_entries)

    lines = [
        "! BOUNDARY CONDITION CONTROL FILE (.TBC) controls the 2D boundary conditions and any 1D/2D boundary links",
        f"! Project : {pname}",
        f"! Created : {ts}",
        "!",
        "",
        "! EXTERNAL BOUNDARIES",
        f"Read GIS BC == gis\\{pname}_2d_bc_L.shp                  ! Reads in 2D boundaries",
    ]

    if has_rainfall:
        rf_entries = [bc for bc in bc_entries if bc.get("bc_type") == "rainfall"]
        rf_names = [bc["name"] for bc in rf_entries]
        if rf_names:
            lines += ["", "! RAINFALL BOUNDARIES"]
            # Rainfall losses — must appear BEFORE the rainfall BC command
            il = bc_entries[0].get("rf_initial_loss", 0) if bc_entries else 0
            cl = bc_entries[0].get("rf_continuing_loss", 0) if bc_entries else 0
            # Get from cfg passed via bc_entries (set in generate_project)
            if not il:
                il = 0
            if not cl:
                cl = 0
            if il and il > 0:
                lines.append(f"Global Rainfall Initial Loss == {il}        ! Initial loss in mm before runoff begins")
            if cl and cl > 0:
                lines.append(
                    f"Global Rainfall Continuing Loss == {cl}     ! Continuing loss rate in mm/hr during event")
            # Spatially varying RF layer if digitised
            rf_shp = os.path.join(project_root, "model", "gis", f"{pname}_2d_rf_R.shp")
            if os.path.isfile(rf_shp):
                lines += [
                    f"Read GIS RF == gis\\{pname}_2d_rf_R.shp          ! Spatially varying rainfall zone polygons",
                    "! Note: Each polygon Name must match a rainfall BC name in bc_dbase.csv",
                ]
            else:
                lines += [
                    f"Global Rainfall BC == {rf_names[0]}              ! Apply rainfall uniformly to entire 2D domain",
                    "! Tip: To apply spatially varying rainfall, digitise 2d_rf_R.shp in Step 3",
                ]

    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    return path


# ─────────────────────────────────────────────────────────────────────────────
# BATCH RUN SCRIPT
# ─────────────────────────────────────────────────────────────────────────────

def write_bat_script(project_root, project_name, exe_path):
    path = os.path.join(project_root, "runs", "_run_model.bat")
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")

    # Bat must cd into runs\ so all relative paths work correctly.
    # TUFLOW resolves Log Folder == log relative to the TCF location (runs\).
    # So runs\log\ must exist before TUFLOW starts.
    results_dir = f"..\\results\\{project_name}\\"
    check_dir = f"..\\check\\{project_name}\\"

    script = (
        f"@echo off\n"
        f"title TUFLOW - {project_name}\n"
        f"\n"
        f"REM ─── Change to the folder containing this bat file ───────────────\n"
        f"cd /d \"%~dp0\"\n"
        f"\n"
        f"echo ============================================================\n"
        f"echo   TUFLOW Project: {project_name}\n"
        f"echo   Generated:      {ts}\n"
        f"echo   TCF:            %~dp0{project_name}.tcf\n"
        f"echo ============================================================\n"
        f"echo.\n"
        f"\n"
        f"set EXE=\"{exe_path}\"\n"
        f"set TCF={project_name}.tcf\n"
        f"\n"
        f"REM ─── Create output folders (TUFLOW will fail if they do not exist) ──\n"
        f"if not exist log\\           mkdir log\n"
        f"if not exist {results_dir}  mkdir {results_dir}\n"
        f"if not exist {check_dir}    mkdir {check_dir}\n"
        f"echo Folders ready.\n"
        f"echo.\n"
        f"\n"
        f"REM ─── Step 1: Test mode  (-t flag) ────────────────────────────────\n"
        f"echo [1/2] TEST MODE  (validates all files — no simulation) ...\n"
        f"echo.\n"
        f"%EXE% -t %TCF%\n"
        f"set TEST_EXIT=%errorlevel%\n"
        f"\n"
        f"echo.\n"
        f"if %TEST_EXIT% geq 2 (\n"
        f"    echo *** TEST FAILED  (exit %TEST_EXIT%) ***\n"
        f"    echo Errors were found. Fix them before running.\n"
        f"    echo Open log\\{project_name}.tlf to see details.\n"
        f"    pause\n"
        f"    exit /b %TEST_EXIT%\n"
        f")\n"
        f"\n"
        f"if %TEST_EXIT% equ 0 (\n"
        f"    echo [TEST PASSED]  Clean — no errors or warnings.\n"
        f") else (\n"
        f"    echo [TEST PASSED with WARNINGS]  Check log\\{project_name}.tlf for details.\n"
        f")\n"
        f"echo.\n"
        f"\n"
        f"REM ─── Step 2: Full simulation ──────────────────────────────────────\n"
        f"echo [2/2] FULL SIMULATION  (press Ctrl+C to cancel) ...\n"
        f"echo       Results will be in: {results_dir}\n"
        f"echo.\n"
        f"pause\n"
        f"\n"
        f"%EXE% -b %TCF%\n"
        f"set SIM_EXIT=%errorlevel%\n"
        f"\n"
        f"echo.\n"
        f"if %SIM_EXIT% equ 0 (\n"
        f"    echo ============================================================\n"
        f"    echo  SIMULATION COMPLETE  (exit 0)\n"
        f"    echo  Results: {results_dir}\n"
        f"    echo ============================================================\n"
        f") else (\n"
        f"    echo ============================================================\n"
        f"    echo  SIMULATION FINISHED  (exit %SIM_EXIT%)\n"
        f"    echo  Check log\\{project_name}.tlf for errors or warnings.\n"
        f"    echo ============================================================\n"
        f")\n"
        f"pause\n"
    )

    with open(path, "w", encoding="utf-8") as f:
        f.write(script)
    return path


# ─────────────────────────────────────────────────────────────────────────────
# QGIS LAYER CREATOR SCRIPT
# ─────────────────────────────────────────────────────────────────────────────

def write_qgis_layer_script(project_root, project_name, crs_epsg):
    crs_str = f"EPSG:{crs_epsg}" if crs_epsg else "EPSG:4326"
    gis_dir = os.path.join(project_root, "model", "gis").replace("\\", "/")
    path = os.path.join(project_root, "model", "gis", "create_layers.py")
    ts = datetime.now().strftime("%Y-%m-%d %H:%M")

    blocks = []
    for layer_key, spec in GIS_LAYER_SPECS.items():
        geom = spec["geom"]
        r, g, b = spec["colour"]
        # Shapefile name uses project prefix: <name>_2d_loc_L.shp
        shp_name = f"{project_name}_{layer_key}"
        field_lines = ""
        for fname, ftype in spec["fields"]:
            qt = "QVariant.Int" if ftype == "Integer" else (
                "QVariant.Double" if ftype == "Double" else "QVariant.String")
            field_lines += f"    lyr.dataProvider().addAttributes([QgsField('{fname}', {qt})])\n"
            field_lines += "    lyr.updateFields()\n"

        blocks.append(
            f"\n# {shp_name}.shp - {spec['purpose']}\n"
            f"lyr = QgsVectorLayer('{geom}?crs={crs_str}', '{shp_name}', 'memory')\n"
            f"{field_lines}"
            f"sym = lyr.renderer().symbol()\n"
            f"sym.setColor(QColor({r}, {g}, {b}))\n"
            f"sym.setOpacity(0.55)\n"
            f"QgsProject.instance().addMapLayer(lyr)\n"
            f"err = QgsVectorFileWriter.writeAsVectorFormat(\n"
            f"    lyr, r'{gis_dir}/{shp_name}.shp', 'UTF-8',\n"
            f"    QgsCoordinateReferenceSystem('{crs_str}'), 'ESRI Shapefile')\n"
            f"print(f'  Created: {shp_name}.shp  ({{err[0]}})')\n"
        )

    script = (
        f"# TUFLOW Project Maker - Auto-Create GIS Layers\n"
        f"# Project: {project_name}  |  {ts}\n"
        f"# CRS: {crs_str}\n"
        f"#\n"
        f"# HOW TO RUN:\n"
        f"#   1. Open QGIS\n"
        f"#   2. Plugins -> Python Console -> Show Editor\n"
        f"#   3. Open this file and click Run (green play button)\n"
        f"#\n"
        f"from qgis.core import (\n"
        f"    QgsVectorLayer, QgsVectorFileWriter, QgsField,\n"
        f"    QgsProject, QgsCoordinateReferenceSystem,\n"
        f")\n"
        f"from qgis.PyQt.QtCore import QVariant\n"
        f"from qgis.PyQt.QtGui import QColor\n"
        f"\n"
        f"print('Creating TUFLOW GIS layers for: {project_name}')\n"
        f"print('Output: {gis_dir}')\n"
        f"print()\n"
        + "".join(blocks) +
        f"\n"
        f"print()\n"
        f"print('All layers created and added to QGIS.')\n"
        f"print()\n"
        f"print('NEXT STEPS - digitise each layer:')\n"
        f"print('  2d_loc_{project_name}_L   : draw 2-point line. Point1=grid origin, Point2=east direction')\n"
        f"print('  2d_code_{project_name}_R  : draw polygon around flood area, set Code=1')\n"
        f"print('  2d_mat_{project_name}_R   : draw land-use zones, set Mat_ID for each')\n"
        f"print('  2d_bc_{project_name}_L    : draw inflow/outflow lines, set Type and Name')\n"
        f"print('  2d_po_{project_name}_P    : optional - click point output locations')\n"
        f"print()\n"
        f"print('See wiki.tuflow.com for detailed guidance.')\n"
    )

    with open(path, "w", encoding="utf-8") as f:
        f.write(script)
    return path


def write_gis_readme(project_root, project_name):
    path = os.path.join(project_root, "model", "gis", "README_GIS_LAYERS.txt")
    ts = datetime.now().strftime("%Y-%m-%d")
    lines = [
        f"TUFLOW GIS Layers - {project_name}",
        "=" * 60,
        f"Generated by TUFLOW Project Maker  |  {ts}",
        "",
        "Run create_layers.py in QGIS Python Console to auto-create",
        "all layers with correct geometry type and attribute fields.",
        "Then digitise each layer as described below.",
        "",
    ]
    for lname, spec in GIS_LAYER_SPECS.items():
        lines += [
            "-" * 60,
            f"FILE   : {project_name.replace(' ', '_')}_{lname}.shp",
            f"TYPE   : {spec['geom']}",
            f"PURPOSE: {spec['purpose']}",
            f"NOTES  : {spec['notes']}",
        ]
        if spec["fields"]:
            lines.append("FIELDS :")
            for fn, ft in spec["fields"]:
                lines.append(f"         {fn} ({ft})")
        else:
            lines.append("FIELDS : (none required - geometry only)")
        lines.append("")
    lines += [
        "=" * 60,
        "See wiki.tuflow.com for screenshots and detailed guidance.",
    ]
    with open(path, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    return path


# ─────────────────────────────────────────────────────────────────────────────
# PROJECTION FILE (placeholder .prj)
# ─────────────────────────────────────────────────────────────────────────────

def write_projection_placeholder(project_root, project_name, crs_epsg):
    """
    Write a placeholder projection.prj file.
    In practice the user should copy a real .prj from their GIS data.
    The TCF references this for SHP Projection.
    """
    path = os.path.join(project_root, "model", "gis", "projection.prj")
    crs = crs_epsg or "4326"
    with open(path, "w", encoding="utf-8") as f:
        f.write("! TUFLOW Projection file\n")
        f.write(f"! Replace this file with a real .prj matching EPSG:{crs}\n")
        f.write("! Copy from your DEM or GIS data, or export from QGIS:\n")
        f.write("!   In QGIS: right-click a layer -> Export -> Save As -> select CRS -> save .prj only\n")
    return path


# ─────────────────────────────────────────────────────────────────────────────
# MASTER GENERATOR
# ─────────────────────────────────────────────────────────────────────────────

def generate_project(config):
    """
    Build the entire project from config dict (from wizard pages).
    Returns {"success": bool, "files": [(label, path), ...], "errors": [str]}
    """
    files = []
    errors = []

    root = config["project_root"]
    name = config["project_name"]

    try:
        # 1 - Folder tree
        create_folder_structure(root)
        files.append(("Folder structure", root))

        # 2 - DEM
        dem_name = "DEM.tif"
        dem_src = config.get("dem_source_path", "")
        if dem_src and os.path.isfile(dem_src):
            try:
                dem_path, dem_name, dem_warn = import_dem(dem_src, root)
                files.append(("DEM", dem_path))
                if dem_warn:
                    errors.append(f"WARNING: DEM: {dem_warn}")
            except Exception as dem_err:
                errors.append(f"WARNING: DEM copy failed — {dem_err}")
        elif dem_src:
            errors.append(f"WARNING: DEM source not found: {dem_src}")

        # Ensure runs/log folder exists — TUFLOW writes .tlf here
        log_dir = os.path.join(root, "runs", "log")
        os.makedirs(log_dir, exist_ok=True)
        files.append(("runs/log/ (TUFLOW log folder)", log_dir))

        # 3 - materials.csv  (correct header: "Material ID,Manning's n,...")
        mat_ids = config.get("material_ids", [1, 3, 4, 5])
        n_overrides = config.get("n_overrides", {})
        p = write_materials_csv(root, mat_ids, n_overrides)
        files.append(("materials.csv", p))

        # 4 - BC time-series CSVs + bc_dbase.csv
        bc_entries = config.get("bc_entries", [])
        bc_db_rows = []
        # End time in hours -> convert to seconds for duration
        end_hr = config.get("end_time", 3)
        start_hr = config.get("start_time", 0)
        duration_s = int((end_hr - start_hr) * 3600)

        rf_il = config.get("rf_initial_loss", 0.0)
        rf_cl = config.get("rf_continuing_loss", 0.0)

        for bc in bc_entries:
            bc_type = bc.get("bc_type", "flow")
            bc_name = bc.get("name", "BC_01").strip()
            # Embed losses into each rainfall BC so write_tbc can access them
            bc["rf_initial_loss"] = rf_il
            bc["rf_continuing_loss"] = rf_cl

            if bc_type == "flow":
                p = write_flow_csv(root, bc_name, duration_s, bc.get("peak_flow", 10.0))
                bc_db_rows.append({
                    "name": bc_name,
                    "source": f"{bc_name}.csv",
                    "col1": "inflow_time_hr",
                    "col2": bc_name,
                })

            elif bc_type == "wl":
                p = write_wl_csv(root, bc_name, bc.get("wl_value", 0.5))
                bc_db_rows.append({
                    "name": bc_name,
                    "source": f"{bc_name}.csv",
                    "col1": "inflow_time_hr",
                    "col2": "Water Level (m RL)",
                })

            elif bc_type == "rainfall":
                p = write_rainfall_csv(root, bc_name, duration_s, bc.get("peak_intensity", 20.0))
                bc_db_rows.append({
                    "name": bc_name,
                    "source": f"{bc_name}.csv",
                    "col1": "inflow_time_hr",
                    "col2": bc_name,
                })
            else:
                continue

            files.append((f"BC: {bc_name}", p))

        p = write_bc_dbase(root, bc_db_rows)
        files.append(("bc_dbase.csv", p))

        # 5 - TCF  (Tutorial Model, Output Folder, BC Control File, Read Materials File, etc.)
        sim_cfg = {
            "demo_mode": config.get("demo_mode", True),
            "solution_scheme": config.get("solution_scheme", "HPC"),
            "hardware": config.get("hardware", "CPU"),
            "sgs": config.get("sgs", True),
            "sgs_sample_target_distance": config.get("sgs_sample_target_distance", 0.5),
            "timestep": config.get("timestep", 1),
            "timestep_maximum": config.get("timestep_maximum", 2.5),
            "start_time": config.get("start_time", 0),
            "end_time": config.get("end_time", 3),
            "set_iwl": config.get("set_iwl", ""),
            "log_folder": "log",
            "write_check_files": config.get("write_check_files", True),
            "map_output_types": config.get("map_output_types", "h V d z0"),
            "map_output_interval": config.get("map_output_interval", 300),
            "tif_output_types": config.get("tif_output_types", "h"),
            "point_output": config.get("point_output", False),
            "dem_name": dem_name,
        }
        p = write_tcf(root, name, sim_cfg)
        files.append(("TCF", p))

        # 6 - TGC  (Read GIS Location — NOT Origin/Orientation)
        grid_cfg = {
            "cell_size": config.get("cell_size", 5),
            "grid_x": config.get("grid_x", 1000),
            "grid_y": config.get("grid_y", 1000),
            "dem_name": dem_name,
        }
        p = write_tgc(root, name, grid_cfg)
        files.append(("TGC", p))

        # 7 - TBC  (Read GIS BC only — no BC Database, no BC Headers)
        p = write_tbc(root, name, bc_entries)
        files.append(("TBC", p))

        # 8 - Batch script
        exe = config.get("tuflow_exe", r"C:\TUFLOW\Releases\2025-0-AE\TUFLOW_iSP_w64.exe")
        p = write_bat_script(root, name, exe)
        files.append(("_run_model.bat", p))

        # 9 - GIS layer creator + README
        crs = config.get("crs_epsg")
        p = write_qgis_layer_script(root, name, crs)
        files.append(("create_layers.py", p))

        p = write_gis_readme(root, name)
        files.append(("README_GIS_LAYERS.txt", p))

        # 10 - Projection placeholder
        p = write_projection_placeholder(root, name, crs)
        files.append(("projection.prj (placeholder)", p))

    except Exception as exc:
        import traceback
        errors.append(str(exc))
        errors.append(traceback.format_exc())
        return {"success": False, "files": files, "errors": errors}

    # Warnings (non-fatal issues) are kept in errors list but success=True
    warnings = [e for e in errors if e.startswith("DEM FORMAT WARNING")]
    hard_errors = [e for e in errors if not e.startswith("DEM FORMAT WARNING")]
    if hard_errors:
        return {"success": False, "files": files, "errors": errors}
    return {"success": True, "files": files, "errors": warnings}
