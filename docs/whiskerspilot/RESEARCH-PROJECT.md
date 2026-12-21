# openpilot project terrain beyond DM — research notes

Date: 2026-12-21. Scope: everything from the operator's handoff that is not the DM disable.
This is research, not a plan. Repos are under `research/openpilot-dm/repos/`; DM findings are in
`FINDINGS.md`.

## The five things that matter most

1. **The Sonata and longitudinal control are confirmed.** `HYUNDAI_SONATA` is "Hyundai Sonata
   2020-23", harness **Hyundai A**, flags `MANDO_RADAR | CHECKSUM_CRC8` (not
   `UNSUPPORTED_LONGITUDINAL`), so `alphaLongitudinalAvailable` is true
   (`opendbc_repo/opendbc/car/hyundai/values.py:338-343`,
   `opendbc_repo/opendbc/car/hyundai/interface.py:92,136`). The toggle is
   `AlphaLongitudinalEnabled`, labelled "openpilot Longitudinal Control (Alpha)" with the
   warning that it may disable AEB (`openpilot/selfdrive/ui/layouts/settings/developer.py:22-27,
   77-83`). `openpilotLongitudinalControl = alpha_long and alphaLongitudinalAvailable`.
   **Nightly correction:** current `RELEASE_BRANCHES` includes `nightly` (and
   `nightly-chestnut`), so `IsReleaseBranch` is true there and the developer toggles are hidden
   (`openpilot/common/version.py:13-14`, `openpilot/system/manager/manager.py:65`,
   `ui/layouts/settings/developer.py:118-130`, `ui/mici/layouts/settings/developer.py:116-121`).
   `master` and `nightly-dev` (also `devel-staging`) are not release channels and show the
   toggles. The handoff's "master/nightly" should be "master/nightly-dev". A release-branch
   fork can change the gate, or the param can be set directly while avoiding the developer
   page (that page removes it on release).
2. **Navigation is already being rebuilt upstream, in two layers.** Official 1.0 has a hidden
   "navigation (alpha)" (commit `4c362ca3`, "nav alpha", 2026-10-11): route engine + map
   rendering + turn-by-turn UI, destination set via comma connect (`NavDestination`). It is
   **comma-four UI only** and **does not feed the driving model or steering** on `master`.
   Separately, public comma branches `nav-model-integration` (Oct 14) and `k-model` (Dec 19)
   add `nav_map` + a 47-value Odin/Maneuver instruction vector to `modeld`; the k-model commits
   are labelled "experiment (DO NOT TRY)". This is the modern successor to the old
   "Navigate on openpilot" idea (0.9.4–0.9.7, gone by 0.9.8).
