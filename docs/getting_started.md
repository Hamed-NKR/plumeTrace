# Getting started

## What is needed

| Item | Why |
|---|---|
| Windows | The EPA programs are Windows builds |
| Python 3.14 | The version the pinned packages in `requirements.txt` were used with, and the oldest one that `pyproject.toml` accepts |
| About 8 GB of free disk space | The hourly model output of all runs takes about 5.5 GB, and each AERMOD run needs more until its output is converted |
| Internet access for `fetch` and `landcover` | Model programs and public data are downloaded, not stored in the repository. `landcover` reads the federal land cover service. The BC station files are province-wide and total about 45 MB |
| Excel | Only for the `workbook` step, which lets Excel recalculate and save the inventory workbook |

## Run it

Run every command from the repository root. The `python` of the first command must be Python 3.14.

```powershell
python -m venv .venv
```

```powershell
.venv\Scripts\python -m pip install -r requirements.txt
```

```powershell
.venv\Scripts\python -m plumetrace fetch
```

```powershell
.venv\Scripts\python -m plumetrace all
```

`fetch` downloads AERMOD, AERMET, AERSCREEN with MAKEMET and BPIPPRM from the EPA, the airport's hourly observations and the soundings from NOAA, and the baseline station's files from the BC air data archive. Each model archive is compared with a recorded SHA-256 value. If the EPA has posted a newer version the step stops and says so, because a new version can change the results. To go on with the newer version, replace the recorded value in `config/downloads.toml` and expect the tables to differ.

`all` runs the steps below in order, except the ones marked optional or not part of `all`. A single step can be run by its name. `fetch` and the run steps create three folders that are not tracked: `_tools` (programs), `_raw` (downloads) and `_work` (model output). The whole run takes about an hour and a half, plus the downloads.

`all` ends with `check-report`, which should report every check passing, and `git status` should show no change under `results/`, `figures/` or the pages. The model files kept under `models/` and `met/` carry the date and time of their run, so they change when that run is made again.

| Step | Module | What it does | Time |
|---|---|---|---|
| `fetch` | `fetch` | Downloads the EPA programs and the public data, and checks the program archives against recorded SHA-256 values. Not part of `all`. The BC station files come over `ftp`, which some networks block | minutes |
| `inventory` | `inventory` | Emission rates, release parameters and annual totals from the evidence register | seconds |
| `landcover` | `landcover` | Surface characteristics from the land cover raster | under a minute |
| `met` | `met` | AERMET, and the completeness tables | a few minutes |
| `bpip` | `bpip` | Building downwash inputs | seconds |
| `aerscreen` | `aerscreen` | One generator at four loads | a few minutes |
| `aermod` | `aermod` | The unit-rate run with hourly output at every receptor | about 15 minutes |
| `baseline` | `background` | Baseline statistics from the station data | seconds |
| `results` | `post` | Scenarios, NO2 tiers, the ozone table, statistics, result tables | under a minute |
| `sensitivity` | `sensitivity` | Eight more AERMOD runs and three more AERMET runs on the near receptors. Finished runs are kept and reused | about an hour |
| `figures` | `plots` | Every figure, from the result tables | under a minute |
| `tables` | `report` | The tables inside the README and the notes | seconds |
| `check-runs` | `checks` | The four direct AERMOD runs that the checks compare with. A finished run of the same case is kept, and `check-runs --rerun` repeats all four | about 15 minutes the first time |
| `check-report` | `checks` | Every check, from the worked cases to the direct runs. Saves the results of the checks and rebuilds the tables of the pages from them | under a minute |
| `validate` | `checks` | Not part of `all`. The same checks on the existing output. It starts no model and changes no output | under a minute |
| `compare` | `reference` | Not part of `all`. The files in `results/`, `figures/` and `models/` against the reference values in `reference/` | seconds |
| `record` | `reference` | Not part of `all`. Saves the present output as the new reference values, with a reason | seconds |
| `calpuff` | `calpuff` | Optional. One case in CALPUFF with two downwash treatments, sixteen runs, up to six at a time, and the comparison with AERMOD. Finished runs are kept and reused. The program is obtained separately (see the [CALPUFF note](calpuff.md)) | about 1.5 hours |
| `workbook` | `workbook` | Optional. Builds the inventory workbook, lets Excel recalculate and save it, and compares its values with the script. Needs Excel | under a minute |

## Check the output

```powershell
.venv\Scripts\python -m plumetrace validate
```

