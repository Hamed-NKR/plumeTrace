# Third-party notices

The licence of this repository (GPL-3.0-or-later) covers its original code and text only. The programs, data sets and documents below belong to their publishers and keep their own terms. None of the programs, raw data files or documents is included in the repository. The `fetch` step downloads the programs and the data from their publishers, except CALPUFF, which is obtained separately.

## Model programs

| Program | Version used | Publisher | In this repository |
|---|---|---|---|
| AERMOD | 26135 | US Environmental Protection Agency, Support Center for Regulatory Atmospheric Modeling (SCRAM) | Input files and summary output written by this project's runs |
| AERMET | 26135 | US EPA, SCRAM | Control file and the program's report |
| AERSCREEN with MAKEMET | 21112 | US EPA, SCRAM | Prompt answers, restart files and output of this project's runs |
| BPIPPRM | 04274 | US EPA, SCRAM | Input and output of this project's run |
| CALPUFF | 5.8.4, an earlier EPA-approved release | Its developer, under the program's own licence agreement. Not fetched by the `fetch` step | A table of the settings this project changed, and result tables. No program file, control file or guide text |

The EPA programs are published at [epa.gov/scram](https://www.epa.gov/scram). The user's guides of all five programs are the reference for every keyword and setting in the input files here. For CALPUFF that is Scire, Strimaitis and Yamartino, *A User's Guide for the CALPUFF Dispersion Model (Version 5)*, Earth Tech, 2000.

## Data

| Data set | Publisher and terms | In this repository |
|---|---|---|
| Integrated Surface Database, hourly observations | NOAA National Centers for Environmental Information. Observations from stations outside the United States can carry conditions on redistribution under WMO Resolution 40 | Completeness statistics, wind roses and summary tables only. The raw files and AERMET's surface and profile files are not included |
| Integrated Global Radiosonde Archive | NOAA National Centers for Environmental Information | Nothing but the station identifiers |
| BC air data archive, validated hourly data | Province of British Columbia, under the Open Government Licence - British Columbia | Yearly statistics of one station |
| 2020 Land Cover of Canada, 30 m | Natural Resources Canada, under the Open Government Licence - Canada | Land cover shares, the surface characteristics derived from them, and one map drawn from the raster |

Contains information licensed under the Open Government Licence - Canada.

Contains information licensed under the Open Government Licence - British Columbia.

## Documents

Values taken from these documents are listed one by one, with table and basis, in `inventory/evidence_register.csv`, and the documents are listed in `inventory/documents.csv`. No document text is reproduced.

| Document | Publisher | Use |
|---|---|---|
| Exhaust emission data sheet of the generator set | The engine's manufacturer, as reproduced in a public permit file of the Washington State Department of Ecology | Emission factors, fuel rate, exhaust flow and temperature by load |
| AP-42, Compilation of Air Pollutant Emission Factors, sections 1.4, 3.4 and 13.4 | US EPA | Boiler and cooling tower factors, generator cross-check |
| Method 19, Table 19-2 | US EPA | Flue gas volume of the boiler |
| 40 CFR Part 1039, Appendix I | US EPA | Certification standard, as a cross-check |
| British Columbia Air Quality Dispersion Modelling Guideline, July 2026 | Province of British Columbia | Method. Its tables of surface characteristics by land use and season are held as data in `config/landcover.toml` |
| Guidance for NO2 Dispersion Modelling in British Columbia, July 2022 | Province of British Columbia | NO2 method. The ARM2 coefficients of its Table A-2 are held as data in `config/no2.toml` |
| Ambient air quality objectives | Metro Vancouver Regional District, Province of British Columbia | Objective values and their forms, in `config/site.toml` |

## Python packages

Installed from the Python Package Index by `requirements.txt` and not included here.

| Package | Licence |
|---|---|
| NumPy | BSD 3-Clause |
| pandas | BSD 3-Clause |
| Matplotlib | Matplotlib licence (based on the Python Software Foundation licence) |
| openpyxl | MIT |
| Pillow | MIT-CMU |
| PyArrow | Apache 2.0 |