3. **CarrotPilot is the fork that has actually wired route-conditioned driving to a 3X-class
   device.** It lists comma three, 3X and four as supported, is Hyundai/Kia/Genesis-focused,
   and exposes **K-model Nav** as an internal model option ("supports NOO without external
   hardware"), plus external **N16 Nav** / **Springbock NOO v8** on eGPU/Jetson, Mapbox /
   Carrot Navigator / stock navigation sources, and ATC (navigation-driven automatic lane
   changes/indicators). Its docs flag the navigation-conditioned Springbock NOO v8 as
   experimental and "road performance unverified"; K-model Nav is labelled NOO-supported.
   `openpilot.distill` / the k-model work are the official upstream sources it ports from.
4. **Training is feasible at fine-tune scale; comma's 1.0 training stack itself is described
   but not in the openpilot repo.** The 1.0 blog/model card give exact architecture and
   numbers: Scarab 27.9M (FastViT-T12 encoder 7.1M), Springbok 375M (ConvNeXt-XL encoder
   349M), pretraining on ~2M one-minute segments, RL in a shared 3.91B world model trained on
   10M segments; Scarab is distilled from Springbok. Weights/graphs are public (openpilot LFS,
   `commaai/openpilot-lfs`, `commaai/openpilot_driving_models`, `commaai/worldmodel-4B`,
   `commaai/vit-ae-2x-f8c32`). The closest public *training* code is the MIT
   `YassineYousfi/openpilot.distill` repo (linked from the official world-model card):
   localizer -> supervised distillation from a big ONNX teacher -> DAgger-style RL in
   `worldmodel-4B`, using `comma5k` or your own segments. Its target model is not the exact
   1.0 Scarab architecture, so expect adaptation, not a drop-in 1.0 trainer.
5. **Testing is real but bounded.** Off-car: process replay regression suites, route replay,
   a MetaDrive bridge simulator, `openpilot.distill`'s world-model RL environment, and
   NVIDIA AlpaSim (Apache-2.0) for closed-loop evaluation. On-car integration tests exist.
   None replace the operator's road supervision. Sensors beyond the 3X's three cameras and
   LiDAR are greenfield: the 1.0 policy consumes two road views only; openpilot has no
   surround-camera or LiDAR pipeline.

## Navigation — the long version

### The old "Navigate on openpilot" (0.9.x)

At `v0.9.5`, `selfdrive/navd/README.md` describes `navd` (takes `NavDestination`, emits
`navRoute` + `navInstruction`, routes via Mapbox), a `mapsd` map renderer publishing a
rendered map on VisionIPC, and `selfdrive/modeld/navmodeld.py` (a separate nav model taking
the 256x256 map image; outputs plan/desire/features consumed by the driving model).
Release notes:

- 0.9.0 (2022-11-21): experimental mode was trained in a "new reprojective simulator" and
  ends up slowing for turns / stopping at lights.
- 0.9.4 (2023-07-27): "Navigate on openpilot in Experimental mode" — map input into the model;
  "keep left or right appropriately at forks and exits"; "lane change behavior is unchanged
  and still activated by the driver"; route on map is green. **This is the model-conditioned
  route-following behavior the operator remembers.**
- 0.9.5 (2023-11-17): "Improved navigate on openpilot performance using navigation
  instructions as an additional model input."
- `navd` is present at `v0.9.7`; absent at `v0.9.8` (2025-02-28); `navmodeld` is already gone
  at 0.9.7. I found no note in 0.9.8/0.9.9 release notes announcing the removal.
- v0.9.9 (2025-05-23) notes "New training architecture using parts from MLSIM".

### Official 1.0 / master now

- `NavigationEnabled` param (default 0) gates `navd` and `mapsd`
  (`openpilot/system/manager/process_config.py:58-59,89-90`). `NavDestination` is a JSON
  lat/lon param set through comma connect's `setNavDestination` RPC
  (`openpilot/system/athena/athenad.py:751-758`); there is no on-device destination entry UI
  in the alpha.
- Routing uses Mapbox Directions v5 either with `$MAPBOX_TOKEN` or comma's API
  (`API_HOST/v1/nav`); map tiles are a hosted PMTiles basemap fetched by byte ranges from
  comma's API (`navigation/navd.py:53-55,104-121`, `navigation/tiles.py`).
- The UI panel is `openpilot/selfdrive/ui/mici/onroad/navigation.py` (comma-four/mici UI only;
  it reads the mapsd VisionIPC stream). The "navigation (alpha)" toggle is in the mici
  developer page and is release-blocked (`ui/mici/layouts/settings/developer.py:86-87,116-121`).
- **No driving integration in master:** aside from the UI, nothing reads `navInstruction` or
  `VISION_STREAM_MAP`; `modeld` has no nav inputs. The big-UI (comma 3/3X) developer page has
  no navigation toggle and the 3X on-road UI has no navigation panel. On a 3X, setting
  `NavigationEnabled` alone would run navd/mapsd but nothing would display or steer.
- `README.md` maps comma 3X to `release-tizi` and comma four to `release-mici`; raw
  `release-tizi` RELEASES.md starts at Version 1.0 (2026-12-15) and contains the same nav
  files. `release-tici` (comma three) tops out at 0.10.0 (2025-08-05). `master` and `nightly`
  are currently 1.0.1-dev ("New Impala driving model"; big `big_driving_tinygrad.pkl` updated
  in `7b463c9b`; `64dce15d` renamed the small model Scarab).

### Unmerged official navigation-model branches

- `origin/nav-model-integration` (tip `afbf2e54`, 2026-10-14): "modeld wired" (`8b8ce13b`) and
  big-model commits `a52113ee`, `a03bb1d4` ("rl nav driving model (80eedcdd/12864)"),
  "n16 nav-wm model" (`afbf2e54`). It wires a 256x256 `nav_map` and `navigation` vector into
  the big driving model (championed as an eGPU/chestnut model). `mapsd`/`navd` get position
  and route changes.
- `origin/k-model` (tip commit `5ee4d510`, 2026-12-19): "modeld: wire nav_map, odin navigation,
  and mapsd heading window"; six commits from Dec 15-19 labelled "experiment: k-model ..." and
  "experiment (DO NOT TRY): k-model intact_10c_s4f_diff_boost". It adds
  `openpilot/selfdrive/navigation/odin.py` (Mapbox maneuver strings -> Valhalla Odin command
  IDs, 46 one-hot + scaled distance = 47 values), reads the `mapsd` map stream into `nav_map`
  (float32), zeroes navigation inputs when stale/invalid, and suppresses desire entries
  [1,2,5,6] when a map is present. This is an on-device small-model k-model (CarrotPilot ships
  the same k-model as its internal model).
- Neither branch is merged on master as of 2026-12-20. Both are public.

### Fork status (navigation-relevant)

| Fork (snapshot) | Base / device | Navigation state |
|---|---|---|
| official master (9633d1b) | 1.0.1-dev; release-tizi for 3X | Hidden alpha nav UI+route (mici only); no model input; unmerged nav-model/k-model branches |
| sunnypilot (fa0c401, 2026.003) | 1.0-line; 3X | Inherits alpha nav stack and mici UI; `sunnypilot/layouts/settings/navigation.py` exists but has no items yet; Sunnylink settings UI contains `NavigationEnabled`; `mapd`/OSM data for speed limits and maps; no NOO/driving nav-model integration found |
| StarPilot (fe2b7d2) | 1.0-line; 3/3X/4 | Inherits alpha nav stack. Has its own navigation runtime (`openpilot/starpilot/navigation/*`: Google/Mapbox routes, tiles, offline roads, phone GPS) publishing `starpilotNavigation` for companion apps / StarPort Android Auto; no nav inputs in `modeld` found. Chestnut advertised on 3, 3X, 4; README also says Model Laboratory paired driving inference is pending integration/Chestnut validation |
| BluePilot (74e1c50, BP 8.0) | 1.0-line; Ford | Inherits alpha nav; `bp` mici UI has a navigation panel; no 3X-specific nav UI found |
| FrogPilot (2f6c13c) | 0.9.7 codebase (RELEASES header), Oct 2026 | Still carries old NoO: `navd`, native `mapsd`, Python `navmodeld` and a native `mapd` (`system/manager/process_config.py:102-103,118,144`); README says it hands over for turns on route while "Navigate on openpilot" guides; classic modeld feeds nav features/instructions into the model only in experimental mode (`frogpilot/selfdrive/modeld/classic/classic_modeld.py:262-277`). Also OSM/Mapbox speed limits. No 1.0 Autospeed/Impala |
| dragonpilot (94ad85c) | 1.0-style DM, pre-build | No navigation processes |
| IQ.Pilot (e105d77) | prebuilt; event-DM base | mici nav UI file present; no navd found in checked tree; `/tmp/lite_hw` DM-lite mode |
| CarrotPilot (67da04a, carrot-wip) | claims comma three, 3X, four; HKG focus | **Most developed nav:** `openpilot/selfdrive/navd/navd.py`, `navigation/{mapsd,map_client,mapbox_tiles,pmtiles,renderer,odin,preview,vehicle_navi_route,...}.py`; Mapbox search/directions/tiles or comma PMTiles; CarrotNavigator/phone route and stock TBT/ADASIS sources; ATC (automatic lane/turn indication) using nav instructions; model inputs via K-model Nav internal, N16 Nav / Springbock NOO v8 external; docs warn experimental/limited validation |
| Mr One 3xl (35a3f0c) | sunnypilot 1.0 + C3XL | sunnypilot mapd; phone_navi was added then removed in 1.0; DM disabled (previous report) |

CarrotPilot specifics (from its docs and code):

- Model choices: internal `CD210` (default), `Scarab`, **`K-model Nav`**; external/shared
  `N16 Nav` (default), Flip Flop, Light speed, Light speed 2, Springbock, **Springbock NOO v8**
  (Jetson-only; eGPU runs standard Springbock). `INTERNAL = {'cd210':'CD210','scarab':'Scarab',
  'k-model':'K-model Nav'}` (`openpilot/common/big_model_catalog.py:17`); model library reports
  `internal_noo: ['k-model']` (`openpilot/selfdrive/modeld/model_library.py:128`).
  `k-model.onnx` is in the repo (70,979,346 bytes); `cheddar_runtime.py` pins
  `K_SHA256`/checkpoint `intact_10c_s4f_diff_boost` and cites comma k-model commit
  `5ee4d510...`.
- Docs (`docs/user/en/settings.md:555`): map generated onroad when position+guidance valid;
  "K-model Nav supports NOO without external hardware"; Mapbox search/directions/tiles need
  network and account/key; `Receiver`/USB screen mode 7 shows the map.
- Navigation sources/priority: connected Carrot navigator takes priority; Mapbox directions/
  instructions; stock nav TBT and ADASIS fallback; vehicle `VehicleNaviRouteDrive`;
  Mapbox Terrain/Streets tiles or comma PMTiles; internal map rendering is CPU grayscale
  (comma 1 m/pixel style) and feeds the model as `nav_map` plus 47-value navigation vector.
- Caveats: docs call Springbock NOO v8 experimental and "road performance unverified";
  navigation inputs may change steering; k-model is internal but needs compile-on-first-use;
  CarrotPilot itself says it is not comma-supported and has different DM/safety policies.
  The device's 3X support is in the README; I did not find a separate exclusion for K-model
  on 3X, and its storage path checks `/TICI`, the same hardware family.

### What "reviving navigation" actually involves (observations, not a plan)

- The old separate `navmodeld` is superseded by feeding map+instruction inputs directly into
  the 1.0 policy (nav-model-integration/k-model). The old NoO's behavior (stay left/right at
  forks/exits; lane changes still driver-initiated) is the baseline; CarrotPilot adds ATC and
  navigation-conditioned Springbock/k-model.
