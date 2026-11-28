# CALPUFF beside AERMOD

The BC guideline points to CALPUFF for a site like this one for two reasons, coastal flow (section 10.3) and a squat building (section 7.6). This note reports a light CALPUFF run that bears on the second reason and not the first, and then sets out what a full run would need.

## What was run

CALPUFF 5.8.4, an earlier EPA-approved release, on the same single-station meteorology as AERMOD, read through CALPUFF's AERMET input mode. In both models the case is four engines at full load and the boiler, with their NOx rates, in every hour, at the 785 inner receptors (the property line, the 20 m and 50 m grids, and the discrete receptors).

| Runs | Downwash | Period | Why |
|---|---|---|---|
| Three, one per year | ISC-type, the older treatment of the ISC model | 2021 to 2023 | The guideline's recommendation for CALPUFF when a building's width to height ratio exceeds 5. Here the ratio is 4 to 7, depending on wind direction |
| Twelve, one per month | PRIME | 2021 | The treatment AERMOD uses, so the downwash option is the same in both models. Other things still differ, among them CALPUFF's own turbulence profiles and its puff transport and sampling |

**What the runs cannot show.** With one station, CALPUFF has the same wind everywhere, as AERMOD does. The three-dimensional wind field that carries a sea breeze is the main reason to use the model at a coastal site, and it is not in these runs.

## Settings

The control file is built from the demonstration file that ships with the program. These are the settings that were changed, following the guideline's Table 7.1 where it gives a value. That table is written for CALPUFF 6.42, and the options below exist under the same names in 5.8.4. The building downwash switch is the one setting that differs between the two sets of runs.

<!-- table:calpuff_settings -->
| Parameter | Value | Meaning here |
| --- | --- | --- |
| `METRUN` | 0 | run the period given below |
| `IBYR` | 2021 | first year |
| `IBMO` | 1 | first month |
| `IBDY` | 1 | first day |
| `IBHR` | 1 | first hour, the hour ending 01:00 |
| `XBTZ` | 8.0 | Pacific Standard Time, the time base of the AERMET files |
| `IRLG` | 8760 | hours in the run |
| `NSPEC` | 1 | one species, NOx as a passive tracer |
| `NSE` | 1 | one species emitted |
| `METFM` | 5 | AERMET surface and profile files, single station |
| `MPRFFM` | 2 | profile file in AERMET format |
| `MGAUSS` | 1 | Gaussian vertical distribution in the near field |
| `MCTADJ` | 3 | partial plume path adjustment (flat here) |
| `MCTSG` | 0 | no sub-grid terrain |
| `MSLUG` | 0 | puffs, not slugs |
| `MTRANS` | 1 | transitional plume rise |
| `MTIP` | 1 | stack-tip downwash |
| `MBDW` | 1 | building downwash: 1 ISC-type, 2 PRIME |
| `MSHEAR` | 0 | no wind shear above stack top |
| `MSPLIT` | 0 | no puff splitting at short range |
| `MCHEM` | 0 | no chemical transformation |
| `MWET` | 0 | no wet removal |
| `MDRY` | 0 | no dry deposition |
| `MDISP` | 2 | dispersion from micrometeorological variables |
| `MCTURB` | 1 | CALPUFF's own turbulence profiles |
| `MPARTL` | 1 | partial plume penetration |
| `MPDF` | 1 | probability density function in convective hours |
| `MSGTIBL` | 0 | no sub-grid shoreline module |
| `MREG` | 0 | no long-range regulatory check |
| `PMAP` | UTM | local coordinates in km, carried as a UTM frame |
| `IUTMZN` | 10 | zone of the site |
| `NX` | 20 | cells east-west |
| `NY` | 20 | cells north-south |
| `DGRIDKM` | 0.5 | cell size in km, also the unit of the puff sampling step |
| `XORIGKM` | -4.970 | south-west corner, km east |
| `YORIGKM` | -4.972 | south-west corner, km north |
| `IBCOMP` | 1 | computational grid, whole domain |
| `LSAMP` | F | discrete receptors only |
| `ICON` | 1 | hourly concentrations saved |
| `LCOMPRS` | F | no compression, so the file can be read record by record |
| `IMBAL` | 1 | hourly mass balance written |
| `MOZ` | 0 | no ozone file |
| `Z0IN` | 0.07 | roughness of the measurement site, replaced hour by hour from the surface file |
| `ELEVIN` | 4.3 | station elevation |
| `XLATIN` | 49.195 | station latitude |
| `XLONIN` | 123.184 | station longitude, degrees west (CALPUFF counts west as positive) |
| `ANEMHT` | 10.0 | anemometer height |
| `ISIGMAV` | 0 | lateral turbulence in the profile file is sigma-theta, as AERMET writes it (missing here, so computed) |
| `XMINZI` | 50.0 | lowest mixing height, the program default |
| `NPT1` | 5 | point sources |
| `NREC` | 785 | discrete receptors |
| `XSAMLEN` | 1.0 | not changed from the demonstration file: longest puff sampling step, in grid cells |
| `MXNEW` | 99 | not changed from the demonstration file: most puffs released per source and hour |
| `MXSAM` | 99 | not changed from the demonstration file: most sampling steps per hour |
| `WSCALM` | .5 | not changed from the demonstration file: wind speed below which an hour is treated as calm (m/s) |
| `SVMIN` | 0.500, 0.500, 0.500, 0.500, 0.500, 0.500, 0.370, 0.370, 0.370, 0.370, 0.370, 0.370 | not changed from the demonstration file: lowest lateral turbulence velocity by stability class, six values over land and six over water (m/s). The guideline's 0.2 is for sites where calms and stagnation are significant, which they are not at this station |
| `SWMIN` | 0.200, 0.120, 0.080, 0.060, 0.030, 0.016, 0.200, 0.120, 0.080, 0.060, 0.030, 0.016 | not changed from the demonstration file: lowest vertical turbulence velocity by stability class, over land and over water (m/s) |
<!-- /table -->

