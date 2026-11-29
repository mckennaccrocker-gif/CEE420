"""Draw the baseline drivable network on satellite imagery. Not a flood map."""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import urllib.parse
import urllib.request
from pathlib import Path

import geopandas as gpd
import matplotlib

matplotlib.use("Agg")
import matplotlib.image as mpimg
import matplotlib.patheffects as pe
import matplotlib.pyplot as plt
from matplotlib import font_manager
from matplotlib.lines import Line2D
from matplotlib.patches import FancyBboxPatch
from matplotlib.patches import Rectangle
from shapely.geometry import box

from geospatial.crs import US_SURVEY_FOOT_M

# Print figure: 11 by 12 inches at 600 dpi.
_FIGURE_SIZE_IN = (11.0, 12.0)
_FIGURE_DPI = 600

# Esri World Imagery export. The image is a background only. It is not a flood extent.
_IMAGERY_EXPORT = "https://services.arcgisonline.com/arcgis/rest/services/World_Imagery/MapServer/export"
_IMAGERY_CREDIT = "Esri, Maxar, Earthstar Geographics, and the GIS User Community"
_IMAGERY_LONG_PX = 4096

# color, line width in points, casing width in points, legend label.
# Colors are chosen to stay visible on aerial photography. Red is reserved for bridges.
_CLASS_STYLE: dict[str, tuple[str, float, float, str]] = {
    "service": ("#ffffff", 0.7, 1.6, "Service"),
    "other": ("#f4f4f4", 0.75, 1.7, "Other drivable"),
    "residential": ("#ffffff", 0.9, 2.0, "Residential"),
    "tertiary": ("#ffe14a", 1.35, 2.7, "Tertiary"),
    "secondary": ("#3c8dff", 1.6, 3.1, "Secondary"),
    "primary": ("#ff7a18", 1.9, 3.5, "Primary"),
    "motorway_trunk": ("#ffcf33", 2.2, 4.0, "Motorway / trunk"),
}
_DRAW_ORDER = [
    "service",
    "other",
    "residential",
    "tertiary",
    "secondary",
    "primary",
    "motorway_trunk",
]
_CASING = "#141414"
_BRIDGE_COLOR = "#e10600"
_BRIDGE_WIDTH = 2.05
_BRIDGE_CASING = 3.7


def save_baseline_map(
    boundary: gpd.GeoDataFrame,
    centerlines: gpd.GeoDataFrame,
    stats: dict[str, float | int],
    path: Path,
    dpi: int | None = None,
) -> None:
    """Save the projected centerlines over Esri World Imagery.

    Both layers must already be in EPSG:3424. The scale bar uses that CRS:
    2 km is converted to US survey feet with 1200/3937. Bridge features are
    drawn from the OSM ``is_bridge`` flag. Red does not mean flooded.
    """
    if boundary.crs is None or centerlines.crs is None:
        raise ValueError("Map layers are missing a CRS.")
    if not boundary.crs.equals(centerlines.crs):
        raise ValueError(
            f"Map CRS mismatch: boundary is {boundary.crs}, centerlines are {centerlines.crs}."
        )

    bounds = _padded_bounds(boundary, pad=0.018)
    image = _load_imagery(bounds)
    family = _font_family()
    figure = plt.figure(figsize=_FIGURE_SIZE_IN, facecolor="white")
    rect = _map_rectangle(bounds)
    axis = figure.add_axes(rect)
    minx, miny, maxx, maxy = bounds
    axis.imshow(
        image,
        extent=(minx, maxx, miny, maxy),
        origin="upper",
        interpolation="bilinear",
        zorder=0,
    )
    axis.set_xlim(minx, maxx)
    axis.set_ylim(miny, maxy)
    axis.set_aspect("equal", adjustable="box")

    _mask_outside(axis, boundary, bounds)
    present = _draw_roads(axis, centerlines)
    _draw_boundary(axis, boundary)
    axis.set_xlim(minx, maxx)
    axis.set_ylim(miny, maxy)
    _scale_bar(axis, length_km=2.0, family=family)
    _north_arrow(axis, family)
    _frame(axis)

    length_km = float(stats["centerline_length_inside_km"])
    has_bridges = bool((centerlines["is_bridge"] == True).any())  # noqa: E712
    _marginalia(figure, rect, present, length_km, stats, family, include_bridge=has_bridges)

    path.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(
        path,
        dpi=_FIGURE_DPI if dpi is None else dpi,
        bbox_inches="tight",
        facecolor="white",
        pad_inches=0.28,
    )
    plt.close(figure)
    _compress_png(path)


