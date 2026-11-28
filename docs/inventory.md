# Emissions inventory

Every rate in this package starts from a row of [inventory/evidence_register.csv](../inventory/evidence_register.csv). A row holds one value with its unit, the kind of evidence it is, the basis it was measured or published on, the document and table it comes from, and the limit on its use. The documents are listed in [inventory/documents.csv](../inventory/documents.csv). Emission factors and equipment data come from the register. The few values that define the case (fuel sulphur, boiler size and firing, tower flow and water quality) come from the case file `config/site.toml`.

## Kinds of evidence

| Kind | Used for | What it is, and its limit |
|---|---|---|
| Manufacturer specification | Generator NOx, CO, PM, HC, fuel rate, exhaust flow and temperature at four loads | Steady-state test of one engine of the exact model and rating. Nominal values. A permit would rest on guaranteed or not-to-exceed values |
| Published emission factor | Boiler (AP-42 section 1.4), cooling tower drift (section 13.4), generator cross-check (section 3.4) | Averages over many units, each with a quality rating from A to E |
| Mass balance | SO2 from fuel sulphur | Exact for the stated fuel, with all sulphur leaving as SO2 |
| Certification standard | Cross-check only | A limit on a weighted average over a test cycle. It is not an hourly rate at any load |

The BC guideline ranks these sources of emission rates in its section 3.3. Approved limits and continuous monitoring come first, and neither exists for a site that is not built.

## Generators

The data sheet gives brake-specific factors by load. A rate is the factor times the brake power at the same load.

$$Q\ [\mathrm{g/s}] = \frac{EF\ [\mathrm{g/bhp\,h}] \times P\ [\mathrm{bhp}]}{3600}$$

The exit velocity follows from the exhaust flow at the stated exhaust temperature and the stack's inside diameter. Cooling along the exhaust run is neglected, which overstates plume rise slightly.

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

Three points decide how these numbers may be used.

1. **Emissions do not scale with load.** NOx per unit of work nearly doubles between half load and full load, while PM per unit of work is highest at low load. One factor times a load fraction would be wrong for both.
2. **The rates are steady-state values.** A cold start and the first minutes of a test are not in the data sheet. A real assessment would ask the supplier for them.
3. **PM is taken as PM2.5.** The sheet reports total PM by the dilution method and does not split filterable from condensable.

## Three numbers for one engine

<!-- table:evidence -->
| Pollutant | Quantity | g/bhp-h | What kind of number it is |
| --- | --- | ---: | --- |
| NOx | data sheet, 25% load | 3.40 | hourly rate at one load, nominal |
| NOx | data sheet, 50% load | 3.20 | hourly rate at one load, nominal |
| NOx | data sheet, 75% load | 5.30 | hourly rate at one load, nominal |
| NOx | data sheet, 100% load | 6.20 | hourly rate at one load, nominal |
| NOx | data sheet, D2 cycle-weighted NOx + total HC (10% mode from the 25% value) | 4.47 | cycle average |
| NOx | EPA Tier 2 engine standard, NMHC + NOx | 4.77 | limit on the cycle average |
| NOx | AP-42 section 3.4, uncontrolled | 10.89 | population average, all makers and duty cycles |
| NOx | AP-42 section 3.4, controlled | 5.90 | population average, all makers and duty cycles |
| CO | data sheet, 25% load | 0.64 | hourly rate at one load, nominal |
| CO | data sheet, 50% load | 0.53 | hourly rate at one load, nominal |
| CO | data sheet, 75% load | 0.21 | hourly rate at one load, nominal |
| CO | data sheet, 100% load | 0.40 | hourly rate at one load, nominal |
| CO | data sheet, D2 cycle-weighted CO (10% mode from the 25% value) | 0.41 | cycle average |
| CO | EPA Tier 2 engine standard, CO | 2.61 | limit on the cycle average |
| CO | AP-42 section 3.4 | 2.49 | population average, all makers and duty cycles |
| PM | data sheet, 25% load | 0.22 | hourly rate at one load, nominal |
| PM | data sheet, 50% load | 0.18 | hourly rate at one load, nominal |
| PM | data sheet, 75% load | 0.03 | hourly rate at one load, nominal |
| PM | data sheet, 100% load | 0.08 | hourly rate at one load, nominal |
| PM | data sheet, D2 cycle-weighted PM (10% mode from the 25% value) | 0.12 | cycle average |
| PM | EPA Tier 2 engine standard, PM | 0.15 | limit on the cycle average |
| PM | AP-42 section 3.4 | 0.32 | population average, all makers and duty cycles |
<!-- /table -->

