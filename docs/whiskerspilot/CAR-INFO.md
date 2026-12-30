# What the car already knows, on the screen

Blind spots, the car ahead, the speed limit, the outside temperature, a low tire, and a word about rain and ice (ideas 9 and 14). It only listens,
and only shows or says. It changes nothing about the driving. **None of it has been tried in our car.**

## Settings

All in Settings > Whiskers, all on by default. Each stays hidden until it has something to say.

| Setting | Shows |
|---|---|
| Blind Spot Marks (`WhiskersBlindSpotMarks`) | An amber bar at the edge while a car is in that blind spot; red and wider while you signal that way |
| Distance to the Car Ahead (`WhiskersLeadMarker`) | Feet or meters under the car ahead, "Radar" or "Camera", and the closing speed. Amber under 4 s to contact, red under 2 s |
| Speed Limit (`WhiskersSpeedLimitSign`) | The car's own limit, else the map's; the next one below it within 350 m. A US sign, or a round one in metric |
| Outside Temperature (`WhiskersOutsideTemp`) | Top right, light blue at 3 C (37 F) and below |
| Tire Pressure (`WhiskersTirePressure`) | Only while the car warns: all four wheels from above, the low ones in color, in psi or kPa |
| Rain and Ice (`WhiskersRainIce`) | "Rain: Leave More Room" after a minute of wiping; "Ice Possible" after 10 s at 3 C or below. No sound |
| Headlights Are Off (`WhiskersLightsOff`) | "Headlights Are Off" or "Only Parking Lights Are On", with a sound, after 3 s of driving above 5 mph in the dark. For 6 s, and again every 2 minutes |
| Lane Lines Hard to See (`WhiskersLinesHidden`) | "Lane Lines Hard to See: Hold the Wheel", with a sound, at 3 °C or less when WhiskersPilot steers above 24 mph. With the wipers on in the last half hour: when the driving model was less than 70% sure of both lines of the lane, averaged over 4 s. Without: less than 30%. For 5 s, and again every 5 minutes. From drawings of snow and drives without it: not yet tried on real snow |

Rain and ice are said once the car moves, then not again before the reason has been gone for 30 minutes (dry wipers, or above 5 C). A stop on the way doesn't count as a new drive, up to 3 hours. Pauses of up to 20 s
between wipes are the same rain, so washing the windshield or a single wipe says nothing.

## Where it comes from

`card` has a parser of its own (`whiskers/car_state.py`, `CarSignals`) on the CAN it already receives, on the powertrain bus, and publishes
`whiskersCarState`. The car port is unchanged. Every message is optional: without it the value is unknown, never a CAN error. A message that stops
arriving is forgotten within 1 to 5 seconds. Classic-CAN Hyundais only.

Checked on 2026-12-24 against one segment from each of 40 public `HYUNDAI_SONATA` cars (commaCarSegments, messages only, no video). All six
messages below are on bus 0 in all 40.

| What | Message and signal | How sure |
|---|---|---|
| Temperature | `DATC11.CR_Datc_OutTempC`, 1 Hz | High. 3 to 36 C, changes in 20 cars. `FATC11`, the other candidate, is in none |
| Tire pressures | `TPMS11.PRESSURE_*`, 5 Hz, `UNIT` 0 | High for psi: 26 to 42 in 39 cars, 0xFF (unknown) in one. All send `UNIT` 0, also the km/h cars |
| Low tire | `TPMS11.POS_*_W_LAMP` | High. In the 3 cars with `TREAD_W_LAMP` these name the low wheels; one has 26 psi where the others have 33 to 38 |
| Wiper switches | `CGW1.CF_Gway_Wiper{Int,Low,High}Sw` | Medium. From the DBC: all 40 had them off |
| Wiper arm | `CGW2.CF_Gway_WiperParkPosition`, 1 at rest | High in one car: with a rain sensor wiping in auto it left rest every 1.3 s. One other shows a single wipe |
| Headlights | `CGW1.CF_Gway_HeadLamp{Low,High}` | High for low beam: on in our car with the switch at low and at auto in the dark (2026-12-29). High beam not seen yet |
| Light switch | `CGW1.CF_Gway_LightSwState` | High, turned through in our car: 0 off, 1 parking, 2 low, 3 auto |
| Dark outside | `CGW2.CF_Gway_AutoLightValue` | High in the dark. Also on in the rain by day, so the warning needs the road camera to agree |
| Speed limit | `Navi_HU.SpeedLim_Nav_Clu`, 5 Hz, unit from `CLU11.CF_Clu_SPEED_UNIT` | Medium. 25 to 65 mph, and 110 in a km/h car; 0 or 255 in 22 of 40. Only cars with built-in navigation |
| Blind spots | `carState`, from `LCA11` | As upstream reads it |

The camera's `LKAS12` sign-reading limit is 0 in every car, so it isn't used.

Plausibility: temperature -40 to 60 C; pressure above 0 and under 500 kPa; limit 5 to 90 mph or 5 to 150 km/h. A pressure with another `UNIT` is left
out, because its scale is unknown; the low-tire picture still works.

## How it was checked

- `whiskers/tests/test_car_info.py`: frames built from the DBC through the parser and through the real `card` to `whiskersCarState`; missing and
  stopped messages; implausible values; the notices on a clock of their own; the setting on, off and default.
- `tools/whiskers/car_info_shots.py` (part of `ui_shots.py`): everything at once and each alone, on a bright and a dark painted picture, beside the
  map, in metric, with long numbers. With the settings off, nothing is drawn in their places.

Not checked: any of it in a car, on the 3X, or on real camera video.

## To read off on the first day with the car

1. Temperature: the same as the dash shows?
2. Tire pressures: the same as the dash, wheel by wheel? Then set the dash to kPa or bar and see whether `TPMS11.UNIT` changes.
3. Wipers: each stalk position, auto with water on the glass, and one wash. Does `whiskersCarState.wipers` follow?
4. Headlights: off, auto at dusk, on.
5. Speed limit: does this car send one at all, and does it match the cluster?
6. Blind spot: a car on each side, with and without the signal. Below about 20 mph the car itself says nothing.
