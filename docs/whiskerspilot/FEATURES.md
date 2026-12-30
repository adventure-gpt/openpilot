# Every switch

Written by `openpilot/tools/whiskers/feature_table.py` from `openpilot/whiskers/features.py`: don't edit it here. These are the features with a plain
switch in Settings, Whiskers. The driving model, driver monitoring, lane changes, the tight turn warning, Stronger Emergency Braking, the brake test and
comma's servers have rows of their own there.

"Tried in the car" says whether anybody has used it on the road. Until then it has only been tested on the desk.

## Driving

| Feature | What it does | Default | Tried in the car | Param |
|---|---|---|---|---|
| Complete Stop, Then Wait for You | When WhiskersPilot plans to stop and no car ahead is the reason, it stops completely and stays until you press the gas, also when a light turns green. Behind other cars it goes on by itself. Also slows down for stop signs that the map on this device knows and the camera may miss; the gas pedal waves one through. It can still miss a sign or a light: be ready to brake. | On | No | `WhiskersFullStop` |
| Brake Earlier and Evenly | Starts to slow down as soon as the driving model plans to, at an even pace, instead of late and hard. | On | No | `WhiskersEarlyBraking` |
| Slow Down for Curves | Slows down gently before curves that the camera sees, with or without a route. The map on this device helps to tell how sharp they are, and never brakes for a curve alone. | On | No | `WhiskersCurveSpeed` |
| More Room Behind Cars | Keeps about a third of a second more to the car ahead in every personality, and starts to slow down earlier for a slower or stopped one. | On | No | `WhiskersLeadRoom` |
| Keep Up Speed | On clear road, speeds up gently toward your set speed when the driving model is content with less. Not when there is a car, stop, light, curve or turn ahead that it would have to slow down for again. Needs the map details of the area on this device. The model may be slow for a reason that this doesn't know: watch the road. | On | No | `WhiskersKeepSpeed` |
| Fewer False Slowdowns | When the driving model brakes lightly for something far ahead, and neither the map nor the camera's search for cars knows a reason, the car only lifts off until the model has meant it for two seconds. Firmer braking, and braking for anything near, is never held back. Needs the map on this device. | On | No | `WhiskersCalmModel` |
| Ease Down to the Set Speed | Coasts down when you lower the set speed or let go of the gas above it, instead of braking for every mph. | On | No | `WhiskersCoastDown` |
| Slow Down for Curves on the Map | Starts to slow down for ramps and sharp curves on your route before the camera can see them. It only acts when the map and the camera agree that the road bends, and it never speeds up. | Off | No | `WhiskersMapCurves` |
| Follow Cars with the Car's Own Camera | Takes the distance and speed of the car ahead from the Sonata's own front camera when WhiskersPilot's camera sees the same car. Meant to notice sooner that it brakes. It does nothing if the radar reports objects, which is better. | Off | No | `WhiskersFactoryCameraLead` |
| Follow Cars with the Car's Own Radar | Takes the distance and speed of the car ahead from the front radar. Only with the extra hardware that keeps the radar and the factory emergency braking on, see docs/whiskerspilot/AEB.md. Without it, it does nothing. | Off | No | `WhiskersRadarLead` |
| Ignore the Radar's Object Reports | For the first drives after the radar was told to report the objects it sees: they are recorded, and WhiskersPilot follows and brakes as if there were none. It does nothing if the radar doesn't report objects. | Off | No | `WhiskersIgnoreRadarPoints` |
| Trust a Car Two Sensors See | Follows and brakes for a car sooner when the radar or the car's own camera measures it where WhiskersPilot's camera has only a hint of one, and notices sooner when somebody cuts in. A sensor alone never brakes. Needs a radar that reports objects, or one of the settings above. | Off | No | `WhiskersSecondWitness` |
| Early Slowdown for Stopped Cars | Lifts off gently when the radar sees something standing in your lane and the camera is not sure about it yet. The radar alone never brakes. Needs a radar that reports objects, or one of the settings above. | Off | No | `WhiskersEarlySlowdown` |
| Slow Down for Cars Far Ahead | Starts to brake lightly when the Sonata's own front camera sees a car far ahead slow down and WhiskersPilot's camera doesn't yet. The gap you keep stays as it is. Not tried on the road yet: it can also slow down a little for nothing. It does nothing if the radar reports objects, or with Follow Cars with the Car's Own Radar. | Off | No | `WhiskersCameraSlowdown` |
| Smoother Stops | Softer changes in braking and acceleration in stop-and-go traffic. Emergency braking is never softened. | On | No | `WhiskersSmoothStops` |
| Stopping in Normal Mode | How the car comes to a stop at signs and behind cars while the driving mode is Normal. Gentle begins earliest, Firm latest. The distance to other cars doesn't change. At a red light with nobody ahead it is the same in all three. On snow or ice choose Gentle. The car does that by itself only while the wipers run near freezing and for half an hour after, or once it has braked with less than it wanted. | Even | No | `WhiskersStopNormal` |
| Stopping in Aggressive Mode | The same for the Aggressive driving mode. Only Firm still brakes behind cars as quickly as that mode did before. | Even | No | `WhiskersStopAggressive` |
| Pulling Off in Normal Mode | How quickly the car pulls off and speeds up on clear road while the driving mode is Normal. Calm is as it was before. | Brisk | No | `WhiskersGoNormal` |
| Pulling Off in Aggressive Mode | The same for the Aggressive driving mode, where Brisk is as it was before. | Strong | No | `WhiskersGoAggressive` |
| Learned Steering | Adds a small correction from a steering model learned on other Sonatas, mostly felt at low speed. It stays close to the standard steering. | On | No | `WhiskersLearnedSteering` |
| Stay Between the Lines | Steers a little toward the middle of the lane when the driving model gets close to a line or cuts a curve. It only acts on lines that the camera sees clearly, and it is weaker than your hand. In turns at junctions there are no lines to go by: there you still have to watch the corner. Around parked cars and cyclists, steer yourself: it holds the car in the lane and doesn't know that they are there. | On | No | `WhiskersLaneGuard` |
| More Room Around Parked Cars | On straight roads, Stay Between the Lines lets the car go up to the center line, so it can move over when the driving model goes around something. The model often doesn't, and doesn't always see parked cars, cyclists or people: steer around them yourself. Not tried on the road yet. Needs Stay Between the Lines. | Off | No | `WhiskersLaneGuardRoom` |
| Slow Down for Curves It Knows | Slows down gently before a curve on a road that this car has driven at least three times, before the camera sees it and without a route. It goes by how people took the curve, if they did. Needs Learn the Roads You Drive. | Off | No | `WhiskersLearnedCurves` |
| Stop Where You Always Stop | Stops evenly at a line where every drive so far has stopped, five times or three with a stop sign on the map, also if the camera doesn't see why. A traffic light that the map doesn't have can become such a place, and then it brakes at green too, unless Look for Signs and Lights is on. The gas pedal drives on. Needs Learn the Roads You Drive. | Off | No | `WhiskersLearnedStops` |
| More Room Where It Cut a Curve | Stay Between the Lines keeps a little farther from the inner line in curves where WhiskersPilot came too close to it on earlier drives. Needs Learn the Roads You Drive. | Off | No | `WhiskersLearnedMargin` |
| Keep Right Without Lines | On a two-way road without lane lines, steers a little to the right of the middle, where the driving model alone drives down the middle. It goes by the edges of the road that the camera sees and is much weaker than your hand. It gives room when the model steers around something, but it can't see parked cars or people itself: watch the right side. Not while the route model drives. | On | No | `WhiskersKeepRight` |
| Stop if Nobody Answers | If nobody touches the wheel, a pedal or a button for several seconds while "Are You There?" or the steering limit warning asks you to take over, WhiskersPilot stays in the lane and brakes gently to a stop. Any touch ends it. It can't switch on the hazard lights. Needs WhiskersPilot to control the gas and brakes. | On | No | `WhiskersUnansweredStop` |
| Stop for Signs and Red Lights | Brakes gently for stop signs on the map and for red lights that the road camera sees, stops completely, and waits until you press the gas. With All, also for a sign or light that the map doesn't have. The gas pedal always goes first. It can miss signs and lights and it can stop for a wrong one: watch the road behind you, too. Needs WhiskersPilot's gas and brake, and Look for Signs and Lights. | Off | No | `WhiskersSeenStops` |
| Real Distance on the Dash | Tells the car's own display the real distance to the car ahead. Other systems of the car read the same messages, so leave it off until the emergency braking check is done. | Off | No | `WhiskersDashDistance` |
| Relaxed Follows Farther | The Relaxed driving personality keeps 1.75 seconds to the car ahead. Without this it keeps the same 1.45 seconds as Standard. | On | No | `WhiskersLongFollow` |
| Ease Off When Steering Is at Its Limit | In a curve where the car's steering motor already gives all it can and that isn't enough, WhiskersPilot slows down a little. It still asks you to take over. | On | No | `WhiskersSteerLimitSlowdown` |
| Pause Steering on Signal | Below this speed your own turn signal pauses the steering, for turning at a corner, also at a turn on your route: you steer. Speed control stays on. Steering comes back a second after the signal ends. Below this speed a signal does not start a lane change. | Off | No | `WhiskersSignalPause` |
| Work the Car's Own Cruise Control | With the car's own cruise control and emergency braking on, WhiskersPilot presses its set-speed buttons to slow down for curves. Speed limits are only shown. It does nothing while WhiskersPilot's own gas and brake are on. Do the parked check in the guide first. | Off | No | `WhiskersSetSpeedButtons` |
| Keep Steering After Braking | Touching the brake only ends the speed control. Steering pauses while you brake and comes back afterwards. | Off | Waiting: It waits for ten ordinary drives, and needs a change to the panda's safety code. | `WhiskersSteerWhileBraking` |

