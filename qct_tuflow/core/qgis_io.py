# -*- coding: utf-8 -*-
"""
qgis_io.py - QCT TUFLOW Manager: QGIS project helpers without widgets.

Reads shapefile attribute names, sets the project CRS and writes the
model's own QGIS project file (.qgz) with the DEM and TUFLOW layers.
"""

import logging
import os

_LOG = logging.getLogger(__name__)


def read_dbf_names(shp_path):
    """Read the 'Name' field values from a shapefile's .dbf sidecar file."""
    dbf_path = shp_path[:-4] + ".dbf"
    if not os.path.isfile(dbf_path):
        dbf_path = shp_path[:-4] + ".DBF"
    if not os.path.isfile(dbf_path):
        return set()
    names = set()
    try:
        with open(dbf_path, "rb") as f:
            raw = f.read()
        if len(raw) < 32:
            return names
        n_records = int.from_bytes(raw[4:8], "little")
        header_sz = int.from_bytes(raw[8:10], "little")
        record_sz = int.from_bytes(raw[10:12], "little")
        fields = []
        pos = 32
        while pos + 32 <= header_sz:
            if raw[pos] == 0x0D:
                break
            fname = raw[pos:pos + 11].split(b"\x00")[0].decode("ascii", "replace").strip()
            flen = raw[pos + 16]
            fields.append((fname, flen))
            pos += 32
        field_offset = 1
        name_offset = -1
        name_len = 0
        for fname, flen in fields:
            if fname.upper() == "NAME":
                name_offset = field_offset
                name_len = flen
                break
            field_offset += flen
        if name_offset < 0 or name_len == 0:
            return names
        for i in range(n_records):
            start = header_sz + i * record_sz
            if start + name_offset + name_len > len(raw):
                break
            val = raw[start + name_offset: start + name_offset + name_len]
            val = val.rstrip(b" \x00").decode("utf-8", "replace").strip()
            if val:
                names.add(val)
    except Exception:
        _LOG.debug("Ignored error", exc_info=True)
    return names


def apply_crs_to_qgis(crs_epsg):
    """Set the current QGIS project CRS to the given EPSG code."""
    if not crs_epsg:
        return
    try:
        from qgis.core import QgsProject, QgsCoordinateReferenceSystem
        crs = QgsCoordinateReferenceSystem(f"EPSG:{crs_epsg}")
        if crs.isValid():
            QgsProject.instance().setCrs(crs)
    except Exception:
        _LOG.debug("Ignored error", exc_info=True)


def make_qgz(qgz_path, project_root, project_name, cfg):
    """
    Create a QGIS .qgz project file with all shapefiles and DEM loaded.
    Uses a standalone QgsProject so the main QGIS project is not disturbed.
    Each TUFLOW project links to exactly one .qgz: model/gis/<name>.qgz
    """
    try:
        from qgis.core import (QgsProject, QgsVectorLayer, QgsRasterLayer,
                               QgsCoordinateReferenceSystem)
        from qgis.PyQt.QtGui import QColor

        proj = QgsProject()

        crs_epsg = cfg.get("crs_epsg")
        if crs_epsg:
            crs = QgsCoordinateReferenceSystem(f"EPSG:{crs_epsg}")
            if crs.isValid():
                proj.setCrs(crs)

        proj.setTitle(project_name)
        gis_dir = os.path.join(project_root, "model", "gis")
        os.makedirs(gis_dir, exist_ok=True)

        # DEM (bottom layer)
        dem_name = cfg.get("dem_name", "DEM.tif")
        dem_path = os.path.join(project_root, "model", "grid", dem_name)
        if os.path.isfile(dem_path):
            dl = QgsRasterLayer(dem_path, "DEM", "gdal")
            if dl.isValid():
                proj.addMapLayer(dl, True)

        # Shapefiles (bottom to top rendering)
        layer_styles = [
            ("2d_mat_R", "#148F77", 0.45),
            ("2d_code_R", "#2E86C1", 0.25),
            ("2d_bc_L", "#E74C3C", 0.85),
            ("2d_loc_L", "#F5B041", 0.90),
            ("2d_po_P", "#8E44AD", 0.90),
        ]
        for key, colour, opacity in layer_styles:
            shp = os.path.join(gis_dir, f"{key}.shp")
            if os.path.isfile(shp):
                lyr = QgsVectorLayer(shp, key, "ogr")
                if lyr.isValid():
                    try:
                        sym = lyr.renderer().symbol()
                        sym.setColor(QColor(colour))
                        sym.setOpacity(opacity)
                    except Exception:
                        _LOG.debug("Ignored error", exc_info=True)
                    proj.addMapLayer(lyr, True)

        # Write the .qgz file
        ok = proj.write(qgz_path)
        return qgz_path if ok else None

    except Exception:
        return None
