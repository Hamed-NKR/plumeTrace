"""Downloads: the public data and the model programs.

Everything fetched goes to folders that are not tracked (``_raw`` for data,
``_tools`` for programs). A complete file already present is left alone. The model
archives are compared with the SHA-256 values recorded when the results in
this repository were produced, because a new model version can change them.
The addresses, the recorded values and the request settings are in
``config/downloads.toml``. The stations and years are in ``config/site.toml``.
The land cover windows are fetched by the ``landcover`` step itself.
"""

from __future__ import annotations

import logging
import shutil
import urllib.request
import zipfile
import zlib

from . import config
from .background import ARCHIVE
from .runs import sha256, unused

LOG = logging.getLogger(__name__)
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
    so an interrupted download is never taken for a finished one. A transfer
    that ends before the length the server announced is an error.
    """
    if path.exists() and path.stat().st_size > 0:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    agent = _CFG["http"]["user_agent"].format(name=config.site()["project"]["name"])
    request = urllib.request.Request(url, headers={"User-Agent": agent})
    with urllib.request.urlopen(request, timeout=_CFG["http"]["timeout_s"]) as response, partial.open("wb") as out:
        shutil.copyfileobj(response, out)
        announced = response.headers.get("Content-Length")
    if announced and partial.stat().st_size != int(announced):
        raise OSError(f"{url} ended after {partial.stat().st_size} of {announced} bytes")
    partial.replace(path)
    return True


def unpack(bundle: zipfile.ZipFile, member: str, target) -> None:
    """Extract one member of an archive unless the same file is already there.

    A file of another length or content, such as one left by an interrupted
    extraction, is kept beside the new one as ``<member>.replaced``.
    """
    info = bundle.getinfo(member)
    path = target / member
    if info.is_dir():
        path.mkdir(parents=True, exist_ok=True)
        return
    if path.is_file() and path.stat().st_size == info.file_size and zlib.crc32(path.read_bytes()) == info.CRC:
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    partial = path.with_name(path.name + ".partial")
    with bundle.open(info) as source, partial.open("wb") as out:
        shutil.copyfileobj(source, out)
    if path.exists():
        kept = path.rename(unused(path.with_name(path.name + ".replaced")))
        LOG.warning("fetch: %s differed from the archive and is kept as %s", path, kept.name)
    partial.replace(path)


def programs() -> None:
    """AERMOD, AERMET, AERSCREEN with MAKEMET, and BPIPPRM from the EPA's SCRAM site.

    Stops with an error when an archive differs from the recorded SHA-256.
    Members already unpacked and intact are left alone.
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
                    unpack(bundle, member, target)
        LOG.info("fetch: %s: %s, checksum matches", name, _state(new))


def _state(new: bool) -> str:
    """How a file came to be there, for the messages."""
    return "downloaded" if new else "present"


def _utc_years(years: list[int], utc_offset_h: float) -> list[int]:
    """Calendar years of UTC data that cover the local-time years.

    Surface files are split by UTC year. West of Greenwich the last local
    hours of the final year fall in the next UTC year. East of it the first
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
        LOG.info("fetch: surface hours %s %s: %s", station, year, _state(new))

    # IGRA soundings, the whole record of each station: the base station and the alternate.
    for station in (m["upper_air_igra_id"], m["upper_air_alternate_igra_id"]):
        new = download(noaa["igra_url"].format(station=station), config.RAW / "noaa" / f"{station}-data.txt.zip")
        LOG.info("fetch: soundings %s: %s", station, _state(new))

    # BC air data archive: one file per parameter and year, holding every station.
    for year in site["baseline"]["years"]:
        for parameter in config.load("baseline")["parameters"]["fetched"]:
            new = download(ARCHIVE.format(year=year, parameter=parameter),
                           config.RAW / "bc_air" / f"{parameter}_{year}.parquet")
            LOG.info("fetch: baseline %s %s: %s", parameter, year, _state(new))


def build() -> None:
    """Fetch the programs, then the data."""
    programs()
    data()
