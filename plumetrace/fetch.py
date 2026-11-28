"""Downloads: the public data and the model programs.

Everything fetched goes to folders that are not tracked (``_raw`` for data,
``_tools`` for programs). A file already present is left alone. The model
archives are compared with the SHA-256 values recorded when the results in
this repository were produced, because a new model version can change them.
The addresses, the recorded values and the request settings are in
``config/downloads.toml``; the stations and years are in ``config/site.toml``.
The land cover windows are fetched by the ``landcover`` step itself.
"""

from __future__ import annotations

import hashlib
import shutil
import urllib.request
import zipfile

from . import config
from .background import ARCHIVE

_CFG = config.load("downloads")

SCRAM = _CFG["programs"]["scram"]

# archive name: (address, SHA-256 of the archive, folder under _tools, members to extract or None for all)
PROGRAMS = {
    a["name"]: (f"{SCRAM}/{a['path']}", a["sha256"], a["folder"], a.get("members"))
    for a in _CFG["programs"]["archive"]
}


def download(url: str, path) -> bool:
    """Fetch one file unless it is already there. Returns True when it was downloaded.

    The file is written under a ``.partial`` name and renamed when complete,
    so an interrupted download is never taken for a finished one.
    """
    if path.exists() and path.stat().st_size > 0:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    agent = _CFG["http"]["user_agent"].format(name=config.site()["project"]["name"])
    request = urllib.request.Request(url, headers={"User-Agent": agent})
    with urllib.request.urlopen(request, timeout=_CFG["http"]["timeout_s"]) as response, partial.open("wb") as out:
        shutil.copyfileobj(response, out)
    partial.replace(path)
    return True


def sha256(path) -> str:
    """SHA-256 of a file as a hexadecimal string, read in blocks of 1 MiB."""
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def programs() -> None:
    """AERMOD, AERMET, AERSCREEN with MAKEMET, and BPIPPRM from the EPA's SCRAM site.

    Stops with an error when an archive differs from the recorded SHA-256.
    Members already unpacked are not overwritten.
    """
    for name, (url, expected, folder, members) in PROGRAMS.items():
        archive = config.TOOLS / "dl" / name
        new = download(url, archive)
        found = sha256(archive)
        if found != expected:
            raise SystemExit(f"fetch: {name} differs from the archive these results were made with.\n"
                             f"  expected {expected}\n  found    {found}\n"
                             "A newer model version may be posted. Results can then differ from the tables here. "
                             "To accept the newer version, update the recorded value in config/downloads.toml.")
        target = config.TOOLS / folder
        target.mkdir(parents=True, exist_ok=True)
        with zipfile.ZipFile(archive) as bundle:
            for member in bundle.namelist():
                if members is None or member in members:
                    if not (target / member).exists():
                        bundle.extract(member, target)
        print(f"fetch: {name}: {'downloaded' if new else 'present'}, checksum matches")


def _utc_years(years: list[int], utc_offset_h: float) -> list[int]:
    """Calendar years of UTC data that cover the local-time years.

    Surface files are split by UTC year. West of Greenwich the last local
    hours of the final year fall in the next UTC year; east of it the first
    local hours fall in the previous one.
    """
    years = list(years)
    if utc_offset_h < 0:
        return years + [max(years) + 1]
    if utc_offset_h > 0:
        return [min(years) - 1] + years
    return years


def data() -> None:
    """Surface hours, soundings and the baseline station's archive files."""
    site = config.site()
    m = site["meteorology"]
    noaa = _CFG["noaa"]

    # NOAA Integrated Surface Database: one file per station and UTC year.
    for year in _utc_years(m["years"], site["site"]["utc_offset_h"]):
        station = m["surface_usaf_wban"]
        new = download(noaa["isd_url"].format(year=year, station=station), config.RAW / "noaa" / f"{station}-{year}.gz")
        print(f"fetch: surface hours {station} {year}: {'downloaded' if new else 'present'}")

    # IGRA soundings, the whole record of each station: the base station and the alternate.
    for station in (m["upper_air_igra_id"], m["upper_air_alternate_igra_id"]):
        new = download(noaa["igra_url"].format(station=station), config.RAW / "noaa" / f"{station}-data.txt.zip")
        print(f"fetch: soundings {station}: {'downloaded' if new else 'present'}")

    # BC air data archive: one file per parameter and year, holding every station.
    for year in site["baseline"]["years"]:
        for parameter in config.load("baseline")["parameters"]["fetched"]:
            new = download(ARCHIVE.format(year=year, parameter=parameter),
                           config.RAW / "bc_air" / f"{parameter}_{year}.parquet")
            print(f"fetch: baseline {parameter} {year}: {'downloaded' if new else 'present'}")


def build() -> None:
    """Fetch the programs, then the data."""
    programs()
    data()