- Dependencies to be aware of: routing/tiles are online services (Mapbox key or comma API with
  dongle key pair); destination is a param; the alpha UI is mici-only; 3X UI needs a nav
  panel; the mapping/rasterizer has measurable CPU cost (Carrot docs report a parked native
  benchmark ~34 ms CPU/wall ~47 ms per render; mapsd ~5% of one core when active, with core 2
  headroom limited on their device).
- Training nav-conditioned models requires route/map labels; public datasets do not carry
  route instructions; CarrotPilot's K-model came from comma's experimental branch, not from a
  public training recipe. Your own drives with chosen routes can supply implicit route labels.

## Models, training, compute, data

From the official 1.0 release post and model card (2026-12-15):

- Springbok: 375M trainable params, ConvNeXt-XL encoder 349M, 32 tokens/frame;
  Scarab: 27.9M, FastViT-T12 encoder 7.1M, 1 token/frame; Scarab also distilled from Springbok;
  policy transformer 4 layers, 8 heads; inputs two 512x256 YUV frames per road view (narrow+wide),
  past 2 s of tokens, traffic side, desire, steering/acceleration lookahead; outputs a 10 s
  3D plan, lane lines/road edges, lead forecasts, raw lateral/longitudinal acceleration,
  unvision reconstruction (training only), etc.