## Alerts

| Feature | What it does | Default | Tried in the car | Param |
|---|---|---|---|---|
| Stop Ahead Warning | Warns you when the map shows a stop sign ahead and the car isn't slowing down for it, also while you drive by hand. Traffic lights are only shown, because the map doesn't know their color. It never brakes. A missing sign on the map means nothing. | On | No | `WhiskersStopAhead` |
| Green Light Chime | A quiet chime when you stand at a light and the driving model sees that it may go. Look before you drive: it can be wrong. | On | No | `WhiskersGreenLight` |
| Look for Signs and Lights | Looks for stop signs and traffic lights in the road camera's picture, four times a second, and joins them with the map. They are shown, and Stop Ahead Warning also warns of signs that the map doesn't have and of red lights. It never brakes by itself. It pauses when the driving model needs the time. | Off | No | `WhiskersSignCamera` |
| Car Ahead Has Left | A quiet chime when you stand still and the car in front of you has driven off. | On | No | `WhiskersLeadDeparture` |
| Rain and Ice | Reminds you once to leave more room when the wipers have run for a while, and warns once when it is close to freezing outside. It changes nothing about the driving. | On | No | `WhiskersRainIce` |
| Headlights Are Off | Warns with a sound when you drive in the dark with the headlights off or with only the parking lights on, and again every two minutes. It can't switch them on. | On | No | `WhiskersLightsOff` |
| Are You There? | Asks when WhiskersPilot has been on for this long and you haven't touched the wheel, a pedal or a button, and then asks you to take over. Touch the wheel to answer. No camera is involved. | Off | No | `WhiskersAttentionCheck` |
| Chime Over the Speed Limit | One chime when you have been this much over the speed limit for a few seconds. The limit comes from the map or the car, and either can be wrong. | 5 mph | No | `WhiskersSpeedChime` |
| Engage and Disengage Chimes | The sound for turning WhiskersPilot on and off. Soft is two gentle notes, up for on and down for off. With Off you hear nothing, also when you brake or cancel or the car's own cruise control ends, so look at the screen. Warnings always sound, and so does WhiskersPilot ending by itself. | Current | No | `WhiskersChimeStyle` |
| Engage and Disengage Volume | How loud these two chimes are, if they are on. Off Only keeps just the one for turning off. Warnings always keep their full volume. | Normal | No | `WhiskersChimeVolume` |

