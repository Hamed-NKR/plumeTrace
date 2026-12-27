# Refined modelling

## Model and options

| Item | Choice |
|---|---|
| Model | AERMOD 26135, regulatory default options, concentration only |
| Dispersion | Rural |
| Terrain | Flat. Every source and receptor at the same elevation |
| Sources | Point sources with building downwash from BPIPPRM and PRIME |
| Meteorology | AERMET 26135, airport surface data and Quillayute soundings, 2021 to 2023 |
| Receptors | 1,409, at ground level |
| Deposition, decay | None |

The input file is [models/aermod/unit/aermod.inp](../models/aermod/unit/aermod.inp).

## One run, many scenarios

AERMOD treats each hour on its own, and the pollutants are modelled as passive. The concentration at a receptor is then linear in each source's emission rate, hour by hour.

$$C(r,t) = \sum_{s} q_s(t)\,K_s(r,t)$$

$`K_s(r,t)`$ is the concentration at receptor $`r`$ in hour $`t`$ from source $`s`$ emitting 1 g/s. The model is run once with unit rates, one source group per source, and writes $`K`$ for every hour and receptor. A scenario is a set of rates $`q_s(t)`$.

Three rules follow from this.

1. **A load case is a source.** Exit velocity and temperature change with load, and plume rise does not scale with the emission rate. Each engine therefore appears once at full load and once at half load, each with its own release parameters.
2. **The schedule comes before the statistic.** An engine that runs 12 hours a year is multiplied into its hours first. Scaling a statistic of continuous operation by a fraction of the year would be wrong.
3. **Chemistry comes after the sum.** The NO2 conversion depends on total NOx, so it is applied once to the summed NOx of each hour and receptor, never source by source.

The model's sources are four engines at 100% load, the same four at 50% load, and the boiler.

## Receptors

| Set | Spacing | Count |
|---|---|---|
| Property line | 20 m | 30 |
| Inner grid, to 200 m | 20 m | 392 |
| To 500 m | 50 m | 360 |
| To 2 km | 250 m | 264 |
| To 5 km | 500 m | 360 |
| Sensitive receptors (hypothetical) | | 3 |

The three outer spacings are the guideline's minimum (section 7.2). The 20 m grid resolves the maximum, which lies within 100 m of the stacks. Receptors inside the property line are dropped.

![Site plan](../figures/site_plan.png)

## Scenarios

| Scenario | Generators | Boiler | Meaning |
|---|---|---|---|
| T-bound | Any one engine at full load, in any hour from 09:00 to 17:00 Pacific Standard Time (the hours ending 10:00 to 17:00), on any day | On | A bound on maintenance testing. In each hour and at each receptor the engine that gives the most is taken, and only then is the statistic formed |
| T-sched | Each engine for one stated hour on the first Wednesday of each month (the hours ending 10:00, 11:00, 13:00 and 14:00). NOx at full load, PM at half load, the load with the highest PM rate | On, in every hour | The same engines on a schedule of 12 hours a year each. Annual means are formed from this scenario |
| E-bound | Four engines in every hour. NOx at full load, PM at the higher of full and half load | On | A continuous bound on emergency operation. It is not a forecast, since an outage does not last a year |

## Objectives and statistics

| Objective | Value | Judged on | Formed here as |
|---|---|---|---|
| NO2, 1-hour (Metro Vancouver) | 79 µg/m³ | Annual 98th percentile of the daily maximum 1-hour value, averaged over three years | Daily maximum per receptor, eighth highest of each year, mean of three years, then the highest receptor |
| NO2, annual (Metro Vancouver) | 22.6 µg/m³ | Annual mean of one year | Mean over the modelled hours of each year, highest year |
| PM2.5, 24-hour (Metro Vancouver) | 25 µg/m³ | Rolling 24-hour average, not to be exceeded | Highest rolling 24-hour window, across midnight and year ends |
| PM2.5, 24-hour (British Columbia) | 25 µg/m³ | Annual 98th percentile of the daily average, one year | Eighth highest calendar-day average, highest year |
| PM2.5, annual | 8 µg/m³ (planning goal 6) | Annual mean of one year | Mean over the modelled hours, highest year |

