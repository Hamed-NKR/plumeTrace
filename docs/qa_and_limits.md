# QA and limits

## What is checked

`python -m plumetrace validate` runs the checks on the existing output and changes none of it. `python -m plumetrace check-report` runs the same checks, rebuilds the tables of the pages, compares them again and writes [results/check_report.csv](../results/check_report.csv). Both fail if any check fails.

<!-- table:check_summary -->
| Group | Checks | Pass | Values reported, not tested |
| --- | ---: | ---: | ---: |
| Worked cases | 23 | 23 | 1 |
| Hand calculations | 8 | 8 |  |
| Meteorology | 4 | 4 | 1 |
| Direct AERMOD runs | 6 | 6 | 1 |
| Screening against the refined model | 1 | 1 | 1 |
| CALPUFF comparison | 5 | 5 | 1 |
| Pages and tables | 4 | 4 |  |
<!-- /table -->

Each group shows a different thing. A row marked reported states a value, cannot pass or fail, and is counted apart.

| Group | What it shows | How |
|---|---|---|
| Worked cases | The statistics AERMOD does not produce itself are formed correctly | Small synthetic series with answers known in advance, several of them run through the same scenario functions the results use: the schedule applied before the mean, engines combined before the statistic, the ARM2 curve at two published points and at its bounds, a 24-hour average with calm hours, a rolling window across midnight, the three-year statistic at each receptor, the rank of the 98th percentile |
| Hand calculations | The inventory is arithmetic a reader can repeat | Each rate rebuilt step by step from the register values, and the data sheet's columns tested against one another through the specific fuel consumption and the air-to-fuel ratio |
| Meteorology | The processed hours are the hours AERMOD used | Hour count, period end, the calm and missing hours compared one by one with AERMOD's own list, and the screening temperature range against the record |
| Direct AERMOD runs | The scenarios built from unit responses equal AERMOD's own answer | Four runs with real rates and schedules, compared at every receptor with the model's own tables |
| Screening against the refined model | The two models agree in the expected direction | The screened engine alone, highest hour, with the other engines reported beside it |
| CALPUFF comparison | The optional CALPUFF runs are consistent with the case | Emitted mass against the rates times the hours, the hours compared against the hours AERMOD models, the two clocks lined up, and the reader of CALPUFF's output tried on good and malformed files |
| Pages and tables | The tables cannot drift from the result files. Numbers in the running text are not covered | Every table in the README and these notes is compared with the result files as found, then regenerated and compared again |

### Which step holds each check

`validate` tests existing output, and the other two steps rebuild it. The groups are those of [results/check_report.csv](../results/check_report.csv).

| Check or file | `validate` | `check-runs` | `check-report` |
|---|---|---|---|
| Worked cases, every row | tested | | tested |
| Hand calculations, every row | tested | | tested |
| `results/hand_checks.csv` | compared with this run | | written |
| Meteorology, every row | tested | | tested |
| The four direct AERMOD runs, and `--rerun` to repeat them | | run | |
| Their input files in `models/aermod/check_*` | | written | |
| Direct AERMOD runs, every comparison with the unit responses | tested | | tested |
| Screening against the refined model, every row | tested | | tested |
| CALPUFF comparison, every row | tested | | tested |
| Pages and tables, the tables as found | tested | | tested |
| Pages and tables, the text between two table blocks | tested | | tested |
| Pages and tables, the sensitivity base case against the full run | tested | | tested |
| Pages and tables, the tables rebuilt and compared again | | | rebuilt and tested |
| `results/check_report.csv` | compared with this run | | written |
| `results/ozone_month_hour_ppb.csv` | compared with the station data | | compared with the station data |

A row that states a value is reported by the same steps that test the rest of its group. The comparisons with saved files are printed and counted, and they are not rows of the report. `check-report` names the saved check files whose content changes. The ozone table is written by the `results` step. `check-runs` keeps a direct run only while its inputs, the program and the code are the same, and `check-runs --rerun` repeats all four.

### Direct runs

The refined results rest on one idea, that scenarios can be formed after the model run by scaling and adding hourly unit responses. Four AERMOD runs test it. The first gives all four engines and the boiler their real NOx rates and asks AERMOD for its own highest 1-hour, highest 24-hour and period-mean tables. The second runs one engine on the hours of the test window with the boiler, as NO2, and asks AERMOD for its own three-year statistic. The third repeats the second with AERMOD's own ozone-limiting option, every source with the highest in-stack ratio of the sources as the results use, and the same ozone values, to test the Tier 3 calculation. It covers one engine with the boiler, not the four-engine cases. AERMOD by default raises the ozone of stable hours to a floor, which the guidance's equation does not have. The third run turns that floor off so that both calculations use the same ozone, and a fourth run leaves it on and reports the difference.

