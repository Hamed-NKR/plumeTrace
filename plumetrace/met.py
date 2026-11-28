"""Meteorology for AERMOD through AERMET.

Hourly surface observations of the airport come from the NOAA Integrated
Surface Database (the format AERMET reads directly) and soundings from the
NOAA Integrated Global Radiosonde Archive, the source the BC guideline names.
Both archives report in UTC and AERMET shifts them to local standard time, so
the files are prepared a few hours beyond each end of the model period.

Options follow the BC guideline (section 5.8): wind directions reported to ten
degrees are randomized, and the low-wind adjustment of the friction velocity
is left off.

Reads the station and period from ``config/site.toml``, the processing options
from ``config/meteorology.toml``, the raw archives from ``_raw/noaa`` and the
sector table ``met/surface_characteristics.csv`` written by the land cover
step. Writes the AERMET run to ``_work/aermet/<tag>``, keeps its control file
and report in ``met/aermet``, and writes ``results/met_completeness_monthly.csv``
and ``results/met_summary.csv``.
"""

from __future__ import annotations

import gzip
import subprocess
import zipfile

from . import config, units

_SETTINGS = config.load("meteorology")

# NOAA archive addresses (config/downloads.toml), filled in by the fetch step
# with the station and the year.
ISD_URL = config.load("downloads")["noaa"]["isd_url"]
IGRA_URL = config.load("downloads")["noaa"]["igra_url"]

TAG = _SETTINGS["run"]["tag"]    # file stem of the base run


def work_dir(tag: str = "base"):
    """The work folder of one AERMET run, created if it does not exist."""
    path = config.WORK / "aermet" / tag
    path.mkdir(parents=True, exist_ok=True)
    return path


def _require_west_of_greenwich() -> None:
    """Stop if the site is east of Greenwich.

    The file preparation below pads the period at its end only: west of
    Greenwich the last local hours of 31 December fall on 1 January of the
    next UTC year. East of it the padding would be needed at the start.
    """
    if config.site()["site"]["utc_offset_h"] > 0:
        raise ValueError("the UTC padding of the meteorological files is written for a site west of Greenwich")


def prepare_surface(path) -> int:
    """Join the yearly surface files, in time order, into one file for AERMET.

    Returns the number of records written.
    """
    _require_west_of_greenwich()
    met = config.site()["meteorology"]
    years = list(met["years"]) + [max(met["years"]) + 1]     # the last local day ends in the next UTC year
    count = 0
    with path.open("w", encoding="latin-1", newline="\n") as out:
        for year in years:
            source = config.RAW / "noaa" / f"{met['surface_usaf_wban']}-{year}.gz"
            with gzip.open(source, "rt", encoding="latin-1") as handle:
                for line in handle:
                    # Of the padding year only 1 January is kept. Columns 20 to 23
                    # of an ISD record hold the month and day (MMDD).
                    if year == years[-1] and line[19:23] != "0101":
                        break
                    out.write(line.rstrip("\r\n") + "\n")
                    count += 1
    return count


def prepare_upper_air(path, igra_id: str) -> int:
    """Cut the station's period-of-record sounding file to the model years, format unchanged.

    December of the year before and January of the year after are kept as a
    margin. Returns the number of soundings written.
    """
    met = config.site()["meteorology"]
    first, last = min(met["years"]) - 1, max(met["years"]) + 1
    source = config.RAW / "noaa" / f"{igra_id}-data.txt.zip"
    soundings = 0
    keep = False
    with zipfile.ZipFile(source) as archive, path.open("w", encoding="ascii", newline="\n") as out:
        with archive.open(archive.namelist()[0]) as handle:
            for raw in handle:
                line = raw.decode("ascii", errors="replace")
                # A header line starts with "#" and opens one sounding; its level
                # lines follow until the next header. Year and month sit in
                # columns 14 to 17 and 19 to 20 of the header.
                if line.startswith("#"):
                    year, month = int(line[13:17]), int(line[18:20])
                    keep = (year == first and month == 12) or (first < year < last) or (year == last and month == 1)
                    soundings += keep
                if keep:
                    out.write(line.rstrip("\r\n") + "\n")
    return soundings


