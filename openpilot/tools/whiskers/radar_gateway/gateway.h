// Which messages pass between the radar and the car. WhiskersPilot, MIT license.
//
// The front radar of a 2020 Sonata sends two things: SCC, the factory cruise, and FCA, the emergency braking. WhiskersPilot
// sends SCC itself, and two senders of one message can't share a wire, so WhiskersPilot normally turns the whole radar off and
// FCA goes with it. This gateway sits in the radar's CAN wires and holds back only the radar's SCC, only while WhiskersPilot's
// SCC is on the car's side. FCA always passes. The idea is sunnypilot's ESCC; this is a new implementation of it.
//
// It never sends anything of its own but the "I am here" message below, and it never changes a message.
//
// Towards the radar it is stricter than a wire: the car's messages pass only while the radar has just been heard. A radar that is
// off or still starting takes nothing, so the messages would pile up here and reach it late, all at once. On a 2023 Sonata Hybrid with
// a red panda and passing everything, the radar reported a fault of its emergency braking (FCA_Failinfo 3) a couple of times a minute.
// The cure and its numbers are from that owner's firmware, github.com/alanbixby/escc-panda. Written anew here.
//
// No hardware here, so it runs in the firmware (main.c) and in tests on a PC (gateway.py).
#pragma once

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

#define GATEWAY_BUS_CAR 0
#define GATEWAY_BUS_RADAR 2
#define GATEWAY_DROP (-1)

// How long WhiskersPilot's SCC12 (every 20 ms) may be missing before the radar's SCC is let through again. The brakes have to
// hear SCC from someone. 150 ms is what ESCC uses on real Sonatas
#define GATEWAY_HOLD_US 150000U

// The radar sends its own messages at least 50 times a second as long as it is awake
#define GATEWAY_AWAKE_US 200000U
// Until it is heard for the first time after power-up, one message a second goes through, in case it waits for one. After that it
// has shown that it speaks by itself
#define GATEWAY_PROBE_US 1000000U
// The queue towards the radar holds 416 messages. With fewer places free than this, nothing more is put in
#define GATEWAY_ROOM 50U

#define GATEWAY_HELLO_ADDR 0x2ABU       // the ID ESCC uses, which WhiskersPilot looks for when it identifies the car
#define GATEWAY_HELLO_PERIOD_US 20000U  // 50 Hz

typedef struct {
  bool openpilot_seen;        // WhiskersPilot's SCC12 is recent
  uint32_t openpilot_ts;      // when it was last heard, us
  bool radar_seen;            // the radar's FCA11 is recent
  uint32_t radar_ts;
  bool lead_seen;             // the radar's SCC11 is recent
  uint32_t lead_ts;
  uint8_t lead[5];            // which car its cruise would follow, as bytes 2 to 6 of the "I am here" message
  uint32_t hello_ts;
  bool awake;                 // anything from the radar is recent
  bool ever_awake;            // it was heard since power-up
  uint32_t awake_ts;
  uint32_t probe_ts;
  uint32_t held_back;         // counters, for debugging over USB
  uint32_t passed_to_car;
  uint32_t passed_to_radar;
  uint32_t asleep;            // not passed on, because the radar is
  uint32_t no_room;           // not passed on, because its queue was nearly full. Should stay 0
  uint32_t radar_faults;      // FCA11 messages in which the radar reports a fault. Should stay 0
} gateway_state;

static inline void gateway_init(gateway_state *s, uint32_t now) {
  s->openpilot_seen = false;
  s->openpilot_ts = now;
  s->radar_seen = false;
  s->radar_ts = now;
  s->lead_seen = false;
  s->lead_ts = now;
  for (size_t i = 0U; i < sizeof(s->lead); i++) {
    s->lead[i] = 0U;
  }
  s->hello_ts = now;
  s->awake = false;
  s->ever_awake = false;
  s->awake_ts = now;
  s->probe_ts = now;
  s->held_back = 0U;
  s->passed_to_car = 0U;
  s->passed_to_radar = 0U;
  s->asleep = 0U;
  s->no_room = 0U;
  s->radar_faults = 0U;
}

static inline bool gateway_is_scc(uint32_t addr) {
  return (addr == 0x420U) || (addr == 0x421U) || (addr == 0x50AU) || (addr == 0x389U);  // SCC11, SCC12, SCC13, SCC14
}

// Questions and answers of diagnostics always pass: a tool can tell the radar to be quiet, and then has to be able to go on
static inline bool gateway_is_diagnostic(uint32_t addr) {
  return (addr >= 0x700U) && (addr <= 0x7FFU);
}

