"""Surface characteristics from the federal land cover raster.

AERSURFACE cannot be used in British Columbia because it reads US land cover.
The BC guideline (section 4.3) gives the manual method instead, with its own
tables of roughness, albedo and Bowen ratio by land use type and season, and it
quotes the averaging rules of the AERMOD Implementation Guide:

* roughness: inverse-distance weighted geometric mean within 1 km of the
  meteorological measurement site, by wind sector;
* Bowen ratio: unweighted geometric mean over 10 km by 10 km;
* albedo: unweighted arithmetic mean over the same 10 km by 10 km.

This module applies those rules to the 2020 Land Cover of Canada (30 m,
Natural Resources Canada), read through the department's web coverage service.

One assumption is made and reported with the results. The raster has one
urban class, which covers about 90% of the 1 km circle around the airport
station and cannot tell pavement from buildings. The BC table value for urban
land (1.0 m) describes buildings. Those cells are assumed to be runway, taxiway
and apron, and take the roughness that AERSURFACE assigns to developed land at
airport sites. The assumption is not verified against imagery or the
anemometer's surveyed position, and the sensitivity runs show what it is worth.

Reads the station and site positions from ``config/site.toml`` and the method,
radii and guideline tables from ``config/landcover.toml``. Raster windows are
downloaded once into ``_raw/landcover``, or a folder of the case's name in it
for a further case, and read from there afterwards. Writes
``met/surface_characteristics.csv``, ``results/landcover_sectors_met_station.csv``
and ``results/landcover_shares.csv``.
"""

from __future__ import annotations

import math
import urllib.request

import numpy as np
from PIL import Image

from . import config, units


def tables() -> dict:
    """BC guideline Tables 4.2, 4.3 and 4.4 (a, b, c): ``roughness`` (m), ``albedo`` and ``bowen`` by moisture class.

    Each land use type has one value for each of ``seasons``, in that order.
    The key order of the roughness table fixes the index of each type in
    ``type_array`` and the column order of the output tables.
    """
    return config.load("landcover")["tables"]


def class_to_type() -> dict[int, str]:
    """The class of the 2020 Land Cover of Canada to the land use type of BC guideline Table 4.1."""
    return {int(code): land_type for code, land_type in config.load("landcover")["class_to_type"].items()}


def _cell() -> float:
    """Side of a raster cell (m)."""
    return config.load("landcover")["grid"]["cell_m"]


# ----------------------------------------------------------------- map projection
# EPSG:3979, NAD83(CSRS) / Canada Atlas Lambert: Lambert conformal conic with
# standard parallels 49 N and 77 N, origin 49 N 95 W, GRS80 ellipsoid.

_A = 6378137.0
_F = 1.0 / 298.257222101
_E = math.sqrt(2 * _F - _F * _F)
_PHI1, _PHI2, _PHIF, _LAMF = map(math.radians, (49.0, 77.0, 49.0, -95.0))


def _m(phi: float) -> float:
    return math.cos(phi) / math.sqrt(1.0 - (_E * math.sin(phi)) ** 2)


def _t(phi: float) -> float:
    es = _E * math.sin(phi)
    return math.tan(math.pi / 4 - phi / 2) / ((1 - es) / (1 + es)) ** (_E / 2)


_N = (math.log(_m(_PHI1)) - math.log(_m(_PHI2))) / (math.log(_t(_PHI1)) - math.log(_t(_PHI2)))
_BIGF = _m(_PHI1) / (_N * _t(_PHI1) ** _N)
_RF = _A * _BIGF * _t(_PHIF) ** _N


def to_grid(lat: float, lon: float) -> tuple[float, float]:
    """Easting and northing in EPSG:3979 from latitude and longitude in degrees."""
    r = _A * _BIGF * _t(math.radians(lat)) ** _N
    theta = _N * (math.radians(lon) - _LAMF)
    return r * math.sin(theta), _RF - r * math.cos(theta)