def _compress_png(path: Path) -> None:
    """Keep the print-sized PNG smaller when pngquant is installed."""
    if shutil.which("pngquant") is None:
        return
    compressed = path.with_name(path.stem + "-quant.png")
    subprocess.run(
        [
            "pngquant",
            "--quality=85-98",
            "--speed",
            "1",
            "--force",
            "--output",
            str(compressed),
            str(path),
        ],
        check=True,
    )
    compressed.replace(path)


def _font_family() -> str:
    names = {font.name for font in font_manager.fontManager.ttflist}
    if "Inter" in names:
        return "Inter"
    return "DejaVu Sans"


def _padded_bounds(boundary: gpd.GeoDataFrame, *, pad: float) -> tuple[float, float, float, float]:
    minx, miny, maxx, maxy = boundary.total_bounds
    dx = maxx - minx
    dy = maxy - miny
    return (minx - pad * dx, miny - pad * dy, maxx + pad * dx, maxy + pad * dy)


def _map_rectangle(bounds: tuple[float, float, float, float]) -> list[float]:
    """Axes rectangle whose inch size matches the projected extent."""
    minx, miny, maxx, maxy = bounds
    data_aspect = (maxx - minx) / (maxy - miny)
    fig_w, fig_h = _FIGURE_SIZE_IN
    top_in = 1.05
    bottom_in = 1.42
    map_h = fig_h - top_in - bottom_in
    map_w = map_h * data_aspect
    side_in = 0.55
    if map_w > fig_w - 2 * side_in:
        map_w = fig_w - 2 * side_in
        map_h = map_w / data_aspect
    left = (fig_w - map_w) / 2
    return [left / fig_w, bottom_in / fig_h, map_w / fig_w, map_h / fig_h]


def _load_imagery(bounds: tuple[float, float, float, float]):
    """Return a north-up World Imagery array aligned to ``bounds`` in EPSG:3424."""
    key = ",".join(f"{value:.2f}" for value in bounds)
    digest = hashlib.sha256(key.encode()).hexdigest()[:16]
    cache = Path("/tmp") / f"cee420-world-imagery-{digest}.png"
    if not cache.is_file():
        cache.write_bytes(_download_imagery(bounds))
    return mpimg.imread(cache)


def _download_imagery(bounds: tuple[float, float, float, float]) -> bytes:
    minx, miny, maxx, maxy = bounds
    aspect = (maxx - minx) / (maxy - miny)
    if aspect >= 1:
        width = _IMAGERY_LONG_PX
        height = max(64, int(round(_IMAGERY_LONG_PX / aspect)))
    else:
        height = _IMAGERY_LONG_PX
        width = max(64, int(round(_IMAGERY_LONG_PX * aspect)))
    query = urllib.parse.urlencode(
        {
            "bbox": f"{minx},{miny},{maxx},{maxy}",
            "bboxSR": "3424",
            "imageSR": "3424",
            "size": f"{width},{height}",
            "format": "png",
            "f": "image",
            "transparent": "false",
        }
    )
    request = urllib.request.Request(
        _IMAGERY_EXPORT + "?" + query,
        headers={"User-Agent": "CEE420-princeton-baseline-map"},
    )
    with urllib.request.urlopen(request, timeout=180) as response:
        payload = response.read()
        content_type = response.headers.get("Content-Type", "")
    if "image" not in content_type or not payload.startswith(b"\x89PNG"):
        detail = payload[:240].decode("utf-8", errors="replace")
        raise RuntimeError(f"Esri World Imagery did not return a PNG ({content_type}): {detail}")
    return payload