Calm and missing hours carry no concentration. A 24-hour average divides the sum of its hours by the count of valid hours or by 18, whichever is larger, which is AERMOD's own rule. The direct runs in [qa_and_limits.md](qa_and_limits.md) confirm it.

## NO2

| Tier | Method | Status here |
|---|---|---|
| 1 | All NOx counted as NO2 | Always reported |
| 2 | BC ARM2 curve for urban stations, a sixth-order polynomial of total NOx in µg/m³ (coefficients of Table A-2) held between 0.2 and 0.9 | Reported |
| 3 | Ozone-limiting method with in-stack ratios and ozone from the baseline station | Reported. The guidance applies it with the Ministry's approval |

```math
\frac{\mathrm{NO_2}}{\mathrm{NO_x}} =
\begin{cases}
\min\bigl(0.9,\ \max\bigl(0.2,\ P(\mathrm{NO_x})\bigr)\bigr) & \mathrm{NO_x} < N_0 \\
0.2 & \mathrm{NO_x} \ge N_0
\end{cases}
\qquad P(x) = \sum_{i=0}^{6} c_i\,x^{\,i}
```

Here $`N_0`$ is the concentration at which the polynomial $`P`$ first reaches 0.2, which is 571 µg/m³ for the urban curve.

![ARM2 curves](../figures/arm2_curves.png)

The polynomial is a fit to monitoring data and has no meaning far beyond them. Past 571 µg/m³ the urban curve swings to 1.1 at 1,200 µg/m³ and below zero at 1,500, which is why the ratio is held at 0.2 from that concentration on. The checks verify where the curve first reaches 0.2, that it exceeds 1 at 1,200 µg/m³ and that the ratio used there is 0.2.

At the NOx levels of the bounds the curve sits on that floor, so Tier 2 is one fifth of Tier 1 there.

The ozone-limiting method takes the NO2 that leaves the stack and adds the NO that the ambient ozone can convert, mole for mole, up to an equilibrium ratio of 0.9.

$$\mathrm{NO_2} = ISR \times \mathrm{NO_x} + \min\bigl(\mathrm{O_3},\ (0.9 - ISR) \times \mathrm{NO_x}\bigr)$$

| Input | Value | Basis |
|---|---|---|
| In-stack ratio, diesel engines | 0.083 | NO2 guidance, Table B-1 |
| In-stack ratio, gas boiler | 0.100 | NO2 guidance, Table B-1 |
| Ratio used for combined plumes | 0.100, the highest of the sources | NO2 guidance, section 3.2.1.3.1 |
| Ozone | One value for each month and hour of the day, the second highest in three years at the baseline station | NO2 guidance, Appendix C, option 2. Table in `results/ozone_month_hour_ppb.csv` |

AERMOD's own ozone-limiting option adds one thing the guidance's equation does not have, a floor on the ozone of stable hours. The results here follow the guidance's equation, and the checks report what the floor would change.

The two refined tiers rest on different evidence, one on ambient NO2 to NOx ratios across the province and the other on local ozone, and they give nearly the same value for the test bound. That is an agreement between two limits, the floor of the ARM2 curve and the ozone available, and not a confirmation of either. For the emergency bound the ozone-limiting result is lower, because four engines emit far more NO than the ozone at the fence line can convert. Which tier a regulator accepts for a source this close to its boundary is a question for the modelling plan.

## Baseline

