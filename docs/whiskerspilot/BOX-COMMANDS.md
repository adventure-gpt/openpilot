# Commands for the EPS speed box, over the car's CAN

For the box between the car and its power steering, with its firmware v4 or newer. **Never tried on a real box or in the car.** No panda change.

The car has to be **switched on, in Park**, and openpilot not engaged. With the car off there is no CAN, so the box hears nothing. SSH works in Park, and is off on the road.

```
ssh -i ~/.ssh/whiskerspilot_3x comma@<3X address> 'cd /data/openpilot && PYTHONPATH=$PWD /usr/local/venv/bin/python openpilot/whiskers/box_cmd.py status'
```

| Command | What it does |
|---|---|
| `status` | the box's own status line, and the last time the power steering let go of the angle |
| `level 0-5` | which messages it changes |
| `vs 0-1` | what the power steering hears in 0x366: 0 or 1 km/h |
| `cap 0-65` | km/h above which it changes nothing |
| `sim today KMH`, `sim box KMH`, `sim off` | the parked test, 80 km/h at most |

`bench` and `freeze` stay USB only: one never works in a car, and after the other the box needs its plug pulled.

**It worked if the first line is `done`** and the second shows the new value. The program then ends with 0. It can take up to 20 s, as the box may have to connect first. Without an answer
the command may still have been done: ask for the `status`.

While angle steering is asked for, the box only takes `status` and `sim off`. So give `sim` first, and start the parked lock test after it.

## How

- **To the box:** openpilot sends 0x4A2 (the radar's equipment message, 2 bytes) twice a second anyway. Only its lowest 3 bits mean something. In four of them in a row the other 13 carry
  the command: `09 E6`, `11` with what and ticket, `19` with the value, `21` with a checksum. Not one message more. card.py puts them in, from the param `WhiskersBoxCommand`.
- **Who hears that:** by the DBC the camera and the brakes read those 3 bits, and they stay as they are. The power steering isn't named as a reader. Once connected, the box gives it the
  usual frame in place of the command.
- **From the box:** four messages of 0x6B0, 20 ms apart, once for each command. Neither the DBC nor the recorded drive has that address. The power steering can't hear them.
- **On the road** nothing is different: the sender and the box each check for Park and standing by themselves, at every one of the four.
- It needs openpilot to control gas and brakes, without the radar interceptor: only then does it send 0x4A2.