def to_geographic(easting: np.ndarray, northing: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Latitude and longitude in degrees from EPSG:3979 coordinates (arrays)."""
    r = np.sign(_N) * np.hypot(easting, _RF - northing)
    t = (r / (_A * _BIGF)) ** (1.0 / _N)
    theta = np.arctan2(easting, _RF - northing)
    lon = theta / _N + _LAMF
    phi = np.pi / 2 - 2 * np.arctan(t)
    for _ in range(8):
        es = _E * np.sin(phi)
        phi = np.pi / 2 - 2 * np.arctan(t * ((1 - es) / (1 + es)) ** (_E / 2))
    return np.degrees(phi), np.degrees(lon)


# ------------------------------------------------------------------------ raster

def _snap(value: float, origin: float, down: bool) -> float:
    """A grid coordinate (m) moved down or up to the nearest cell edge of the national grid."""
    cell = _cell()
    steps = (value - origin) / cell
    return origin + (math.floor(steps) if down else math.ceil(steps)) * cell


def fetch(lat_min: float, lat_max: float, lon_min: float, lon_max: float, name: str = "window"):
    """The land cover window that covers a latitude and longitude box.

    The window is downloaded only when ``<name>_<coverage>.tif`` does not exist
    yet. Afterwards that file is read, and a file that does not cover the box
    is an error. Returns the class array (rows from north to south), and the
    easting of the west edge and the northing of the north edge of the array,
    in m (EPSG:3979).
    """
    # The box corners are projected and the window widened to whole cells, so
    # that the returned cells are those of the national grid.
    settings = config.load("landcover")
    service, cell = settings["service"], settings["grid"]["cell_m"]
    east0, north0 = settings["grid"]["origin_m"]             # outer corner of the national grid
    corners = [to_grid(lat, lon) for lat in (lat_min, lat_max) for lon in (lon_min, lon_max)]
    e_min = _snap(min(c[0] for c in corners), east0, True)
    e_max = _snap(max(c[0] for c in corners), east0, False)
    n_min = _snap(min(c[1] for c in corners), north0, True)
    n_max = _snap(max(c[1] for c in corners), north0, False)
    folder = config.RAW / "landcover"
    if config.further():                                     # windows of two cases have the same names
        folder /= config.CASE.name
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}_{service['coverage']}.tif"
    if not path.exists():
        # WCS 1.1.1 GetCoverage request for the box, as GeoTIFF.
        url = (f"{service['url']}?service=WCS&version=1.1.1&request=GetCoverage&identifier={service['coverage']}"
               f"&BoundingBox={e_min:.0f},{n_min:.0f},{e_max:.0f},{n_max:.0f},urn:ogc:def:crs:EPSG::3979"
               "&format=image/geotiff")
        agent = f"{config.site()['project']['name']} land cover fetch"
        request = urllib.request.Request(url, headers={"User-Agent": agent})
        with urllib.request.urlopen(request, timeout=service["timeout_s"]) as response:
            path.write_bytes(response.read())
    image = Image.open(path)
    classes = np.asarray(image)
    # The GeoTIFF tags give the cell size and the position of the first cell;
    # a window on another grid would misplace every cell.
    scale = image.tag_v2.get(33550)      # ModelPixelScaleTag
    tie = image.tag_v2.get(33922)        # ModelTiepointTag: raster (i, j, k), then model (x, y, z) of that point
    if scale is None or tie is None or not all(abs(size - cell) <= 1e-6 for size in scale[:2]):
        raise ValueError(f"the land cover window is not on the {cell:g} m national grid")
    west, north = float(tie[3]), float(tie[4])
    east, south = west + classes.shape[1] * cell, north - classes.shape[0] * cell
    if max(west - e_min, e_max - east, south - n_min, n_max - north) > 1.0:     # m, since the request gives whole metres
        raise config.DataError(f"{path} does not cover the area asked for. Delete the file, and the step fetches the window again")
    return classes, west, north


def cell_geometry(classes: np.ndarray, west: float, north: float, lat0: float, lon0: float):
    """Distance (m) and true bearing (degrees from north) of every cell centre from a point.

    Also returns the east and north offsets (m) of the cell centres, the last
    two of the four arrays.
    """
    rows, cols = classes.shape
    cell = _cell()
    east = west + (np.arange(cols) + 0.5) * cell
    nrth = north - (np.arange(rows) + 0.5) * cell
    ee, nn = np.meshgrid(east, nrth)
    lat, lon = to_geographic(ee, nn)
    # Local plane around the point. Grid north is not true north this far from
    # the central meridian, so bearings are formed from latitude and longitude.
    dy = (lat - lat0) * units.M_PER_DEG_LAT
    dx = (lon - lon0) * units.M_PER_DEG_LON_EQ * math.cos(math.radians(lat0))
    return np.hypot(dx, dy), (np.degrees(np.arctan2(dx, dy)) + 360.0) % 360.0, dx, dy


def type_array(classes: np.ndarray) -> np.ndarray:
    """Index into the land use types for every cell (-1 where the class has no type)."""
    names = list(tables()["roughness"])
    out = np.full(classes.shape, -1, dtype=int)
    for code, land_type in class_to_type().items():
        out[classes == code] = names.index(land_type)
    return out


def _season_index(season: str, south_coast: bool | None = None) -> int:
    """Column of the tables for a season.

    The BC guideline uses the autumn column for winter on the south coast, where
    snow cover and freezing do not persist. ``south_coast`` defaults to the
    setting in ``config/landcover.toml``.
    """
    if south_coast is None:
        south_coast = config.load("landcover")["method"]["winter_uses_autumn"]
    seasons = tables()["seasons"]
    if season == "winter" and south_coast:
        return seasons.index("autumn")
    return seasons.index(season)


def _weighted_z0(types: np.ndarray, distance: np.ndarray, col: int, airport_z0: float | None = None) -> float:
    """Inverse-distance weighted geometric mean roughness (m) of a set of cells, for one table column.

    Distances are held at half a cell or more, so that the cell under the
    point does not take all the weight. ``airport_z0`` replaces the table value
    of urban cells.
    """
    roughness = tables()["roughness"]
    names = list(roughness)
    weights = 1.0 / np.maximum(distance, _cell() / 2)
    values = np.array([roughness[names[i]][col] for i in types])
    if airport_z0 is not None:
        values = np.where(types == names.index("urban"), airport_z0, values)
    return float(np.exp(np.sum(weights * np.log(values)) / np.sum(weights)))


def station_characteristics(lat0: float, lon0: float, moisture: str | None = None,
                            n_sectors: int | None = None, airport: bool | None = None) -> dict:
    """Surface characteristics for AERMET around a measurement site.

    Returns the roughness (m) by sector and season, the albedo and the Bowen
    ratio of each moisture class by season, the land use shares of the box,
    and the class raster with its west and north edges. ``moisture``,
    ``n_sectors`` and ``airport`` default to ``config/landcover.toml``;
    ``moisture`` is carried through as a label only, as every class is computed.
    """
    settings = config.load("landcover")
    method, area, guideline = settings["method"], settings["around_station"], settings["tables"]
    moisture = moisture if moisture is not None else method["moisture"]
    n_sectors = n_sectors if n_sectors is not None else method["sectors"]
    airport = airport if airport is not None else method["airport_rule"]
    dlat, dlon = area["window_deg"]
    classes, west, north = fetch(lat0 - dlat, lat0 + dlat, lon0 - dlon, lon0 + dlon, "station")
    distance, bearing, dx, dy = cell_geometry(classes, west, north, lat0, lon0)
    types = type_array(classes)
    names = list(guideline["roughness"])
    width = 360.0 / n_sectors           # degrees
    half = area["box_half_width_m"]
    near = (distance <= area["roughness_radius_m"]) & (types >= 0)
    box = (np.abs(dx) <= half) & (np.abs(dy) <= half) & (types >= 0)

    # Roughness by wind sector within the roughness radius. Sectors are
    # numbered from 1, clockwise from north; a bearing on a sector edge belongs
    # to the sector that starts there.
    sectors = []
    for k in range(n_sectors):
        start, end = k * width, (k + 1) * width
        in_sector = near & (bearing >= start) & (bearing < end)
        cell_types = types[in_sector]
        shares = {names[i]: float((cell_types == i).mean()) for i in range(len(names)) if (cell_types == i).any()}
        z0 = {season: _weighted_z0(cell_types, distance[in_sector], _season_index(season),
                                   method["airport_developed_z0_m"] if airport else None)
              for season in guideline["seasons"]}
        dominant = max(shares, key=shares.get)
        sectors.append({"sector": k + 1, "start_deg": start, "end_deg": end, "cells": int(in_sector.sum()),
                        "shares": shares, "dominant": dominant, "z0": z0})

    # Albedo (arithmetic mean) and Bowen ratio (geometric mean, every moisture
    # class) over the square box, without weighting.
    box_types = types[box]
    albedo, bowen = {}, {}
    for season in guideline["seasons"]:
        col = _season_index(season)
        albedo[season] = float(np.mean([guideline["albedo"][names[i]][col] for i in box_types]))
        bowen[season] = {m: float(np.exp(np.mean(np.log([table[names[i]][col] for i in box_types]))))
                         for m, table in guideline["bowen"].items()}
    box_shares = {names[i]: float((box_types == i).mean()) for i in range(len(names)) if (box_types == i).any()}
    return {"sectors": sectors, "albedo": albedo, "bowen": bowen, "box_shares": box_shares,
            "moisture": moisture, "classes": classes, "west": west, "north": north}


def setting(lat0: float, lon0: float, radius_m: float | None = None, name: str = "site") -> dict:
    """Land use shares within a radius (m) of a point, and its own roughness (m) by season without the airport rule.

    The roughness uses the same radius and weighting as at the station, over
    all directions. ``radius_m`` defaults to ``config/landcover.toml``.
    """
    settings = config.load("landcover")
    area = settings["around_site"]
    radius_m = radius_m if radius_m is not None else area["radius_m"]
    dlat, dlon = area["window_deg"]
    classes, west, north = fetch(lat0 - dlat, lat0 + dlat, lon0 - dlon, lon0 + dlon, name)
    distance, _, _, _ = cell_geometry(classes, west, north, lat0, lon0)
    types = type_array(classes)
    names = list(settings["tables"]["roughness"])
    inside = (distance <= radius_m) & (types >= 0)
    shares = {names[i]: float((types[inside] == i).mean()) for i in range(len(names)) if (types[inside] == i).any()}
    near = (distance <= settings["around_station"]["roughness_radius_m"]) & (types >= 0)
    z0 = {season: _weighted_z0(types[near], distance[near], _season_index(season)) for season in settings["tables"]["seasons"]}
    return {"shares": shares, "z0_1km": z0}


def build() -> dict:
    """Write the surface characteristics table for AERMET and the land use summaries.

    Returns the station and site results of ``station_characteristics`` and
    ``setting``.
    """
    site = config.site()
    met = site["meteorology"]
    settings = config.load("landcover")
    station_area = settings["around_station"]
    roughness_km = station_area["roughness_radius_m"] / units.M_PER_KM
    box_km = 2 * station_area["box_half_width_m"] / units.M_PER_KM
    site_km = settings["around_site"]["radius_m"] / units.M_PER_KM
    result = station_characteristics(met["surface_latitude"], met["surface_longitude"])

    # AERMET's sector table: one row per sector and season. Albedo and Bowen
    # ratio are the same in every sector; the roughness varies.
    rows = []
    for s in result["sectors"]:
        for season in settings["tables"]["seasons"]:
            rows.append({"season": season, "sector": s["sector"], "start_deg": int(s["start_deg"]),
                         "end_deg": int(s["end_deg"]), "albedo": round(result["albedo"][season], 3),
                         "bowen_average": round(result["bowen"][season]["average"], 3),
                         "bowen_wet": round(result["bowen"][season]["wet"], 3),
                         "bowen_dry": round(result["bowen"][season]["dry"], 3),
                         "roughness_m": round(s["z0"][season], 4)})
    config.write_csv(config.MET / "surface_characteristics.csv", rows)

    # Land use shares of each sector within the roughness radius.
    sector_rows = []
    for s in result["sectors"]:
        row = {"sector": s["sector"], "start_deg": int(s["start_deg"]), "end_deg": int(s["end_deg"]),
               f"cells_within_{roughness_km:g}km": s["cells"], "dominant_type": s["dominant"]}
        for land_type in settings["tables"]["roughness"]:
            row[land_type.replace(" ", "_") + "_share"] = round(s["shares"].get(land_type, 0.0), 3)
        sector_rows.append(row)
    config.write_csv(config.RESULTS / "landcover_sectors_met_station.csv", sector_rows)

    # Land use shares of the station box and around the notional site, largest first.
    here = setting(site["site"]["latitude"], site["site"]["longitude"])
    summary = [{"place": f"{box_km:g} km by {box_km:g} km around the meteorological station", "land_type": k,
                "share": round(v, 3)}
               for k, v in sorted(result["box_shares"].items(), key=lambda kv: -kv[1])]
    summary += [{"place": f"within {site_km:g} km of the notional site", "land_type": k, "share": round(v, 3)}
                for k, v in sorted(here["shares"].items(), key=lambda kv: -kv[1])]
    config.write_csv(config.RESULTS / "landcover_shares.csv", summary)

    print("land cover: roughness by sector (summer, m): " + ", ".join(f"{s['z0']['summer']:.3f}" for s in result["sectors"]))
    print("land cover: albedo " + ", ".join(f"{k} {v:.3f}" for k, v in result["albedo"].items()))
    print(f"land cover: Bowen ({result['moisture']} moisture) "
          + ", ".join(f"{k} {v[result['moisture']]:.2f}" for k, v in result["bowen"].items()))
    print(f"land cover: within {site_km:g} km of the site "
          + ", ".join(f"{k} {v:.0%}" for k, v in sorted(here["shares"].items(), key=lambda kv: -kv[1])))
    print(f"land cover: {roughness_km:g} km roughness at the site without the airport rule (summer) "
          + f"{here['z0_1km']['summer']:.2f} m")
    return {"station": result, "site": here}
