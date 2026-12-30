#!/usr/bin/env python3
"""Tries the radar gateway on a table, before it goes into the car: plays the car and the radar to it, and looks at what comes out the other side.
NEVER RUN ON HARDWARE YET. See docs/whiskerspilot/AEB.md.

  python openpilot/tools/whiskers/radar_gateway/bench.py --simulate                    # no hardware: the gateway's own code, on this computer
  python openpilot/tools/whiskers/radar_gateway/bench.py --panda SERIAL --box SERIAL   # a second panda plays both sides
  python openpilot/tools/whiskers/radar_gateway/bench.py --car slcan:COM5 --radar slcan:COM6   # or two USB to CAN adapters, with python-can
  python openpilot/tools/whiskers/radar_gateway/bench.py --panda SERIAL --log rlog.zst     # with the messages of a real drive
  python openpilot/tools/whiskers/radar_gateway/bench.py --panda SERIAL --unplug           # also without power: it asks you to pull the plug

The wires: bus 0 of the second panda (or the --car adapter) to the car's side of the harness, bus 1 (or --radar) to the radar's side. 500 kbit/s, and
120 ohms between high and low on each side, or nothing arrives. Not with the car: this sends the radar's messages, emergency braking among them.
"""
import argparse
import itertools
import sys
import time
from collections import Counter, defaultdict
from dataclasses import dataclass, field

CAR, RADAR = 0, 2  # the two sides, numbered as in gateway.h
SCC = (0x420, 0x421, 0x50A, 0x389)
SCC11, SCC12, FCA11, FCA12, HELLO, DIAGNOSTIC = 0x420, 0x421, 0x38D, 0x483, 0x2AB, 0x7D0
FROM_RADAR = (*SCC, FCA11, FCA12, 0x4A2, 0x7D8)
STEP = 0.002     # s
HOLD = 0.15      # as in gateway.h
LATE = 0.1       # s more than that is too long: USB takes its share
NAMES = {CAR: "the car", RADAR: "the radar"}

Message = tuple[int, bytes, int]  # address, data, the side it is put in at, or came out at
Traffic = list[tuple[float, int, bytes, int]]  # with the time it is due


# *** what is played ***

def made_up(seconds: float = 10.0) -> Traffic:
  """The rates are a Sonata's. The data counts up, so that no two messages of one address are the same, and a lost or late one shows"""
  rates = {RADAR: {SCC11: 50, SCC12: 50, 0x389: 50, FCA11: 50, 0x50A: 5, FCA12: 5, 0x4A2: 50},
           CAR: {0x386: 50, 0x394: 50, 0x220: 100, 0x2B0: 100, 0x366: 100, 0x260: 100, 0x4F1: 50, 0x251: 100, 0x340: 100, 0x541: 10, 0x593: 5}}
  out = []
  for side, addresses in rates.items():
    for addr, rate in addresses.items():
      for i in range(round(seconds * rate)):
        data = bytearray(((i + 1) * 0x9E3779B97F4A7C15 + addr & (1 << 64) - 1).to_bytes(8, "little"))
        if addr == FCA11:  # all of it, braking included, but without a fault
          data[4] &= 0xF8
        out.append((i / rate + addr % 16 * 1e-4, addr, bytes(data), side))
  return sorted(out)


def recorded(path: str, seconds: float = 10.0) -> Traffic:
  from openpilot.tools.lib.logreader import LogReader
  out: Traffic = []
  t0 = None
  for m in LogReader(path, sort_by_time=True):
    if m.which() != "can":
      continue
    now = m.logMonoTime * 1e-9
    messages = [(c.address, bytes(c.dat)) for c in m.can if c.src == 0 and len(c.dat) <= 8]
    if t0 is None:
      if not any(addr == FCA11 for addr, _ in messages):  # from where the radar is awake
        continue
      t0 = now
    if now - t0 > seconds:
      break
    out += [(now - t0, addr, dat, RADAR if addr in FROM_RADAR else CAR) for addr, dat in messages]
  if not out:
    raise SystemExit("the radar's emergency braking isn't in this log: it takes a drive with the car's own cruise control")
  return out