## Screen

| Feature | What it does | Default | Tried in the car | Param |
|---|---|---|---|---|
| Blind Spot Marks | A mark at the edge of the screen while a car is in your blind spot, stronger when you signal that way. | On | No | `WhiskersBlindSpotMarks` |
| Distance to the Car Ahead | Shows the distance to the car that WhiskersPilot follows, and whether the radar measured it or the camera estimated it. | On | No | `WhiskersLeadMarker` |
| Speed Limit | Shows the speed limit from the map or from the car's own navigation. It is only shown: WhiskersPilot doesn't change its speed for it. The map can be wrong or out of date. | On | No | `WhiskersSpeedLimitSign` |
| Outside Temperature | Shows the temperature that the car measures, in blue when it is close to freezing. | On | No | `WhiskersOutsideTemp` |
| Tire Pressure | Shows which tire is low, and nothing while all four are fine. | On | No | `WhiskersTirePressure` |
| Path Shows Slowing and Stopping | The path on the road turns amber while WhiskersPilot slows down, and striped red when it is going to stop or brakes hard. It shows only when WhiskersPilot controls the speed. | On | No | `WhiskersStopColors` |
| Why It Slows Down | Says below your speed what WhiskersPilot slows down for: a curve, a stop sign, the car ahead. It says nothing when the driving model brakes by itself, which doesn't tell why. | On | No | `WhiskersSlowingReason` |
| Known Road | On a road that this car remembers, a small sign says how often it was driven, and what comes next: a usual stop, a tight curve or rough road. Needs Learn the Roads You Drive. | On | No | `WhiskersKnownRoad` |
| Steering Effort | A bar at the bottom shows how much of the car's steering WhiskersPilot is using. When it is full, be ready to steer. | On | No | `WhiskersSteeringBar` |
| Time at a Stop | Shows under your speed how long you have been standing, after five seconds. Not in park or reverse, and not in the first minute of a drive. | On | No | `WhiskersStoppedTimer` |
| Side Window on Your Turn Signal | Shows the side window as the cabin camera sees it while your turn signal is on. It is no blind spot check: look over your shoulder. | Off | No | `WhiskersSideView` |
| Calm Night Screen | When it is dark, the camera picture fades to a dark screen with the path, the car ahead, your speed and directions. Alerts stay as bright as ever and bring the picture back at once, and so do your turn signal, a turn on your route and a tap on the screen. | On | No | `WhiskersNightScreen` |
| Brightness by Day | How bright the screen is while you drive by day. Auto follows the light outside. Dim is hard to read in the sun. | Auto | No | `WhiskersDayBrightness` |
| Brightness at Night | How bright the screen is while you drive in the dark. Auto is the darkest that the display does well. Dimmer darkens everything a little more, alerts too. | Auto | No | `WhiskersNightBrightness` |
| Larger Text While Driving | Speeds, distances, directions and alerts on the driving screen are about a quarter larger, where they fit. | On | No | `WhiskersLargeText` |