def _mask_outside(axis: plt.Axes, boundary: gpd.GeoDataFrame, bounds: tuple[float, float, float, float]) -> None:
    """Fade the area outside Princeton so the municipality stays the subject."""
    frame = box(*bounds)
    polygon = boundary.geometry.union_all()
    outside = gpd.GeoDataFrame(geometry=[frame.difference(polygon)], crs=boundary.crs)
    outside.plot(ax=axis, facecolor="#f7f4ef", edgecolor="none", alpha=0.55, zorder=1)


def _draw_roads(axis: plt.Axes, centerlines: gpd.GeoDataFrame) -> list[str]:
    present: list[str] = []
    for index, road_class in enumerate(_DRAW_ORDER):
        subset = centerlines[centerlines["road_class"] == road_class]
        if subset.empty:
            continue
        color, width, casing, _label = _CLASS_STYLE[road_class]
        subset.plot(ax=axis, color=_CASING, linewidth=casing, zorder=2 + index, capstyle="round")
        subset.plot(ax=axis, color=color, linewidth=width, zorder=10 + index, capstyle="round")
        present.append(road_class)
    bridges = centerlines[centerlines["is_bridge"] == True]  # noqa: E712
    if not bridges.empty:
        bridges.plot(ax=axis, color="#ffffff", linewidth=_BRIDGE_CASING, zorder=20, capstyle="round")
        bridges.plot(ax=axis, color=_BRIDGE_COLOR, linewidth=_BRIDGE_WIDTH, zorder=21, capstyle="round")
    return present


def _draw_boundary(axis: plt.Axes, boundary: gpd.GeoDataFrame) -> None:
    outline = boundary.boundary
    outline.plot(ax=axis, color="#111111", linewidth=2.6, zorder=30)
    outline.plot(ax=axis, color="#ffffff", linewidth=1.15, zorder=31)


def _frame(axis: plt.Axes) -> None:
    # GeoPandas names the axes from the CRS ("Easting [US survey foot]").
    # Those titles are not part of this figure.
    axis.set_xlabel("")
    axis.set_ylabel("")
    axis.set_xticks([])
    axis.set_yticks([])
    axis.tick_params(bottom=False, left=False, labelbottom=False, labelleft=False)
    for spine in axis.spines.values():
        spine.set_visible(True)
        spine.set_color("#1c1c1c")
        spine.set_linewidth(0.8)


def _marginalia(
    figure: plt.Figure,
    rect: list[float],
    present: list[str],
    length_km: float,
    stats: dict[str, float | int],
    family: str,
    *,
    include_bridge: bool,
) -> None:
    left = rect[0]
    top = rect[1] + rect[3]
    figure.text(
        left,
        top + 0.055,
        "Princeton, New Jersey",
        ha="left",
        va="bottom",
        fontsize=20,
        color="#1a1a1a",
        fontfamily=family,
        fontweight="medium",
    )
    figure.text(
        left,
        top + 0.028,
        "Drivable roads",
        ha="left",
        va="bottom",
        fontsize=12,
        color="#3a3a3a",
        fontfamily=family,
    )
    figure.text(
        left,
        top + 0.010,
        "OpenStreetMap drive network on satellite imagery. Red is a bridge tag, not floodwater.",
        ha="left",
        va="bottom",
        fontsize=9,
        color="#4a4a4a",
        fontfamily=family,
    )

    handles = _legend_handles(present, include_bridge=include_bridge)
    figure.legend(
        handles=handles,
        loc="lower left",
        bbox_to_anchor=(left, 0.052),
        bbox_transform=figure.transFigure,
        ncol=4,
        frameon=False,
        fontsize=8.5,
        handlelength=1.7,
        columnspacing=1.15,
        borderaxespad=0,
        prop={"family": family, "size": 8.5},
    )
    figure.text(
        left,
        0.038,
        f"{length_km:.2f} km of centerline inside the municipality"
        f"   ·   {int(stats['n_intersections'])} intersections"
        f"   ·   {int(stats['n_components'])} connected component",
        ha="left",
        va="bottom",
        fontsize=8.5,
        color="#1a1a1a",
        fontfamily=family,
    )
    figure.text(
        left,
        0.016,
        "Satellite imagery: "
        + _IMAGERY_CREDIT
        + ".  Roads © OpenStreetMap contributors (ODbL).  Boundary: NJGIN.  EPSG:3424.",
        ha="left",
        va="bottom",
        fontsize=6.5,
        color="#5c5c5c",
        fontfamily=family,
    )


