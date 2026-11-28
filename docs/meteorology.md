# Meteorology

AERMOD needs two files from AERMET. The surface file holds one row per hour with the boundary-layer quantities AERMET derives (heat flux, friction velocity, Obukhov length, mixing heights), and the profile file holds the measured wind and temperature. This note records the data, the options and the quality checks behind those files.

## Data

| Input | Source | Station |
|---|---|---|
| Hourly surface observations | NOAA Integrated Surface Database, in the format AERMET reads directly | Vancouver International Airport, 2021 to 2023 |
| Upper air soundings | NOAA Integrated Global Radiosonde Archive, the source the BC guideline names (section 5.8.3.3) | Quillayute, Washington |
| Land cover | 2020 Land Cover of Canada, 30 m, Natural Resources Canada | 1 km circle and 10 km square around the airport station |

Both NOAA archives report in UTC and AERMET shifts them to Pacific Standard Time, so the files are prepared a few hours beyond each end of the model period. The airport lies about 8 km west of the notional site on the same flat delta.

![Setting on the Fraser River delta](../figures/location_map.png)

## Options

| Option | Setting | Basis |
|---|---|---|
| AERMET version | 26135, both stages in one control file | |
| Wind direction | Randomized within the ten-degree reporting sector | Guideline 5.8.3.2 |
| Low-wind adjustment of the friction velocity | Off | Guideline 5.8.2 |
| Anemometer height | 10 m | |
| Sounding time | Morning sounding, chosen by AERMET for the station's longitude | |

The control file is [met/aermet/yvr.inp](../met/aermet/yvr.inp), and AERMET's own report is kept beside it.

## Surface characteristics

AERSURFACE reads United States land cover and cannot be used in British Columbia. The guideline gives a manual method instead (section 4.3), with its own tables by land use type and season and the averaging rules of the AERMOD Implementation Guide:

- roughness length as an inverse-distance weighted geometric mean within 1 km of the anemometer, by 30-degree sector;
- Bowen ratio as a geometric mean over a 10 km by 10 km square;
- albedo as an arithmetic mean over the same square.

Winter takes the autumn values, as the guideline directs for the south coast, where snow cover does not persist.

The land cover classes are matched to the land use rows of the guideline's tables. The raster's shrubland class takes the row the tables call desert shrubland, the closest they offer.

<!-- table:surface -->
| Season | Albedo | Bowen ratio | Roughness by sector (m) |
| --- | ---: | ---: | ---: |
| winter | 0.17 | 0.646 | 0.049 to 0.070 |
| spring | 0.142 | 0.421 | 0.065 to 0.071 |
| summer | 0.145 | 0.608 | 0.070 to 0.084 |
| autumn | 0.17 | 0.646 | 0.049 to 0.070 |

Land cover, 10 km by 10 km around the meteorological station: urban 49%, water 37%, desert shrubland 6%, grassland 3%, coniferous forest 2%, cultivated land 2%.

Land cover, within 3 km of the notional site: urban 60%, cultivated land 22%, desert shrubland 6%, coniferous forest 5%, water 5%, grassland 2%.
<!-- /table -->

**The roughness rests on one assumption.** The raster has a single urban class, which covers about 90% of the 1 km circle around the station and cannot tell pavement from buildings. The table value for urban land is 1.0 m, which describes buildings. Those cells are assumed here to be runway, taxiway and apron, and take 0.07 m, the value AERSURFACE assigns to developed land at airport sites. The assumption is not checked against imagery or the anemometer's surveyed position. Without the assumption the same tables give 0.6 to 1.0 m by sector. Two sensitivity runs in [refined_modelling.md](refined_modelling.md) use 0.51 m and 1.0 m in every sector.

## Completeness

The guideline's test is 90% recovery in every month for every variable (section 5.5). The morning sounding is one of the required inputs (section 5.8.1), so it is counted as well, as the share of days with a sounding AERMET could use.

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

![Data recovery by month](../figures/met_completeness.png)

The years 2022 to 2024 were processed first. They failed the test in March and November 2024, and their tables are kept under [results/rejected_period_2022_2024](../results/rejected_period_2022_2024). The years 2021 to 2023 fail it in two months. In February 2021 the recovery of the surface variables is 82 to 84%. In July 2023 there is no sounding on four days in a row, which leaves 87% of the days, and AERMET computes no convective parameters on those days.

Two different things reduce the hours AERMOD can model, and they are counted apart. A missing observation is a gap in the record. A calm hour is a valid observation of no wind, which a steady-state plume model cannot use. Only the first is a completeness failure.

### What the two months could change

<!-- table:completeness -->
| Quantity | Value |
| --- | ---: |
| Statistic as modelled, highest receptor | 799 µg/m³ |
| Eighth-highest daily maximum of 2021 at that receptor | 957 µg/m³ |
| Eighth-highest daily maximum of 2022 at that receptor | 700 µg/m³ |
| Eighth-highest daily maximum of 2023 at that receptor | 738 µg/m³ |
| Scheduled test hours in the period | 144 h |
| Scheduled test hours that are calm or missing, so not modelled | 7 h |
| Hours of 2021-02 that are calm or missing | 144 of 672 h |
| Scheduled test hours of 2021-02 that are calm or missing | 0 of 4 h |
| Days of 2021-02 among the eight highest days of 2021 at that receptor | 1 day |
| Statistic with 2021-02 replaced by the same month of 2022, highest receptor | 766 µg/m³ |
| Statistic with 2021-02 replaced by the same month of 2023, highest receptor | 799 µg/m³ |
| Hours of 2023-07 that are calm or missing | 72 of 744 h |
| Scheduled test hours of 2023-07 that are calm or missing | 0 of 4 h |
| Days of 2023-07 among the eight highest days of 2023 at that receptor | 1 day |
| Statistic with 2023-07 replaced by the same month of 2021, highest receptor | 772 µg/m³ |
| Statistic with 2023-07 replaced by the same month of 2022, highest receptor | 772 µg/m³ |
<!-- /table -->

Each of the two months is replaced in turn by the same month of each other year, and the 1-hour statistic of the test bound is formed again. The replacement borrows another year's weather, so it shows how far the result could move, not what the missing hours held. In these four trials the statistic stays the same or falls by 3 to 4%. One of the eight highest days of its year lies in each of the two months, which is why a replacement can lower the result.

## Calms

Calm hours are 3.7% of the record, and the longest run is five hours. AERMOD skips a calm hour, which matters for a low release, since the highest real concentrations near a short stack can occur in light and variable wind. The guideline points to CALPUFF where calms are frequent or long (sections 5.6 and 10.2). At this station they are neither.

## Wind

![Wind roses](../figures/wind_rose.png)

The record is dominated by easterly winds, with a second mode from the west and north-west. Night and day differ, which is the signature of the land and sea breeze at a coastal airport. A single-station model carries that pattern only as it was measured at the airport.

## Representativeness

The meteorology describes the airport. The land within 1 km of the notional site is far rougher, about 0.5 m by the same tables. Surface characteristics must describe the measurement site, since they are used to interpret what was measured there, and the difference between the two sites is a limit of the single-station approach. It is one of the reasons a real assessment at such a site would consider site-specific data or a three-dimensional wind field.
