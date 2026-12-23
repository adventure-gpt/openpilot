#!/usr/bin/env bash
# Builds the radar gateway's firmware for a red panda: build.sh <folder>. Flash it with flash.py. Needs a built WhiskersPilot (scons).
set -e
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
ROOT="$(cd "$HERE/../../../.." && pwd)"
OUT="$(mkdir -p "${1:?where to put it}" && cd "$1" && pwd)"
PANDA="$ROOT/panda"
cd "$PANDA"

hash_of() { tr -d '\r' < "$1" | sha256sum | cut -c1-8 | sed 's/\(..\)\(..\)\(..\)\(..\)/0x\4\3\2\1U/'; }
VERSION="WhiskersGateway-$(git -C "$ROOT" rev-parse --short=8 HEAD)"

# as in panda/SConscript
FLAGS=(-mcpu=cortex-m7 -mhard-float -DSTM32H7 -DSTM32H725xx -Iboard/stm32h7/inc -mfpu=fpv5-d16 -DALLOW_DEBUG
  -Wall -Wextra -Wstrict-prototypes -Werror -mlittle-endian -mthumb -nostdlib -fno-builtin -std=gnu11 -fmax-errors=1
  -Tboard/stm32h7/stm32h7x5_flash.ld -fsingle-precision-constant -fdata-sections -Os -g -I. -I"$ROOT/opendbc_repo" -I"$HERE"
  "-DGITVERSION=\"$VERSION\"" "-DHEALTH_PACKET_VERSION=$(hash_of board/health.h)"
  "-DCAN_PACKET_VERSION_HASH=$(hash_of "$ROOT/opendbc_repo/opendbc/safety/can.h")")

arm-none-eabi-gcc "${FLAGS[@]}" -Wl,--section-start,.isr_vector=0x8020000 -o "$OUT/gateway.elf" \
  board/stm32h7/startup_stm32h7x5xx.s board/stm32h7/self_test.s "$HERE/main.c"
arm-none-eabi-objcopy -O binary "$OUT/gateway.elf" "$OUT/gateway.bin"
SETLEN=1 python3 board/crypto/sign.py "$OUT/gateway.bin" "$OUT/gateway.bin.signed" board/crypto/certs/debug
arm-none-eabi-size "$OUT/gateway.elf"
echo "built $OUT/gateway.bin.signed ($VERSION)"
