"""The radar gateway's C code (gateway.h) on a PC, for tests and the simulator."""
import re
import subprocess
import tempfile
from functools import cache
from pathlib import Path

from cffi import FFI

HEADER = Path(__file__).with_name("gateway.h")
CAR, RADAR, DROP = 0, 2, -1


@cache
def _library():
  ffi = FFI()
  state = re.search(r"typedef struct \{.*?\} gateway_state;", HEADER.read_text(), re.DOTALL)
  assert state is not None
  ffi.cdef(state.group(0) + """
    void init(gateway_state *s, uint32_t now);
    int forward(gateway_state *s, int bus, uint32_t addr, bool extended, uint32_t now);
    bool hello_due(gateway_state *s, uint32_t now);
  """)
  with tempfile.TemporaryDirectory() as folder:
    source, library = Path(folder) / "gateway.c", Path(folder) / "gateway.so"
    source.write_text(f'''#include "{HEADER}"
      void init(gateway_state *s, uint32_t now) {{ gateway_init(s, now); }}
      int forward(gateway_state *s, int bus, uint32_t addr, bool extended, uint32_t now) {{ return gateway_forward(s, bus, addr, extended, now); }}
      bool hello_due(gateway_state *s, uint32_t now) {{ return gateway_hello_due(s, now); }}''')
    subprocess.run(["cc", "-std=c11", "-Wall", "-Wextra", "-Werror", "-shared", "-fPIC", "-o", library, source], check=True)
    return ffi, ffi.dlopen(str(library))


class Gateway:
  HELLO = (0x2AB, bytes(8), CAR)

  def __init__(self, now: float = 0.0):
    self.ffi, self.lib = _library()
    self.state = self.ffi.new("gateway_state *")
    self.lib.init(self.state, self._us(now))

  @staticmethod
  def _us(now: float) -> int:
    return round(now * 1e6) & 0xFFFFFFFF

  def forward(self, bus: int, addr: int, now: float, extended: bool = False) -> int:
    return self.lib.forward(self.state, bus, addr, extended, self._us(now))

  def hello_due(self, now: float) -> bool:
    return self.lib.hello_due(self.state, self._us(now))