def site_char_lines(roughness: float | None = None) -> list[str]:
    """FREQ_SECT, SECTOR and SITE_CHAR lines from the surface characteristics table.

    ``roughness`` replaces the tabulated roughness length (m) in every sector
    and season. The Bowen ratio is taken from the moisture class of the land
    cover settings.
    """
    rows = config.read_csv(config.MET / "surface_characteristics.csv")
    bowen_column = f"bowen_{config.load('landcover')['method']['moisture']}"
    seasons = {"winter": 1, "spring": 2, "summer": 3, "autumn": 4}     # AERMET's season numbers
    sectors = sorted({(int(r["sector"]), int(r["start_deg"]), int(r["end_deg"])) for r in rows})
    lines = [f"   FREQ_SECT  SEASONAL {len(sectors)}"]
    lines += [f"   SECTOR     {k} {start} {end}" for k, start, end in sectors]
    # One SITE_CHAR line per season and sector: albedo, Bowen ratio, roughness (m).
    for row in sorted(rows, key=lambda r: (seasons[r["season"]], int(r["sector"]))):
        lines.append(f"   SITE_CHAR  {seasons[row['season']]} {int(row['sector'])} "
                     f"{float(row['albedo']):.3f} {float(row[bowen_column]):.3f} "
                     f"{roughness if roughness is not None else float(row['roughness_m']):.4f}")
    return lines


def _location(latitude: float, longitude: float) -> str:
    """Latitude and longitude as AERMET's LOCATION keyword writes them, e.g. ``49.195N 123.184W``."""
    ns = "N" if latitude >= 0 else "S"
    ew = "E" if longitude >= 0 else "W"
    return f"{abs(latitude):.3f}{ns} {abs(longitude):.3f}{ew}"


def control_file(tag: str, upper_air: dict, roughness: float | None = None) -> str:
    """The combined stage 1 and stage 2 control file, as text.

    ``upper_air`` holds the sounding station's ``id``, ``lat``, ``lon`` (degrees)
    and ``elev`` (m).
    """
    _require_west_of_greenwich()
    met = config.site()["meteorology"]
    tz = -config.site()["site"]["utc_offset_h"]     # hours behind UTC, positive west of Greenwich, as LOCATION expects
    y0, y1 = min(met["years"]), max(met["years"])
    lines = [
        "JOB",
        f"   REPORT     {tag}.rpt",
        f"   MESSAGES   {tag}.msg",
        # Stage 1, soundings. The extract starts a day early to cover the shift
        # from UTC to local time.
        "UPPERAIR",
        "   DATA       upper_air.igra IGRA",
        "   EXTRACT    upper_air_extract.txt",
        "   QAOUT      upper_air_qa.txt",
        f"   XDATES     {y0 - 1}/12/31 TO {y1}/12/31",
        f"   LOCATION   {upper_air['id']} {_location(upper_air['lat'], upper_air['lon'])} {tz} {upper_air['elev']:.1f}",
        # Stage 1, hourly surface observations. The station number is the WBAN
        # half of the USAF-WBAN identifier.
        "SURFACE",
        "   DATA       surface.isd ISHD",
        "   EXTRACT    surface_extract.txt",
        "   QAOUT      surface_qa.txt",
        f"   XDATES     {y0}/01/01 TO {y1}/12/31",
        f"   LOCATION   {met['surface_usaf_wban'].split('-')[1]} "
        f"{_location(met['surface_latitude'], met['surface_longitude'])} {tz} {met['surface_elevation_m']:.1f}",
        # Stage 2, the boundary-layer parameters for AERMOD.
        "METPREP",
        f"   XDATES     {y0}/01/01 TO {y1}/12/31",
        f"   OUTPUT     {tag}.sfc",
        f"   PROFILE    {tag}.pfl",
    ]
    lines += [f"   METHOD     {method}" for method in _SETTINGS["aermet"]["methods"]]
    lines.append(f"   NWS_HGT    WIND {met['anemometer_height_m']:.1f}")
    lines += site_char_lines(roughness)
    return "\n".join(lines) + "\n"