<!-- table:baseline -->
| Pollutant | Year | Data capture | Valid days | 98th percentile of the daily 1-hour maximum | 98th percentile of the daily mean | Annual mean |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| NO2 | 2021 | 99.5% | 364 | 67.1 | 44.5 | 19.0 |
| NO2 | 2022 | 99.3% | 365 | 65.1 | 44.9 | 19.6 |
| NO2 | 2023 | 98.3% | 359 | 66.4 | 41.8 | 18.4 |
| PM2.5 | 2021 | 98.8% | 358 | 28.4 | 11.5 | 4.70 |
| PM2.5 | 2022 | 99.3% | 363 | 28.9 | 16.5 | 5.29 |
| PM2.5 | 2023 | 98.9% | 360 | 26.5 | 10.9 | 4.74 |
<!-- /table -->

Richmond South is a Metro Vancouver station on the same delta, about 6 km from the notional site. The baseline year is the most recent one, as the guideline says (section 8.1.4). For 1-hour NO2 the mean of the three years is used, to match the form of the objective. The rank that stands for the 98th percentile follows the count of valid days.

The 24-hour PM2.5 value of 2022 is well above the other two years. Whether days of regional smoke belong in a baseline is an exclusion decision the guideline leaves to analysis of the record, and none was made here.

## Results

### NO2 and NOx

*Illustrative comparison for a hypothetical site. Not a compliance result.* "Where" gives the distance of the receptor from the centre of the receptor grid, the point (30, 28) m in local coordinates, and the kind of receptor.

<!-- table:results_no2 -->
| Scenario | Statistic | Method | Increment | Baseline | Total | Objective | Total as share of objective | Where |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| T-bound | highest 1-hour value (diagnostic) | as NO2, total conversion | 1,519 |  |  |  |  | 68 m, boundary |
| T-bound | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 1, total conversion | 799 | 66.2 | 865 | 79.0 | 1,095% | 68 m, boundary |
| T-bound | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 2, BC ARM2 urban curve | 160 | 66.2 | 226 | 79.0 | 286% | 68 m, boundary |
| T-bound | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 3, ozone-limiting method, in-stack ratio 0.100 | 161 | 66.2 | 227 | 79.0 | 287% | 70 m, boundary |
| T-sched | highest 1-hour value (diagnostic) | as NO2, total conversion | 645 |  |  |  |  | 76 m, boundary |
| T-sched | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 1, total conversion | 57.4 | 66.2 | 124 | 79.0 | 156% | 70 m, boundary |
| T-sched | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 2, BC ARM2 urban curve | 51.7 | 66.2 | 118 | 79.0 | 149% | 70 m, boundary |
| T-sched | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 3, ozone-limiting method, in-stack ratio 0.100 | 51.7 | 66.2 | 118 | 79.0 | 149% | 70 m, boundary |
| T-sched | annual mean, highest year (2023) | Tier 1, total conversion | 7.24 | 18.4 | 25.6 | 22.6 | 113% | 76 m, boundary |
| T-sched | annual mean, highest year (2023) | Tier 2, BC ARM2 urban curve | 6.49 | 18.4 | 24.9 | 22.6 | 110% | 76 m, boundary |
| E-bound | highest 1-hour value | as NO2, total conversion | 3,267 |  |  |  |  | 70 m, boundary |
| E-bound | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 1, total conversion | 2,706 | 66.2 | 2,772 | 79.0 | 3,509% | 70 m, boundary |
| E-bound | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 2, BC ARM2 urban curve | 541 | 66.2 | 607 | 79.0 | 769% | 70 m, boundary |
| E-bound | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 3, ozone-limiting method, in-stack ratio 0.100 | 340 | 66.2 | 406 | 79.0 | 514% | 70 m, boundary |
| Boiler alone | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 1, total conversion | 57.4 | 66.2 | 124 | 79.0 | 156% | 70 m, boundary |
| Boiler alone | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 2, BC ARM2 urban curve | 51.7 | 66.2 | 118 | 79.0 | 149% | 70 m, boundary |
| Boiler alone | 3-year mean of annual 98th percentile daily 1-hour maximum | Tier 3, ozone-limiting method, in-stack ratio 0.100 | 51.7 | 66.2 | 118 | 79.0 | 149% | 70 m, boundary |
<!-- /table -->