- Training: pretraining on ~2M 1-minute segments (about 33k hours) with automated labels
  (localization, lane/road-edge segnet, lead fusion); world model is 3.91B DiT trained on
  10M segments, predicts future narrow+wide frames and reference plan; RL post-training uses
  100k segments (Springbok 12.5M trainable, Scarab 6.4M); Scarab final KD on 16k cached
  simulation windows. The published model card has full details and links to model reports.
- 1.0.1-dev "Impala": `7b463c9b` updates the big model pkl; the 1.0 small model was renamed
  Scarab (`64dce15d`). Springbok/Impala are big-model/chestnut names.
- Weights:
  - `openpilot/selfdrive/modeld/models/driving_supercombo.onnx` (small/Scarab) and
    `big_driving_tinygrad.pkl` + big warp pkls are git-LFS in openpilot; `commaai/openpilot-lfs`
    (121.35 GiB) mirrors the LFS blobs.
  - `commaai/openpilot_driving_models` (HF, 14.48 GB): 21 big ONNX files. Checkpoint IDs match
    the model-card report UUIDs (e.g. 96459b27... is Springbok post-training). No small ONNX
    or pkl is in that repo.
  - `commaai/worldmodel-4B` (HF, 3 GB): `model.fp8_nvfp4.torchpackage`, includes DiT
    architecture/inference modules; README links RL/inference examples to
    `YassineYousfi/openpilot.distill`.
  - `commaai/vit-ae-2x-f8c32` (HF, 0.48 GB): joint two-view VAE encoder/decoder.
  - `commaai/comma10k-segnet` (HF, 0.04 GB).