// Call often. Without it, an old timestamp could look recent again when the clock wraps after 71 minutes
static inline void gateway_tick(gateway_state *s, uint32_t now) {
  if (s->openpilot_seen && ((uint32_t)(now - s->openpilot_ts) > GATEWAY_HOLD_US)) {
    s->openpilot_seen = false;
  }
  if (s->radar_seen && ((uint32_t)(now - s->radar_ts) > GATEWAY_HOLD_US)) {
    s->radar_seen = false;
  }
  if (s->lead_seen && ((uint32_t)(now - s->lead_ts) > GATEWAY_HOLD_US)) {
    s->lead_seen = false;
  }
  if (s->awake && ((uint32_t)(now - s->awake_ts) > GATEWAY_AWAKE_US)) {
    s->awake = false;
  }
}

// The bus a message goes on to, or GATEWAY_DROP. extended: 29 bit address, which the car doesn't use here.
// room: how many places are free in the queue towards the radar
static inline int gateway_forward(gateway_state *s, int bus, uint32_t addr, bool extended, uint32_t room, uint32_t now) {
  int to = GATEWAY_DROP;
  const bool scc = !extended && gateway_is_scc(addr);
  gateway_tick(s, now);

  if (bus == GATEWAY_BUS_CAR) {
    if (scc) {
      // SCC on the car's side can only be WhiskersPilot's. The radar never hears its own messages from someone else in a stock car,
      // so it doesn't here either
      if (addr == 0x421U) {
        s->openpilot_seen = true;
        s->openpilot_ts = now;
      }
    } else {
      bool pass = s->awake || (!extended && gateway_is_diagnostic(addr));
      if (!pass && !s->ever_awake && ((uint32_t)(now - s->probe_ts) >= GATEWAY_PROBE_US)) {
        s->probe_ts = now;
        pass = true;
      }
      if (!pass) {
        s->asleep += 1U;
      } else if (room < GATEWAY_ROOM) {
        s->no_room += 1U;
      } else {
        to = GATEWAY_BUS_RADAR;
        s->passed_to_radar += 1U;
      }
    }
  } else if (bus == GATEWAY_BUS_RADAR) {
    s->awake = true;
    s->ever_awake = true;
    s->awake_ts = now;
    if (!extended && (addr == 0x38DU)) {  // FCA11
      s->radar_seen = true;
      s->radar_ts = now;
    }
    if (scc && s->openpilot_seen) {
      s->held_back += 1U;
    } else {
      to = GATEWAY_BUS_CAR;
      s->passed_to_car += 1U;
    }
  } else {
    // not connected
  }
  return to;
}

// Call for every message with at least 7 bytes. The radar's SCC11 says which car its cruise would follow, and WhiskersPilot can't
// hear that while SCC is held back. data: the message's bytes
static inline void gateway_listen(gateway_state *s, int bus, uint32_t addr, bool extended, const uint8_t *data, uint32_t now) {
  if ((bus == GATEWAY_BUS_RADAR) && !extended && (addr == 0x420U)) {
    s->lead[0] = (uint8_t)((data[2] & 0x01U) | ((data[2] >> 6U) << 1U));  // ObjValid and ACC_ObjStatus, side by side
    for (size_t i = 1U; i < sizeof(s->lead); i++) {
      s->lead[i] = data[i + 2U];  // its side, distance and relative speed, as they are
    }
    s->lead_seen = true;
    s->lead_ts = now;
  }
  if ((bus == GATEWAY_BUS_RADAR) && !extended && (addr == 0x38DU) && ((data[4] & 0x07U) != 0U)) {  // FCA_Failinfo
    s->radar_faults += 1U;
  }
}

// The 8 bytes of GATEWAY_HELLO_ADDR, laid out as ESCC does it. ESCC also puts copies of the emergency braking signals in bytes 0,
// 1 and 7 and forks act on them, but some of its frames are garbled. Here those stay zero: FCA11 itself is on the wire
static inline void gateway_hello(gateway_state *s, uint8_t *out, uint32_t now) {
  gateway_tick(s, now);
  for (size_t i = 0U; i < 8U; i++) {
    out[i] = 0U;
  }
  for (size_t i = 0U; s->lead_seen && (i < sizeof(s->lead)); i++) {
    out[i + 2U] = s->lead[i];
  }
}

// Whether it is time to send GATEWAY_HELLO_ADDR to the car.
// Only while the radar sends FCA11: WhiskersPilot must not leave the radar on when there is no emergency braking to keep, and a
// parked car's wires have to stay quiet or its battery runs down
static inline bool gateway_hello_due(gateway_state *s, uint32_t now) {
  bool due = false;
  gateway_tick(s, now);
  if ((uint32_t)(now - s->hello_ts) >= GATEWAY_HELLO_PERIOD_US) {
    s->hello_ts = now;
    due = s->radar_seen;
  }
  return due;
}
