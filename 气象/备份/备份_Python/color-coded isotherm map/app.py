from __future__ import annotations

import json
import math
import os
import uuid
import xml.etree.ElementTree as ET
from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from flask import Flask, jsonify, render_template, request, send_from_directory
from matplotlib.colors import BoundaryNorm, ListedColormap
from matplotlib.font_manager import FontProperties, fontManager
from matplotlib.path import Path as MplPath
from matplotlib.patches import PathPatch
from pykrige.ok import OrdinaryKriging
from shapely.geometry import MultiPolygon, Point, Polygon, box
from shapely.ops import unary_union
from shapely.prepared import prep


BASE_DIR = Path(__file__).resolve().parent
OUTPUT_DIR = BASE_DIR / "static" / "outputs"
OUTPUT_DIR.mkdir(parents=True, exist_ok=True)


def _font_search_dirs() -> list[Path]:
    """Return existing local font directories on Windows."""
    dirs = [Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"]
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        dirs.append(Path(local_app_data) / "Microsoft" / "Windows" / "Fonts")
    return [directory for directory in dirs if directory.is_dir()]


def _first_existing_font(filenames: list[str], extra_paths: list[Path] | None = None) -> Path | None:
    """Return the first existing font file matching the ordered candidate names."""
    search_dirs = _font_search_dirs()
    for name in filenames:
        for directory in search_dirs:
            candidate = directory / name
            if candidate.is_file():
                return candidate
    for candidate in extra_paths or []:
        if candidate.is_file():
            return candidate
    return None


def _static_noto_sans_sc(vf_path: Path) -> Path:
    """Instantiate a static Regular (wght=400) TTF from Noto Sans SC VF for Matplotlib.

    Matplotlib's FreeType backend ignores variable-font weight axes and renders
    NotoSansSC-VF at its default wght=100 (Thin) unless given a static instance.
    """
    cache_dir = BASE_DIR / ".font_cache"
    cached_path = cache_dir / "NotoSansSC-Regular.ttf"
    try:
        if cached_path.is_file() and cached_path.stat().st_mtime >= vf_path.stat().st_mtime:
            return cached_path
        from fontTools.ttLib import TTFont
        from fontTools.varLib.instancer import instantiateVariableFont

        cache_dir.mkdir(parents=True, exist_ok=True)
        static_font = instantiateVariableFont(TTFont(str(vf_path)), {"wght": 400})
        tmp_path = cache_dir / f"NotoSansSC-Regular-{os.getpid()}.tmp.ttf"
        static_font.save(str(tmp_path))
        tmp_path.replace(cached_path)
        return cached_path
    except Exception:
        return vf_path


def _register_font_if_needed(font_path: Path) -> None:
    """Ensure Matplotlib's font manager knows about a custom or cached font file."""
    resolved = str(font_path.resolve())
    if not any(str(Path(entry.fname).resolve()) == resolved for entry in fontManager.ttflist):
        fontManager.addfont(resolved)


def cjk_font_properties() -> FontProperties | None:
    """Return Google Noto Sans SC as the default CJK/result font, with fallbacks."""
    static_noto = _first_existing_font([
        "NotoSansSC-Regular.ttf",
        "NotoSansSC-Regular.otf",
        "NotoSansCJKsc-Regular.otf",
    ])
    if static_noto is not None:
        _register_font_if_needed(static_noto)
        return FontProperties(fname=str(static_noto))

    vf_noto = _first_existing_font([
        "NotoSansSC-VF.ttf",
        "NotoSansSC-VariableFont_wght.ttf",
    ])
    if vf_noto is not None:
        resolved_noto = _static_noto_sans_sc(vf_noto)
        _register_font_if_needed(resolved_noto)
        return FontProperties(fname=str(resolved_noto))

    for entry in fontManager.ttflist:
        if entry.name in {"Noto Sans SC", "Noto Sans CJK SC"}:
            return FontProperties(fname=entry.fname)

    fallback = _first_existing_font([
        "msyh.ttc",      # Microsoft YaHei
        "simhei.ttf",    # SimHei
        "simsun.ttc",    # SimSun
    ])
    return FontProperties(fname=str(fallback)) if fallback is not None else None


CJK_FONT = cjk_font_properties()
plt.rcParams["font.family"] = "sans-serif"
plt.rcParams["font.sans-serif"] = ["Noto Sans SC", "DejaVu Sans"]


def mongolian_font_properties() -> FontProperties | None:
    """Return a font with traditional Mongolian script glyphs, if available."""
    font_path = _first_existing_font([
        "NotoSansMongolian-Regular.ttf",
        "NotoSansMongolian-VF.ttf",
        "monbaiti.ttf",  # Mongolian Baiti fallback
    ])
    return FontProperties(fname=str(font_path)) if font_path is not None else None


MONGOLIAN_FONT = mongolian_font_properties()


def mongolian_cyrillic_font_properties() -> FontProperties | None:
    """Return a font that contains Mongolian Cyrillic Ө/ө and Ү/ү glyphs."""
    dejavu_sans = Path(matplotlib.get_data_path()) / "fonts" / "ttf" / "DejaVuSans.ttf"
    font_path = _first_existing_font(
        ["NotoSans-Regular.ttf"],
        extra_paths=[dejavu_sans],
    )
    if font_path is None:
        font_path = _first_existing_font([
            "arial.ttf",
            "segoeui.ttf",
            "tahoma.ttf",
        ])
    return FontProperties(fname=str(font_path)) if font_path is not None else None


MONGOLIAN_CYRILLIC_FONT = mongolian_cyrillic_font_properties()


def dot_name_font_properties(text: str) -> FontProperties | None:
    """Choose a font covering the Mongolian characters used in a dot name."""
    contains_mongolian_cyrillic = any(char in "ӨөҮү" for char in text)
    if contains_mongolian_cyrillic and MONGOLIAN_CYRILLIC_FONT:
        return MONGOLIAN_CYRILLIC_FONT

    contains_mongolian = any(
        0x1800 <= ord(char) <= 0x18AF or 0x11660 <= ord(char) <= 0x1167F
        for char in text
    )
    return MONGOLIAN_FONT if contains_mongolian and MONGOLIAN_FONT else CJK_FONT

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 80 * 1024 * 1024

TARGET_COLOR_STOPS = [
    (-74, "#ffffff"),
    (-73, "#ffffff"),
    (-72, "#ffffff"),
    (-71, "#ffffff"),
    (-70, "#ffffff"),
    (-69, "#ffffff"),
    (-68, "#ffffff"),
    (-67, "#ffffff"),
    (-66, "#ffffff"),
    (-65, "#ffffff"),
    (-64, "#ffffff"),
    (-63, "#ffffff"),
    (-62, "#ffffff"),
    (-61, "#ffffff"),
    (-60, "#ffffff"),
    (-59, "#ffffff"),
    (-58, "#ffffff"),
    (-57, "#ffffff"),
    (-56, "#ffffff"),
    (-55, "#ffffff"),
    (-54, "#ffffff"),
    (-53, "#ffffff"),
    (-52, "#ffffff"),
    (-51, "#ffffff"),
    (-50, "#ffffff"),
    (-49, "#ffffff"),
    (-48, "#ffffff"),
    (-47, "#ffffff"),
    (-46, "#ffffff"),
    (-45, "#ffffff"),
    (-44, "#ffffff"),
    (-43, "#ffffff"),
    (-42, "#ffffff"),
    (-41, "#ffffff"),
    (-40, "#ffffff"),
    (-39, "#fed4e7"),
    (-38, "#fca8cf"),
    (-37, "#fb7db6"),
    (-36, "#f9519e"),
    (-35, "#f72585"),
    (-34, "#ea238a"),
    (-33, "#dd208f"),
    (-32, "#d01d94"),
    (-31, "#c31a99"),
    (-30, "#b6189e"),
    (-29, "#a815a3"),
    (-28, "#9b12a8"),
    (-27, "#8d0fad"),
    (-26, "#800cb2"),
    (-25, "#730ab7"),
    (-24, "#670ab3"),
    (-23, "#5c0baf"),
    (-22, "#510bab"),
    (-21, "#460ca7"),
    (-20, "#3a0ca4"),
    (-19, "#3b15ab"),
    (-18, "#3c1eb3"),
    (-17, "#3d26ba"),
    (-16, "#3e2fc2"),
    (-15, "#4037c9"),
    (-14, "#4040d1"),
    (-13, "#4148d8"),
    (-12, "#4251e0"),
    (-11, "#4359e7"),
    (-10, "#4361ef"),
    (-9, "#446cef"),
    (-8, "#4576ef"),
    (-7, "#4681ef"),
    (-6, "#478bef"),
    (-5, "#4995f0"),
    (-4, "#49a0f0"),
    (-3, "#4aaaf0"),
    (-2, "#4bb5f0"),
    (-1, "#4cbff0"),
    (0, "#4cc9f0"),
    (1, "#6fcbd1"),
    (2, "#92cdb2"),
    (3, "#b5cf93"),
    (4, "#d8d174"),
    (5, "#d0ce6c"),
    (6, "#c7cb64"),
    (7, "#bfc85c"),
    (8, "#b6c454"),
    (9, "#acbd40"),
    (10, "#a2b52c"),
    (11, "#98ae18"),
    (12, "#8ea604"),
    (13, "#a8ac03"),
    (14, "#c2b102"),
    (15, "#dcb601"),
    (16, "#f5bb00"),
    (17, "#eea701"),
    (18, "#e69302"),
    (19, "#df7f03"),
    (20, "#d76a03"),
    (21, "#d15c03"),
    (22, "#cb4e02"),
    (23, "#c54001"),
    (24, "#bf3100"),
    (25, "#000000"),
    (26, "#000000"),
    (27, "#000000"),
    (28, "#000000"),
    (29, "#000000"),
    (30, "#000000"),
    (31, "#000000"),
    (32, "#000000"),
    (33, "#000000"),
    (34, "#000000"),
    (35, "#000000"),
    (36, "#000000"),
    (37, "#000000"),
    (38, "#000000"),
    (39, "#000000"),
    (40, "#000000"),
    (41, "#000000"),
    (42, "#000000"),
    (43, "#000000"),
    (44, "#000000"),
    (45, "#000000"),
    (46, "#000000"),
    (47, "#000000"),
    (48, "#000000"),
    (49, "#000000"),
    (50, "#000000"),
    (51, "#000000"),
    (52, "#000000"),
    (53, "#000000"),
    (54, "#000000"),
]


def target_color_rules() -> tuple[list[float], list[str], list[str]]:
    boundaries = [-75.0] + [float(stop) for stop, _ in TARGET_COLOR_STOPS]
    colors = [color for _, color in TARGET_COLOR_STOPS]
    labels = [f"{int(boundaries[index])} to {int(boundaries[index + 1])}" for index in range(len(colors))]
    return boundaries, colors, labels


def target_color_legend(boundaries: list[float], colors: list[str], labels: list[str]) -> list[dict[str, str]]:
    legend = [{"color": "#ffffff", "label": "<= -75", "range": "<= -75"}]
    legend.extend(
        {"color": colors[index], "label": labels[index], "range": labels[index]}
        for index in range(len(colors))
    )
    legend.append({"color": "#000000", "label": ">= 54", "range": ">= 54"})
    return legend


def read_excel_columns(file_storage) -> list[str]:
    excel = pd.ExcelFile(file_storage)
    df = excel.parse(excel.sheet_names[0], nrows=5)
    return [str(column) for column in df.columns]


def parse_coordinate_block(text: str) -> list[tuple[float, float]]:
    coordinates: list[tuple[float, float]] = []
    for token in text.replace("\n", " ").replace("\t", " ").split():
        parts = token.split(",")
        if len(parts) < 2:
            continue
        try:
            lon = float(parts[0])
            lat = float(parts[1])
        except ValueError:
            continue
        coordinates.append((lon, lat))
    return coordinates


def local_name(tag: str) -> str:
    return tag.rsplit("}", 1)[-1]


def descendants_named(element: ET.Element, name: str) -> list[ET.Element]:
    return [child for child in element.iter() if local_name(child.tag) == name]


def first_descendant_named(element: ET.Element, name: str) -> ET.Element | None:
    matches = descendants_named(element, name)
    return matches[0] if matches else None


def polygon_from_element(element: ET.Element) -> Polygon | MultiPolygon | None:
    outer_boundary = first_descendant_named(element, "outerBoundaryIs")
    if outer_boundary is None:
        return None
    outer = first_descendant_named(outer_boundary, "coordinates")
    if outer is None or not outer.text:
        return None

    outer_coords = parse_coordinate_block(outer.text)
    if len(outer_coords) < 4:
        return None

    holes: list[list[tuple[float, float]]] = []
    for inner_boundary in descendants_named(element, "innerBoundaryIs"):
        inner_coords = first_descendant_named(inner_boundary, "coordinates")
        if inner_coords is not None and inner_coords.text:
            hole_coords = parse_coordinate_block(inner_coords.text)
            if len(hole_coords) >= 4:
                holes.append(hole_coords)

    polygon = Polygon(outer_coords, holes)
    if not polygon.is_valid:
        polygon = polygon.buffer(0)
    return polygon if not polygon.is_empty else None


def parse_kml_boundaries(files) -> tuple[Polygon | MultiPolygon, list[Polygon | MultiPolygon]]:
    """Return (unioned boundary, list of individual province polygons)."""
    polygons: list[Polygon | MultiPolygon] = []

    for file_storage in files:
        tree = ET.parse(file_storage)
        root = tree.getroot()
        for polygon_element in descendants_named(root, "Polygon"):
            polygon = polygon_from_element(polygon_element)
            if polygon is not None:
                polygons.append(polygon)

    if not polygons:
        raise ValueError("No valid Polygon boundaries were found in the selected KML files.")

    unioned = unary_union(polygons)
    if unioned.is_empty:
        raise ValueError("The selected KML boundaries are empty after parsing.")
    return unioned, polygons


def dataframe_from_upload(
    file_storage,
    lat_col: str,
    lon_col: str,
    value_col: str,
    dot_name_col: str | None = None,
    main_dot_col: str | None = None,
    is_deduced_col: str | None = None,
) -> pd.DataFrame:
    df = pd.read_excel(file_storage)
    required = [lat_col, lon_col, value_col]
    missing = [column for column in required if column not in df.columns]
    if missing:
        raise ValueError(f"Missing required column(s): {', '.join(missing)}")

    if dot_name_col and dot_name_col not in df.columns:
        raise ValueError(f"Missing selected dot name column: {dot_name_col}")
    if main_dot_col and main_dot_col not in df.columns:
        raise ValueError(f"Missing selected Main Dot column: {main_dot_col}")
    if is_deduced_col and is_deduced_col not in df.columns:
        raise ValueError(f"Missing selected Is Deduced? column: {is_deduced_col}")

    data = df[required].rename(columns={lat_col: "lat", lon_col: "lon", value_col: "value"})
    if dot_name_col:
        data["dot_name"] = df[dot_name_col].fillna("").astype(str).str.strip()
    if main_dot_col:
        data["is_main_dot"] = df[main_dot_col].fillna("").astype(str).str.strip().ne("")
    if is_deduced_col:
        data["is_deduced"] = df[is_deduced_col].fillna("").astype(str).str.strip().ne("")
    data[["lat", "lon", "value"]] = data[["lat", "lon", "value"]].apply(
        pd.to_numeric, errors="coerce"
    )
    data.loc[~np.isfinite(data["value"]), "value"] = np.nan
    data = data.dropna(subset=["lat", "lon"])
    data = data[
        data["lat"].between(-90, 90)
        & data["lon"].between(-180, 180)
    ]
    if data["value"].notna().sum() < 4:
        raise ValueError("At least four valid latitude, longitude, and value rows are required for Kriging.")
    return data


def normalize_color_rules(raw_rules: str) -> tuple[list[float], list[str], list[str]]:
    rules = json.loads(raw_rules)
    cleaned = []
    for rule in rules:
        lower = float(rule["min"])
        upper = float(rule["max"])
        color = str(rule["color"])
        label = str(rule.get("label") or f"{lower:g} to {upper:g}")
        if not color.startswith("#") or len(color) not in (4, 7):
            raise ValueError(f"Invalid color value: {color}")
        if upper <= lower:
            raise ValueError("Each color rule maximum must be greater than its minimum.")
        cleaned.append((lower, upper, color, label))

    cleaned.sort(key=lambda item: item[0])
    if len(cleaned) < 2:
        raise ValueError("Please provide at least two color rules.")

    boundaries = [cleaned[0][0]]
    colors: list[str] = []
    labels: list[str] = []
    for lower, upper, color, label in cleaned:
        if not math.isclose(lower, boundaries[-1], rel_tol=0, abs_tol=1e-9):
            raise ValueError("Color rules must be continuous with no gaps or overlaps.")
        boundaries.append(upper)
        colors.append(color)
        labels.append(label)
    return boundaries, colors, labels


def make_grid(bounds: tuple[float, float, float, float], point_count: int = 300) -> tuple[np.ndarray, np.ndarray]:
    min_lon, min_lat, max_lon, max_lat = bounds
    width = max_lon - min_lon
    height = max_lat - min_lat
    if width <= 0 or height <= 0:
        raise ValueError("KML boundary extent is invalid.")

    if width >= height:
        nx = point_count
        ny = max(40, int(point_count * height / width))
    else:
        ny = point_count
        nx = max(40, int(point_count * width / height))

    return np.linspace(min_lon, max_lon, nx), np.linspace(min_lat, max_lat, ny)


def kriging_surface(
    data: pd.DataFrame,
    grid_lon: np.ndarray,
    grid_lat: np.ndarray,
    mode: str = "mean",
) -> np.ndarray:
    """Interpolate station values onto a regular grid using Ordinary Kriging.

    Parameters
    ----------
    mode : {"mean", "low", "high"}
        Controls how the surface is corrected where Kriging smoothing causes it
        to deviate significantly from the source station values.

        ``"mean"``
            Pure Kriging — no correction applied.  Smoothing is maximal.  Best
            for daily-mean or normal temperature maps where isolated cold
            mountain stations should not dominate their neighbourhood.

        ``"low"``
            Cold-biased correction.  Where a station's exact minimum is colder
            than the Kriging estimate, a smooth Gaussian correction (σ ≈ 2°)
            is blended in so the coldest recorded value always appears on the
            map.  Warm corrections are suppressed wherever cold ones are active.
            Designed for all-time or seasonal *minimum* temperature maps.

        ``"high"``
            Warm-biased correction — the mirror of ``"low"``.  Where a
            station's maximum exceeds the Kriging estimate, that extreme is
            blended back in.  Cold corrections are suppressed wherever warm ones
            are active.  Designed for all-time or seasonal *maximum*
            temperature maps.
    """
    # Deduplicate stations at identical coordinates to prevent singular matrix errors
    deduped = (
        data
        .assign(_lon_r=data["lon"].round(6), _lat_r=data["lat"].round(6))
        .groupby(["_lon_r", "_lat_r"], as_index=False)
        .agg(lon=("lon", "mean"), lat=("lat", "mean"), value=("value", "mean"))
    )

    # Basic, smooth Kriging configuration
    kriging = OrdinaryKriging(
        deduped["lon"].to_numpy(),
        deduped["lat"].to_numpy(),
        deduped["value"].to_numpy(),
        variogram_model="spherical",
        nlags=20,
        verbose=False,
        enable_plotting=False,
    )

    values, _ = kriging.execute("grid", grid_lon, grid_lat)
    values = np.asarray(values, dtype=float)

    if mode == "mean":
        # No correction — return the smooth Kriging surface as-is.
        return values

    # --- Smooth correction pass (used by "low" and "high" modes) ---
    # For every station where the interpolated surface misses the exact value by
    # more than 0.5 units, inject a radial Gaussian correction (sigma ≈ 2°)
    # centred on that station.  The correction delta decays smoothly to zero at
    # the edges so the contour lines remain perfectly smooth with no pixel
    # artefacts.
    #
    # Accumulation rule: cold deltas and warm deltas are collected independently
    # (each cell keeps the most-extreme value seen across all stations).
    # When combining:
    #   "low"  mode → cold wins; warm is suppressed where cold is active.
    #   "high" mode → warm wins; cold is suppressed where warm is active.
    lon_step = float(grid_lon[1] - grid_lon[0])
    lat_step = float(grid_lat[1] - grid_lat[0])
    sigma_deg = 2.0            # correction radius ≈ 200 km — wide enough to be smooth
    sigma_lon_cells = sigma_deg / lon_step
    sigma_lat_cells = sigma_deg / lat_step

    lon_grid, lat_grid = np.meshgrid(grid_lon, grid_lat)

    max_cold_delta = np.zeros_like(values)   # most-negative delta (colder than Kriging)
    max_warm_delta = np.zeros_like(values)   # most-positive  delta (warmer than Kriging)

    for _, row in deduped.iterrows():
        lat_idx = int(np.argmin(np.abs(grid_lat - row["lat"])))
        lon_idx = int(np.argmin(np.abs(grid_lon - row["lon"])))
        diff = float(row["value"]) - values[lat_idx, lon_idx]

        if abs(diff) <= 0.5:
            continue

        # Gaussian weight field centred on this station
        dist_lon = (lon_grid - row["lon"]) / lon_step
        dist_lat = (lat_grid - row["lat"]) / lat_step
        gauss = np.exp(-0.5 * ((dist_lon / sigma_lon_cells) ** 2 +
                                (dist_lat / sigma_lat_cells) ** 2))
        center_val = gauss[lat_idx, lon_idx]
        if abs(center_val) < 1e-12:
            continue

        # delta field: equals diff at the station centre, decays outward
        delta = diff * gauss / center_val

        if diff < 0:
            max_cold_delta = np.minimum(max_cold_delta, delta)
        else:
            max_warm_delta = np.maximum(max_warm_delta, delta)

    has_cold = max_cold_delta < 0
    has_warm = max_warm_delta > 0

    if mode == "low":
        # Cold corrections win; apply warm only where cold is absent
        values[has_cold] += max_cold_delta[has_cold]
        values[has_warm & ~has_cold] += max_warm_delta[has_warm & ~has_cold]
    else:  # mode == "high"
        # Warm corrections win; apply cold only where warm is absent
        values[has_warm] += max_warm_delta[has_warm]
        values[has_cold & ~has_warm] += max_cold_delta[has_cold & ~has_warm]

    return values


def clip_surface_to_boundary(surface: np.ndarray, grid_lon: np.ndarray, grid_lat: np.ndarray, boundary) -> np.ma.MaskedArray:
    prepared = prep(boundary)
    mask = np.ones(surface.shape, dtype=bool)
    for row_index, lat in enumerate(grid_lat):
        for col_index, lon in enumerate(grid_lon):
            point = Point(float(lon), float(lat))
            mask[row_index, col_index] = not prepared.contains(point) and not prepared.touches(point)
    return np.ma.array(surface, mask=mask)


MIN_OUTLINE_AREA_RATIO = 0.00002


def is_visible_outline_part(area: float, total_area: float) -> bool:
    return total_area <= 0 or (area / total_area) >= MIN_OUTLINE_AREA_RATIO


def orthographic_project(lon, lat, center_lon: float, center_lat: float):
    lon_rad = np.radians(lon)
    lat_rad = np.radians(lat)
    center_lon_rad = math.radians(center_lon)
    center_lat_rad = math.radians(center_lat)
    delta_lon = lon_rad - center_lon_rad
    x = np.cos(lat_rad) * np.sin(delta_lon)
    y = (
        math.cos(center_lat_rad) * np.sin(lat_rad)
        - math.sin(center_lat_rad) * np.cos(lat_rad) * np.cos(delta_lon)
    )
    return x, y


def projection_center(boundary) -> tuple[float, float]:
    point = boundary.representative_point()
    return float(point.x), float(point.y)


def projected_ring_parts(coordinates, center_lon: float, center_lat: float) -> tuple[list[tuple[float, float]], list[int]]:
    vertices = list(coordinates)
    if not vertices:
        return [], []
    if vertices[0] != vertices[-1]:
        vertices.append(vertices[0])

    lon = np.array([vertex[0] for vertex in vertices], dtype=float)
    lat = np.array([vertex[1] for vertex in vertices], dtype=float)
    x, y = orthographic_project(lon, lat, center_lon, center_lat)
    projected_vertices = list(zip(x.tolist(), y.tolist()))
    codes = [MplPath.MOVETO] + [MplPath.LINETO] * (len(projected_vertices) - 2) + [MplPath.CLOSEPOLY]
    return projected_vertices, codes


def draw_boundary_outline(ax, boundary, center_lon: float, center_lat: float) -> None:
    total_area = float(boundary.area)
    polygons = list(boundary.geoms) if isinstance(boundary, MultiPolygon) else [boundary]
    for polygon in polygons:
        if not is_visible_outline_part(float(polygon.area), total_area):
            continue
        exterior_lon, exterior_lat = polygon.exterior.xy
        exterior_x, exterior_y = orthographic_project(exterior_lon, exterior_lat, center_lon, center_lat)
        ax.plot(exterior_x, exterior_y, color="#1f2937", linewidth=1.1, antialiased=True)


def draw_province_borders(
    ax,
    province_polygons: list,
    center_lon: float,
    center_lat: float,
    clip_patch: PathPatch | None = None,
) -> None:
    """Draw individual province borders as dotted dark-grey lines."""
    for geom in province_polygons:
        polys = list(geom.geoms) if isinstance(geom, MultiPolygon) else [geom]
        for polygon in polys:
            exterior_lon, exterior_lat = polygon.exterior.xy
            exterior_x, exterior_y = orthographic_project(
                np.array(exterior_lon), np.array(exterior_lat), center_lon, center_lat
            )
            line, = ax.plot(
                exterior_x, exterior_y, color="#b0b0b0", linewidth=0.6,
                linestyle="solid", antialiased=True,
            )
            if clip_patch is not None:
                line.set_clip_path(clip_patch)


def ring_to_path_parts(coordinates) -> tuple[list[tuple[float, float]], list[int]]:
    vertices = list(coordinates)
    if not vertices:
        return [], []
    if vertices[0] != vertices[-1]:
        vertices.append(vertices[0])
    codes = [MplPath.MOVETO] + [MplPath.LINETO] * (len(vertices) - 2) + [MplPath.CLOSEPOLY]
    return vertices, codes


def boundary_clip_patch(boundary, center_lon: float, center_lat: float) -> PathPatch:
    vertices: list[tuple[float, float]] = []
    codes: list[int] = []
    total_area = float(boundary.area)
    polygons = list(boundary.geoms) if isinstance(boundary, MultiPolygon) else [boundary]

    for polygon in polygons:
        if not is_visible_outline_part(float(polygon.area), total_area):
            continue
        ring_vertices, ring_codes = projected_ring_parts(polygon.exterior.coords, center_lon, center_lat)
        vertices.extend(ring_vertices)
        codes.extend(ring_codes)

    return PathPatch(MplPath(vertices, codes), facecolor="none", edgecolor="none", antialiased=True)


def get_merged_intervals(intervals: list[tuple[float, float]]) -> list[tuple[float, float]]:
    if not intervals:
        return []
    intervals.sort(key=lambda x: x[0])
    merged = [intervals[0]]
    for current in intervals[1:]:
        previous = merged[-1]
        if current[0] <= previous[1] + 1e-9:
            merged[-1] = (previous[0], max(previous[1], current[1]))
        else:
            merged.append(current)
    return merged


def save_surface_image(
    surface: np.ndarray,
    grid_lon: np.ndarray,
    grid_lat: np.ndarray,
    boundary,
    boundaries: list[float],
    colors: list[str],
    province_polygons: list | None = None,
    under_color: str = "#ffffff",
    over_color: str = "#000000",
    value_levels: list[int] | None = None,
    extra_lats: list[float] | None = None,
    extra_lons: list[float] | None = None,
    coordinate_data: pd.DataFrame | None = None,
    dot_name_font_size: float = 24,
    isotherm_label_font_size: float = 8,
    dot_text_position: str = "name-right-value-left",
) -> str:
    filename = f"isotherm-{uuid.uuid4().hex}.png"
    output_path = OUTPUT_DIR / filename

    center_lon, center_lat = projection_center(boundary)
    lon_mesh, lat_mesh = np.meshgrid(grid_lon, grid_lat)
    x_mesh, y_mesh = orthographic_project(lon_mesh, lat_mesh, center_lon, center_lat)
    clip_patch = boundary_clip_patch(boundary, center_lon, center_lat)
    clip_vertices = clip_patch.get_path().vertices
    if len(clip_vertices) == 0:
        raise ValueError("The selected KML boundaries could not be projected.")

    min_x, min_y = np.nanmin(clip_vertices, axis=0)
    max_x, max_y = np.nanmax(clip_vertices, axis=0)
    extent_width = max(max_x - min_x, 0.05)
    extent_height = max(max_y - min_y, 0.05)
    margin_x = extent_width * 0.05
    margin_y = extent_height * 0.05
    aspect = max(extent_width / extent_height, 0.2)
    width = 16
    height = min(max(width / aspect, 4), 20)

    fig, ax = plt.subplots(figsize=(width, height), dpi=150)
    ax.add_patch(clip_patch)
    cmap = ListedColormap(colors)
    cmap.set_under(under_color)
    cmap.set_over(over_color)
    # BoundaryNorm uses left-closed intervals [boundaries[i], boundaries[i+1]).
    # Our color rule defines RIGHT-closed intervals (prev, value].
    # Subtract a tiny epsilon so that a value exactly equal to an integer boundary
    # falls just below the edge — landing in the correct lower band.
    shifted_surface = surface - 1e-9

    norm = BoundaryNorm(boundaries, cmap.N)

    # contourf draws smooth filled regions between exact level boundaries —
    # no visible grid cells.  The bullseye rings were produced by the Kriging
    # surface itself (ill-conditioned solver → local spikes); now that
    # pseudo_inv=True yields a clean surface, contourf is artifact-free.
    contour_fill = ax.contourf(
        x_mesh,
        y_mesh,
        shifted_surface,
        levels=boundaries,
        cmap=cmap,
        norm=norm,
        extend="both",
        antialiased=False,
    )
    contour_fill.set_clip_path(clip_patch)

    # Draw contour lines at the pre-filtered multiples-of-10 levels.
    if value_levels:
        import matplotlib.patheffects as path_effects

        contour_lines = ax.contour(
            x_mesh,
            y_mesh,
            shifted_surface,
            levels=sorted(value_levels),
            colors="black",
            linewidths=0.7,
            linestyles="solid",
            antialiased=True,
        )
        contour_lines.set_clip_path(clip_patch)
        
        # Calculate valid label locations strictly inside the KML boundary
        # to ensure non-closed lines get labels properly placed inside.
        clip_mpl_path = clip_patch.get_path()
        label_locations = []

        text_alignments = {
            "name-left-value-right": (("right", "bottom"), ("left", "top")),
            "both-left": (("right", "bottom"), ("right", "top")),
            "name-right-value-left": (("left", "bottom"), ("right", "top")),
            "both-right": (("left", "bottom"), ("left", "top")),
        }
        name_alignment, value_alignment = text_alignments.get(
            dot_text_position, text_alignments["name-right-value-left"]
        )
        name_ha, name_va = name_alignment
        value_ha, value_va = value_alignment

        visible_coordinates = None
        dot_text_boxes = []
        if coordinate_data is not None:
            visible_coordinates = coordinate_data[
                coordinate_data.apply(lambda row: boundary.covers(Point(row["lon"], row["lat"])), axis=1)
            ]
            if not visible_coordinates.empty:
                point_x, point_y = orthographic_project(
                    visible_coordinates["lon"].to_numpy(),
                    visible_coordinates["lat"].to_numpy(),
                    center_lon,
                    center_lat,
                )
                finite_points = np.isfinite(point_x) & np.isfinite(point_y)
                visible_coordinates = visible_coordinates.iloc[np.flatnonzero(finite_points)]
                point_x = point_x[finite_points]
                point_y = point_y[finite_points]

                # Set the final plot transform before measuring the coordinate
                # text boxes used for collision avoidance.
                ax.set_xlim(min_x - margin_x, max_x + margin_x)
                ax.set_ylim(min_y - margin_y, max_y + margin_y)
                ax.set_aspect("equal", adjustable="box")
                fig.subplots_adjust(left=0, right=1, bottom=0, top=1)

                temporary_texts = []
                for (_, row), x, y in zip(visible_coordinates.iterrows(), point_x, point_y):
                    name = str(row.get("dot_name", "") or "").strip()
                    if name:
                        temporary_texts.append(ax.text(
                            x, y, name, fontsize=dot_name_font_size, ha=name_ha, va=name_va,
                            fontproperties=dot_name_font_properties(name),
                        ))
                    if pd.notna(row.get("value")):
                        temporary_texts.append(ax.text(
                            x, y, f"{float(row['value']):g}", fontsize=dot_name_font_size,
                            ha=value_ha, va=value_va, fontproperties=CJK_FONT,
                        ))
                fig.canvas.draw()
                renderer = fig.canvas.get_renderer()
                dot_text_boxes = [
                    artist.get_window_extent(renderer).expanded(1.15, 1.25)
                    for artist in temporary_texts
                ]
                for artist in temporary_texts:
                    artist.remove()

                # Use the widest contour label as a conservative collision box.
                widest_label = max((f"{level:g}" for level in value_levels), key=len)
                sample_label = ax.text(
                    point_x[0], point_y[0], widest_label,
                    fontsize=isotherm_label_font_size, ha="center", va="center",
                )
                fig.canvas.draw()
                label_extent = sample_label.get_window_extent(fig.canvas.get_renderer())
                label_half_width = label_extent.width * 0.8
                label_half_height = label_extent.height * 0.8
                sample_label.remove()
            else:
                label_half_width = label_half_height = 0
        else:
            label_half_width = label_half_height = 0
        
        paths = []
        if hasattr(contour_lines, "collections") and contour_lines.collections:
            for col in contour_lines.collections:
                paths.extend(col.get_paths())
        elif hasattr(contour_lines, "get_paths"):
            paths.extend(contour_lines.get_paths())

        for path in paths:
            vertices = path.vertices
            if len(vertices) == 0:
                continue
            inside = clip_mpl_path.contains_points(vertices)
            if not inside.any():
                continue
            indices = np.where(inside)[0]
            groups = np.split(indices, np.where(np.diff(indices) > 1)[0] + 1)
            longest_group = max(groups, key=len)
            if len(longest_group) > 0:
                if dot_text_boxes:
                    sample_positions = np.linspace(
                        0, len(longest_group) - 1, min(160, len(longest_group)), dtype=int
                    )
                    candidates = vertices[longest_group[sample_positions]]
                    display_candidates = ax.transData.transform(candidates)
                    collision_counts = []
                    for cx, cy in display_candidates:
                        collision_count = sum(
                            cx + label_half_width >= box.x0
                            and cx - label_half_width <= box.x1
                            and cy + label_half_height >= box.y0
                            and cy - label_half_height <= box.y1
                            for box in dot_text_boxes
                        )
                        collision_counts.append(collision_count)

                    # Prefer the contour midpoint whenever it is clear. If it
                    # collides, move only as far as needed to find a clear spot.
                    midpoint = (len(longest_group) - 1) / 2
                    clear = [i for i, count in enumerate(collision_counts) if count == 0]
                    pool = clear if clear else range(len(candidates))
                    best = min(
                        pool,
                        key=lambda i: (collision_counts[i], abs(sample_positions[i] - midpoint)),
                    )
                    label_locations.append(tuple(candidates[best]))
                else:
                    mid_idx = longest_group[len(longest_group) // 2]
                    label_locations.append(tuple(vertices[mid_idx]))
                
        if label_locations:
            texts = ax.clabel(
                contour_lines,
                levels=sorted(value_levels),
                fmt="%g",
                fontsize=isotherm_label_font_size,
                colors="black",
                inline=True,
                inline_spacing=2,
                manual=label_locations,
            )
        else:
            texts = ax.clabel(
                contour_lines,
                levels=sorted(value_levels),
                fmt="%g",
                fontsize=isotherm_label_font_size,
                colors="black",
                inline=True,
                inline_spacing=2,
            )
            for txt in texts:
                tx, ty = txt.get_position()
                if not clip_mpl_path.contains_point((tx, ty)):
                    txt.set_visible(False)

        for txt in texts:
            txt.set_path_effects([path_effects.withStroke(linewidth=2.5, foreground="#FFFF00")])

    if province_polygons:
        draw_province_borders(ax, province_polygons, center_lon, center_lat, clip_patch)

    if extra_lats or extra_lons:
        polygons = list(boundary.geoms) if isinstance(boundary, MultiPolygon) else [boundary]
        lon_intervals = []
        lat_intervals = []
        for poly in polygons:
            poly_min_lon, poly_min_lat, poly_max_lon, poly_max_lat = poly.bounds
            lon_intervals.append((poly_min_lon, poly_max_lon))
            lat_intervals.append((poly_min_lat, poly_max_lat))
        
        lon_intervals = get_merged_intervals(lon_intervals)
        lat_intervals = get_merged_intervals(lat_intervals)

    if extra_lats:
        for lat in extra_lats:
            for int_min_lon, int_max_lon in lon_intervals:
                num_points = max(10, int((int_max_lon - int_min_lon) * 2))
                lons = np.linspace(int_min_lon, int_max_lon, num_points)
                lats_arr = np.full_like(lons, lat)
                x, y = orthographic_project(lons, lats_arr, center_lon, center_lat)
                line, = ax.plot(x, y, color="grey", linestyle=":", linewidth=1.0, antialiased=True)
                line.set_clip_path(clip_patch)

    if extra_lons:
        for lon in extra_lons:
            for int_min_lat, int_max_lat in lat_intervals:
                num_points = max(10, int((int_max_lat - int_min_lat) * 2))
                lats_arr = np.linspace(int_min_lat, int_max_lat, num_points)
                lons_arr = np.full_like(lats_arr, lon)
                x, y = orthographic_project(lons_arr, lats_arr, center_lon, center_lat)
                line, = ax.plot(x, y, color="grey", linestyle=":", linewidth=1.0, antialiased=True)
                line.set_clip_path(clip_patch)

    if coordinate_data is not None:
        import matplotlib.patheffects as path_effects

        visible_coordinates = coordinate_data[
            coordinate_data.apply(lambda row: boundary.covers(Point(row["lon"], row["lat"])), axis=1)
        ]
        if not visible_coordinates.empty:
            point_x, point_y = orthographic_project(
                visible_coordinates["lon"].to_numpy(),
                visible_coordinates["lat"].to_numpy(),
                center_lon,
                center_lat,
            )
            text_alignments = {
                "name-left-value-right": (("right", "bottom"), ("left", "top")),
                "both-left": (("right", "bottom"), ("right", "top")),
                "name-right-value-left": (("left", "bottom"), ("right", "top")),
                "both-right": (("left", "bottom"), ("left", "top")),
            }
            name_alignment, value_alignment = text_alignments.get(
                dot_text_position, text_alignments["name-right-value-left"]
            )
            name_ha, name_va = name_alignment
            value_ha, value_va = value_alignment
            for (_, row), x, y in zip(visible_coordinates.iterrows(), point_x, point_y):
                if not np.isfinite(x) or not np.isfinite(y):
                    continue
                ax.plot(x, y, marker="o", markersize=3.5, color="black", linestyle="none", zorder=8)
                name = str(row.get("dot_name", "") or "").strip()
                is_deduced = bool(row.get("is_deduced", False))
                text_color = "red" if is_deduced else "black"
                if name:
                    name_text = ax.text(
                        x, y, name, color=text_color, fontsize=dot_name_font_size, ha=name_ha, va=name_va,
                        zorder=9, fontproperties=dot_name_font_properties(name),
                    )
                    name_text.set_path_effects([path_effects.withStroke(linewidth=2.5, foreground="white")])

                if pd.notna(row.get("value")):
                    value_text = ax.text(
                        x, y, f"{float(row['value']):g}", color=text_color,
                        fontsize=dot_name_font_size, ha=value_ha, va=value_va,
                        zorder=9, fontproperties=CJK_FONT,
                    )
                    value_text.set_path_effects([path_effects.withStroke(linewidth=2.5, foreground="white")])

    draw_boundary_outline(ax, boundary, center_lon, center_lat)
    ax.set_xlim(min_x - margin_x, max_x + margin_x)
    ax.set_ylim(min_y - margin_y, max_y + margin_y)
    ax.set_aspect("equal", adjustable="box")
    ax.axis("off")
    fig.subplots_adjust(left=0, right=1, bottom=0, top=1)
    fig.savefig(output_path, transparent=True, pad_inches=0)
    plt.close(fig)
    return f"/static/outputs/{filename}"


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/excel-columns", methods=["POST"])
def excel_columns():
    try:
        file = request.files.get("excel")
        if file is None:
            raise ValueError("Please choose an Excel file.")
        return jsonify({"columns": read_excel_columns(file)})
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/api/render", methods=["POST"])
def render_map():
    try:
        excel = request.files.get("excel")
        kml_files = request.files.getlist("kml")
        if excel is None:
            raise ValueError("Please choose an Excel file.")
        if not kml_files:
            raise ValueError("Please choose at least one KML boundary file.")

        lat_col = request.form["lat_col"]
        lon_col = request.form["lon_col"]
        value_col = request.form["value_col"]
        dot_name_col = request.form.get("dot_name_col", "").strip() or None
        main_dot_col = request.form.get("main_dot_col", "").strip() or None
        is_deduced_col = request.form.get("is_deduced_col", "").strip() or None
        coordinate_info_mode = request.form.get("coordinate_info_mode", "none")
        if coordinate_info_mode not in {"none", "main", "all"}:
            coordinate_info_mode = "none"
        if coordinate_info_mode == "main" and not main_dot_col:
            raise ValueError("Select a Main Dot column to show coordinates information for main dots.")
        dot_text_position = request.form.get("dot_text_position", "name-right-value-left")
        if dot_text_position not in {
            "name-left-value-right", "both-left", "name-right-value-left", "both-right"
        }:
            dot_text_position = "name-right-value-left"
        try:
            dot_name_font_size = float(request.form.get("dot_name_font_size", "24"))
        except ValueError:
            raise ValueError("Dot name font size must be a number between 1 and 36.")
        if not math.isfinite(dot_name_font_size) or not 1 <= dot_name_font_size <= 36:
            raise ValueError("Dot name font size must be a number between 1 and 36.")
        try:
            isotherm_label_font_size = float(request.form.get("isotherm_label_font_size", "8"))
        except ValueError:
            raise ValueError("Isotherm label font size must be a number between 1 and 36.")
        if not math.isfinite(isotherm_label_font_size) or not 1 <= isotherm_label_font_size <= 36:
            raise ValueError("Isotherm label font size must be a number between 1 and 36.")

        extra_lats = json.loads(request.form.get("extra_lats", "[]"))
        extra_lons = json.loads(request.form.get("extra_lons", "[]"))

        coordinate_range_fields = {
            "min_latitude": ("Minimum latitude", -90, 90),
            "max_latitude": ("Maximum latitude", -90, 90),
            "min_longitude": ("Minimum longitude", -180, 180),
            "max_longitude": ("Maximum longitude", -180, 180),
        }
        coordinate_range = {}
        for field, (label, lower_limit, upper_limit) in coordinate_range_fields.items():
            raw_value = request.form.get(field, "").strip()
            if not raw_value:
                coordinate_range[field] = None
                continue
            try:
                value = float(raw_value)
            except ValueError:
                raise ValueError(f"{label} must be a number.")
            if not math.isfinite(value) or not lower_limit <= value <= upper_limit:
                raise ValueError(f"{label} must be between {lower_limit} and {upper_limit}.")
            coordinate_range[field] = value

        min_lat = coordinate_range["min_latitude"]
        max_lat = coordinate_range["max_latitude"]
        min_lon = coordinate_range["min_longitude"]
        max_lon = coordinate_range["max_longitude"]
        if min_lat is not None and max_lat is not None and min_lat >= max_lat:
            raise ValueError("Minimum latitude must be less than maximum latitude.")
        if min_lon is not None and max_lon is not None and min_lon >= max_lon:
            raise ValueError("Minimum longitude must be less than maximum longitude.")

        # ── Parse the dynamic color rule sent by the frontend ──────────────
        raw_color_rule = request.form.get("color_rule")
        if not raw_color_rule:
            raise ValueError("Color rule is not defined. Please generate a color rule before drawing.")

        entries = json.loads(raw_color_rule)  # [{"value": int, "color": "#rrggbb"}, …]
        if len(entries) < 2:
            raise ValueError("Color rule must contain at least two entries.")

        # Sort by value and build BoundaryNorm inputs.
        # Each entry represents a color RANGE where:
        #   - entry[0] with value V0 covers the range (V0-1, V0]
        #   - entry[i] with value Vi covers the range (V_{i-1}, Vi]
        # So the boundaries are exact integers: [V0-1, V0, V1, V2, ...]
        entries.sort(key=lambda e: e["value"])
        entry_values = [int(e["value"]) for e in entries]
        entry_colors = [str(e["color"]) for e in entries]

        # Build exact-integer BoundaryNorm boundaries: N colors → N+1 edges
        boundaries = [entry_values[0] - 1] + list(entry_values)
        colors = entry_colors
        under_color = entry_colors[0]   # values below lower bound
        over_color  = entry_colors[-1]  # values above upper bound

        # Legend: each entry represents the range (prev, value]
        legend_items = []
        for i, v in enumerate(entry_values):
            lower = entry_values[i - 1] if i > 0 else entry_values[0] - 1
            label = f"{lower} to {v}"
            legend_items.append({"color": entry_colors[i], "label": label, "range": label})

        coordinate_data = dataframe_from_upload(
            excel, lat_col, lon_col, value_col, dot_name_col, main_dot_col, is_deduced_col
        )
        data = coordinate_data.dropna(subset=["value"]).copy()
        coordinates_to_show = coordinate_data
        if coordinate_info_mode == "main":
            coordinates_to_show = coordinate_data[coordinate_data["is_main_dot"]]
        boundary, province_polygons = parse_kml_boundaries(kml_files)
        if any(value is not None for value in coordinate_range.values()):
            range_boundary = box(
                min_lon if min_lon is not None else -180,
                min_lat if min_lat is not None else -90,
                max_lon if max_lon is not None else 180,
                max_lat if max_lat is not None else 90,
            )
            intersection = boundary.intersection(range_boundary)
            polygon_parts = []

            def collect_polygons(geometry):
                if isinstance(geometry, Polygon):
                    polygon_parts.append(geometry)
                elif isinstance(geometry, MultiPolygon):
                    polygon_parts.extend(geometry.geoms)
                elif hasattr(geometry, "geoms"):
                    for part in geometry.geoms:
                        collect_polygons(part)

            collect_polygons(intersection)
            if not polygon_parts:
                raise ValueError("Coordinates Range does not overlap the selected KML boundaries with any area.")
            boundary = unary_union(polygon_parts)
        min_lon, min_lat, max_lon, max_lat = boundary.bounds
        grid_lon, grid_lat = make_grid((min_lon, min_lat, max_lon, max_lat))
        interp_mode = request.form.get("interp_mode", "mean")
        if interp_mode not in ("mean", "low", "high"):
            interp_mode = "mean"
        surface = kriging_surface(data, grid_lon, grid_lat, mode=interp_mode)

        # Clamp the kriging surface to the actual source data value range to
        # prevent extrapolation from producing values beyond what the data supports.
        data_min = float(data["value"].min())
        data_max = float(data["value"].max())
        surface = np.clip(surface, data_min, data_max)

        clipped = clip_surface_to_boundary(surface, grid_lon, grid_lat, boundary)

        visible_values = clipped.compressed()
        if len(visible_values) == 0:
            raise ValueError("No interpolated grid cells fall inside the selected KML boundaries.")

        # Contour lines at multiples of 10 that lie within the data range
        multiples_of_10 = [
            v for v in range(
                math.ceil(data_min / 10) * 10,
                math.floor(data_max / 10) * 10 + 1,
                10,
            )
        ]

        image_url = save_surface_image(
            surface, grid_lon, grid_lat, boundary, boundaries, colors, province_polygons,
            under_color=under_color, over_color=over_color,
            value_levels=multiples_of_10,
            extra_lats=extra_lats,
            extra_lons=extra_lons,
            coordinate_data=coordinates_to_show if coordinate_info_mode != "none" else None,
            dot_name_font_size=dot_name_font_size,
            isotherm_label_font_size=isotherm_label_font_size,
            dot_text_position=dot_text_position,
        )

        return jsonify(
            {
                "image_url": image_url,
                "legend": legend_items,
                "stats": {
                    "points": int(len(data)),
                    "min": float(np.nanmin(visible_values)),
                    "max": float(np.nanmax(visible_values)),
                    "mean": float(np.nanmean(visible_values)),
                },
            }
        )
    except Exception as exc:
        return jsonify({"error": str(exc)}), 400


@app.route("/static/outputs/<path:filename>")
def output_file(filename: str):
    return send_from_directory(OUTPUT_DIR, filename)


if __name__ == "__main__":
    app.run(debug=True, port=5001)