- Chestnut: official shop says "Pair chestnut with comma four"; README offers
  `nightly-chestnut` and `nightly-chestnut-dev`; code detects chestnut by USB ID and uses
  `big_*` model files, with no device-type gate in `modeld` I saw. StarPilot README claims
  "Chestnut eGPU is supported on comma 3, 3X, and 4. The 3 and 3X may need additional GPS
  setup"; it also notes Model Laboratory paired driving inference pending integration/Chestnut
  validation. CarrotPilot supports eGPU (its "eGPU" line of models) and a Jetson option with
  firmware/boot updates; its internal K-model Nav needs neither.
- Public training pipeline: `YassineYousfi/openpilot.distill` (MIT, pushed 2026-11-10, 50
  stars; linked by the official world-model README):
  - `localizer/` minimal GNSS+IMU+wheel KF/RTS localizer (uses `commaai/laika`), benchmarked
    against comma5k localizer (median 3D position 0.449 m).
  - `supervised/train.py`: distills a teacher `big_driving_supercombo.onnx` into a smaller
    ConvNeXt-pico Supercombo; losses combine GT images/plan/action and teacher hidden-state
    distillation; example command `torchrun ... supervised.train --steps 5000 --batch-size 8`
    (PyTorch 2.13, timm, onnxruntime-gpu, wandb).
  - `rl/`: FastAPI world-model server (`rl.server`), env actor supercombo/wasd, `rl.train.py`
    DAgger-style RL in the learned world model; needs `commaai/worldmodel-4B` package.
  - Uses comma5k (or your own drive segments dropped into data/) for supervised; a single
    comma5k segment is used in the RL example.
  - Its model is *not* the exact 1.0 Scarab (FastViT-T12/ConvNeXt-XL temporal transformer)
    architecture; treat as a working public template.
- Datasets (HF/HF metadata, verified sizes):
  - `commaai/comma5k` — 5,000 one-minute fleet segments with narrow+wide road HEVC,
    thumbnail, rlog.zst, frame_info.safetensors, localizer.safetensors; 683.25 GiB; license
    "comma-av-dataset"; explicitly a preview of comma's larger dataset. It is the dataset the
    worldmodel-4B card references.
  - `commaai/commaCarSegments` — 100,000 files, 564 GiB, raw CAN rlogs only (`rlog.zst`),
    read with openpilot LogReader.
  - `commaai/commaSteeringControl` — 42.37 GiB; steering-torque/lateral-dynamics data from
    ~12,500 h of openpilot-engaged driving across hundreds of cars; 122 files.
  - `commaai/commavq` — 55.31 GiB; 100,000 one-minute HEVC/VQ-token segments (128 tokens ×
    10 bits per frame at 20 fps), 43 files; encoder/decoder + world-model example in
    github.com/commaai/commavq; 2023-era world model, not the 4B DiT. HF card notes it is a
    preview-style dataset of 100k minutes.
  - `commaai/comma2k19` — 208.62 GiB; 33 h of 2018 highway driving with CAN/IMU/GPS/camera.
  - `commaai/comma10k` — 10k images for segnet training (GitHub MIT, 700 stars); HF has the
    segnet weights.
  - Non-comma sensor-rich sets (not inspected): Waymo Open (5 cams + LiDAR), nuScenes (6 cams
    + LiDAR + radar), Argoverse, CARLA. Useful for surround/LiDAR architecture experiments,
    not a drop-in for openpilot's camera geometry/log format.
