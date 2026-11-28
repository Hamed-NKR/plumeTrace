# Screening

A screening run answers two questions before the refined model is set up. Which operating condition governs, and is a refined run needed at all.

## Why four runs

A generator's emission rate, exhaust flow and exhaust temperature change together with load. Less load means less NOx, and it also means a cooler, slower exhaust that rises less. Which effect wins cannot be read from the data sheet, so the BC guideline asks for screening at 25, 50, 75 and 100% load where these quantities vary (section 3.4.2).

## Setup

| Item | Value |
|---|---|
| Model | AERSCREEN 21112, which runs AERMOD in screening mode with meteorology from MAKEMET |
| Source | One generator stack, 12 m high, 0.56 m inside diameter |
| Building | 60 m by 40 m by 10 m, through BPIPPRM and PRIME |
| Terrain | Flat |
| Dispersion | Rural |
| Temperature range | The lowest and highest hourly temperature of the three modelled years |
| Minimum wind speed | 0.5 m/s at 10 m |
| Surface characteristics | The annual values of the AERMET table |
| Low-wind adjustment | Off |
| Distances | From the stack to 5 km, with the distance to the property line stated |

AERSCREEN is an interactive program. Each run is driven by a file of answers in the order of its prompts. The answers, the program's own restart file and its output are kept under [models/aerscreen](../models/aerscreen), so a run can be repeated by hand.

## Result

<!-- table:screening -->
| Load | NOx (g/s) | Exit velocity (m/s) | Result per unit rate (µg/m³ per g/s) | Highest 1-hour NOx (µg/m³) | At (m) |
| --- | ---: | ---: | ---: | ---: | ---: |
| 25% | 0.774 | 12.8 | 411 | 319 | 79 |
| 50% | 1.46 | 22.6 | 318 | 463 | 79 |
| 75% | 3.62 | 26.1 | 292 | 1,056 | 79 |
| 100% | 5.65 | 32.0 | 263 | 1,485 | 79 |
<!-- /table -->

![Screening by load](../figures/screening_by_load.png)

The concentration per unit of emission falls from 411 to 263 µg/m³ per g/s between quarter load and full load, because the hotter, faster exhaust at full load rises higher. The emission rate rises more than sevenfold over the same range. Full load therefore governs NOx, and the refined model carries the full-load case for it.

PM behaves differently. Its rate is highest at half load, where the dispersion is also poorer than at full load, so half load governs PM and the refined model carries that case as well.

Every maximum falls at 79 m under the same condition, a stable hour with a wind of 2.5 m/s. That places the highest concentrations within about 100 m of the stacks, in the wake of the building, and close to the property line.

## What the screening does not say

The screened maximum is a 1-hour value of NOx from one engine under the worst meteorology the screening set contains. It is not a statistic of any objective, and it has no baseline. The full-load value of 1,485 µg/m³ is far above the 1-hour NO2 objective of 79 µg/m³ even before a baseline is added, so a refined run is needed.

The screening was run for the second engine of the row (GEN2). For that engine the refined model's highest hour of three years is 1,156 µg/m³, below the screening value. The engine at the west end of the row reaches 1,488 µg/m³ in the refined model, which slightly exceeds the screening value of 1,485 µg/m³. Screening one unit of a row does not bound the others, because the wake differs with the position of the stack along the building, and the end unit would have been the better one to screen. The check step compares these numbers on every build.