`validate` tests the output that is already there and leaves it as it is. It does not test whether that output belongs to the present files in `config/`, so the steps after a change to the case come first. It also compares the saved results of the checks with its own, and the saved ozone table with the station data. To rebuild the check output, run the other two steps in this order.

```powershell
.venv\Scripts\python -m plumetrace check-runs
```

```powershell
.venv\Scripts\python -m plumetrace check-report
```

`validate` and `check-report` need the model output, the station data and the result files of the steps before them, but not the figures. The base case of the sensitivity runs is compared with the full run when `results/sensitivity.csv` exists. Both stop with a message when a direct run is missing or damaged. Both end with exit status 1 if a check fails. An unknown step or option ends with exit status 2 before any step runs. [QA and limits](qa_and_limits.md) lists which step holds each check.

## Compare with the reference values

`reference/` holds a copy of every result table and a hash of every figure and of every file in `models/`. This command lists every number that differs by more than the tolerance and every text that differs, each with its file, row, column and both values. It also lists missing and new files, rows and columns, and the other files whose hash has changed. It ends with exit status 1 if there is any difference.

```powershell
.venv\Scripts\python -m plumetrace compare
```

The tables are compared cell by cell. The columns that identify a row are compared as text. The run dates and times that the model programs write are left out of the hashes. The hash of a figure depends on the version of Matplotlib and the fonts of the computer, so a figure drawn elsewhere can differ while its table is the same. The tolerances and the rules for dates are in `reference/settings.toml`, and a change to that file is a difference as well.

A change that is meant to move a value is recorded in two calls. The first prints the differences and a code, and leaves the reference values as they are. The second saves the new values, with the code and the reason that is to be kept.

```powershell
.venv\Scripts\python -m plumetrace record --reason="why the values change"
```

```powershell
.venv\Scripts\python -m plumetrace record --reason="why the values change" --confirm=code
```

The reason, the differences and the replaced tables are kept in `reference/history/`. Where no values have been recorded yet, `record` saves the present ones without a reason.

## Tests

The unit tests in `tests/` cover the unit conversions, the NO2 methods, the statistics, the reference values, the configuration schema, the records of the model runs, the check steps and the command line. One of them compares the values written in the code with the list in `tests/hardcoded_allowlist.toml`, and fails when a new one is added. It leaves out `checks.py`, and it passes the numbers -1, 0, 1 and 2 unless they are named settings, defaults or named arguments. They need no model program or download and take a minute or two.

```powershell
.venv\Scripts\python -m pip install -r requirements-dev.txt -e ".[gis,plot]"
```

```powershell
.venv\Scripts\python -m pytest
```

They complement the checks, which test the model output against direct runs and hand calculations.

The first command also installs the package in editable mode, so that the Python of `.venv` runs `-m plumetrace` from any folder. The files stay in the repository, and only this mode is supported, because the steps read `config/` and write their results beside the package. `gis` adds the reader of the land cover raster and `plot` adds Matplotlib.

Two more commands check the style and the types of the code. Their rules are in `pyproject.toml`.

```powershell
.venv\Scripts\python -m ruff check .
```

```powershell
.venv\Scripts\python -m mypy
```

GitHub runs the tests and these checks on Windows and Ubuntu, together with `ruff format --check .` for the layout of the files that `pyproject.toml` does not exclude and `compare` for `results/`, `figures/` and `models/`.

## Where things are

| To see | Open |
|---|---|
| The case: sources, scenarios, objectives, stations | `config/site.toml` |
| Every method choice and model setting, one file per topic | `config/*.toml` |
| Where each emission value comes from | `inventory/evidence_register.csv` |
| The choices and their basis in the guideline | `docs/modelling_plan.md` |
| The AERMOD input | `models/aermod/unit/aermod.inp` |
| Every result | `results/results_summary.csv` |
| What passed and what was compared | `results/check_report.csv` |

## Change the case

Edit `config/site.toml` and run the steps that depend on the change. A new stack height, for example, needs `inventory`, `bpip`, `aerscreen`, `aermod`, `results`, `sensitivity`, `figures` and `tables`. A change of the inventory also needs `workbook`, because a test compares the saved workbook with the case. A new test window or schedule needs only `results`, `sensitivity`, `figures` and `tables` before the checks, because the hourly responses do not change. The same holds for a new or changed scenario. When the test window or a scenario of the direct runs changes, `check-runs` comes before `check-report`. When the number of scheduled months changes, run `inventory` and `workbook` as well, because the annual test hours change.