- Compute assessment for the operator's hardware:
  - Scarab (27.9M) full fine-tune is comfortably within 16 GB; Springbok (375M) full fine-tune
    is plausible with mixed precision/gradient checkpointing; both are far smaller than the
    3.91B world model. Inference of a 375M policy is easy; training unaugmented from scratch at
    comma scale is not feasible on one GPU (2M segments + 10M-segment world model + RL rollouts),
    so distillation/fine-tuning from public weights is the realistic path.
  - RL against `worldmodel-4B`: weights are 3 GB in fp8/nvfp4 (3.22 GB decimal per HF);
    a 5070 Ti (Blackwell, 16 GB) should hold the weights, but autoregressive 30-step
    denoising/frame and policy rollouts are the likely throttle; I found no stated GPU/VRAM
    requirement or 50xx validation. `openpilot.distill` requires torch 2.13/onnxruntime-gpu.
  - Storage: comma5k 683 GiB and comma2k19 209 GiB are the big ones; 55 GiB commaVQ, 42 GiB
    commaSteeringControl, 564 GiB commaCarSegments; 2 TB spare external capacity covers a
    selection, but the operator's plan (active data on internal SSD) matters. 1.0 pretraining
    pool is 2M segments vs comma5k's 5k, so public pretraining data is a small preview, not
    comma-scale.
- World-model simulator facts: the 1.0 model card says the world model learns to predict future
  camera frames and a reference plan; it uses recent frames, future anchors and ego motion, no
  map. The reward uses the discrepancy between the policy's commanded accelerations and the
  world model's forecast from 0.6 s earlier. It does not create new roads (world model is
  trained on real 10M segments). The public HF package gives inference modules; RL examples
  exist via openpilot.distill; the internal trainer for the 10M-segment world model is not
  in the openpilot repo.
- Public evaluation references: the model card used `tinysim` (depth reprojection),
  NuRec (Gaussian splatting), and AlpaSim public 26.01. I found the AlpaSim repo
  (`NVlabs/alpasim`, Apache-2.0, ~1.35k stars, pushed 2026-12-15) but not public repos for
  `tinysim`/NuRec in this pass.

## Automated testing / replay / simulation

- `openpilot/selfdrive/test/process_replay/README.md`: deterministic process replay regression
  tests; runs processes on test segments and compares known-good output; listed processes
  controlsd, radard, plannerd, calibrationd, dmonitoringd, locationd, paramsd, ubloxd,
  torqued; supports `--whitelist-procs`, `--whitelist-cars`, `--ignore-fields`, `--ignore-msgs`,
  `--update-refs`; forks can maintain their own reference logs. This is the most useful
  PC-side check for code changes, but it is not closed-loop.
- `openpilot/tools/replay/README.md`: replays a route from comma connect or a local `--data_dir`
  through the UI/services; `--allow` whitelist; debug/visualization; route data comes from
  qlog/rlog segments.
- `openpilot/tools/sim/README.md`: openpilot runs in MetaDrive via `run_bridge.py`; launch
  script sets `SIMULATION=1`, `SKIP_FW_QUERY=1`, `FINGERPRINT=HONDA_CIVIC_2022`, blocks
  camerad/loggerd/encoderd/micd/logmessaged/manage_athenad (`openpilot/tools/sim/launch_openpilot.sh`);
  keyboard controls, interactive; synthetic world, not Hyundai, not the world-model sim.
  `openpilot/tools/sim/bridge/metadrive/` requires MetaDrive installed.
- `openpilot.distill/rl`: world-model closed-loop environment (policy acts, world model
  generates future frames + plan); `rl/train.py`; requires `commaai/worldmodel-4B` server.
  It's the most relevant public "training-time simulation" tool; frame rate in the example is
  5 fps, 50 rollout frames; viewer available.
- AlpaSim (NVIDIA): Apache-2.0 open AV simulation platform for end-to-end policy testing,
  used by comma for 1.0's public closed-loop benchmark; external dependency.
- On-device: `openpilot/selfdrive/test/test_onroad.py` (unit/integration with mocked messages
  and processes), CI workflows; ADB/SSH settings exist for remote device work. None of this
  validates real-road behavior; the operator's supervision remains the last gate.