def _legend_handles(present: list[str], *, include_bridge: bool) -> list[Line2D]:
    """Two rows, read left to right. Matplotlib fills a legend down each column."""
    by_name = {name: _CLASS_STYLE[name] for name in present}
    # Column-major positions for ncol=4:
    # residential, tertiary, secondary, primary
    # motorway, bridge, other
    slots = [
        "residential",
        "motorway_trunk",
        "tertiary",
        "bridge",
        "secondary",
        "other",
        "primary",
        "service",
    ]
    handles: list[Line2D] = []
    for name in slots:
        if name == "bridge":
            if include_bridge:
                handles.append(
                    Line2D(
                        [0],
                        [0],
                        color=_BRIDGE_COLOR,
                        linewidth=2.6,
                        solid_capstyle="round",
                        label="Bridge (OSM tag)",
                    )
                )
            continue
        style = by_name.get(name)
        if style is None:
            continue
        line = Line2D([0], [0], color=style[0], linewidth=2.4, solid_capstyle="round", label=style[3])
        # White streets disappear on the page unless the dark casing is in the swatch too.
        if style[0].lower() in {"#ffffff", "#f4f4f4"}:
            line.set_path_effects([pe.Stroke(linewidth=4.2, foreground=_CASING), pe.Normal()])
        handles.append(line)
    return handles


def _scale_bar(axis: plt.Axes, *, length_km: float, family: str) -> None:
    """Draw a 2 km scale bar in EPSG:3424 US survey feet."""
    length_ftus = (length_km * 1000.0) / US_SURVEY_FOOT_M
    x0, x1 = axis.get_xlim()
    y0, y1 = axis.get_ylim()
    dx = x1 - x0
    dy = y1 - y0
    x = x0 + 0.04 * dx
    y = y0 + 0.038 * dy
    bar_h = 0.0072 * dy
    pad_x = 0.014 * dx
    pad_y = 0.012 * dy
    label_gap = 0.010 * dy
    chip_w = length_ftus + 2 * pad_x
    chip_h = bar_h + label_gap + 0.016 * dy + 2 * pad_y
    axis.add_patch(
        FancyBboxPatch(
            (x - pad_x, y - pad_y),
            chip_w,
            chip_h,
            boxstyle="round,pad=0.0,rounding_size=180",
            facecolor="white",
            edgecolor="#d5d5d5",
            linewidth=0.5,
            zorder=40,
            alpha=0.94,
        )
    )
    half = length_ftus / 2
    axis.add_patch(Rectangle((x, y), half, bar_h, facecolor="#111111", edgecolor="#111111", linewidth=0.3, zorder=41))
    axis.add_patch(Rectangle((x + half, y), half, bar_h, facecolor="white", edgecolor="#111111", linewidth=0.6, zorder=41))
    label_y = y + bar_h + label_gap
    for position, text, align in (
        (x, "0", "center"),
        (x + half, "1", "center"),
        (x + length_ftus, "2 km", "center"),
    ):
        axis.text(
            position,
            label_y,
            text,
            ha=align,
            va="bottom",
            fontsize=7.5,
            color="#1a1a1a",
            fontfamily=family,
            zorder=42,
        )


def _north_arrow(axis: plt.Axes, family: str) -> None:
    stroke = [pe.withStroke(linewidth=2.4, foreground="#111111")]
    axis.annotate(
        "",
        xy=(0.955, 0.94),
        xytext=(0.955, 0.855),
        xycoords="axes fraction",
        arrowprops={
            "arrowstyle": "-|>",
            "color": "white",
            "lw": 1.3,
            "mutation_scale": 11,
            "shrinkA": 0,
            "shrinkB": 0,
        },
        zorder=40,
    )
    axis.text(
        0.955,
        0.955,
        "N",
        transform=axis.transAxes,
        ha="center",
        va="bottom",
        fontsize=10,
        color="white",
        fontfamily=family,
        fontweight="medium",
        path_effects=stroke,
        zorder=41,
    )