# *** the two ends ***

class Simulated:
  """The gateway's own C code. broken: what a bad one could do, for the test of this file"""

  def __init__(self, broken: str = ""):
    from openpilot.tools.whiskers.radar_gateway.gateway import Gateway
    self.time, self.broken = 1.0, broken
    self.box, self.out = Gateway(self.time), []
    self.powered = True

  def now(self) -> float:
    return self.time

  def sleep(self, seconds: float) -> None:
    for _ in range(max(round(seconds * 1000), 1)):
      self.time += 1e-3
      if self.powered and self.box.hello_due(self.time) and self.broken != "no hello":
        self.out.append(self.box.hello(self.time))

  def send(self, messages: list[Message]) -> None:
    for addr, dat, side in messages:
      other = RADAR if side == CAR else CAR
      to = self.box.pass_on(side, addr, dat, self.time) if self.powered else other
      if self.broken == "leaks" and addr == SCC12 and side == RADAR:
        to = CAR
      if self.broken == "wire" and side == CAR and addr not in SCC:
        to = RADAR
      if self.broken == "loses" and addr == FCA11 and dat[0] % 32 == 0:
        continue
      if to == other:
        self.out.append((addr, bytes([dat[0] ^ 1, *dat[1:]]) if self.broken == "changes" and addr == 0x4A2 else dat, to))

  def receive(self) -> list[Message]:
    out, self.out = self.out, []
    return out

  def state(self) -> dict[str, int] | None:
    s = self.box.state
    return {"flags": 1, "faults": 0, "no_room": s.no_room, "radar_faults": s.radar_faults}


class Real:
  def now(self) -> float:
    return time.monotonic()

  def sleep(self, seconds: float) -> None:
    time.sleep(seconds)

  def __init__(self, box: str | None):
    self.box = None
    if box is not None:
      from openpilot.tools.whiskers.radar_gateway.flash import read_state
      from panda import Panda
      self.box, self.read_state = Panda(box), read_state
      if not self.box.get_version().startswith("WhiskersGateway"):
        raise SystemExit(f"{box} runs {self.box.get_version()}, not the gateway. flash.py puts it on")

  def state(self) -> dict[str, int] | None:
    return None if self.box is None else self.read_state(self.box)


class OnePanda(Real):
  BUSES = {CAR: 0, RADAR: 1}

  def __init__(self, serial: str, box: str | None):
    super().__init__(box)
    from opendbc.car.structs import CarParams
    from panda import Panda
    self.panda = Panda(serial)
    if self.panda.get_version().startswith("WhiskersGateway"):
      raise SystemExit("that one is the gateway itself. --panda is the other one")
    self.panda.set_safety_mode(CarParams.SafetyModel.allOutput)
    self.panda.set_heartbeat_disabled()
    self.panda.can_clear(0xFFFF)
    self.sides = {bus: side for side, bus in self.BUSES.items()}

  def send(self, messages: list[Message]) -> None:
    if messages:
      self.panda.can_send_many([(addr, dat, self.BUSES[side]) for addr, dat, side in messages])

  def receive(self) -> list[Message]:
    return [(addr, bytes(dat), self.sides[bus]) for addr, dat, bus in self.panda.can_recv() if bus in self.sides]  # above 127: what it sent itself


class TwoAdapters(Real):
  """python-can's name of the interface, a colon, and its channel"""

  def __init__(self, car: str, radar: str, box: str | None):
    super().__init__(box)
    import can
    self.message = can.Message
    self.buses = {}
    for side, name in ((CAR, car), (RADAR, radar)):
      interface, _, channel = name.partition(":")
      self.buses[side] = can.Bus(interface=interface, channel=channel, bitrate=500000)

  def send(self, messages: list[Message]) -> None:
    for addr, dat, side in messages:
      self.buses[side].send(self.message(arbitration_id=addr, data=dat, is_extended_id=False))

  def receive(self) -> list[Message]:
    out = []
    for side, bus in self.buses.items():
      while (m := bus.recv(0)) is not None:
        if not m.is_error_frame and not m.is_extended_id:
          out.append((m.arbitration_id, bytes(m.data), side))
    return out