A step that runs a model keeps its finished runs. It uses a run again when the inputs, the program, the code and the output files are unchanged, and repeats it otherwise, so no folder has to be deleted after a change to the case. After every change `check-runs` and then `check-report` come last, because the direct runs belong to the case too. The comparison with CALPUFF needs `calpuff` before `figures`. `run.json` in the folder of a run is its completion record, with the SHA-256 values of the inputs, the program and the output. It is written only after the output has been checked.

The files of a failed run stay in a folder whose name ends with `.failed` until the run is made again, and no step reads them. A run that was cut off can leave a folder that ends with `.staging`, which the next run clears. Output without a record is read, with a warning, if it passes the same checks. The step that makes such a run moves the old folder to `_work/unrecorded` and runs the model again. A folder with a file that was changed or added by hand is moved there as well. The folders there take the room of their output until they are deleted by hand.

Run one step at a time. Two programs cannot write the same run at once, but nothing keeps a step from reading a run that another step is replacing.

After `calpuff` or `workbook` is run on its own, run `figures`, `tables` and `check-report` again, so that the pages take up the new tables.

Five modules are not steps. `config` holds the paths and reads the configuration files, `schema` checks them, `units` holds the constants and conversions, `runs` starts the model programs and keeps their completion records, and `__main__` is the command line.

### Scenarios

Each `[[scenarios.run]]` table in `config/site.toml` is one scenario, and a case has one or more. `engines` says how many engines run and `hours` says when.

| `engines` | Meaning |
|---|---|
| `"none"` | The boiler alone. `hours` is `"every"`, and `load` is left out |
| `"one"` | Any one engine. Each hour and receptor takes the engine that gives the most there |
| `"all"` | The whole fleet, added up |

| `hours` | Meaning |
|---|---|
| `"every"` | Every hour of the model years |
| `"window"` | The hours of `test_window_hours` on every day |
| `"schedule"` | Each engine in its own hours of the monthly schedule. Not with `"one"` |
| `{ start_date = "2022-01-10", start_hour = 10, length_h = 72 }` | A dated period, here 72 hours from the hour ending 10:00 on 10 January 2022. It has to lie in the model years |

`load` is `"governing"` or `"emergency"` and names the loads in `config/aermod.toml`. With several loads, each hour and receptor takes the load that gives the most. The boiler runs in every hour of each scenario. `results` lists what is calculated, `fields` the columns that go into `receptor_fields.csv` for the maps, and `notes` the texts for the note column of `results_summary.csv`. The comments in `config/site.toml` describe each word that these lists can hold. No two scenarios may begin with the same word, since it starts the names of their columns. Only one may list the result `completeness` and only one the field `annual_no2_total_conversion`. `row_order` names every scenario once, in the order of the headline table.

Other files name a scenario by its `id`, and a name that `site.toml` does not have is refused. These keys are `scenario` in `[map_near]` and `[map_domain]` of `figures.toml`, `scenario` in each `[[columns]]` table of `sensitivity.toml`, and `fleet_scenario` and `unit_scenario` in `[direct_runs]` of `checks.toml`. All but the one of `sensitivity.toml` may be left out. A map without a scenario is not drawn. The direct runs without one are not made, and the check report says so.

## Add a case

The case described in these pages is at the root of the repository. A further case has a folder in `cases/`, and `--case` names it in any step. The name of the folder starts with a small letter and has only small letters, digits, hyphens and underscores.

```text
python -m plumetrace inventory --case=harbour
```

The folder `cases/harbour/` then takes the place of the root. It holds `case.toml` and the folders `config/` and `inventory/`, and the steps write `results/`, `figures/`, `met/`, `models/` and `_work/` beside them. `case.toml` has the same keys as `config/site.toml` and starts with the list `own_settings`, such as `own_settings = ["report", "landcover"]` for a case with its own `config/report.toml` and `config/landcover.toml`. Every other file is taken from `config/` at the root, so both cases follow a change there. `report.toml` is always an own file, because it lists the pages of the case, and `downloads.toml` never is. The model programs in `_tools/` and the station records in `_raw/` serve all cases, and the land cover windows of a case are in `_raw/landcover/harbour/`.

Three things come before the first step. `inventory/` needs its own `evidence_register.csv` and, for the workbook, `documents.csv`. Each page in `report.toml` has to exist in the folder of the case, with the marks between which its tables are written. The tables of the checks stay empty until `check-report` has run. `record` and `compare` read `reference/settings.toml` of the case. `fetch` keeps a file that is there already. A sounding archive, or the surface file of a model year, that was downloaded before that year ended has to be deleted from `_raw/noaa/`, so that `fetch` gets the whole record. This also holds for the surface file of the year after the last model year of another case, since that case needs only its first hours.