- There is no public, turnkey, comma-1.0-identical closed-loop test harness inside openpilot.
  The pieces are: process replay (deterministic, narrow), MetaDrive (synthetic, broad),
  openpilot.distill RL / worldmodel (learned, slow, experimental), AlpaSim (third-party
  closed-loop), and device logs.

## Sensors: surround cameras and LiDAR

- Current 3X camera set: narrow road, wide road, cabin/driver (camerad configs; the 1.0 model
  uses narrow+wide frames as two 512x256 YUV views per frame, past 2 s; driver camera is for
  DM only). `openpilot/common/transformations/camera.py` `DeviceCameraConfig` has exactly
  narrow_road/cabin/wide_road.
- No first-class LiDAR or surround-camera support in the inspected repos (grep for lidar/
  surround shows only replay UI lint names and unrelated text). Adding them would touch:
  sensor drivers/camerad/VisionIPC (or a new daemon/service), log schema/services, data
  collection & labeling, model input path/warp transforms, and training. Public LiDAR/
  surround datasets help research but not direct openpilot integration.
- Third-party/portal services: Waymo Open, nuScenes, Argoverse for multi-camera+LiDAR model
  work; CARLA for synthetic sensor data. The 3X's compute and USB/power limits and the lack
  of any openpilot sensor-abstraction layer for LiDAR are the main hardware/software unknowns.
- Comma's existing model is map-free and camera-only; adding route/map inputs is a smaller,
  already-prototyped step (k-model) than adding LiDAR/surround cameras.

## Hardware, forks, timeline, immediate items

- Comma harness page: "Hyundai Sonata 2020-23 — Harness: Hyundai A"; harness kit includes
  comma power, harness connector, harness box; **does not include the OBD-C cable, sold
  separately** (exceptions: OBD-II/long cable kits). OBD-C shop: $20, variants "comma four
  OBD-C", "comma 3/3X OBD-C standard right-angle", "comma OBD-C long". The operator needs the
  3/3X right-angle (or the 9.5 ft long if the harness kit calls for it); the comma-four OBD-C
  is a different part; a regular USB-C is not a substitute. Seller's included cable should
  be checked against that. The 2020-23 Sonata harness is correct.
- 3X remains officially supported: official README maps comma 3X to `release-tizi`
  (1.0 on 2026-12-15) and `nightly`; comma three's `release-tici` is 0.10.0 (2025-08-05).
  AGNOS 20 (1.0) covers comma four and comma 3X. No explicit 3X end-of-support date found in
  the repo/README; the operator's "possibly around 2027" is inference, not an announced date.
- 3X vs comma four: comma four gets the new mici UI (including the alpha nav panel), new
  night mode, driver-camera preview and other 1.0 UI items; 3X keeps the big UI and on-device
  Scarab. Chestnut official pairing is comma four; StarPilot advertises chestnut on 3, 3X, 4
  with validation caveats; CarrotPilot has eGPU/Jetson options and internal K-model Nav.
- Other forks: sunnypilot is the broadest general fork (staging 2026.003, 3X, NNLC/MADS/
  model selector, mapd OSM, inherited alpha nav); StarPilot adds chestnut (3/3X/4), JetLink
  external compute, StarPort/companion navigation, AOL runtime; FrogPilot remains on the
  0.9.7 codebase with old NoO and lots of customization; BluePilot is Ford-focused 1.0-line;
  dragonpilot lags the 1.0 nav/model features; IQ.Pilot is a prebuilt event-DM/IQ-lite fork;
  Mr One is a vendor build of sunnypilot with DM removed.
- NHTSA PE26007 is context from the handoff (early-stage probe into crashes into stopped/slow
  vehicles). The 1.0 model card's open-loop pretraining table lists a "stopped-lead pass
  rate" of 29.6% for Scarab and 42.5% for Springbok — an internal metric, not a real-world
  crash rate, but it shows stopped-lead scenarios are still a weak spot worth targeting in any
  test regime. With openpilot longitudinal the car's factory AEB may be disabled (per the
  toggle warning), so this matters.