![Baseline plus increment against the objective](../figures/no2_budget.png)

### Two baseline methods

The NO2 guidance lists its baseline methods in order of refinement (section 3.3.2). The first adds the 98th percentile of the baseline to the 98th percentile of the model, two values that need not occur in the same hour. The second adds to every modelled hour the 98th percentile of the baseline for that hour of the day, and forms the statistic of the sum.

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

The baseline by hour of the day is in `results/baseline_no2_by_hour.csv`. The second method lowers the totals by 12 to 15 µg/m³. It does not change the finding. The baseline's own 98th percentile by hour of day runs from 46 µg/m³ in the early afternoon to 59 µg/m³ in the morning peak, which leaves 20 to 33 µg/m³ under the objective, and the boiler alone adds more than that at the property line.

![Modelled 1-hour NO2 increment, near field](../figures/map_no2_test_bound_near.png)

![Modelled 1-hour NO2 increment, domain](../figures/map_no2_test_bound_domain.png)

### PM2.5

*Illustrative comparison for a hypothetical site. Not a compliance result.*

<!-- table:results_pm -->
| Scenario | Statistic | Method | Increment | Baseline | Total | Objective | Total as share of objective | Where |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| T-sched | highest rolling 24-hour average | primary combustion PM | 2.20 | 10.9 | 13.2 | 25.0 | 53% | 81 m, boundary |
| T-sched | annual 98th percentile of the daily average, highest year | primary combustion PM | 1.33 | 10.9 | 12.3 | 25.0 | 49% | 76 m, boundary |
| T-sched | annual mean, highest year (2023) | primary combustion PM | 0.55 | 4.74 | 5.29 | 8.00 | 66% | 76 m, boundary |
| E-bound | highest rolling 24-hour average | primary combustion PM | 30.6 | 10.9 | 41.6 | 25.0 | 166% | 81 m, boundary |
| E-bound | annual 98th percentile of the daily average, highest year | primary combustion PM | 24.2 | 10.9 | 35.1 | 25.0 | 141% | 81 m, boundary |
| E-bound | annual mean, highest year (2022) | primary combustion PM | 4.37 | 4.74 | 9.11 | 8.00 | 114% | 76 m, boundary |
<!-- /table -->

PM2.5 here is primary combustion PM from the engines and the boiler. On the stated test schedule the increment is small. The emergency bound is above the value of the 24-hour objective, but it describes four engines running through every hour of three years.

## What controls the highest values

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

Every one of these hours has a wind between north-west and north-east at 2.6 to 3.6 m/s, which carries the wake of the building to the south property line, 40 m south of the building. Four of the five are stable hours. None is a calm, and none is a summer afternoon.

The test window ends at 17:00. In December and January the hour ending 17:00 falls around sunset, and the meteorological file shows it stable on every day of those two months. A window that closes earlier in winter would remove those hours from the bound.

## Sensitivity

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

Each row changes one choice of the base case. A change smaller than 0.5% is not shown. The cases use the 785 inner receptors (the property line, the 20 m and 50 m grids, which cover a square of 1 km, and the discrete receptors), and the first row must equal the full run, which the checks verify.

The no-building case shows what the wake adds. The ARM2 curve for coastal stations changes nothing, because both curves are on their floor of 0.2 at these concentrations.

## What a real assessment would do next

1. Agree the modelling plan with the regional district, including the NO2 tier and the baseline method.
2. Replace nominal emission rates with the supplier's guaranteed values and the control configuration actually bought.
3. Settle the test schedule and window with the operator, since the schedule moves this result more than any modelling choice tested here.
4. Settle the NO2 tier with the regulator, and use hourly ozone matched to the meteorological hours if Tier 3 is accepted.
5. Decide between AERMOD and CALPUFF for this coastal setting on evidence, with site-representative meteorology.