## Reconciliation

Four things were settled before any result was read.

1. **Time base.** AERMET's files are in local standard time with hours 1 to 24, and CALPUFF counts hours 0 to 23. If the two clocks were an hour apart, the concentrations of the two models would correlate better with a shift than without. They correlate best with no shift. The reader of CALPUFF's output also checks the start and end of every hour it reads against the hour of the meteorological file.
2. **Coordinates and units.** Source and receptor positions are the AERMOD values in kilometres. Concentrations are converted from g/m³.
3. **Missing and calm hours.** CALPUFF stops on an hour with missing meteorology. Each hour that AERMET marks missing was given the meteorology of the last valid hour, and is left out of every comparison. The puffs released in such an hour are still in the air afterwards, so the hours that follow are not free of it, and every run starts with clean air. The carry-over table below shows what that is worth. Calm hours were left as they are. AERMOD skips them, and CALPUFF models them.
4. **Emitted mass.** CALPUFF's own mass balance must equal the emission rates times the hours. It is shown for the ISC-type runs, which all finished.

<!-- table:calpuff_alignment -->
| CALPUFF hour minus AERMOD hour | Correlation of the two models' concentrations over all receptors and hours |
| ---: | ---: |
| -2 | 0.276 |
| -1 | 0.327 |
| 0 | 0.526 |
| +1 | 0.335 |
| +2 | 0.284 |
<!-- /table -->

<!-- table:calpuff_hours -->
| Quantity | Hours |
| --- | ---: |
| Hours in the three years | 26,280 |
| Hours AERMET marks missing, given the meteorology of the last valid hour and left out of every comparison | 1,046 |
| Hours whose temperature AERMET substituted in the surface file only, written into the profile file as well (a further such hour is one that AERMET marks missing) | 29 |
| Calm hours, skipped by AERMOD and modelled by CALPUFF | 977 |
| Hours compared, ISC-type downwash | 24,257 |
| Hours of 2021 completed by the PRIME runs | 7,683 |
| Hours compared, PRIME downwash | 7,096 |
| Compared hours that come one or two hours after a missing hour | 1,072 |
| Calm hours among the highest 0.1% of hours (26) by CALPUFF value, ISC-type downwash | 0 |
<!-- /table -->

<!-- table:calpuff_mass -->
| Downwash | Year | Hours | Emitted by the model (t) | Rate times hours (t) | Advected out (t) | Left in the domain at the end (kg) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| ISC-type | 2021 | 8,760 | 716.561 | 716.561 | 716.54 | 21.05 |
| ISC-type | 2022 | 8,760 | 716.561 | 716.561 | 716.468 | 92.96 |
| ISC-type | 2023 | 8,760 | 716.561 | 716.561 | 716.516 | 45.46 |
<!-- /table -->

## Carry-over and cell size

The comparison was formed twice, once with all compared hours, and once without the two hours after every missing hour and the first two hours of every run.

<!-- table:calpuff_carryover -->
| Downwash | Hours used | Hours | Highest hour, ratio to AERMOD | Mean, ratio to AERMOD | Receptor-hours within a factor of two |
| --- | --- | ---: | ---: | ---: | ---: |
| ISC-type | All compared hours | 24,257 | 0.64 | 0.53 | 38% |
| ISC-type | Without the two hours after each missing hour and the first two hours of each run | 23,180 | 0.64 | 0.53 | 38% |
| PRIME | All compared hours | 7,096 | 0.90 | 0.96 | 57% |
| PRIME | Without the two hours after each missing hour and the first two hours of each run | 6,844 | 0.90 | 0.96 | 58% |
<!-- /table -->

Leaving those hours out changes the ratios in the second decimal place at most, so carry-over does not drive the comparison.

The cell size of the grid sets the unit of the program's puff sampling step. The first month was run again with cells half as wide. That is one test of one numerical control, and the release limits on puffs and sampling steps per hour were left as they are.

<!-- table:calpuff_numerics -->
| Quantity | Value |
| --- | ---: |
| Hours compared (2021-01, ISC-type downwash) | 690 |
| Highest 1-hour value, fine cells over base cells | 1 |
| Mean over all receptors and hours, fine cells over base cells | 1.04 |
| Receptor-hours within 10% of each other, where either exceeds 10 µg/m³ (%) | 64 |
<!-- /table -->