<!-- table:direct_checks -->
| Comparison with AERMOD's own table | Result | Detail |
| --- | --- | --- |
| E-bound, highest 1-hour value | pass | largest relative difference over 1,409 receptors 2.0e-07; highest receptor 3266.65 native, 3266.65 from unit responses |
| E-bound, highest calendar-day 24-hour average | pass | largest relative difference over 1,409 receptors 1.5e-06; highest receptor 1788.28 native, 1788.28 from unit responses |
| E-bound, period mean over valid hours | pass | largest relative difference over 1,409 receptors 3.9e-05; highest receptor 223.41 native, 223.41 from unit responses |
| Engine 1 in the test window with the boiler, total conversion, three-year mean of the annual eighth-highest daily maximum | pass | largest relative difference over 1,409 receptors 4.4e-06; highest receptor 718.95 native, 718.95 from unit responses |
| Ozone-limiting method without AERMOD's ozone floor, engine 1 in the test window with the boiler, three-year mean of the annual eighth-highest daily maximum | pass | largest relative difference over 1,409 receptors 4.7e-06; highest receptor 158.86 native, 158.86 from unit responses |
| Ozone-limiting method without AERMOD's ozone floor, engine 1 in the test window with the boiler, three-year mean of the annual highest daily maximum | pass | largest relative difference over 1,409 receptors 8.7e-07; highest receptor 208.76 native, 208.76 from unit responses |
| AERMOD's ozone floor in stable hours, same case with the floor on | reported | AERMOD higher by up to 1.5% at a single receptor; highest receptor 158.86 with the floor, 158.86 without |
<!-- /table -->

The agreement is at the level of the precision AERMOD writes its tables with. It also confirms the treatment of calm and missing hours, since AERMOD's 24-hour and period averages use its own rule for them.

### Workbook

The inventory workbook holds live formulas. When the `workbook` step is run, Excel recalculates and saves it, and 56 saved values are compared with the script's values. The comparison would catch, for example, a rounded molar-mass ratio in the sulphur balance. The step needs Excel and is not part of `all`.

### Installed programs

The model archives are compared with recorded SHA-256 values when they are downloaded.

## What the checks do not show

1. That the inputs describe a real site. There is none.
2. That AERMOD is the right model for this setting. The checks show the model was run as intended, not that a steady-state model represents coastal flow.
3. That the emission rates would hold for a delivered engine. They are nominal data-sheet values.
4. That the surface roughness assigned to the airport is right. It rests on an assumption, and the sensitivity runs show its weight.

## Limits

1. **Hypothetical site, no reviewed plan.** A real assessment starts with a modelling plan agreed with the regulator. Inside Metro Vancouver that is the regional district, with its own plan form.
2. **Coastal flow.** The guideline recommends CALPUFF with a three-dimensional wind field where shore effects matter (section 10.3). AERMOD is argued here only for the near field of short, downwashed stacks, where the highest concentrations occur within about 100 m. The [CALPUFF note](calpuff.md) reports a single-station CALPUFF run and sets out what a full run would need.
3. **Representativeness.** The meteorology describes the airport, which is taken as smooth. The land around the notional site is rougher.
4. **Completeness.** February 2021 is below the monthly recovery rule for surface data, and July 2023 for soundings. Their possible effect is shown in the [meteorology note](meteorology.md).
5. **Emission rates.** Nominal steady-state values of one engine test. Start-up is not included.
6. **Bounds, not forecasts.** The test bound and the emergency bound describe what the rules of each scenario allow, not what an operator would do.
7. **NO2.** The ARM2 curves and the ozone-limiting inputs are provincial guidance, applied here by analogy. Tier 3 uses ozone by month and hour of the day, not hourly ozone matched to the meteorology, and it needs the Ministry's approval in a real assessment.
8. **Baseline.** One station, with the guidance's fixed-baseline method and its hour-of-day method. The monthly or seasonal hour-of-day method was not used.
9. **PM.** Primary combustion PM only. The cooling tower is in the inventory and not in the model, and secondary particulate is not treated.
10. **Downwash of a squat building.** The building's width to height ratio is 4 to 7, depending on wind direction. The guideline reports that the older ISC treatment performed better than PRIME for ratios above 5 (section 7.6). AERMOD offers PRIME only, and every high value occurs in the building wake. The no-building case of the sensitivity table shows how much the wake adds, and the [CALPUFF note](calpuff.md) compares the two downwash treatments for this case.
11. **One building.** Neighbouring structures, which would change the downwash, are not included.
