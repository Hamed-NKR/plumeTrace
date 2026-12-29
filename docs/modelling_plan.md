# Modelling plan

The BC guideline asks for a dispersion modelling plan before any model is run (step 8 of its eleven steps), so that the method is agreed before a result exists. Inside Metro Vancouver the regional district decides and has its own plan form. This exercise has no regulator, so the plan below records the choices under the headings the province lists for a plan (guideline section 11.1) and states for each choice what a real assessment would add.

Section numbers refer to the *British Columbia Air Quality Dispersion Modelling Guideline* (July 2026) unless the *Guidance for NO2 Dispersion Modelling in British Columbia* (July 2022) is named.

## 1. Approach

| Item | Choice | Basis | A real assessment would add |
|---|---|---|---|
| Purpose | A worked example of a permit-style assessment for a new source. No decision rests on it | 1.6, step 1 | The decision to be supported and the regulator's information requirements |
| Level | Level 1 screening first, then a Level 2 refined run | 1.5 | Agreement on the level in the plan |
| Screening model | AERSCREEN | 2.1 | |
| Refined model | AERMOD | 2.2, 2.3 | A reasoned choice between AERMOD and CALPUFF for a coastal site (see section 9 below and the [CALPUFF note](calpuff.md)) |

## 2. Site and setting

| Item | Choice | Basis | A real assessment would add |
|---|---|---|---|
| Site | Hypothetical, on flat industrial land on the Fraser River delta, about 8 km east of the airport station and several kilometres inland of the Strait of Georgia | | A real site plan, surveyed stack and building positions |
| Terrain | Flat. Every source and receptor is at the same elevation | 4.1 | Terrain processing where relief exists |
| Urban or rural | Rural dispersion option, as an assumption of this exercise. Land in the urban class covers 60% of the 3 km circle around the notional site. That one class holds detached housing, which the land-use test counts as rural, as well as commercial and industrial land, so the raster cannot settle the test. A sensitivity run with the urban option shows what the choice is worth | 2.2 | The land-use or population test done on proper land-use data, agreed in the plan |
| Plant boundary | The property line. Receptors inside it are not modelled | 7.3 | |

## 3. Sources and emission rates

| Item | Choice | Basis | A real assessment would add |
|---|---|---|---|
| Generators | Manufacturer's emission data sheet for the exact model and rating, by load | 3.3.3 | Guaranteed or not-to-exceed values from the supplier, and the control configuration actually bought |
| Boiler | Published emission factors (AP-42), with their ratings | 3.3.4 | Burner data from the supplier |
| SO2 | Mass balance on fuel sulphur | 3.3 | |
| Load | Screened at 25, 50, 75 and 100% | 3.4.2 | |
| Normal operation | Maintenance testing, as a bound (T-bound) and as a stated schedule (T-sched), with the boiler on. The bound lets any one engine run at full load in any hour of the window on any day. The engines are combined hour by hour before the statistic is formed | 3.4.1 | The operator's real test schedule |
| Abnormal operation | Emergency running of all four engines as a continuous bound (E-bound), with the meteorology that causes the maximum. No likelihood is estimated, and the inventory assumes 24 hours a year. NOx at full load. PM at the higher of full load and half load, since the half-load PM rate is the higher one | 3.4.3 | Outage statistics for the supply |
| Time averages | The maximum 1-hour rate for 1-hour results. Scheduled hours for annual means | 3.5 | |
| PM | Filterable plus condensable where both are given, treated as PM2.5 | 3.6 | Size-resolved data |

## 4. Meteorology

| Item | Choice | Basis | A real assessment would add |
|---|---|---|---|
| Surface data | Vancouver International Airport, hourly, 2021 to 2023, from the NOAA archive in the format AERMET reads | 5.1, 5.2.1 | The Meteorological Service of Canada's own record, and a case for representativeness |
| Upper air | Quillayute, Washington, morning sounding, from the Integrated Global Radiosonde Archive | 5.3, 5.8.3.3 | The sensitivity to the sounding station is done here with Port Hardy (sensitivity table). It would be taken further if results depended on it |
| Period | Three consecutive years | 5.4 | Up to five years |
| Completeness | 90% in every month for every variable is the test, morning soundings included. February 2021 does not meet it for the surface variables (82 to 84%), and July 2023 does not meet it for soundings (27 of 31 days). The consequence is assessed with the results: the scheduled test hours lost, the place of each month among the highest days, and the statistic with the month replaced by the same month of the other years | 5.5 | Recovery of the missing hours from the station operator, or another period |
| Calms | Frequency and length of calm periods are reported, since they bear on the choice of model | 5.6, 10.2 | |
| Wind direction | Randomized within the ten-degree reporting sector | 5.8.3.2 | |
| Low-wind options | Not enabled | 5.8.2 | |

## 5. Surface characteristics

| Item | Choice | Basis | A real assessment would add |
|---|---|---|---|
| Method | The guideline's tables, with the averaging rules it quotes: roughness as an inverse-distance weighted geometric mean within 1 km of the anemometer by 30-degree sector, Bowen ratio as a geometric mean and albedo as an arithmetic mean over 10 km by 10 km | 4.3 | |
| Land cover | 2020 Land Cover of Canada, 30 m | 4.2 | A check against current imagery |
| Seasons | Autumn values used for winter, as the guideline says for the south coast | 4.3 | |
| Moisture | Average moisture conditions in every year | 4.3.3 | The wet, average or dry class of each year from precipitation against the 30-year normal |
| Airport pavement | An assumption of this exercise. The raster's one urban class covers about 90% of the 1 km circle and cannot tell pavement from buildings. Those cells are assumed to be runway, taxiway and apron, and take the roughness AERSURFACE gives developed land at airport sites (0.07 m), not the table's 1.0 m for built-up land. Two sensitivity runs show what the assumption is worth | 4.3 | The anemometer's surveyed position and a judgement by sector from imagery |