## Navigation

| Feature | What it does | Default | Tried in the car | Param |
|---|---|---|---|---|
| Where To? Before You Drive | When the car is on and hasn't been driven yet, half of the screen asks where to go: Search, Use Phone, Home and Work. It makes room for the road as you pull away, and comes back the next time you switch the car on. | On | No | `WhiskersStartScreen` |
| Road Details from the Map | Reads speed limits, stop signs, traffic lights and curves from the map on this device. The speed limit, the stop warning and the curve slowdown need it. It needs a map details file, see docs/whiskerspilot/MAP-DETAILS.md, and does nothing without one. The map can be wrong or incomplete. | On | No | `WhiskersMapInfo` |
| Learn Stop Signs | Remembers where you came to a full stop at a crossing that the map isn't sure about. After the second time it counts as a stop sign. If the car slows down for one that isn't there, press the gas: it learns that too. The places stay on this device. | On | No | `WhiskersLearnStops` |
| Spoken Directions | Says the next turn out loud. An alert always goes first. | On | No | `WhiskersSpokenDirections` |
| Places Shared from Your Phone | Accepts a place that you share from Google Maps, Apple Maps or another app. The link is opened on this device to find out where it leads. | On | No | `WhiskersPhoneShare` |
| Phone Page Away from Home | Also answers your own devices on your Tailscale network, not only those on the same Wi-Fi. | Off | No | `WhiskersTailnetPage` |
| Roadwork and Weather | Shows roadwork and severe weather on the way. Your rough position goes to the National Weather Service, and the roadwork list comes from your state's public feed. | Off | No | `WhiskersRoadConditions` |
| Hold Cancel to End the Route | Hold the cruise control's cancel button on the steering wheel for 5 seconds to end navigation. A short press only cancels cruise, as always. Holding it cancels cruise too. | On | No | `WhiskersCancelButtonRoute` |
| Prefer Roads You Really Take | Uses your own recorded way to a place you often drive to, instead of the router's. The routes stay on your devices. | Off | No | `WhiskersUsualRoutes` |
| Learn the Roads You Drive | Remembers every road this car drives: where it stops, how it takes the curves, rough spots, and where WhiskersPilot was slow or cut a corner. It gets better with each drive and needs no destination. The stop warning then knows your usual stops too. It stays on this device, without names or times. | Off | No | `WhiskersRoadMemory` |
| Use Bypass Lanes at Intersections | Where a short road cuts the corner next to an intersection, the route takes it instead of going through the middle. Routers sometimes leave these out. It needs a map details file, and the router has to agree that the way is no longer. | On | No | `WhiskersBypassLanes` |
| Live Traffic | Asks Mapbox every few minutes how long the rest of the way takes in today's traffic, which sends it your position. Reroute also takes a way that saves at least 3 minutes and a tenth of the time, never close to a turn and never instead of a way you chose. It needs a Mapbox token. | On | No | `WhiskersLiveTraffic` |
| Mapbox's Map Where Yours Ends | Past the edge of the offline map, or without one, the map comes from Mapbox while there is a connection. It needs a Mapbox token, and Route Provider on Auto or Mapbox. It tells Mapbox which part of the map you see. | On | No | `WhiskersMapboxMap` |
| Search Without a Connection | Finds addresses in the map details file on this device when there is no connection or the online search finds nothing. It only knows the houses that OpenStreetMap has. Without such a file it does nothing. | On | No | `WhiskersOfflineSearch` |
| Faster GPS Start | While parked on Wi-Fi, downloads the orbit data of the GPS satellites from Qualcomm, whose chip is in the 3X, so that the first position comes sooner. Qualcomm sees your internet address, and nothing else is sent. The first time it needs a restart of the device. | Off | No | `WhiskersFastGps` |
| Voice Commands | Listens for "Whiskers" and a few commands, such as "take me home", once the recognizer below is downloaded. Everything is understood on this device, and listening keeps and sends nothing. | Off | No | `WhiskersVoiceCommands` |

