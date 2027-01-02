#pragma once

#include <string>
#include <unordered_map>

#include "openpilot/cereal/gen/cpp/log.capnp.h"

inline static std::unordered_map<std::string, ParamKeyAttributes> keys = {
    {"AccessToken", {CLEAR_ON_MANAGER_START | DONT_LOG, STRING}},
    {"AdbEnabled", {PERSISTENT, BOOL}},
    {"AlwaysOnDM", {PERSISTENT, BOOL}},
    {"AlwaysOnDMLock", {PERSISTENT, BOOL}},
    {"ApiCache_FirehoseStats", {PERSISTENT, JSON}},
    {"AssistNowToken", {PERSISTENT | DONT_LOG, STRING}},
    {"AthenadPid", {PERSISTENT, INT}},
    {"AthenadUploadQueue", {PERSISTENT, JSON}},
    {"AthenadRecentlyViewedRoutes", {PERSISTENT, STRING}},
    {"BootCount", {PERSISTENT, INT}},
    {"CalibrationParams", {PERSISTENT, BYTES}},
    {"CameraDebugExpGain", {CLEAR_ON_MANAGER_START, STRING}},
    {"CameraDebugExpTime", {CLEAR_ON_MANAGER_START, STRING}},
    {"CarBatteryCapacity", {PERSISTENT, INT}},
    {"CarParams", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BYTES}},
    {"CarParamsCache", {CLEAR_ON_MANAGER_START, BYTES}},
    {"CarParamsPersistent", {PERSISTENT, BYTES}},
    {"CarParamsPrevRoute", {PERSISTENT, BYTES}},
    {"CompletedTrainingVersion", {PERSISTENT, STRING, "0"}},
    {"ControlsReady", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"CurrentBootlog", {PERSISTENT, STRING}},
    {"CurrentRoute", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, STRING}},
    {"DisableDriverCameraIR", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BOOL}},
    {"DisableLogging", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BOOL}},
    {"DisablePowerDown", {PERSISTENT, BOOL}},
    {"DisableUpdates", {PERSISTENT, BOOL}},
    {"DisengageOnAccelerator", {PERSISTENT, BOOL, "0"}},
    {"DongleId", {PERSISTENT, STRING}},
    {"DoReboot", {CLEAR_ON_MANAGER_START, BOOL}},
    {"DoShutdown", {CLEAR_ON_MANAGER_START, BOOL}},
    {"DoUninstall", {CLEAR_ON_MANAGER_START, BOOL}},
    {"DriverTooDistracted", {CLEAR_ON_MANAGER_START | CLEAR_ON_IGNITION_ON, BOOL}},
    {"DriverLockoutCount", {CLEAR_ON_MANAGER_START | CLEAR_ON_IGNITION_ON, INT, "0"}},
    {"AlphaLongitudinalEnabled", {PERSISTENT | DEVELOPMENT_ONLY, BOOL, "1"}},  // WhiskersPilot: on by default
    {"FirmwareQueryDone", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"ForcePowerDown", {PERSISTENT, BOOL}},
    {"GitBranch", {PERSISTENT, STRING}},
    {"GitCommit", {PERSISTENT, STRING}},
    {"GitCommitDate", {PERSISTENT, STRING}},
    {"GitDiff", {PERSISTENT, STRING}},
    {"GithubSshKeys", {PERSISTENT, STRING}},
    {"GithubUsername", {PERSISTENT, STRING}},
    {"GitRemote", {PERSISTENT, STRING}},
    {"GsmApn", {PERSISTENT, STRING}},
    {"GsmMetered", {PERSISTENT, BOOL, "1"}},
    {"GsmRoaming", {PERSISTENT, BOOL}},
    {"HardwareSerial", {PERSISTENT, STRING}},
    {"HasAcceptedTerms", {PERSISTENT, STRING, "0"}},
    {"WhiskersSpasLightTouch", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpasOnlyTight", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpasTorqueBegins", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpasResult", {PERSISTENT, JSON}},
    {"WhiskersSpasReturns", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpasSpeedOne", {PERSISTENT, BOOL, "0"}},
    {"WhiskersSpasSpeedAsks", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION | CLEAR_ON_IGNITION_ON, BOOL}},  // the speed test has a trial to do
    {"WhiskersSpasSpeedToday", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION | CLEAR_ON_IGNITION_ON, BOOL}},  // the driver has said yes to it
    {"WhiskersSoftStart", {PERSISTENT, BOOL, "1"}},
    {"WhiskersCloseFollow", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpasOnTime", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpasSteering", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpasHoldAtStop", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpasStraighten", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpasStraightenResult", {PERSISTENT, JSON}},
    {"WhiskersSpasParkedTest", {PERSISTENT, BOOL, "0"}},  // TEST VERSION ONLY, whiskers/spas_parked_test.py
    {"WhiskersSpasTestResult", {PERSISTENT, JSON}},
    {"WhiskersSpasParkedHold", {PERSISTENT, BOOL, "0"}},  // TEST VERSION ONLY: 10 degrees for 60 s in place of lock to lock
    {"WhiskersSpasSweepTest", {PERSISTENT, BOOL, "0"}},  // TEST VERSION ONLY, whiskers/spas_sweep_test.py
    {"WhiskersSpasSweepTestResult", {PERSISTENT, JSON}},
    {"InitialCruiseSpeedKph", {PERSISTENT, INT, "40"}},
    {"InstallDate", {PERSISTENT, TIME}},
    {"IsDriverViewEnabled", {CLEAR_ON_MANAGER_START, BOOL}},
    {"IsEngaged", {PERSISTENT, BOOL}},
    {"IsLdwEnabled", {PERSISTENT, BOOL}},
    {"IsLiveStreaming", {CLEAR_ON_MANAGER_START | CLEAR_ON_IGNITION_ON, BOOL}},
    {"IsMetric", {PERSISTENT, BOOL}},
    {"IsOffroad", {CLEAR_ON_MANAGER_START, BOOL}},
    {"IsRhdDetected", {PERSISTENT, BOOL}},
    {"IsReleaseBranch", {CLEAR_ON_MANAGER_START, BOOL}},
    {"IsTestedBranch", {CLEAR_ON_MANAGER_START, BOOL}},
    {"JoystickDebugMode", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"LanguageSetting", {PERSISTENT, STRING, "en"}},
    {"LastAthenaPingTime", {CLEAR_ON_MANAGER_START, INT}},
    {"LastGPSPosition", {PERSISTENT, BYTES}},
    {"LastManagerExitReason", {CLEAR_ON_MANAGER_START, STRING}},
    {"LastOffroadStatusPacket", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, JSON}},
    {"LastAgnosPowerMonitorShutdown", {CLEAR_ON_MANAGER_START, STRING}},
    {"LastPowerDropDetected", {CLEAR_ON_MANAGER_START, STRING}},
    {"LastUpdateException", {CLEAR_ON_MANAGER_START, STRING}},
    {"LastUpdateRouteCount", {PERSISTENT, INT, "0"}},
    {"LastUpdateTime", {PERSISTENT, TIME}},
    {"LastUpdateUptimeOnroad", {PERSISTENT, FLOAT, "0.0"}},
    // TODO: rename the Live* learner cache keys to match their Cereal services, with migration for persisted values.
    {"LiveDelay", {PERSISTENT, BYTES}},
    {"LiveParametersV2", {PERSISTENT, BYTES}},
    {"LivestreamEncoderBitrate", {CLEAR_ON_MANAGER_START | DONT_LOG, INT}},
    {"LivestreamRequestKeyframe", {CLEAR_ON_MANAGER_START | DONT_LOG, BOOL}},
    {"LiveTorqueParameters", {PERSISTENT | DONT_LOG, BYTES}},
    {"LocationFilterInitialState", {PERSISTENT, BYTES}},
    {"LateralManeuverMode", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"LongitudinalManeuverMode", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"LongitudinalPersonality", {PERSISTENT, INT, std::to_string(static_cast<int>(cereal::LongitudinalPersonality::STANDARD))}},
    {"NavigationEnabled", {PERSISTENT, BOOL, "1"}},  // WhiskersPilot: on by default
    {"NavDestination", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, JSON}},
    {"NetworkMetered", {PERSISTENT, BOOL}},
    {"ObdMultiplexingChanged", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"ObdMultiplexingEnabled", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"Offroad_CarUnrecognized", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, JSON}},
    {"Offroad_ChestnutBranch", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_ChestnutModelError", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_ChestnutNotDetected", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, JSON}},
    {"Offroad_ChestnutOverheated", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_ChestnutPcieUnavailable", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_ChestnutUpdateFailed", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, JSON}},
    {"Offroad_ChestnutUsbSlow", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, JSON}},
    {"Offroad_ConnectivityNeeded", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_ConnectivityNeededPrompt", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_ExcessiveActuation", {PERSISTENT, JSON}},
    {"Offroad_Pairing", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_Recalibration", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, JSON}},
    {"Offroad_TemperatureTooHigh", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_UnregisteredHardware", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_UploadsIgnored", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_UpdateFailed", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_WhiskersOsUntested", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_WhiskersOsUpdate", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_WhiskersRadarReports", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_WhiskersRecording", {PERSISTENT, JSON}},
    {"Offroad_WhiskersStorage", {CLEAR_ON_MANAGER_START, JSON}},
    {"Offroad_DriverMonitoringUncertain", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, JSON}},
    {"OnroadCycleRequested", {CLEAR_ON_MANAGER_START, BOOL}},
    {"OpenpilotEnabledToggle", {PERSISTENT, BOOL, "1"}},
    {"PandaHeartbeatLost", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"PairingEmail", {PERSISTENT, STRING}},
    {"PairingProvider", {PERSISTENT, STRING}},
    {"PrimeType", {PERSISTENT, INT}},
    {"RecordAudio", {PERSISTENT, BOOL, "1"}},  // WhiskersPilot: record cabin audio by default
    {"RecordFront", {PERSISTENT, BOOL, "1"}},  // WhiskersPilot: record the cabin camera by default
    {"RecordFrontLock", {PERSISTENT, BOOL}},  // for the internal fleet
    {"SecOCKey", {PERSISTENT | DONT_LOG, STRING}},
    {"Notifications", {PERSISTENT, JSON}},
    {"ShowDebugInfo", {PERSISTENT, BOOL}},
    {"RouteCount", {PERSISTENT, INT, "0"}},
    {"SnoozeUpdate", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"SshEnabled", {PERSISTENT, BOOL}},
    {"UbloxAvailable", {PERSISTENT, BOOL}},
    {"UpdateAvailable", {CLEAR_ON_MANAGER_START | CLEAR_ON_ONROAD_TRANSITION, BOOL}},
    {"UpdateFailedCount", {CLEAR_ON_MANAGER_START, INT}},
    {"UpdaterAvailableBranches", {PERSISTENT, STRING}},
    {"UpdaterCurrentDescription", {CLEAR_ON_MANAGER_START, STRING}},
    {"UpdaterCurrentReleaseNotes", {CLEAR_ON_MANAGER_START, BYTES}},
    {"UpdaterFetchAvailable", {CLEAR_ON_MANAGER_START, BOOL}},
    {"UpdaterNewDescription", {CLEAR_ON_MANAGER_START, STRING}},
    {"UpdaterNewReleaseNotes", {CLEAR_ON_MANAGER_START, BYTES}},
    {"UpdaterState", {CLEAR_ON_MANAGER_START, STRING}},
    {"UpdaterTargetBranch", {CLEAR_ON_MANAGER_START, STRING}},
    {"UpdaterLastFetchTime", {PERSISTENT, TIME}},
    {"UptimeOffroad", {PERSISTENT, FLOAT, "0.0"}},
    {"UptimeOnroad", {PERSISTENT, FLOAT, "0.0"}},
    {"ChestnutActive", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION | CLEAR_ON_IGNITION_ON, BOOL}},
    {"ChestnutLoading", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION | CLEAR_ON_IGNITION_ON, BOOL}},
    {"ChestnutRetry", {CLEAR_ON_MANAGER_START | CLEAR_ON_IGNITION_ON, BOOL}},
    {"Version", {PERSISTENT, STRING}},

    // ***** WhiskersPilot *****
    {"WhiskersDriverMonitoring", {PERSISTENT, BOOL, "0"}},  // opt back in to driver monitoring; off in this fork
    {"WhiskersDrivingModel", {PERSISTENT, STRING, "auto"}},  // auto | stock | knav
    {"WhiskersAutoLaneChange", {PERSISTENT, BOOL, "0"}},  // the turn signal alone starts a lane change
    {"WhiskersRouteLaneChange", {PERSISTENT, BOOL, "1"}},  // asks for the lane changes of the route
    {"WhiskersTurnSignals", {PERSISTENT, BOOL, "0"}},  // turn signals for the route, or a reminder on cars that don't allow it
    {"WhiskersTightTurnAngle", {PERSISTENT, INT, "135"}},  // degrees at the steering wheel; tighter turns on the route are announced. 0: off
    {"WhiskersStrongBraking", {PERSISTENT, BOOL, "1"}},  // on by default (untested on the car); up to 6 m/s^2 instead of 3.5 when nothing less avoids the car ahead
    {"WhiskersOsDownload", {PERSISTENT, BOOL, "0"}},  // updates may download AGNOS from comma's file server
    {"WhiskersRadarOnCameraSide", {PERSISTENT, BOOL, "0"}},  // only for a rewired radar, see docs/whiskerspilot/AEB.md
    {"WhiskersReadRadar", {PERSISTENT, BOOL, "0"}},  // read the radar's settings once at the next start, see whiskers/radar_setting.py
    {"WhiskersRadarSetting", {PERSISTENT, JSON}},  // and what it said
    {"WhiskersRouteModelGuard", {PERSISTENT, JSON}},
    {"WhiskersBoxCommand", {CLEAR_ON_MANAGER_START | CLEAR_ON_IGNITION_ON, JSON}},  // for the EPS speed box, see whiskers/box_cmd.py
    {"WhiskersTimeZone", {PERSISTENT, STRING}},  // such as America/New_York, from the operator's computer; see tools/whiskers/dashcam_sync.py
    {"WhiskersSetupLater", {PERSISTENT, BOOL, "0"}},  // the optional part of the setup was put off; see whiskers/setup_status.py
    {"WhiskersDefaults", {PERSISTENT, JSON}},  // the features' defaults that this device has followed, see whiskers/new_defaults.py
    {"WhiskersCommaServers", {PERSISTENT, BOOL, "0"}},  // the choice to connect to comma's servers; see whiskers/comma_servers.py
    {"WhiskersCommaDrives", {PERSISTENT, BOOL, "0"}},  // what comma's servers are used for, see COMMA_USES in whiskers/policy.py
    {"WhiskersCommaRemote", {PERSISTENT, BOOL, "0"}},
    {"WhiskersCommaAccount", {PERSISTENT, BOOL, "0"}},
    {"WhiskersCommaGps", {PERSISTENT, BOOL, "0"}},
    {"WhiskersCommaActive", {PERSISTENT, STRING}},  // the uses that took effect: only manager turns them on, when it starts
    {"WhiskersShadowDm", {PERSISTENT, BOOL, "0"}},  // with driver monitoring off, log what it would have seen and done
    {"WhiskersResearch", {PERSISTENT, STRING}},  // the research preset in use; see whiskers/research_modes.py
    {"WhiskersResearchSaved", {PERSISTENT, JSON}},  // what its settings were before
    {"WhiskersModelStatus", {CLEAR_ON_MANAGER_START, JSON}},  // last modeld model selection, for settings
    // *** the settings in whiskers/features.py, with the same defaults ***
    {"WhiskersMapCurves", {PERSISTENT, BOOL, "1"}},
    {"WhiskersFactoryCameraLead", {PERSISTENT, BOOL, "0"}},
    {"WhiskersCameraSlowdown", {PERSISTENT, BOOL, "1"}},
    {"WhiskersRadarLead", {PERSISTENT, BOOL, "1"}},
    {"WhiskersIgnoreRadarPoints", {PERSISTENT, BOOL, "0"}},
    {"WhiskersCrawlSeen", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSecondWitness", {PERSISTENT, BOOL, "1"}},
    {"WhiskersEarlySlowdown", {PERSISTENT, BOOL, "1"}},
    {"WhiskersFullStop", {PERSISTENT, BOOL, "1"}},
    {"WhiskersStopAtLine", {PERSISTENT, BOOL, "1"}},
    {"WhiskersEarlyBraking", {PERSISTENT, BOOL, "1"}},
    {"WhiskersCurveSpeed", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLeadRoom", {PERSISTENT, BOOL, "1"}},
    {"WhiskersKeepSpeed", {PERSISTENT, BOOL, "1"}},
    {"WhiskersCalmModel", {PERSISTENT, BOOL, "1"}},
    {"WhiskersCoastDown", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSlowingReason", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLearnStops", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSmoothStops", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLimoStop", {PERSISTENT, BOOL, "1"}},
    {"WhiskersStopNormal", {PERSISTENT, INT, "1"}},  // 0 gentle, 1 even, 2 firm: whiskers/driving_mode.py
    {"WhiskersStopAggressive", {PERSISTENT, INT, "1"}},
    {"WhiskersGoNormal", {PERSISTENT, INT, "1"}},  // 0 calm, 1 brisk, 2 strong
    {"WhiskersGoAggressive", {PERSISTENT, INT, "2"}},
    {"WhiskersLearnedSteering", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLaneGuard", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLaneGuardRoom", {PERSISTENT, BOOL, "1"}},
    {"WhiskersKeepRight", {PERSISTENT, BOOL, "1"}},
    {"WhiskersUnansweredStop", {PERSISTENT, BOOL, "0"}},
    {"WhiskersSeenStops", {PERSISTENT, INT, "2"}},  // 0 off, 1 what the map has too, 2 also what only the camera sees
    {"WhiskersDashDistance", {PERSISTENT, BOOL, "1"}},
    {"WhiskersDashSpeed", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSteadyFollow", {PERSISTENT, BOOL, "1"}},
    {"WhiskersHillSpeed", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLongFollow", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSteerLimitSlowdown", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSignalPause", {PERSISTENT, INT, "10"}},  // mph
    {"WhiskersSetSpeedButtons", {PERSISTENT, BOOL, "0"}},
    {"WhiskersSteerWhileBraking", {PERSISTENT, BOOL, "0"}},
    {"WhiskersLowSpeedTorque", {PERSISTENT, BOOL, "0"}},
    {"WhiskersLowSpeedTorqueRate", {PERSISTENT, BOOL, "0"}},
    {"WhiskersRunsWide", {PERSISTENT, BOOL, "1"}},
    {"WhiskersTooTight", {PERSISTENT, BOOL, "1"}},
    {"WhiskersTurnSpeed", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSignalTurn", {PERSISTENT, BOOL, "1"}},
    {"WhiskersTryTurns", {PERSISTENT, BOOL, "0"}},
    {"WhiskersBendSpeed", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLaneEnds", {PERSISTENT, BOOL, "1"}},
    {"WhiskersMergeRoom", {PERSISTENT, BOOL, "1"}},
    {"WhiskersStopAhead", {PERSISTENT, BOOL, "1"}},
    {"WhiskersGreenLight", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSignCamera", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLeadDeparture", {PERSISTENT, BOOL, "1"}},
    {"WhiskersRainIce", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLightsOff", {PERSISTENT, BOOL, "1"}},
    {"WhiskersWifiCheck", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLinesHidden", {PERSISTENT, BOOL, "1"}},
    {"WhiskersAttentionCheck", {PERSISTENT, INT, "0"}},
    {"WhiskersLimitPress", {PERSISTENT, INT, "1"}},  // 1: the limit, 2: 5 over
    {"WhiskersAutoSetSpeed", {PERSISTENT, BOOL, "0"}},
    {"WhiskersLimitOver", {PERSISTENT, INT, "5"}},  // mph or km/h
    {"WhiskersSignalAtStop", {PERSISTENT, BOOL, "1"}},
    {"WhiskersFinishTurn", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpeedChime", {PERSISTENT, INT, "0"}},  // mph over the limit
    {"WhiskersChimeStyle", {PERSISTENT, STRING, "current"}},  // current | soft | off
    {"WhiskersChimeVolume", {PERSISTENT, STRING, "normal"}},  // normal | quiet | off_only
    {"WhiskersBlindSpotMarks", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLeadMarker", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpeedLimitSign", {PERSISTENT, BOOL, "1"}},
    {"WhiskersOutsideTemp", {PERSISTENT, BOOL, "1"}},
    {"WhiskersTirePressure", {PERSISTENT, BOOL, "1"}},
    {"WhiskersStopColors", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSteeringBar", {PERSISTENT, BOOL, "1"}},
    {"WhiskersStoppedTimer", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSideView", {PERSISTENT, BOOL, "1"}},
    {"WhiskersNightScreen", {PERSISTENT, BOOL, "1"}},
    {"WhiskersDayBrightness", {PERSISTENT, INT, "0"}},  // percent, 0 automatic
    {"WhiskersNightBrightness", {PERSISTENT, INT, "0"}},
    {"WhiskersLargeText", {PERSISTENT, BOOL, "1"}},
    {"WhiskersStartScreen", {PERSISTENT, BOOL, "1"}},
    {"WhiskersMapInfo", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSpokenDirections", {PERSISTENT, BOOL, "0"}},
    {"WhiskersPhoneShare", {PERSISTENT, BOOL, "1"}},
    {"WhiskersTailnetPage", {PERSISTENT, BOOL, "0"}},
    {"WhiskersRoadConditions", {PERSISTENT, BOOL, "0"}},
    {"WhiskersContinueTrip", {PERSISTENT, BOOL, "1"}},
    {"WhiskersUsualRoutes", {PERSISTENT, BOOL, "1"}},
    {"WhiskersCancelButtonRoute", {PERSISTENT, BOOL, "1"}},
    {"WhiskersRoadMemory", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLearnedCurves", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLearnedStops", {PERSISTENT, BOOL, "0"}},
    {"WhiskersLearnedMargin", {PERSISTENT, BOOL, "1"}},
    {"WhiskersKnownRoad", {PERSISTENT, BOOL, "1"}},
    {"WhiskersBypassLanes", {PERSISTENT, BOOL, "1"}},
    {"WhiskersLiveTraffic", {PERSISTENT, STRING, "time"}},  // off | time | reroute
    {"WhiskersMapboxMap", {PERSISTENT, BOOL, "1"}},
    {"WhiskersOfflineSearch", {PERSISTENT, BOOL, "1"}},
    {"WhiskersFastGps", {PERSISTENT, BOOL, "0"}},
    {"WhiskersVoiceCommands", {PERSISTENT, BOOL, "0"}},
    {"WhiskersVoiceHeard", {CLEAR_ON_MANAGER_START | DONT_LOG, JSON}},  // the last voice command, from listend to voiced
    {"WhiskersCloud", {PERSISTENT, BOOL, "1"}},
    {"WhiskersCloudVideo", {PERSISTENT, STRING, "auto"}},
    {"WhiskersCloudCellular", {PERSISTENT, BOOL, "1"}},
    {"WhiskersBookmarkNotes", {PERSISTENT, BOOL, "0"}},
    {"WhiskersDriveSummary", {PERSISTENT, BOOL, "1"}},
    {"WhiskersAutoClip", {PERSISTENT, BOOL, "1"}},
    {"WhiskersWheelBookmark", {PERSISTENT, BOOL, "1"}},
    {"WhiskersBlindTest", {PERSISTENT, STRING}},
    {"WhiskersSettingsBackup", {PERSISTENT, BOOL, "1"}},
    {"WhiskersSafeStart", {PERSISTENT, BOOL, "1"}},
    {"WhiskersPhoneSettings", {PERSISTENT, BOOL, "1"}},
    {"WhiskersShutdownHours", {PERSISTENT, INT, "30"}},
    {"WhiskersHealthPage", {PERSISTENT, BOOL, "1"}},
    {"WhiskersDriveGuard", {PERSISTENT, BOOL, "1"}},  // out of Park, no SSH or ADB: drive_guard.py
    // *** what belongs to them ***
    {"WhiskersBrakeTest", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},  // the one-stop brake test, for one drive
    {"WhiskersBrakeTestResult", {PERSISTENT, JSON}},  // of the last one; see whiskers/brake_test.py
    {"WhiskersBlindTestState", {PERSISTENT, JSON}},  // which of the two is on now, and the marks so far
    {"WhiskersCalendarNext", {CLEAR_ON_MANAGER_START | DONT_LOG, JSON}},  // the next appointment with a place
    {"WhiskersCalendarUrl", {PERSISTENT | DONT_LOG, STRING}},  // a private calendar address
    {"WhiskersCloudProxy", {PERSISTENT, STRING}},  // host:port of Tailscale's proxy, if it runs without a network interface
    {"WhiskersCloudStatus", {CLEAR_ON_MANAGER_START, JSON}},
    {"WhiskersCloudToken", {PERSISTENT | DONT_LOG, STRING}},
    {"WhiskersCloudUrl", {PERSISTENT | DONT_LOG, STRING}},
    {"WhiskersDriveStarted", {CLEAR_ON_MANAGER_START | CLEAR_ON_IGNITION_ON, BOOL}},  // driven since the car was switched on; see drive_start.py
    {"WhiskersFailedStarts", {PERSISTENT, INT, "0"}},  // in a row; see whiskers/safe_start.py
    {"WhiskersGpsAid", {PERSISTENT, JSON}},  // the age of the orbit data, and how long the last first fix took
    {"WhiskersLastDrive", {PERSISTENT | DONT_LOG, JSON}},  // the summary of the last drive
    {"Offroad_WhiskersSafeStart", {PERSISTENT, JSON}},  // the standard settings were put back, with a button to undo it
    {"WhiskersSettingsAside", {PERSISTENT | DONT_LOG, JSON}},  // what the settings were before the standard ones were put back
    {"WhiskersShareToken", {PERSISTENT | DONT_LOG, STRING}},  // can only share a place
    {"MapboxToken", {PERSISTENT | DONT_LOG, STRING}},
    {"NavFavorites", {PERSISTENT | DONT_LOG, JSON}},  // home and work: not in every log, which may go to comma
    {"NavGeocoder", {PERSISTENT, STRING, "auto"}},  // auto | mapbox | photon | nominatim
    {"NavLastPosition", {PERSISTENT | DONT_LOG, JSON}},
    {"NavRecents", {PERSISTENT | DONT_LOG, JSON}},
    {"NavTripGoesOn", {CLEAR_ON_MANAGER_START | CLEAR_ON_OFFROAD_TRANSITION, BOOL}},
    {"NavUnfinishedTrip", {PERSISTENT | DONT_LOG, JSON}},  // see navigation/unfinished_trip.py
    {"NavRoutingProvider", {PERSISTENT, STRING, "auto"}},  // auto | mapbox | valhalla | offline
    {"NavStatus", {CLEAR_ON_MANAGER_START, JSON}},
    {"NavTilesPath", {PERSISTENT, STRING}},
    {"NavTilesSource", {PERSISTENT, STRING, "auto"}},  // auto | local | http | mapbox
    {"NavTilesUrl", {PERSISTENT | DONT_LOG, STRING}},  // may have a key in it
    {"NavValhallaUrl", {PERSISTENT, STRING, "https://valhalla1.openstreetmap.de"}},
    {"NavWebEnabled", {PERSISTENT, BOOL, "1"}},
    {"NavWebToken", {PERSISTENT | DONT_LOG, STRING}},
};