## 6. Domain, receptors and buildings

| Item | Choice | Basis | A real assessment would add |
|---|---|---|---|
| Domain | 10 km by 10 km | 7.1 | |
| Receptors | 20 m along the boundary, 50 m to 500 m, 250 m to 2 km, 500 m to 5 km, with a 20 m grid within 200 m to resolve the maximum | 7.2 | |
| Sensitive receptors | Three hypothetical ones at stated distances | 7.4 | Real ones from a land-use survey |
| Height | Ground level | 7.5 | |
| Downwash | One building, through BPIPPRM and PRIME | 7.6 | Every structure on and near the site |
| Stacks | Vertical and uncapped | 10.4 | The real termination. A rain cap removes the vertical momentum |

## 7. Model options

AERMOD's regulatory default options (7.7). No deposition, no decay. One run with a unit emission rate per source and load case gives the hourly concentration at every receptor, and scenarios are formed afterwards by scaling and adding those hourly values.

## 8. Baseline and NO2

| Item | Choice | Basis | A real assessment would add |
|---|---|---|---|
| Station | Richmond South, a long-running Metro Vancouver station on the same delta, about 6 km from the notional site, with validated hourly NO2 and PM2.5 for all three years | 8.1.2 | Confirmation from the district that the data are final, and a comparison with other stations |
| Year and rank | The most recent year, as the guideline says, with at least 75% data capture in every quarter. The one exception is 1-hour NO2, which takes the mean of the three years to match the form of the objective. The rank that stands for the 98th percentile follows the count of valid days | 8.1.4 | |
| Hours and days | The archive stamps each value with the end of its hour in Pacific Standard Time, all year. Days, months and years are counted in local standard time, so each day has 24 hours. The reader also gives the hours by UTC interval, for comparison with records on another clock | The archive's own date and time columns | |
| Validation | Only values with the archive's status Level 2 are accepted. A value with another status, a stamp used twice, or a value outside -1 to 5,000 ppb or ug/m3 stops the reader | `config/baseline.toml` | |
| 1-hour NO2 baseline | The 98th percentile of the daily 1-hour maximum, as the mean of the three years to match the form of the objective, added to the modelled 98th percentile. This is the guidance's first, fixed-baseline method. It is not the statistic of the combined hourly series. The guidance's second method, the 98th percentile of the baseline by hour of the day added to every modelled hour, is reported beside it | 8.1.4, NO2 guidance 3.3.2 | The monthly or seasonal hour-of-day baseline of the same guidance, if needed |
| 24-hour and annual | 98th percentile of the daily mean, and the annual mean | 8.1.4 | |
| Double counting | The monitor record holds the existing sources of the area and cannot hold a source that does not exist yet, so nothing is counted twice | 8.1 | |
| NO2, Tier 1 | Total conversion, always reported | NO2 guidance 3.2.1.1 | |
| NO2, Tier 2 | The BC ARM2 curve for urban stations (Table A-2), applied to the total NOx of each hour and receptor, bounded between 0.2 and 0.9, baseline added after | NO2 guidance 3.2.1.2 | Agreement of the curve with the regulator |
| NO2, Tier 3 | The ozone-limiting method on the combined plume, with the highest in-stack ratio of the sources (0.100, Table B-1) and ozone by month and hour of the day from the baseline station (Appendix C, option 2). Shown beside Tier 2 | NO2 guidance 3.2.1.3 | The Ministry's approval, which the guidance requires for this tier, and hourly ozone matched to the meteorology |

## 9. Departures and limits

1. **Coastal flow.** The guideline recommends CALPUFF with a three-dimensional wind field where shore effects matter (10.3). AERMOD is used here because the highest concentrations of short, downwashed stacks occur within about 100 m, where the guideline accepts a straight-line model (1.5.2). The sea breeze and its effect beyond the near field are not represented.
2. **Representativeness.** The airport is taken as smooth (roughness about 0.07 m, an assumption). Land within 1 km of the notional site is far rougher (about 0.5 m by the same tables). The meteorology describes the measurement site, as the guidance requires, and that difference is a stated limit.
3. **Squat building.** The building's width to height ratio is 4 to 7. Section 7.6 reports that the ISC downwash treatment performed better than PRIME for ratios above 5 and recommends it in CALPUFF. AERMOD offers PRIME only, so the wake-driven values near the property line carry that uncertainty. A CALPUFF run of one case with both treatments shows its size.
4. **Completeness.** Two months of the three years are below the monthly 90% rule, one for surface data and one for soundings.
5. **Provincial guidance inside Metro Vancouver.** The NO2 guidance and the ARM2 curves are provincial. Their use here is by analogy, and the district would decide.
6. **No reviewed plan.** Every choice above would be put to the regulator before modelling.

## 10. QA/QC

Section 9 of the guideline. The checks are listed in [qa_and_limits.md](qa_and_limits.md) and run with `python -m plumetrace validate`.