# *** the tests ***

@dataclass
class Played:
  sent: dict[int, list[tuple[float, int, bytes]]] = field(default_factory=lambda: defaultdict(list))      # by the side they went in at
  arrived: dict[int, list[tuple[float, int, bytes]]] = field(default_factory=lambda: defaultdict(list))   # by the side they came out at
  before: set[tuple[int, int, bytes]] = field(default_factory=set)  # all that was ever sent, with the side

  def compare(self, side: int, skip=(), after: float = 0.0) -> list[str]:
    """What went in at this side has to come out at the other one, the same and in order"""
    other, out = RADAR if side == CAR else CAR, []
    went, came = defaultdict(list), defaultdict(list)
    for t, addr, dat in self.sent[side]:
      if t >= after and addr not in skip:
        went[addr].append(dat)
    for _, addr, dat in self.arrived[other]:
      came[addr].append(dat)
    for addr, data in went.items():
      known = set(data)
      got = [dat for dat in came[addr] if dat in known]
      lost = sum((Counter(data) - Counter(got)).values())
      if lost:
        out.append(f"{lost} of {len(data)} messages {addr:#x} from {NAMES[side]} didn't arrive")
      elif len(got) == len(data) and got != data:
        out.append(f"{addr:#x} from {NAMES[side]} arrives in another order")
    strange = Counter(addr for _, addr, dat in self.arrived[other] if (side, addr, dat) not in self.before and addr != HELLO)
    out += [f"{n} messages {addr:#x} came out for {NAMES[other]} that nobody sent like this" for addr, n in strange.items()]
    return out

  def count(self, side: int, addresses) -> int:
    return sum(addr in addresses for _, addr, _ in self.arrived[side])


