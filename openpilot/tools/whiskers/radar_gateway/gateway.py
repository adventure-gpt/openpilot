"""The radar gateway's C code (gateway.h) on a PC, for tests and the simulator."""
import re
import subprocess
import tempfile
from functools import cache
from pathlib import Path

from cffi import FFI

HEADER = Path(__file__).with_name("gateway.h")
CAR, RADAR, DROP = 0, 2, -1
QUEUE = 415  # places in panda's queue towards the radar


@cache
def _library():
  ffi = FFI()
  state = re.search(r"typedef struct \{.*?\} gateway_state;", HEADER.read_text(), re.DOTALL)
  assert state is not None
  ffi.cdef(state.group(0) + """
    void init(gateway_state *s, uint32_t now);
    int forward(gateway_state *s, int bus, uint32_t addr, bool extended, uint32_t room, uint32_t now);
    void listen(gateway_state *s, int bus, uint32_t addr, bool extended, const uint8_t *data, uint32_t now);
    void hello(gateway_state *s, uint8_t *out, uint32_t now);
    bool hello_due(gateway_state *s, uint32_t now);
  """)
  with tempfile.TemporaryDirectory() as folder:
    source, library = Path(folder) / "gateway.c", Path(folder) / "gateway.so"
    source.write_text(f'''#include "{HEADER}"
      void init(gateway_state *s, uint32_t now) {{ gateway_init(s, now); }}
      int forward(gateway_state *s, int bus, uint32_t addr, bool extended, uint32_t room, uint32_t now) {{
        return gateway_forward(s, bus, addr, extended, room, now); }}
      void listen(gateway_state *s, int bus, uint32_t addr, bool extended, const uint8_t *data, uint32_t now) {{
        gateway_listen(s, bus, addr, extended, data, now); }}
      void hello(gateway_state *s, uint8_t *out, uint32_t now) {{ gateway_hello(s, out, now); }}
      bool hello_due(gateway_state *s, uint32_t now) {{ return gateway_hello_due(s, now); }}''')
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC", "-o", library, source], check=True)
    return ffi, ffi.dlopen(str(library))


class Gateway:
  HELLO_ADDR = 0x2AB

  def __init__(self, now: float = 0.0):
    self.ffi, self.lib = _library()
    self.state = self.ffi.new("gateway_state *")
    self.lib.init(self.state, self._us(now))

  @staticmethod
  def _us(now: float) -> int:
    return round(now * 1e6) & 0xFFFFFFFF

  def forward(self, bus: int, addr: int, now: float, extended: bool = False, room: int = QUEUE) -> int:
    return self.lib.forward(self.state, bus, addr, extended, room, self._us(now))

  def pass_on(self, bus: int, addr: int, dat: bytes, now: float) -> int:
    """What the firmware does with a message: where it goes, and a look inside"""
    to = self.forward(bus, addr, now)
    if len(dat) >= 7:
      self.lib.listen(self.state, bus, addr, False, dat, self._us(now))
    return to

  def hello(self, now: float) -> tuple[int, bytes, int]:
    out = self.ffi.new("uint8_t[8]")
    self.lib.hello(self.state, out, self._us(now))
    return self.HELLO_ADDR, bytes(out), CAR

  def hello_due(self, now: float) -> bool:
    return self.lib.hello_due(self.state, self._us(now))
