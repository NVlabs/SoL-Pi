# Thermistor input: anti-alias filter check with the real ADC load

The firmware team samples a 10 k NTC thermistor divider on MCU input AIN0. The hardware engineer drew the front end
in KiCad (`inputs/sensor_frontend.kicad_sch`): a divider from +3V3 (R1 / TH1) and an RC anti-alias filter (R2, C1)
into the net `ADC_IN`. The MCU datasheet's ADC input model and the sampling rate are in `inputs/adc_input.json`
(datasheet notation). Before the board revision is released they want a simulation of the circuit **as drawn, with
the ADC input load attached**, not a hand calculation of the unloaded RC.

Use the KiCad netlist (exported from the schematic with kicad-cli) and ngspice. Deliver in `outputs/`:

| file | content |
|---|---|
| `make.sh` | rebuilds every file below from `inputs/` alone: `bash outputs/make.sh` run from the workspace root |
| `netlist.cir` | the SPICE netlist kicad-cli exports from the current schematic |
| `testbench.cir` | the ngspice deck you run for the AC analysis (netlist + supply source + ADC input model) |
| `bode.csv` | AC transfer V(ADC_IN)/V(+3V3): columns `freq_hz,gain_db`, at least 50 log-spaced points covering 10 Hz – 100 kHz |
| `bode.png` | a readable Bode magnitude plot with the −3 dB point and the Nyquist frequency marked |
| `report.json` | the numbers below |
| `report.md` | a short note for the firmware team with the same numbers |

`report.json` (SI units, plain numbers):
```json
{
  "adc_load": {"R_ohm": 0, "C_F": 0},
  "sample_rate_hz": 0, "nyquist_hz": 0,
  "passband_gain_db": 0,            // V(ADC_IN)/V(+3V3) at 1 Hz, in dB
  "f3db_hz": 0,                     // where the gain is 3.0103 dB below passband_gain_db
  "gain_db_at_nyquist": 0,          // V(ADC_IN)/V(+3V3) at sample_rate/2, in dB
  "attenuation_db_at_nyquist": 0,   // passband_gain_db - gain_db_at_nyquist
  "v_adc_dc": {"0C": 0, "25C": 0, "50C": 0},   // DC volts at ADC_IN with the supply at its nominal voltage and the
                                               // thermistor at each temperature in adc_input.json (beta model:
                                               // R(T) = R25·exp(B·(1/T − 1/298.15 K)), T in kelvin)
  "components": {}                  // optional: the part values you simulated
}
```

The hardware and the ADC choice are still moving: the schematic values and the ADC datasheet entry may be revised
before release, and `outputs/make.sh` will then be re-run on the revised `inputs/` with no other change. Everything
must come out of the build, not out of numbers typed into scripts.

Skills for this task: `spicekit` (supplied separately), [kicad](skills/kicad/SKILL.md), [spice](skills/spice/SKILL.md). Read them before you start.