def run(tag: str | None = None, alternate_upper_air: bool = False, roughness: float | None = None) -> None:
    """Prepare the inputs and run AERMET in ``_work/aermet/<tag>``.

    ``tag`` defaults to the base run's tag. ``alternate_upper_air`` uses the
    second sounding station of the case, and ``roughness`` one roughness length
    (m) for every sector and season. Both exist for the sensitivity runs.
    """
    tag = tag or TAG
    met = config.site()["meteorology"]
    work = work_dir(tag)
    prefix = "upper_air_alternate" if alternate_upper_air else "upper_air"
    ua = {"igra": met[f"{prefix}_igra_id"], "id": met[f"{prefix}_id"], "lat": met[f"{prefix}_latitude"],
          "lon": met[f"{prefix}_longitude"], "elev": met[f"{prefix}_elevation_m"]}
    n_surface = prepare_surface(work / "surface.isd")
    n_soundings = prepare_upper_air(work / "upper_air.igra", ua["igra"])
    (work / f"{tag}.inp").write_text(control_file(tag, ua, roughness), encoding="ascii", newline="\r\n")
    exe = config.TOOLS / "aermet" / "aermet.exe"
    with (work / "run.log").open("w") as log:
        subprocess.run([str(exe), f"{tag}.inp"], cwd=work, stdout=log, stderr=subprocess.STDOUT, check=False)
    print(f"aermet: {n_surface} surface records and {n_soundings} soundings prepared in {work}")
    # AERMET closes its screen log with the run status; the last lines are enough.
    tail = (work / "run.log").read_text(errors="replace").strip().splitlines()[-3:]
    print("aermet: " + " | ".join(t.strip() for t in tail))


def build() -> None:
    """Run AERMET for the base case and keep its control file and report in ``met/aermet``."""
    run(TAG)
    keep = config.MET / "aermet"
    keep.mkdir(parents=True, exist_ok=True)
    work = work_dir(TAG)
    for name in [f"{TAG}.inp", f"{TAG}.rpt"]:
        if (work / name).exists():
            config.keep_copy(work / name, keep / name)


# ------------------------------------------------------------------------- QA

# Columns of the AERMET surface file, in file order.
SFC_COLUMNS = ["year", "month", "day", "jday", "hour", "heat_flux", "ustar", "wstar", "vptg", "zic", "zim",
               "monin_obukhov", "z0", "bowen", "albedo", "wind_speed", "wind_direction", "zref", "temperature",
               "ztemp", "precip_code", "precip_rate", "humidity", "pressure", "cloud_cover", "wind_flag", "subs"]


def read_sfc(path):
    """The AERMET surface file as a table, with validity flags as AERMOD applies them.

    ``calm`` marks a reported wind speed of zero. ``missing`` marks an hour that
    AERMOD cannot model because wind, temperature or a boundary-layer parameter
    is absent. ``valid`` hours are the rest.
    """
    import pandas as pd
    frame = pd.read_csv(path, sep=r"\s+", skiprows=1, header=None, names=SFC_COLUMNS)   # first line is the header record
    frame["calm"] = frame["wind_speed"] == 0.0
    # AERMET's missing-value codes: 999 for wind and temperature, -9 for u* and
    # w*, -99999 for the Monin-Obukhov length and -999 for mixing heights.
    wind_missing = (frame["wind_speed"] >= 900) | (frame["wind_direction"] >= 900)
    temperature_missing = frame["temperature"] >= 900
    pbl_missing = (frame["ustar"] < -8) | (frame["monin_obukhov"] < -90000) | (frame["zim"] < -900)
    convective = frame["monin_obukhov"].between(-90000, 0, inclusive="neither")
    pbl_missing |= convective & ((frame["zic"] < -900) | (frame["wstar"] < -8))   # no sounding, no convective layer
    frame["missing"] = ~frame["calm"] & (wind_missing | temperature_missing | pbl_missing)
    frame["valid"] = ~frame["calm"] & ~frame["missing"]
    return frame


def _runs(flags) -> list[int]:
    """Lengths of consecutive runs of True in a boolean sequence."""
    out, n = [], 0
    for flag in flags:
        if flag:
            n += 1
        elif n:
            out.append(n)
            n = 0
    if n:
        out.append(n)
    return out