The engine is certified to a standard of 6.4 g/kWh for NMHC and NOx together, which is 4.77 g/bhp-h. Its data sheet shows 6.20 g/bhp-h of NOx at full load. Both are correct. The standard limits an average over five steady modes weighted toward part load, and the data sheet weighted the same way gives 4.47 g/bhp-h. The data sheet has no 10% mode, so its 25% value stands in for that mode in the weighted average.

A rate built from the certification standard would understate full-load NOx by about a quarter. A rate built from the uncontrolled AP-42 factor would overstate it by three quarters. The model takes the data sheet.

## Boiler

Fuel use follows from the heat input on the higher heating value, and the AP-42 factors are per volume of gas burned.

$$Q = EF\ [\mathrm{lb}/10^6\,\mathrm{scf}] \times \frac{H\ [\mathrm{MMBtu/h}]}{HHV\ [\mathrm{Btu/scf}]}$$

The flue gas volume comes from the EPA Method 19 F factors. The dry factor at zero oxygen is scaled to 3% oxygen, the same excess air is added to the wet factor, and the result is brought from 20 °C to the stack temperature.

$$V_{dry,\,3\%} = F_d \times \frac{20.9}{20.9 - 3}$$

The burner type is not specified, so the uncontrolled NOx factor for small boilers is used. A low-NOx burner would halve it.

## Cooling tower

Drift is a fraction of the circulating flow, and the solids left when a droplet evaporates are the dissolved solids it carried. All of it is counted as PM2.5, which is an upper bound. The tower is in the inventory and not in the model, since drift is not a combustion plume and deposits near the tower.

## Annual totals

<!-- table:annual -->
| Source | Activity | Hours per unit and year | Pollutant | t/y |
| --- | --- | ---: | --- | ---: |
| generators (4 units) | maintenance tests at full load | 12 | NOx | 0.98 |
| generators (4 units) | emergency operation at full load (assumed hours) | 24 | NOx | 1.95 |
| generators (4 units) | maintenance tests at full load | 12 | PM | 0.013 |
| generators (4 units) | emergency operation at full load (assumed hours) | 24 | PM | 0.025 |
| boiler | full firing, bound | 8760 | NOx | 3.99 |
| boiler | full firing, bound | 8760 | PM | 0.3 |
| cooling tower | drift | 8760 | PM | 0.79 |
<!-- /table -->

The annual totals take the tests at full load. At half load the PM total of the tests would be 12% higher and their NOx total about a quarter of the value shown. The boiler, not the generators, carries the annual NOx. Standby engines matter for short averaging periods.

## Hand calculations

<!-- table:hand_checks -->
| Check | Steps | Result | Expectation |
| --- | --- | --- | --- |
| NOx at full load | 6.20 g/bhp-h x 3280 bhp / 3600 s/h | 5.6489 g/s | equals the inventory row |
| specific fuel consumption | 157.9 gal/h x 3.7854 L/gal x 0.85 kg/L x 1000 g/kg / (3280 bhp x 0.7457 kW/bhp) | 208 g/kWh | 190 to 230 g/kWh for a large diesel engine |
| exhaust flow against fuel | 16700 acfm at 885 F to kg/h by the ideal gas law, minus fuel, over fuel | air to fuel 25.3, excess-air ratio 1.75 | 1.6 to 2.1 at full load |
| SO2 from fuel sulphur | fuel kg/h x 15e-6 x 64.066/32.065 x 1000 g/kg / 3600 s/h | 0.00423 g/s | about 24 times below the data sheet's figure for older fuel |
| certification standard is a cycle average | D2 weights 0.05, 0.25, 0.30, 0.30, 0.10 on rate times power | 4.47 g/bhp-h against a limit of 4.77 | below the limit, while the full-load rate is above the number |
| boiler NOx | 3.0 MW x 3.4121 MMBtu/h per MW x 1e6 Btu/MMBtu / 1020 Btu/scf x 100 lb/1e6 scf x 453.59 g/lb / 3600 s/h | 0.1264 g/s | equals the inventory row |
<!-- /table -->

The fuel rate, the brake power and the exhaust flow come from different columns of the data sheet. The specific fuel consumption and the air-to-fuel ratio they imply both fall in the normal range for a large turbocharged diesel engine, so the columns are consistent with one another.

## Workbook

[inventory/plumeTrace_inventory.xlsx](../inventory/plumeTrace_inventory.xlsx) repeats the inventory with live formulas. Input cells hold register values, and every other number is a formula a reader can follow. The file is recalculated and saved by Excel, and 56 of its saved values are compared with the script's values whenever the `workbook` step is run.