## Drives

| Feature | What it does | Default | Tried in the car | Param |
|---|---|---|---|---|
| Your Own Cloud | Copies your drives to your own WhiskersCloud server while the car is parked. Nothing goes to comma. It needs an address and a token, see docs/whiskerspilot/CLOUD.md. | On | Doesn't matter | `WhiskersCloud` |
| What the Cloud Gets | Auto: full on unmetered Wi-Fi, such as at home, and small on cellular, metered Wi-Fi or a phone's hotspot. Small is the short log and the small road video, about 150 MB an hour. Full adds the full logs and videos, over 10 GB an hour; the server only has room for the newest hour or two. | Auto | Doesn't matter | `WhiskersCloudVideo` |
| Cloud over Cellular | Also copies while the device has no Wi-Fi: about 150 MB for each hour of driving. If you choose Full above, it is more than 10 GB. | On | Doesn't matter | `WhiskersCloudCellular` |
| Spoken Notes | After you tap the flag, a tone sounds and the next 20 seconds of sound are kept with the drive as a note, also while microphone recording is off. Everybody in the car can be heard on it. | Off | No | `WhiskersBookmarkNotes` |
| Summary After Each Drive | Shows how the last drive went on the home screen: time, distance, how much of it WhiskersPilot drove, take-overs, hard braking and warnings. | On | No | `WhiskersDriveSummary` |
| Keep Hard Moments | Keeps the video around a hard jolt, very hard braking, a warning or a sudden take-over for longer when the storage is full: up to an hour of it. What you bookmarked or kept yourself always comes first. | On | No | `WhiskersAutoClip` |
| Bookmark with the Wheel | The lane-keeping button on the steering wheel marks the moment and keeps that part of the drive, like the flag on the screen. The car may also switch its own lane keeping with it. | On | No | `WhiskersWheelBookmark` |
| Blind Comparison | Picks one of two comfort settings for each drive without telling you, and asks for a thumb up or down afterwards. The result shows after every ten rated drives. Distance compares the Relaxed personality's two following distances and only counts drives made in Relaxed from start to end, Stops compares Smoother Stops off and on. Both need WhiskersPilot's gas and brake. | Off | No | `WhiskersBlindTest` |

## Setup

| Feature | What it does | Default | Tried in the car | Param |
|---|---|---|---|---|
| Back Up Settings | Includes your settings and calibration in the copies on your computer and in your own cloud. Favorites and places only go to your computer. Keys and tokens are left out. | On | Doesn't matter | `WhiskersSettingsBackup` |
| Standard Settings After Failed Starts | If WhiskersPilot fails to start three times in a row, it starts with the standard settings, keeps yours aside and tells you. | On | No | `WhiskersSafeStart` |
| Settings on the Phone Page | Lets a paired phone change the switches in these tabs, those under Driving only while the car is off. Tokens, the microphone, access from other networks, lane changes, driver monitoring, Stronger Emergency Braking and comma's servers stay here. | On | Doesn't matter | `WhiskersPhoneSettings` |
| Shut Down When Parked | How long the 3X stays on after you park. It always shuts down before the car's battery gets low. A copy of your drives that is running keeps it on, but a short time leaves less room to start one. | 30 h | Doesn't matter | `WhiskersShutdownHours` |
| Health Page | One page on your phone that says whether all is well: storage, temperature, version, errors, GPS and the last copy. | On | No | `WhiskersHealthPage` |