def qa(tag: str | None = None) -> dict:
    """Completeness by month and variable, calms and hour accounting, from the surface file and AERMET's messages.

    Writes the monthly and summary tables and returns the summary as a dictionary.
    """
    import calendar
    tag = tag or TAG
    met = config.site()["meteorology"]
    rules = _SETTINGS["completeness"]
    threshold = rules["threshold_pct"]
    long_calm = rules["long_calm_run_h"]
    frame = read_sfc(work_dir(tag) / f"{tag}.sfc")
    expected = sum(366 if calendar.isleap(y) else 365 for y in met["years"]) * 24

    # Days for which AERMET found no morning sounding, and so computed no convective parameters.
    no_sounding: dict[tuple[int, int], int] = {}
    for line in (work_dir(tag) / f"{tag}.msg").read_text(encoding="ascii", errors="replace").splitlines():
        if "NO SOUNDING AVAILABLE FOR DATE" in line:
            date = line.split("FOR DATE")[1].split()[0]     # YYYYMMDD
            key = (int(date[:4]), int(date[4:6]))
            no_sounding[key] = no_sounding.get(key, 0) + 1

    # Recovery of each variable in each month, as a share of the hours (or days,
    # for soundings) of the calendar month. A calm hour has no direction by
    # definition and counts as recovered. Cloud cover 99 is AERMET's missing code.
    monthly = []
    for (year, month), group in frame.groupby(["year", "month"]):
        days = calendar.monthrange(int(year), int(month))[1]
        hours = days * 24
        row = {"year": int(year), "month": int(month), "hours_expected": hours, "rows_in_file": len(group),
               "wind_speed_pct": units.PERCENT * (group["wind_speed"] < 900).sum() / hours,
               "wind_direction_pct": units.PERCENT * ((group["wind_direction"] < 900) | group["calm"]).sum() / hours,
               "temperature_pct": units.PERCENT * (group["temperature"] < 900).sum() / hours,
               "cloud_cover_pct": units.PERCENT * (group["cloud_cover"] < 99).sum() / hours,
               "soundings_pct": units.PERCENT * (days - no_sounding.get((int(year), int(month)), 0)) / days,
               "calm_hours": int(group["calm"].sum()), "missing_hours": int(group["missing"].sum()),
               "valid_model_hours_pct": units.PERCENT * group["valid"].sum() / hours}
        monthly.append({k: (round(v, 1) if isinstance(v, float) else v) for k, v in row.items()})
    config.write_csv(config.RESULTS / "met_completeness_monthly.csv", monthly)

    # Summary over the whole period: the months that fail the recovery test,
    # calm and missing hours with their longest runs, and the substitutions
    # AERMET made (the last column of the surface file lists them by code).
    variables = rules["variables"]
    below = [(m["year"], m["month"], v, m[v]) for m in monthly for v in variables if m[v] < threshold]
    calm_runs = _runs(frame["calm"].tolist())
    missing_runs = _runs(frame["missing"].tolist())
    subs = frame["subs"].value_counts().to_dict()
    summary = {
        "hours_expected": expected, "rows_in_file": len(frame),
        "calm_hours": int(frame["calm"].sum()), "calm_pct": round(units.PERCENT * frame["calm"].mean(), 2),
        "longest_calm_run_h": max(calm_runs, default=0),
        f"calm_runs_of_{long_calm}h_or_more": sum(1 for r in calm_runs if r >= long_calm),
        "missing_hours": int(frame["missing"].sum()), "missing_pct": round(units.PERCENT * frame["missing"].mean(), 2),
        "longest_missing_run_h": max(missing_runs, default=0),
        "valid_model_hours": int(frame["valid"].sum()), "valid_model_hours_pct": round(units.PERCENT * frame["valid"].mean(), 2),
        "hours_with_cloud_cover_substituted": int(sum(v for k, v in subs.items() if "CC" in k)),
        "hours_with_temperature_substituted": int(sum(v for k, v in subs.items() if "TT" in k)),
        f"months_below_{threshold:g}pct_any_variable": len({(y, m) for y, m, _, _ in below}),
        "days_without_a_sounding": sum(no_sounding.values()),
        "lowest_monthly_completeness_pct": min(m[v] for m in monthly for v in variables),
        "temperature_min_k": float(frame.loc[frame["temperature"] < 900, "temperature"].min()),
        "temperature_max_k": float(frame.loc[frame["temperature"] < 900, "temperature"].max()),
        "lowest_nonzero_wind_speed_m_s": float(frame.loc[frame["wind_speed"] > 0, "wind_speed"].min()),
    }
    config.write_csv(config.RESULTS / "met_summary.csv", [{"quantity": k, "value": v} for k, v in summary.items()])

    for year, group in frame.groupby("year"):
        print(f"met qa: {int(year)}: {len(group)} hours, calm {group['calm'].mean():.1%}, missing {group['missing'].mean():.1%}, "
              f"valid {group['valid'].mean():.1%}")
    print(f"met qa: lowest monthly completeness of any variable {summary['lowest_monthly_completeness_pct']}%, "
          f"months below {threshold:g}%: {summary[f'months_below_{threshold:g}pct_any_variable']}")
    print(f"met qa: longest calm run {summary['longest_calm_run_h']} h, longest missing run {summary['longest_missing_run_h']} h")
    for item in below[:12]:
        print(f"met qa: below {threshold:g}%: {item}")
    return summary


def build_all() -> None:
    """Process the meteorology and write its completeness tables."""
    build()
    qa(TAG)