A case has one or more buildings, each in a `[[building]]` table with an `id` of its own. BPIPPRM is given all of them. AERSCREEN takes a single rectangular building with its sides along the axes, and `screening.building` names it. Another building may have any outline that does not cross itself. The `[boiler]` table may be left out together with `scenarios.boiler_hours_per_year`, and the case then has the generators as its only sources. A scenario with `engines = "none"` needs the boiler. A case with other buildings or stacks also needs its own `sensitivity.toml`, since the texts and the stack heights in it are those of the case at the root. A case with scenarios of its own lists `figures`, `sensitivity` and `checks` in `own_settings`, unless its scenarios have the ids that the files at the root name.

## Configuration

Values that describe the case or a method choice belong here. Some are written in the code, and `tests/hardcoded_allowlist.toml` lists each of them with the file and the table of its subject. Fixed parts of the programs' input formats, the layout of single figures and the answers of the worked cases stay in the code. The case is `config/site.toml`. The other files in `config/` hold the choices and settings of one topic each, with a comment on every key and the guideline section or table it comes from.

| File | Holds |
|---|---|
| `site.toml` | The site, buildings, property line, receptors, sources, scenarios, objectives, stations and screening temperatures |
| `inventory.toml` | Which register rows are read, the certification test-cycle weights, the evidence comparison, the workbook name and tolerances |
| `downloads.toml` | Program archives with their SHA-256 values, and the addresses of the data archives |
| `landcover.toml` | The land cover service, the averaging areas, the colours and names of the land use types on the map, and the guideline's tables of roughness, albedo and Bowen ratio |
| `meteorology.toml` | AERMET options and the completeness rule |
| `screening.toml` | AERSCREEN options |
| `aermod.toml` | AERMOD options, the load cases of the unit-rate run and the source identifiers |
| `no2.toml` | The ARM2 coefficients and bounds, and the ozone-limiting method |
| `statistics.toml` | The valid-day rule and the rank of the 98th percentile |
| `baseline.toml` | The baseline year, the archive's clock and the values it accepts, data capture and the ozone table |
| `runs.toml` | Time limits of the model programs except AERSCREEN, whose limit is in `screening.toml`, and how a finished or failed run is recognized |
| `sensitivity.toml` | Each sensitivity case and its parameters, and the scenarios whose numbers are reported for it |
| `calpuff.toml` | The CALPUFF grid, runs, comparison rules and control-file options |
| `checks.toml` | Tolerances and plausibility ranges of the checks, the scenarios of the direct runs, and the inputs of the worked cases |
| `report.toml` | Which pages carry generated tables, and which tables each page has to hold |
| `figures.toml` | Colours, type sizes and line widths of the figures, and the size, extents, levels and some of the texts of each |

The check described below reads every file once. The steps of one command then share what they read, so each takes a file from the disk at most once more. A missing file or a missing required key stops the run.

`plumetrace/schema.py` states the type, unit and allowed range of every key. Each command checks all files of `config/` against it before the first step runs. It also compares keys that depend on each other, such as a screened unit and the list of generators. A wrong configuration ends the command with exit status 2 and one line for each problem, with the file, the key and the reason. A problem that only a step can find, such as a missing row of the evidence register or a station file with a doubled stamp, ends that step with exit status 1.

```text
error: the configuration has to be corrected before a step can run

site.toml: generator.stack_height_m must be above 0 m, not -8.0.
```

The limits catch a slip such as a wrong unit or sign. They do not say that a value is right for the case. A new key needs a line in the schema, because an unknown key is refused as well. `schema_version` at the top of `site.toml` names the layout of all files in `config/`, and any other version is refused. The worked cases of the checks have a small plant of their own in `config/checks.toml`, so they hold for any case. `checks.py` calculates the answers that follow from the rates, the scheduled hours and the unit conversion inputs. The ARM2 answers, the 24-hour average with calm hours, the percentile ranks, the answers of the ozone-limiting method and the scheduled days of the year are fixed there. A change of the curves and their bounds, the daily statistics, the equilibrium ratio, or the scheduled weekday and months needs new ones.

## Reading order

1. The [README](../README.md) for the case and the headline result.
2. The [modelling plan](modelling_plan.md) for the choices.
3. The notes on the [inventory](inventory.md), [screening](screening.md), [meteorology](meteorology.md) and [refined modelling](refined_modelling.md).
4. [QA and limits](qa_and_limits.md) for what was checked and what the package does not show.
5. The [CALPUFF note](calpuff.md) for the same case in CALPUFF and the next step at a coastal site.