In that month the highest hour changes by about 0.1% and the mean rises by 4%. About two thirds of the receptor-hours are within 10% of each other, so the values at single receptors in single hours are not converged at this cell size. No high percentile was tested, and the test covers one month and the ISC-type option only.

## The PRIME runs did not all finish

Three of the twelve runs with PRIME downwash stopped with the same numerical error, a negative square root in a wind profile routine reached from the plume rise step. The cause was not isolated, and the runs with ISC-type downwash did not meet it. A yearly run loses everything after such a stop, so the PRIME runs were made month by month, and a month that stops keeps the hours before the error.

<!-- table:calpuff_prime_runs -->
| Run | Hours completed | How it ended |
| --- | --- | --- |
| 2021-01 | 744 of 744 hours | Completed |
| 2021-02 | 672 of 672 hours | Completed |
| 2021-03 | 560 of 744 hours | Stopped by a numerical error (a negative square root in a wind profile routine, reached from the plume rise step) |
| 2021-04 | 128 of 720 hours | Stopped by a numerical error (a negative square root in a wind profile routine, reached from the plume rise step) |
| 2021-05 | 744 of 744 hours | Completed |
| 2021-06 | 720 of 720 hours | Completed |
| 2021-07 | 744 of 744 hours | Completed |
| 2021-08 | 744 of 744 hours | Completed |
| 2021-09 | 720 of 720 hours | Completed |
| 2021-10 | 744 of 744 hours | Completed |
| 2021-11 | 720 of 720 hours | Completed |
| 2021-12 | 443 of 744 hours | Stopped by a numerical error (a negative square root in a wind profile routine, reached from the plume rise step) |
<!-- /table -->

The ISC-type runs finished in every year.

## Results

All values are NOx. The number in brackets is the ratio to AERMOD in the same hours. The share within a factor of two and the correlation are for receptor-hours where either model exceeds 10 µg/m³.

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

![CALPUFF against AERMOD](../figures/calpuff_quantiles.png)

## What the comparison says

1. **With the same downwash option the two models are close at the high end.** Over the hours of 2021 that the PRIME runs completed, CALPUFF with PRIME gives a highest hour 10% below AERMOD's, an eighth-highest daily maximum 7% below, and a mean over all receptors and hours 4% below. The figure sets the quantiles of each model's hourly peaks against each other, so its points are not pairs of the same hour. From the upper quartile to the 99th percentile the two distributions are within 10%, and at the very top CALPUFF's is 10 to 14% lower. At the median CALPUFF's is about a quarter lower, and at the tenth percentile it is about a third of AERMOD's. Receptor by receptor and hour by hour the two scatter more, and 57% of the pairs are within a factor of two.
2. **Here the downwash treatment matters more than the model.** With the ISC-type treatment, CALPUFF's highest hour is about a third below AERMOD's, its three-year 98th percentile statistic about a quarter below, and its mean over all receptors and hours about half. The lower quarter of its hourly peaks is under 10 µg/m³, where AERMOD's lower quartile is about 350. For a building this squat the guideline recommends that treatment in CALPUFF, so the choice between the two models here is in large part a choice between two downwash treatments.
3. **CALPUFF does not place its peaks in calm hours, by its own calm treatment.** AERMOD skips 977 calm hours, and CALPUFF models them. CALPUFF's highest value in a calm hour is 54 µg/m³ with the ISC-type treatment and 96 µg/m³ with PRIME, a few percent of its highest hour, and none of the highest 0.1% of its hours (26) is calm. In a calm hour the program gives a new puff its final rise at once and applies no building downwash (user's guide, section 2.14), so these low values follow from that treatment and say nothing about a real wake in a real calm. The lowest turbulence velocities were left at the program's defaults, which the settings table lists.
4. **None of this tests the coastal question.** Both models used the airport's wind everywhere. The statements above hold for these settings, these hours and these statistics.

## What a full run would need

A hybrid run needs a three-dimensional wind field from CALMET, built from numerical weather model output and surface stations, with overwater data for the strait. The sources, the building, the receptors and the scenarios carry over from this package unchanged. The sub-grid shoreline option (`MSGTIBL`) is a judgement for a site a few kilometres inland, and belongs in the modelling plan.

A comparison of that run with AERMOD should look at afternoon hours with an onshore wind and night hours with a land breeze, where a single airport record is weakest, and at the statistic of each objective formed the same way from both models.

## Program

The program is not part of this repository and is not fetched by the `fetch` step. It comes from the EPA-approved version downloads on the CALPUFF site of its developer (calpuff.org). The `calpuff` step expects the program at `_tools/calpuff/CALPUFF/calpuff.exe` and its demonstration control file at `_tools/calpuff/CALPUFF/DEMO/CPUF.INP`, which is how the release archive unpacks. Version 5.8.4 was used because its archive could be checked against an independently archived copy. The later release 5.8.5 was not run, and it may behave differently in the PRIME runs. The program's user's guide is the reference for the control file: Scire, Strimaitis and Yamartino, *A User's Guide for the CALPUFF Dispersion Model (Version 5)*, Earth Tech, 2000.
