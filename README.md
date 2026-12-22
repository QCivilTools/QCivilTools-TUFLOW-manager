# QCT TUFLOW Manager

Part of **QCivilTools (QCT)**, free QGIS plugins for civil and hydraulic
engineering design. After installation the tool is under
**QCivilTools > TUFLOW Manager** and on the QCivilTools toolbar.

QCT TUFLOW Manager builds a ready-to-run TUFLOW HPC 2D flood model in eight
steps, in one window that keeps the QGIS map usable.

## Model Builder

- **New Project** creates the TUFLOW folder tree (`runs`, `model/gis`,
  `model/grid`, `bc_dbase`, `results`, `check`), a QGIS project
  `model/gis/<name>.qgz` and a settings file `<name>.tpmaker`.
  **Open Project** continues a saved project; **Save** stores the settings.
1. **Project**: active project, model CRS, folder tree, TUFLOW exe.
2. **Import DEM**: pick a GeoTIFF, load and zoom to it; warning for tiled
   GeoTIFFs that TUFLOW cannot read.
3. **GIS Layers**: create `2d_loc_L`, `2d_code_R`, `2d_mat_R`, `2d_bc_L`
   and optional `2d_rf_R` and `2d_po_P`, digitise them in QGIS and save them
   as shapefiles with only the TUFLOW fields.
4. **CSV Files**: `materials.csv` (16 land uses, editable Manning's n);
   flow, water level and rainfall boundaries with `bc_dbase.csv`.
5. **Grid & Sim**: tutorial (licence-free) mode, end time, scheme,
   timesteps, CPU or GPU, cell size, grid extent, map outputs.
6. **Control Files**: preview, edit and save the `.tcf`, `.tgc`, `.tbc`.
7. **File Editor**: edit and save every project file.
8. **Run & Log**: generate all files, pre-run checks, TUFLOW test mode and
   full run with live output, stop, and a `.tlf` log viewer.

## Log, Help and About

- **Log** tab: every action, result, warning and error with the time and
  level (INFO, WARNING, ERROR); Clear, Copy and Save.
- **Help** panel on the right follows the selected tab and step; the tick
  box at the bottom hides it.
- **About** tab: the list of QCivilTools tools with the installed and newest
  versions. It can install and update QCivilTools tools from their
  QCivilTools pages on GitHub; it always asks first, downloads over HTTPS
  from GitHub only, keeps the replaced copy as a backup and never installs
  Python packages.

When you close the window you can save the project settings and choose to
keep or remove the layers the tool added. The next open starts fresh.

## Requirements

- QGIS 3.16 to 4.x.
- TUFLOW is not included: install and license it from TUFLOW Products
  (tutorial models run without a licence). Runs use Windows batch files, so
  running needs Windows; building the model works on any system.

## Install

Latest version: **0.0.1** (test version):
[QCT-TUFLOW-Manager-0_0_1.zip](https://github.com/QCivilTools/QCivilTools-TUFLOW-manager/raw/main/QCT-TUFLOW-Manager-0_0_1.zip)

Download the ZIP and use QGIS
**Plugins > Manage and Install Plugins > Install from ZIP**, or install it
from the About tab of any QCivilTools tool or the QCivilTools GitHub Plugin
Manager.

## Licence

GPL-3.0-or-later. Author: Dat Vu (datmast@gmail.com).
Source and issues: https://github.com/QCivilTools/QCivilTools-TUFLOW-manager