- Comma server policy: forks that nerf DM/actuation may be banned from comma's servers; the
  car runs locally without them. The car's code, not panda safety limits, is what gets
  changed; panda safety limits remain in place.

## Corrections / clarifications to the earlier handoff

1. `nightly` is in `RELEASE_BRANCHES` in current code (with `nightly-chestnut`), so the alpha
   longitudinal/nav toggles are hidden there. `master`, `nightly-dev`, `devel-staging` are not
   release channels and show them. `release-tizi` (3X 1.0) hides them.
2. Official 1.0 is not navigation-free: the hidden nav alpha (route + map + turn instructions,
   comma-connect destinations) has been in the code since 2026-10-11, but on comma-four UI
   only and not wired into the driving model. "Doesn't make turns" is true of master; the
   k-model/nav-model branches are trying to change that.
3. Official chestnut is comma-four only per the shop; StarPilot claims 3/3X/4 with caveats;
   CarrotPilot's K-model Nav is the no-extra-hardware nav route for a 3X in a fork.
4. Car model naming: Scarab (27.9M) = small on-device, Springbok (375M) = big/chestnut for
   1.0; 1.0.1-dev "Impala" updates the big model (not a third size tier).
5. Harness does not include the OBD-C cable; it is a separate $20 part; the 3X variant is
   "comma 3/3X OBD-C standard right-angle" (long 9.5 ft for kits that call for it).

## Key open questions this leaves

- Fork base: CarrotPilot (navigation + K-model Nav + DM switch, HKG-focused, fast-moving,
  not comma-supported) vs official 1.0/master + cherry-picking k-model/nav work vs StarPilot
  if a chestnut/big model on 3X is wanted vs sunnypilot for a feature-rich conventional fork.
- Navigation product: route-conditioned policy (k-model/Springbock NOO) vs deterministic ATC
  turn/lane-change automation vs map/display only; online Mapbox/comma API dependency vs
  self-hosted tiles; destination entry via comma connect vs phone/Carrot Navigator.
- Training: use `openpilot.distill` + worldmodel-4B + comma5k as the starting lab, or work
  from the 1.0 weights/graphs and reconstruct the 1.0 training stack; data budget (the 3X's
  own logs vs public 683 GiB comma5k preview vs 2M-segment comma scale).
- Testing ambition: how much to invest in closed-loop evaluation (openpilot.distill RL /
  AlpaSim) before relying on road tests, and what stopped-lead/slow-lead scenarios to make
  first-class.
- Sensors: surround/LiDAR is a new project (drivers, logging, model, data); 3X compute and
  power are unknowns.

## Evidence index

Repos (all cloned under `research/openpilot-dm/repos/`): openpilot-official `9633d1b` (with
`v0.9.0/5/7/8/9` tags fetched, `origin/nav-model-integration`, `origin/k-model` commits),
sunnypilot `fa0c401`, starpilot `fe2b7d2`, bluepilot `74e1c50`, frogpilot `2f6c13c`,
dragonpilot `94ad85c`, iqpilot `e105d77`, carrotpilot `67da04a`, openpilot.distill `HEAD`,
mrone-3xl `35a3f0c`.

Web: comma.ai blog "openpilot 1.0: Release Notes" (https://blog.comma.ai/1.0release/);
"openpilot 1.0: Model Card" (https://blog.comma.ai/1.0release-model-card/);
https://comma.ai/shop/chestnut; https://comma.ai/shop/obd-c-cable;
https://comma.ai/shop/car-harness; HF model/dataset API and READMEs:
commaai/openpilot-lfs, commaai/openpilot_driving_models, commaai/worldmodel-4B,
commaai/vit-ae-2x-f8c32, commaai/comma5k, commaai/comma2k19, commaai/commavq,
commaai/commaSteeringControl, commaai/commaCarSegments; GitHub:
github.com/YassineYousfi/openpilot.distill, github.com/NVlabs/alpasim,
github.com/commaai/commavq, github.com/commaai/comma2k19, github.com/commaai/comma10k.

Not verified here: no device tests, no training runs, no simulated rollouts. CarrotPilot's
3X K-model Nav and StarPilot chestnut-on-3X are documented claims; the official k-model/nav
model branches are unmerged experiments. Sizes from Hugging Face metadata are current as of
the query date.
