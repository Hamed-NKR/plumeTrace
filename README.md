# plumeTrace

[![tests](https://github.com/Hamed-NKR/plumeTrace/actions/workflows/tests.yml/badge.svg)](https://github.com/Hamed-NKR/plumeTrace/actions/workflows/tests.yml)

A worked air quality assessment of a hypothetical standby-generator site, organized the way a British Columbia submission is organized. Each emission rate is traced from its source document to the modelled concentration at the property line.

![Modelled 1-hour NO2 increment over the 10 km domain](figures/map_no2_test_bound_domain.png)

> **A personal exercise.** The site is hypothetical. Results are modelled increments beside ambient objectives. Nothing here is a compliance demonstration, and no regulator has reviewed the method.

## What it does

- **Inventory.** Emission rates for four standby diesel generators, a natural gas boiler and a cooling tower, each traced to its document, table and operating basis. A manufacturer's data sheet, published emission factors and a mass balance are kept apart, because they are different kinds of evidence.
- **Screening.** One generator is screened with AERSCREEN at four loads, since emissions, exhaust flow and exhaust temperature change together with load.
- **Meteorology.** Three years of airport observations and soundings are processed with AERMET and checked month by month against the BC guideline's recovery rule. Surface characteristics come from the federal land cover raster.
- **Refined modelling.** AERMOD is run once with unit emission rates. Scenarios, NO2 conversion and the objective statistics are then formed from its hourly output.
- **NO2.** All three tiers of the BC guidance: total conversion, the ambient ratio curve, and the ozone-limiting method.
- **Baseline.** Three years of validated monitoring data from a Metro Vancouver station, combined with the model by two of the guidance's methods.
- **Sensitivity.** Eleven cases that each change one choice: stack height, no building, test load, test window, NO2 curve, urban option, sounding station, surface roughness.
- **CALPUFF.** A single-station run of one case in CALPUFF, with both of its building downwash treatments, compared with AERMOD hour by hour.
- **Checks.** Worked cases with known answers, hand calculations, and direct AERMOD runs whose own tables must match the post-processing.

The method follows the *British Columbia Air Quality Dispersion Modelling Guideline* (July 2026) and the *Guidance for NO2 Dispersion Modelling in British Columbia* (July 2022). Each choice is recorded in the [modelling plan](docs/modelling_plan.md) with its basis in the guideline.

| Program | What it is |
|---|---|
| AERSCREEN | The US EPA's screening model. It runs AERMOD on a matrix of worst-case meteorology |
| AERMET | The meteorological preprocessor of AERMOD |
| AERMOD | The US EPA's steady-state plume model, one of the two refined models the BC guideline accepts |
| BPIPPRM | Works out the building dimensions each stack sees from every wind direction |
| PRIME | The building downwash algorithm inside AERMOD |
| CALPUFF | A puff model, the other refined model of the BC guideline. Used here for one comparison case |

## Workflow

```mermaid
flowchart TD
    REG[Evidence register<br/>data sheet, AP-42, mass balance] --> INV[Inventory<br/>g/s by source and load]
    INV --> SCR[AERSCREEN<br/>one generator, four loads]
    SCR -->|governing load| UNIT
    LC[Land cover, 30 m] --> SFC[Surface characteristics]
    OBS[Airport hours and soundings] --> MET[AERMET]
    SFC --> MET
    MET -->|surface and profile files| UNIT[AERMOD<br/>unit rate per source]
    BLD[Building and stacks] --> BPIP[BPIPPRM] --> UNIT
    UNIT -->|hourly response at every receptor| POST[Scenarios, NO2 tiers, statistics]
    INV -->|rates and schedules| POST
    MON[Station NO2, PM2.5, ozone] --> BASE[Baseline and ozone] --> POST
    POST --> RES[Tables and maps]
    POST --> CHK[Checks against direct AERMOD runs]
    MET -->|same files| CPF[CALPUFF<br/>two downwash treatments]
    BPIP --> CPF
    CPF -->|same receptors and hours| CMP[Comparison with AERMOD]
    UNIT --> CMP
```

## The case

Four standby generator sets (2,250 kW electrical each, 12 m stacks) stand beside a building 60 m by 40 m and 10 m high. A 3 MW gas boiler exhausts through the roof. A wet cooling tower is carried in the inventory only. The site sits on flat industrial land on the Fraser River delta, about 8 km east of the airport weather station.

![Site plan](figures/site_plan.png)

| Scenario | What runs | What the result means |
|---|---|---|
| T-bound | Any one engine at full load in any hour between 09:00 and 17:00 Pacific Standard Time (the hours ending 10:00 to 17:00) on any day, boiler on | A bound on maintenance testing |
| T-sched | Each engine for one hour on the first Wednesday of the month (the hours ending 10:00, 11:00, 13:00 and 14:00), boiler on in every hour | The same engines on a stated schedule of 12 hours a year each, and the annual means |
| E-bound | Four engines in every hour, boiler on | A continuous bound on emergency operation, not a forecast |

NOx results take the engines at full load. PM results take them at half load, the load with the highest PM rate, and the emergency bound takes the higher of the two loads.

## Inventory

A rate from a brake-specific factor is the factor times the brake power at the same load.

$$Q\ [\mathrm{g/s}] = \frac{EF\ [\mathrm{g/bhp\,h}] \times P\ [\mathrm{bhp}]}{3600}$$

Sulphur dioxide follows from the fuel, with all sulphur leaving as SO2.

$$Q_{SO_2} = \dot m_{fuel} \times w_S \times \frac{M_{SO_2}}{M_S}$$

<!-- table:rates -->
| Load | NOx (g/s) | NOx (kg/h) | CO (g/s) | PM (g/s) | SO2 (g/s) | Exhaust (K) | Exit velocity (m/s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 25% | 0.774 | 2.79 | 0.146 | 0.0501 | 0.0013 | 691 | 12.8 |
| 50% | 1.46 | 5.25 | 0.241 | 0.082 | 0.0025 | 719 | 22.6 |
| 75% | 3.62 | 13.0 | 0.143 | 0.0205 | 0.0032 | 728 | 26.1 |
| 100% | 5.65 | 20.3 | 0.364 | 0.0729 | 0.0042 | 747 | 32.0 |

| Source | NOx (g/s) | CO (g/s) | PM (g/s) | SO2 (g/s) | Exhaust (K) | Exit velocity (m/s) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Boiler, full firing | 0.126 | 0.106 | 0.0096 | 0.00076 | 423 | 14.6 |
| Cooling tower drift (inventory only) |  |  | 0.025 |  |  |  |
<!-- /table -->

The data sheet, the certification standard and AP-42 give three different numbers for the same engine, and they answer three different questions. The standard limits a weighted average over a five-mode test cycle. Weighted the same way, the data sheet's NOx plus total hydrocarbons is under the limit, while its full-load NOx alone is above the number. AP-42 is an average over many engines and duty cycles.

![Three kinds of evidence for one engine](figures/evidence_comparison.png)

More in [docs/inventory.md](docs/inventory.md). The workbook [inventory/plumeTrace_inventory.xlsx](inventory/plumeTrace_inventory.xlsx) carries every formula.

## Screening

<!-- table:screening -->
| Load | NOx (g/s) | Exit velocity (m/s) | Result per unit rate (µg/m³ per g/s) | Highest 1-hour NOx (µg/m³) | At (m) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 25% | 0.774 | 12.8 | 411 | 319 | 79 |
| 50% | 1.46 | 22.6 | 318 | 463 | 79 |
| 75% | 3.62 | 26.1 | 292 | 1,056 | 79 |
| 100% | 5.65 | 32.0 | 263 | 1,485 | 79 |
<!-- /table -->

![Screening by load](figures/screening_by_load.png)

Per gram emitted, low load is the worse case, because a cooler and slower exhaust rises less. The mass rate rises faster with load than dispersion improves, so full load governs NOx. For PM the half-load rate is the highest, so half load governs PM. The screening was run for the second engine of the row. In the refined model an engine at the end of the row slightly exceeds that screening value, so screening one engine did not bound the others. More in [docs/screening.md](docs/screening.md).

## Meteorology

![Setting on the Fraser River delta](figures/location_map.png)

<!-- table:met_summary -->
| Quantity | Value |
| --- | --- |
| Hours expected and present | 26,280 and 26,280 |
| Calm hours | 977 (3.7%) |
| Longest run of calm hours | 5 h |
| Hours AERMOD cannot model (missing data) | 1,046 (4.0%) |
| Longest run of missing hours | 27 h |
| Hours modelled | 24,257 (92.3%) |
| Hours with cloud cover or temperature substituted by AERMET | 78 and 30 |
| Months below 90% recovery for any variable, soundings included | 2 (lowest value 82%) |
| Days without a morning sounding | 26 |
| Lowest wind speed above zero in the record | 0.4 m/s |
<!-- /table -->

![Data recovery by month](figures/met_completeness.png)

The guideline asks for 90% recovery in every month for every variable. The years 2022 to 2024 were processed first and failed in two months of 2024. The period 2021 to 2023 misses the rule in two months. February 2021 has 82 to 84% of its surface hours, and July 2023 has a morning sounding on 27 of its 31 days. The period is used with those limits stated and their possible effect assessed. Calm hours are few and short at this station, which matters because AERMOD skips them.

![Wind roses](figures/wind_rose.png)

More in [docs/meteorology.md](docs/meteorology.md).

## Refined modelling

AERMOD is a steady-state model with no memory between hours, and the pollutants are treated as passive. The concentration from any set of sources is then a sum of unit responses.

$$C(r,t) = \sum_{s} q_s(t)\,K_s(r,t)$$

Here $`K_s(r,t)`$ is the hourly concentration at receptor $`r`$ from source $`s`$ emitting 1 g/s, and $`q_s(t)`$ is its emission rate in that hour. Each load case keeps its own response, because plume rise does not scale with the rate. The schedule is applied before any statistic is formed, and where any engine may be the one on test, the engines are combined hour by hour first.

The 1-hour NO2 objective is judged on the three-year mean of the annual 98th percentile of the daily maximum 1-hour concentration $`D`$, which is the eighth highest of a year's daily values.

$$S(r) = \frac{1}{3}\sum_{y=1}^{3} D_{(8)}(r,y)$$

The statistic is formed at each receptor, and the highest receptor is then taken.

NO2 is reported by three tiers, each applied once to the total NOx of an hour and receptor. Tier 1 counts all NOx as NO2. Tier 2 is the Ambient Ratio Method 2 (ARM2) curve that the BC guidance gives for urban stations, a polynomial in the NOx concentration in µg/m³ with the coefficients $`c_i`$ of its Table A-2.

```math
\frac{\mathrm{NO_2}}{\mathrm{NO_x}} =
\begin{cases}
\min\bigl(0.9,\ \max\bigl(0.2,\ P(\mathrm{NO_x})\bigr)\bigr) & \mathrm{NO_x} < N_0 \\
0.2 & \mathrm{NO_x} \ge N_0
\end{cases}
\qquad P(x) = \sum_{i=0}^{6} c_i\,x^{\,i}
```

Here $`N_0`$ is the concentration at which the polynomial $`P`$ first reaches 0.2, which is 571 µg/m³ for the urban curve. The polynomial is a fit to monitoring data and has no meaning far beyond them. Past 571 µg/m³ the urban curve swings to 1.1 at 1,200 µg/m³ and below zero at 1,500, which is why the ratio is held at 0.2 from that concentration on.

Tier 3 is the ozone-limiting method (OLM), with the in-stack ratio $`ISR`$ of the guidance and ozone from the baseline station. Ozone enters as its NO2 equivalent, 1.880 µg/m³ per ppb.

$$\mathrm{NO_2} = ISR \times \mathrm{NO_x} + \min\bigl(\mathrm{O_3},\ (0.9 - ISR) \times \mathrm{NO_x}\bigr)$$

![ARM2 curves](figures/arm2_curves.png)

### One-hour NO2 against the objective

The objective is Metro Vancouver's 1-hour objective for NO2, 79 µg/m³ (42 ppb), which equals the 2025 national standard. The provincial objective is 113 µg/m³.

*Illustrative comparison for a hypothetical site. Not a compliance result.*

<!-- table:headline -->
| Case | NO2 method | Increment (µg/m³) | Baseline (µg/m³) | Total (µg/m³) | Share of the objective |
| --- | --- | ---: | ---: | ---: | ---: |
| Boiler alone | Tier 1, total conversion | 57.4 | 66.2 | 124 | 156% |
| Boiler alone | Tier 2, BC ARM2 curve | 51.7 | 66.2 | 118 | 149% |
| Boiler alone | Tier 3, ozone-limiting method | 51.7 | 66.2 | 118 | 149% |
| Tests on the monthly schedule, boiler on | Tier 1, total conversion | 57.4 | 66.2 | 124 | 156% |
| Tests on the monthly schedule, boiler on | Tier 2, BC ARM2 curve | 51.7 | 66.2 | 118 | 149% |
| Tests on the monthly schedule, boiler on | Tier 3, ozone-limiting method | 51.7 | 66.2 | 118 | 149% |
| A test in any window hour on any day (bound), boiler on | Tier 1, total conversion | 799 | 66.2 | 865 | 1,095% |
| A test in any window hour on any day (bound), boiler on | Tier 2, BC ARM2 curve | 160 | 66.2 | 226 | 286% |
| A test in any window hour on any day (bound), boiler on | Tier 3, ozone-limiting method | 161 | 66.2 | 227 | 287% |
| Four engines in every hour (bound), boiler on | Tier 1, total conversion | 2,706 | 66.2 | 2,772 | 3,509% |
| Four engines in every hour (bound), boiler on | Tier 2, BC ARM2 curve | 541 | 66.2 | 607 | 769% |
| Four engines in every hour (bound), boiler on | Tier 3, ozone-limiting method | 340 | 66.2 | 406 | 514% |
<!-- /table -->

![Baseline plus increment against the objective](figures/no2_budget.png)

![Near-field map](figures/map_no2_test_bound_near.png)

### Two baseline methods

The guidance's first method adds the baseline's 98th percentile to the model's. Its second adds the baseline's 98th percentile for each hour of the day to every modelled hour, and then forms the statistic.

*Illustrative comparison for a hypothetical site. Not a compliance result.*

<!-- table:baseline_methods -->
| Case | NO2 method | Total, fixed baseline (µg/m³) | Share of objective | Total, hour-of-day baseline (µg/m³) | Share of objective |
| --- | --- | ---: | ---: | ---: | ---: |
| Boiler alone | Tier 1, total conversion | 124 | 156% | 111 | 141% |
| Boiler alone | Tier 2, BC ARM2 curve | 118 | 149% | 106 | 134% |
| Boiler alone | Tier 3, ozone-limiting method | 118 | 149% | 106 | 134% |
| Tests on the monthly schedule, boiler on | Tier 1, total conversion | 124 | 156% | 111 | 141% |
| Tests on the monthly schedule, boiler on | Tier 2, BC ARM2 curve | 118 | 149% | 106 | 134% |
| Tests on the monthly schedule, boiler on | Tier 3, ozone-limiting method | 118 | 149% | 106 | 134% |
| A test in any window hour on any day (bound), boiler on | Tier 1, total conversion | 865 | 1,095% | 850 | 1,076% |
| A test in any window hour on any day (bound), boiler on | Tier 2, BC ARM2 curve | 226 | 286% | 211 | 267% |
| A test in any window hour on any day (bound), boiler on | Tier 3, ozone-limiting method | 227 | 287% | 212 | 268% |
<!-- /table -->

### What controls the highest values

Positions are local coordinates in metres, east and north of the south-west corner of the building.

<!-- table:conditions -->
| Scenario | Quantity | Value (µg/m³) | Date and hour ending | Wind (m/s, from) | Obukhov length (m, positive is stable) | Mixing height (m) | Where |
| --- | --- | ---: | --- | --- | --- | --- | --- |
| T-bound | NOx, eighth-highest daily maximum, engine 1 on test, boiler on | 957 | 2021-11-18, 16:00 | 3.1, 337 deg | 112 | 257 | (30, -40) m, boundary |
| T-bound | NOx, eighth-highest daily maximum, engine 1 on test, boiler on | 700 | 2022-12-16, 12:00 | 3.6, 335 deg | -90 | 402 | (30, -40) m, boundary |
| T-bound | NOx, eighth-highest daily maximum, engine 4 on test, boiler on | 738 | 2023-12-13, 10:00 | 2.6, 26 deg | 125 | 204 | (30, -40) m, boundary |
| T-bound | NOx, highest hour, engine 1 on test, boiler on | 1,519 | 2021-12-16, 17:00 | 2.6, 342 deg | 9 | 183 | (30, -40) m, boundary |
| E-bound | NOx, highest hour, four engines and the boiler | 3,267 | 2021-04-14, 21:00 | 2.6, 340 deg | 9 | 281 | (49, -40) m, boundary |
<!-- /table -->

### Sensitivity

Each row changes one choice of the base case and shows the change in four results. A change smaller than 0.5% is not shown.

<!-- table:sensitivity -->
| Case | What changes | Test bound, total conversion | Test bound, ARM2 | Emergency bound, highest hour of NOx | Boiler alone |
| --- | --- | ---: | ---: | ---: | ---: |
| base | Base case on the inner receptors | 799 | 160 | 3,267 | 57.4 |
| stack 17 m | Generator stacks at 17 m instead of 12 m | 571 (-28%) | 115 (-28%) | 2,196 (-33%) | 57.4 |
| stack 25 m | Generator stacks at 25 m, the good engineering practice formula height for this building | 267 (-66%) | 89.4 (-44%) | 819 (-75%) | 57.4 |
| no building | The same stacks with no building, so no downwash | 113 (-86%) | 80.0 (-50%) | 744 (-77%) | 7.92 (-86%) |
| test at 75% load | Maintenance test at 75% load instead of full load | 598 (-25%) | 127 (-20%) | 3,267 | 57.4 |
| midday window | Test window 11:00 to 15:00 instead of 09:00 to 17:00 | 699 (-12%) | 140 (-12%) | 3,267 | 57.4 |
| night window | Test window 00:00 to 06:00, to show what the daytime window avoids | 1,170 (+46%) | 234 (+46%) | 3,267 | 57.4 |
| ARM2, coastal | BC ARM2 curve for coastal stations instead of the urban curve | 799 | 160 | 3,267 | 57.4 |
| urban option | AERMOD's urban option for every source, population 2,600,000 | 889 (+11%) | 178 (+11%) | 3,562 (+9%) | 55.6 (-3%) |
| second sounding | Soundings from Port Hardy, British Columbia instead of the first choice | 806 (+1%) | 161 (+1%) | 3,267 | 57.4 |
| roughness 0.51 m | Roughness length of 0.51 m in every sector and season, the value of the land around the site | 979 (+23%) | 196 (+23%) | 3,703 (+13%) | 58.1 (+1%) |
| roughness 1.0 m | Roughness length of 1.0 m in every sector and season, the table value for built-up land | 1,058 (+32%) | 212 (+32%) | 3,916 (+20%) | 59.5 (+4%) |
<!-- /table -->

### What the results say

1. **The baseline takes most of the objective.** At the baseline station the 98th percentile of the daily 1-hour maximum is about 66 µg/m³, against an objective of 79. In this case little room is left.
2. **The boiler alone uses that room.** A small boiler with a short, downwashed stack 60 m from the property line adds about 57 µg/m³ in the form of the objective. The refined baseline method lowers the total and does not change that finding.
3. **The test schedule decides the result.** On the stated schedule the four engines run on 12 days a year. In this run none of those days displaces the boiler's eighth-highest day at the highest receptor, so the result equals the boiler alone. That outcome belongs to these dates, hours and weather. Twelve test days are enough to set an eighth-highest daily maximum, so another schedule could give more, up to the bound that allows a test in any window hour of any day.
4. **The two refined NO2 methods give nearly the same value for the test bound.** That is an agreement between two limits. ARM2 sits on its floor of 0.2 at these concentrations, and the ozone-limiting method is capped by the ozone available.
5. **The highest hours are not calms.** They are hours with a wind of about 3 m/s from the north, most of them stable, which carry the wake of the building to the south property line. In December and January the last hour of the test window falls around sunset.
6. **Of the design choices tested, stack height moves the result most.** A stack at the good engineering practice formula height cuts the test bound by two thirds, and a test at 75% load cuts it by a quarter. Without the building the bound falls by 86%, so the wake accounts for most of it. The sounding station changes almost nothing, and neither does the choice of ARM2 curve, since both curves are on their floor. Surface roughness and the urban option raise the bound by 11 to 32%, and both rest on assumptions here.

All results, including PM2.5, are in [docs/refined_modelling.md](docs/refined_modelling.md).

## CALPUFF beside AERMOD

The guideline points to CALPUFF for a site like this one for two reasons, coastal flow and a squat building. One case was carried into CALPUFF 5.8.4 on the same single-station meteorology, which bears on the second reason and not the first. The case is four engines at full load and the boiler, at the 785 inner receptors (the property line, the 20 m and 50 m grids, and the discrete receptors). It was run with ISC-type downwash, the older treatment of the ISC model, for the three years, and with PRIME downwash for 2021. The number in brackets is the ratio to AERMOD in the same hours.

*Illustrative comparison for a hypothetical site. Not a compliance result.*

<!-- table:calpuff_comparison -->
**2021 to 2023** (24,257 hours)

| Model | Downwash | Highest 1-hour NOx (µg/m³) | Three-year 98th percentile statistic (µg/m³) | Mean over all receptors and hours (µg/m³) | Receptor-hours within a factor of two | Correlation of receptor-hours | Highest value in a calm hour (µg/m³) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AERMOD | PRIME | 3,267 | 2,706 | 37.2 |  |  | not modelled |
| CALPUFF | ISC-type | 2,092 (0.64) | 1,966 (0.73) | 19.6 (0.53) | 38% | 0.35 | 54.4 |

**Hours of 2021 that the PRIME runs completed** (7,096 hours)

| Model | Downwash | Highest 1-hour NOx (µg/m³) | Eighth-highest daily maximum (µg/m³) | Mean over all receptors and hours (µg/m³) | Receptor-hours within a factor of two | Correlation of receptor-hours | Highest value in a calm hour (µg/m³) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| AERMOD | PRIME | 3,077 | 2,740 | 36.5 |  |  | not modelled |
| CALPUFF | PRIME | 2,780 (0.90) | 2,561 (0.93) | 34.8 (0.96) | 57% | 0.82 | 96.5 |
| CALPUFF | ISC-type | 2,062 (0.67) | 2,002 (0.73) | 20.6 (0.56) | 38% | 0.37 | 44.5 |
<!-- /table -->

![CALPUFF against AERMOD](figures/calpuff_quantiles.png)

With the same downwash option the two models are close at the high end. The highest hour differs by 10%, and the mean over all receptors and hours by 4%. The ISC-type treatment, which the guideline recommends in CALPUFF where a building's width to height ratio exceeds 5, gives a highest hour about a third lower and a mean about half. For these settings and statistics the downwash option therefore matters more than the choice between the two models. CALPUFF also models the calm hours that AERMOD skips, and by its own calm treatment it does not place its peaks there. Three of the twelve monthly runs with PRIME stopped with a numerical error, whose cause was not isolated.

More in [docs/calpuff.md](docs/calpuff.md), including the settings, the treatment of missing and calm hours, the mass balance, the PRIME runs that stopped, and what a full run with a three-dimensional wind field would need.

## Checks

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

A row marked reported states a value and is not counted as a check. When the `workbook` step is run, the workbook is recalculated and saved by Excel, and its saved values are compared cell by cell with the script. More in [docs/qa_and_limits.md](docs/qa_and_limits.md).

The `validate` step repeats these checks on existing output and changes none of it. The direct runs and the tables are rebuilt by `check-runs` and `check-report`. The `compare` step lists every value of the result tables that has moved from the recorded reference values by more than a small tolerance, and every figure and file in `models/` that has changed in more than its run date and time.

## Limits

1. The site is hypothetical, and no modelling plan was reviewed.
2. Coastal flow is not represented. The guideline recommends CALPUFF with a three-dimensional wind field where shore effects matter. AERMOD is argued here only for the near field of short, downwashed stacks, and the CALPUFF run here uses the same single station.
3. The building is squat, with a width to height ratio of 4 to 7. The guideline reports that the older ISC downwash treatment performed better than PRIME for such buildings, and AERMOD offers PRIME only. Every high value occurs in the building wake, and the no-building case in the sensitivity table shows how much the wake adds.
4. The airport is taken as far smoother than the land around the notional site, on an assumption about the land cover class. The meteorology describes the measurement site and not the application site.
5. Two months of the three years are below the guideline's monthly recovery rule, one for surface data and one for soundings.
6. Generator rates are nominal data-sheet values from a single engine test, not guaranteed values, and start-up is not included.
7. The BC NO2 guidance is provincial. Inside Metro Vancouver the regional district decides which method applies, and Tier 3 needs approval.

## Getting started

[docs/getting_started.md](docs/getting_started.md) lists the prerequisites and the commands. With the environment set up, these commands download the model programs and data and run the main assessment. CALPUFF and the workbook are separate steps.

```text
.venv\Scripts\python -m plumetrace fetch
.venv\Scripts\python -m plumetrace all
```

The unit tests need no model program or download. They use the packages in `requirements-dev.txt`, which also holds ruff for the style of the code and mypy for its types.

```text
.venv\Scripts\python -m pip install -r requirements-dev.txt -e ".[gis,plot]"
.venv\Scripts\python -m pytest
```

## Layout

| Path | Holds |
|---|---|
| `config/` | The case (`site.toml`) and one file of method choices and model settings per topic |
| `inventory/` | Evidence register, document list, workbook |
| `met/` | AERMET control file and report, surface characteristics |
| `models/` | Inputs and key outputs of BPIPPRM, AERSCREEN and AERMOD, and the CALPUFF settings |
| `plumetrace/` | The code. The steps and their modules are listed in [docs/getting_started.md](docs/getting_started.md) |
| `tests/` | Unit tests of the conversions, NO2 methods, statistics, reference values, model runs, check steps and command line |
| `reference/` | The recorded values of the result tables, and the hashes of the figures and of the files in `models/` |
| `results/` | Result tables |
| `figures/` | Figures, drawn from the result tables |
| `docs/` | Modelling plan, method notes, the CALPUFF note, getting started |

## Sources and licence

The models, data sets and documents used here are listed with their terms in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). None of the programs, raw data files or documents is included in this repository. The `fetch` step downloads them from their publishers, except CALPUFF, which is obtained separately (see the [CALPUFF note](docs/calpuff.md)). The original code and text are released under the [GNU General Public License](LICENSE), version 3 or any later version.
