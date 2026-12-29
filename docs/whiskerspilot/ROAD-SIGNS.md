# Stop signs and traffic lights: camera and map together

The map misses stop signs, has some in the wrong place, and never knows what color a light is. So the road camera looks for both, and what it sees is
joined with the map. Two settings, both **off**, and **never tried in the car**:

| Setting | Default | What it does |
|---|---|---|
| Look for Signs and Lights (Settings, Whiskers, Alerts) | off | The camera looks for stop signs and lights and shows them. Stop Ahead Warning then also warns of signs that the map doesn't have and of red lights. It never brakes |
| Stop for Signs and Red Lights (Settings, Whiskers, Driving) | off | **On Map** brakes for the map's stop signs and for its lights while the camera sees them red. **All** also brakes for what only the camera sees. Needs WhiskersPilot's gas and brake, and the setting above |

**It can miss a sign or a light, and it can stop for a wrong one.** openpilot's driving model stops for many of them by itself, as before; this only adds to it.

## What it does

`signsd` takes a picture of the road camera four times a second and gives it to a small network (350,000 weights, made for this). The network says where
stop signs and lights are in the picture and which lamp is lit.

The graphics chip belongs to the driving model, which needs 30.8 of every 50 ms on the 3X
([upstream's own measurement](IDEAS.md)). The whole network at once would make it wait. So the network is cut into four pieces of about the same size, and
one of them runs after each picture that the driving model has finished. What is in a picture is known 0.15 s after it was taken.

`openpilot/whiskers/road_signs.py` follows each thing over many pictures. A real sign stands still on the ground and grows in the picture as the car comes
closer, at the pace that fits a sign's real size. That gives its distance, and leaves out red octagons that are something else: the small one on a
yellow "stop ahead" sign, one on a truck, one for the side road. Then it is joined with the map:

| | Camera sees it | Not yet | Had a clear view of nothing |
|---|---|---|---|
| Stop sign the map is sure of | stop | stop | slow down to 10 mph |
| Stop sign the map only expects | stop | nothing | nothing |
| Stop sign the map doesn't have | stop, with **All** | | |
| Light, on the map | stop at red | nothing | nothing |
| Light the map doesn't have | the same, with **All** | | |

"Nothing" means that the driving model decides, as without this. Green, yellow, red and green at once, or a lamp it can't make out do nothing.

Where to stop comes from the sign or light itself: 2 m before the sign, 16 m before the light, or at the map's line if that is nearer. A painted line
seen from above (`stop_line.py`, no network) moves a known stop nearer, never farther.

## What keeps a wrong one harmless

- It only ever makes the plan slower. At most 2.2 m/s² where camera and map agree, 1.7 where only one of them says so.
- A stop that would take more than that when it is first known isn't begun. Stop Ahead Warning speaks up instead.
- **The gas pedal ends it at once**, and the same sign doesn't stop the car again.
- A light that turns green lets go of the brakes within half a second. Once the car stands, it waits for the gas pedal: it never drives off by itself.
- For a sign that the map doesn't have, more is asked: it has to face the car, stand within 6 m of its way, be clear, and have grown as a sign of that
  size does. A red light has to have a light's shape and height.
- Above 60 mph it only stops for what both know.
- The driving model goes first. If it loses pictures, or a piece of the network takes longer than what the driving model leaves free, the network looks
  half as often, then not at all for that drive.

## How it was checked

@@RESULTS@@

## New drives make it better

Everything here runs on the PC, and the pictures stay there: they show where you live.

```
python -m openpilot.tools.whiskers.lab.signs.label teacher <drive>/files/*/fcamera.hevc   # a big detector looks at everything
python -m openpilot.tools.whiskers.lab.signs.watch new.onnx looks/ <drive>/files/*/fcamera.hevc  # and the small one
python -m openpilot.tools.whiskers.lab.signs.label todo stopSign      # sheets with only what they disagree on, or neither is sure of
python -m openpilot.tools.whiskers.lab.signs.label say 3=wrong 4-9=yes 12=red
python -m openpilot.tools.whiskers.lab.signs.train --out runs/new.pt --without <drive to test on> --export new.onnx
```

The most is learned from what only the small network sees (`todo ... --small`): its own mistakes. Training gives them a share of their own.

Then the judgment, with the same code that runs on the 3X: `evaluate.py record`, then `draft`, which guesses from the drive what there was, for you to
correct in `truth.json` with the video beside it, then `judge`. It counts
stop signs and red lights known in time, and false stops, with the map, without it, and with the map's places moved by 15 m. Before a new network
goes into `openpilot/selfdrive/modeld/models/` (`--export new.onnx` also writes `new_1.onnx` to `new_4.onnx`, they are `road_signs_1.onnx` and so on
there), train one without a drive and judge it on that drive. `evaluate.py places` writes
what the camera saw as places for the map. That list names where you drive and stays on the PC.

The big detector is D-FINE-L (Apache-2.0). The network starts from ImageNet's weights of MobileNetV4 (Apache-2.0). It learned from COCO, Open Images
and [comma10k](https://github.com/commaai/comma10k) (MIT, from GitHub), and from this car's own drives. No picture is in this repository.

## What only the car can answer

- [ ] **Time.** Nothing was measured on the 3X yet. On a PC's processor a piece takes a fifth of what the driving model takes, or less, which would be some
      6 ms on the 3X, where 19 are free. On the desk first: `model_timing.py` times the pieces as "signs", and the driving model beside them as
      "stock+signs". Then in drives: `whiskersRoadSigns.slowestPart` and `modelV2.frameDropPerc`.
- [ ] **Looking only, for at least five drives**, with Look for Signs and Lights on and Stop for Signs off. Every sign and light the car passes is
      a test, in sun, at night and in rain. Then judge those drives as above.
- [ ] Then **On Map**, with nobody behind, foot over the brake: does it begin early enough, and stand at the line?
- [ ] **All** last, and only when the drives before had no false stop that would have braked.
- [ ] Night, low sun, snow on signs, flashing lights, arrows for another lane, temporary lights and flaggers' signs: hardly any or none of these were
      in the recorded drives.