class Bench:
  def __init__(self, ends, traffic: Traffic):
    self.ends = ends
    self.length = traffic[-1][0] + 0.02
    self.traffic = {side: [m for m in traffic if m[3] == side] for side in (CAR, RADAR)}
    self.at = {CAR: 0.0, RADAR: 0.0}  # how far each side has been played, in seconds of the traffic
    self.sent: set[tuple[int, int, bytes]] = set()
    self.whiskers = itertools.count(1)

  def next_part(self, side: int, seconds: float) -> Traffic:
    """It goes on where it stopped, and begins again at the end"""
    begin, end = self.at[side], self.at[side] + seconds
    self.at[side] = end
    rounds = [n * self.length for n in range(int(begin // self.length), int(end // self.length) + 1)]
    return [(t0 + t - begin, addr, dat, side) for t0 in rounds for t, addr, dat, _ in self.traffic[side] if begin <= t0 + t < end]

  def play(self, seconds: float, radar: bool = True, whiskers: bool = False, speed: float = 1.0, drain: float = 0.1) -> Played:
    """whiskers: WhiskersPilot's own cruise messages are on the car's side. drain: how long it only listens afterwards"""
    out, start = Played(before=self.sent), self.ends.now()
    due = [(t / speed, addr, dat, side) for side in ((CAR, RADAR) if radar else (CAR,)) for t, addr, dat, side in self.next_part(side, seconds * speed)
           if side == RADAR or addr not in SCC]
    if whiskers:
      due += [(i * 0.02, addr, b"\xEE" + next(self.whiskers).to_bytes(7, "big"), CAR) for i in range(round(seconds * 50)) for addr in SCC]
    due.sort(key=lambda m: m[0])
    waiting, at_end = iter(due), start + seconds + drain
    message = next(waiting, None)
    while self.ends.now() < at_end or message is not None:
      now = self.ends.now()
      now_due = []
      while message is not None and message[0] <= now - start:
        now_due.append(message[1:])
        message = next(waiting, None)
      self.ends.send(now_due)
      for addr, dat, side in now_due:
        out.sent[side].append((now, addr, dat))
        self.sent.add((side, addr, dat))
      self.ends.sleep(STEP)
      now = self.ends.now()
      for addr, dat, side in self.ends.receive():
        out.arrived[side].append((now, addr, dat))
    return out

  # each returns what is wrong

  def asleep(self) -> list[str]:
    """The radar is off or still starting: the car's messages stay out of its wires, and a tool's questions pass"""
    self.ends.sleep(0.5)
    self.ends.receive()
    p = self.play(3.0, radar=False)
    out = []
    if len(p.arrived[RADAR]) > 5:  # one a second before the radar was ever heard
      out.append(f"{len(p.arrived[RADAR])} messages went to a radar that sleeps")
    if p.count(CAR, (HELLO,)):
      out.append("it says that it is there while the radar sleeps. WhiskersPilot would count on the emergency braking")
    question = bytes.fromhex("0210030000000000")
    self.ends.send([(DIAGNOSTIC, question, CAR)])
    self.ends.sleep(0.05)
    if (DIAGNOSTIC, question, RADAR) not in self.ends.receive():
      out.append("a diagnostic question doesn't get through")
    return out

  def wire(self) -> list[str]:
    """WhiskersPilot isn't there: everything passes, both ways"""
    self.play(0.3)
    p = self.play(min(self.length, 10.0))
    return p.compare(RADAR) + p.compare(CAR, skip=SCC)

  def driving(self) -> list[str]:
    """WhiskersPilot drives: the radar's cruise messages stay out, its emergency braking passes"""
    self.play(0.3, whiskers=True, drain=0.0)
    p = self.play(10.0, whiskers=True)
    out = p.compare(RADAR, skip=SCC) + p.compare(CAR, skip=SCC)
    radars = {dat for _, addr, dat in p.sent[RADAR] if addr in SCC}
    if leaked := sum(addr in SCC and dat in radars for _, addr, dat in p.arrived[CAR]):
      out.append(f"{leaked} of the radar's cruise messages reached the car next to WhiskersPilot's")
    if heard := p.count(RADAR, SCC):
      out.append(f"the radar hears {heard} of WhiskersPilot's cruise messages")
    hellos = [dat for _, addr, dat in p.arrived[CAR] if addr == HELLO]
    if not 450 <= len(hellos) <= 520:
      out.append(f"it says that it is there {len(hellos) / 10:.0f} times a second instead of 50")
    leads = {bytes([(dat[2] & 1) | dat[2] >> 6 << 1, *dat[3:7]]) for _, addr, dat in p.sent[RADAR] if addr == SCC11}
    if hellos and sum(dat[2:7] in leads for dat in hellos) < 0.95 * len(hellos):
      out.append("the car ahead that it tells isn't the radar's")
    if hellos and any(dat[0] or dat[1] or dat[7] for dat in hellos):
      out.append("it sends something in the bytes where other forks look for emergency braking")
    return out

  def handover(self) -> list[str]:
    """WhiskersPilot stops: the car gets the radar's cruise messages again, soon but not before"""
    begin = self.play(1.0, whiskers=True, drain=0.0)
    after = self.play(1.0)
    stopped = max(t for t, addr, dat in begin.sent[CAR] if addr == SCC12)
    radars = {dat for _, addr, dat in after.sent[RADAR] if addr == SCC12}
    back = min((t for t, addr, dat in after.arrived[CAR] if addr == SCC12 and dat in radars), default=float("inf")) - stopped
    if not HOLD - 0.02 <= back <= HOLD + LATE:
      return [f"the radar's cruise came back after {back:.2f} s, and {HOLD:.2f} to {HOLD + LATE:.2f} is right"]
    return []

  def restart(self) -> list[str]:
    """The radar goes off and comes back: nothing old waits for it, and all is as before"""
    self.play(0.5)
    p = self.play(1.0, radar=False)
    out = []
    late = [t for t, addr, _ in p.arrived[RADAR] if t - p.sent[CAR][0][0] > 0.2 + LATE]
    if late:
      out.append(f"{len(late)} messages still went to the radar after it went off")
    back = self.play(2.0)
    old = {(addr, dat) for _, addr, dat in p.sent[CAR]} - {(addr, dat) for _, addr, dat in back.sent[CAR]}
    if waited := sum((addr, dat) in old for _, addr, dat in back.arrived[RADAR]):
      out.append(f"{waited} old messages waited for the radar")
    return out + back.compare(RADAR) + back.compare(CAR, skip=SCC, after=back.sent[RADAR][0][0] + LATE)

  def load(self) -> list[str]:
    """Twice as much as in the car: no emergency braking message is lost"""
    self.play(0.3, speed=2.0, whiskers=True, drain=0.0)
    p = self.play(5.0, speed=2.0, whiskers=True)
    return [x for x in p.compare(RADAR, skip=SCC) if f"{FCA11:#x}" in x or f"{FCA12:#x}" in x]

  def counters(self) -> list[str]:
    """What the box itself says"""
    s = self.ends.state()
    if s is None:
      return []
    out = [] if s["flags"] & 1 else ["it isn't in the wires: is the harness box plugged in?"]
    return out + [f"{name}: {s[key]:#x}" for key, name in (("faults", "faults of the board"), ("no_room", "messages dropped for want of room"),
                                                          ("radar_faults", "messages in which it read a fault of the radar")) if s[key]]

  def unplugged(self) -> list[str]:
    """Without power it is a plain wire"""
    p = self.play(3.0)
    return p.compare(RADAR) + p.compare(CAR, skip=SCC)


def run(bench: Bench, unplug: bool = False, say=print, ask=input) -> int:
  """How many tests went wrong"""
  tests = [bench.asleep, bench.wire, bench.driving, bench.handover, bench.restart, bench.load, bench.counters]
  failed = 0

  def one(test) -> None:
    nonlocal failed
    problems = test()
    failed += bool(problems)
    say(f"{'PROBLEM' if problems else 'ok     '}  {test.__doc__}")
    for problem in problems:
      say(f"           {problem}")
  for test in tests:
    one(test)
  if unplug:
    ask("Take all power away from the box, its USB too, and press Enter: ")
    one(bench.unplugged)
    ask("Give it its power back, wait five seconds, and press Enter: ")
    one(bench.wire)
  say("Nothing went wrong" if not failed else f"{failed} went wrong. NOT INTO THE CAR like this")
  return failed


def main() -> int:
  parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
  parser.add_argument("--simulate", action="store_true")
  parser.add_argument("--panda", help="serial number of the panda that plays the car and the radar")
  parser.add_argument("--car", help="instead: the adapter on the car's side")
  parser.add_argument("--radar", help="and the one on the radar's side")
  parser.add_argument("--box", help="serial number of the gateway, if its USB is connected too")
  parser.add_argument("--log", help="a full log (rlog) of a drive with the car's own cruise control, instead of made-up messages")
  parser.add_argument("--unplug", action="store_true")
  args = parser.parse_args()
  if bool(args.simulate) + bool(args.panda) + bool(args.car and args.radar) != 1:
    parser.error("one of --simulate, --panda, or --car with --radar")
  ends = Simulated() if args.simulate else OnePanda(args.panda, args.box) if args.panda else TwoAdapters(args.car, args.radar, args.box)
  failed = run(Bench(ends, recorded(args.log) if args.log else made_up()), args.unplug and not args.simulate)
  if args.simulate:
    print("This was a simulation. It says nothing about a real box.")
  elif not failed:
    print("Next: the box alone in the car, parked. docs/whiskerspilot/AEB.md, When the hardware is in.")
  return bool(failed)


if __name__ == "__main__":
  sys.exit(main())
