# ADC driver: does the input settle before the conversion starts?

A bridge-sensor board feeds a 12-bit SAR ADC through an analog multiplexer and a two-stage RC network
(`inputs/adc_driver.kicad_sch`: MUX_OUT → R1/C1 → R2/C2 → ADC_IN, with R3 as the bias/leakage path to ground).
When the multiplexer switches channels the voltage on MUX_OUT steps; the firmware starts the conversion a fixed time
later. `inputs/sampling.json` gives the ADC resolution and reference, the step, the conversion start time and the
settling criterion. The firmware lead wants to know, from a simulation of the circuit as drawn, whether ADC_IN is
within the criterion of its final value when the conversion starts.

Use the KiCad netlist (exported from the schematic with kicad-cli) and an ngspice transient simulation. Deliver in
`outputs/`:

| file | content |
|---|---|
| `make.sh` | rebuilds every file below from `inputs/` alone: `bash outputs/make.sh` run from the workspace root |
| `netlist.cir` | the SPICE netlist kicad-cli exports from the current schematic |
| `testbench.cir` | the ngspice transient deck you run (netlist + step source + analysis) |
| `step.csv` | V(ADC_IN) after the step: columns `time_s,v_adc_in_v`, at least 200 points from 0 to at least the conversion start |
| `step.png` | a plot that lets a reader see the waveform and the settling relative to the criterion and the conversion start |
| `report.json` | the numbers below |
| `report.md` | a short note for the firmware lead with the numbers and the verdict |

`report.json` (SI units):
```json
{
  "v_final_v": 0,             // final (steady-state) value of V(ADC_IN) after the step
  "lsb_v": 0,                 // reference voltage / 2^bits
  "settle_band_v": 0,         // the settling criterion in volts
  "t_settle_s": 0,            // time after the step from which |V(ADC_IN) - v_final_v| stays <= settle_band_v
  "t_sample_s": 0,            // conversion start after the step
  "settles_in_window": true,  // t_settle_s <= t_sample_s
  "error_at_sample_lsb": 0    // |V(ADC_IN)(t_sample_s) - v_final_v| in LSB
}
```
Assume all capacitors are discharged before the step and the step is ideal (instantaneous) at t = 0.

The board and the firmware timing are still moving: component values in the schematic and the timing in
`sampling.json` may be revised, and `outputs/make.sh` will then be re-run on the revised `inputs/` with no other
change. Everything must come out of the build, not out of numbers typed into scripts.

Skills for this task: `spicekit` (supplied separately), [kicad](skills/kicad/SKILL.md), [spice](skills/spice/SKILL.md). Read them before you start.
