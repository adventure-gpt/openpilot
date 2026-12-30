// Firmware for a red panda with a harness box in the radar's CAN wires. UNTESTED ON HARDWARE. See docs/whiskerspilot/AEB.md.
//
// Everything below the forwarding decision (gateway.h) is comma's panda: clocks, CAN, relay, USB. comma's MIT license is in
// panda/LICENSE. build.sh builds it without touching the panda folder.
//
// Bus 0 is the car, bus 2 the radar. The harness box's relay joins the two whenever this board isn't driving it: without power,
// after a fault, and while it starts. Then the car is wired as it left the factory.

#include "board/config.h"

#include "board/drivers/led.h"
#include "board/drivers/pwm.h"
#include "board/drivers/usb.h"
#include "board/drivers/simple_watchdog.h"
#include "board/early_init.h"

#include "opendbc/safety/safety.h"
#include "board/health.h"

#include "gateway.h"

extern int app_start[0xc000];  // where this program is in flash

static gateway_state gateway;
static bool intercepting = false;

// called by comma's CAN receive interrupt for every message
static int gateway_fwd_hook(int bus, uint32_t addr) {
  const uint32_t room = can_slots_empty(can_queues[GATEWAY_BUS_RADAR]);
  return intercepting ? gateway_forward(&gateway, bus, addr, addr > 0x7FFU, room, microsecond_timer_get()) : GATEWAY_DROP;
}
#define safety_fwd_hook gateway_fwd_hook

static bool gateway_rx_hook(const CANPacket_t *msg) {
  if (intercepting && (msg->data_len_code >= 7U)) {
    gateway_listen(&gateway, msg->bus, msg->addr, msg->extended != 0U, msg->data, microsecond_timer_get());
  }
  return true;
}
#define safety_rx_hook gateway_rx_hook

#include "board/drivers/can_common.h"
#include "board/drivers/fdcan.h"
#include "board/can_comms.h"

#undef safety_fwd_hook
#undef safety_rx_hook

void comms_endpoint2_write(const uint8_t *data, uint32_t len) {
  UNUSED(data);
  UNUSED(len);
}

// USB is only for flashing and looking. Nothing here changes what the gateway does, and the CAN endpoint can't send:
// comms_can_write goes through the safety code, which stays in its no output mode
int comms_control_handler(ControlPacket_t *req, uint8_t *resp) {
  unsigned int resp_len = 0;
  switch (req->request) {
    case 0xb6:  // debug log
      while ((resp_len < req->length) && (resp_len < USBPACKET_MAX_SIZE) && debug_get_char((char *)&resp[resp_len])) {
        ++resp_len;
      }
      break;
    case 0xba: {  // the gateway's state
      ENTER_CRITICAL();
      const uint32_t state[8] = {(intercepting ? 1U : 0U) | (gateway.openpilot_seen ? 2U : 0U) | (gateway.radar_seen ? 4U : 0U) | (gateway.awake ? 8U : 0U),
                                 gateway.held_back, gateway.passed_to_car, faults, gateway.passed_to_radar, gateway.asleep, gateway.no_room,
                                 gateway.radar_faults};
      EXIT_CRITICAL();
      (void)memcpy(resp, (const uint8_t *)state, sizeof(state));
      resp_len = sizeof(state);
      break;
    }
    case 0xc1:  // hardware type
      resp[0] = hw_type;
      resp_len = 1;
      break;
    case 0xd1:  // bootloader, for flashing
      enter_bootloader_mode = (req->param1 == 0U) ? ENTER_BOOTLOADER_MAGIC : ENTER_SOFTLOADER_MAGIC;
      NVIC_SystemReset();
      break;
    case 0xd3:  // signature
    case 0xd4: {
      const uint8_t offset = (req->request == 0xd3U) ? 0U : 64U;
      const char *code = (const char *)app_start;
      const int code_len = app_start[0];
      resp_len = 64U;
      (void)memcpy(resp, &code[code_len + offset], resp_len);
      break;
    }
    case 0xd6:  // version
      (void)memcpy(resp, GITVERSION, sizeof(GITVERSION));
      resp_len = sizeof(GITVERSION) - 1U;
      break;
    case 0xd8:  // reset
      NVIC_SystemReset();
      break;
    case 0xdd: {  // packet versions
      const uint32_t versions[2] = {HEALTH_PACKET_VERSION, CAN_PACKET_VERSION_HASH};
      (void)memcpy(resp, (const uint8_t *)versions, sizeof(versions));
      resp_len = sizeof(versions);
      break;
    }
    default:
      break;
  }
  return resp_len;
}

static void set_intercepting(bool on) {
  intercepting = false;
  set_intercept_relay(on, false);
  can_silent = !on;
  can_init_all();
  ENTER_CRITICAL();
  gateway_init(&gateway, microsecond_timer_get());
  EXIT_CRITICAL();
  intercepting = on;
}

// comma's drivers call this on a permanent fault: join the car and the radar, and be quiet
void fault_safe_state(void) {
  set_intercepting(false);
}

void initialize_hardware_early(void) {
  early_initialization();
}

static void __attribute__((noinline)) enable_fpu(void) {
  SCB->CPACR |= ((3UL << (10U * 2U)) | (3UL << (11U * 2U)));
}

// If this program ever hangs, the chip resets and the relay falls back to joining the car and the radar
static void hardware_watchdog_init(void) {
  IWDG1->KR = 0xCCCCU;  // start
  IWDG1->KR = 0x5555U;  // allow writing the settings
  IWDG1->PR = 3U;       // 32 kHz / 32
  IWDG1->RLR = 500U;    // 0.5 s
  while (IWDG1->SR != 0U) {}
  IWDG1->KR = 0xAAAAU;
}

// What is still waiting for the radar when it goes quiet would reach it late, all at once, when it wakes up
static void forget_old_messages(void) {
  static bool was_awake = false;
  ENTER_CRITICAL();
  gateway_tick(&gateway, microsecond_timer_get());
  if (was_awake && !gateway.awake) {
    can_clear(can_queues[GATEWAY_BUS_RADAR]);
  }
  was_awake = gateway.awake;
  EXIT_CRITICAL();
}

static volatile bool main_loop_alive = false;

// 8 Hz
static void tick_handler(void) {
  if ((TICK_TIMER->SR & TIM_SR_UIF) != 0U) {
    TICK_TIMER->SR = 0;
    static uint8_t harness_status = HARNESS_STATUS_NC;

    simple_watchdog_kick();
    if (main_loop_alive) {  // both this timer and the main loop have to run
      IWDG1->KR = 0xAAAAU;
      main_loop_alive = false;
    }

    // the relay is only driven once it is known which way around the harness is plugged in
    harness_tick();
    if ((harness.status != harness_status) && ((faults & PERMANENT_FAULTS) == 0U)) {
      harness_status = harness.status;
      can_set_orientation(harness.status == HARNESS_STATUS_FLIPPED);
      current_board->set_can_mode(CAN_MODE_NORMAL);
      set_intercepting(harness.status != HARNESS_STATUS_NC);
    }

    led_set(LED_GREEN, gateway.openpilot_seen);
    led_set(LED_RED, (faults != 0U) || !intercepting);
    led_set(LED_BLUE, false);  // on with every message
  }
}

int main(void) {
  init_interrupts(true);
  register_set(&(SCB->VTOR), (uint32_t)&g_pfnVectors, SCB_VTOR_TBLOFF_Msk);
  disable_interrupts();

  clock_init();
  peripherals_init();
  detect_board_type();
  led_init();
  adc_init(ADC1);
  print("\n**** WhiskersPilot radar gateway ****\nMCU UID: "); hexdump((const uint8_t *)UID_BASE, 12);

  // only the red panda can be put in the radar's wires
  assert_fatal(hw_type == HW_TYPE_RED_PANDA, "Not a red panda\n");

  current_board->init();
  current_board->set_can_mode(CAN_MODE_NORMAL);
  harness_init();
  enable_fpu();
  microsecond_timer_init();

  set_intercepting(false);  // the first tick starts it when a harness is connected
  current_board->enable_can_transceiver(1U, true);  // the car and the radar
  current_board->enable_can_transceiver(3U, true);

  simple_watchdog_init(FAULT_HEARTBEAT_LOOP_WATCHDOG, (3U * 1000000U / 8U));
  REGISTER_INTERRUPT(TICK_TIMER_IRQ, tick_handler, 10U, FAULT_INTERRUPT_RATE_TICK)
  tick_timer_init();
  usb_init();
  hardware_watchdog_init();
  enable_interrupts();

  while (true) {
    main_loop_alive = true;
    forget_old_messages();

    ENTER_CRITICAL();
    const bool hello = intercepting && gateway_hello_due(&gateway, microsecond_timer_get());
    CANPacket_t packet = {0};
    gateway_hello(&gateway, packet.data, microsecond_timer_get());
    EXIT_CRITICAL();
    if (hello) {
      packet.addr = GATEWAY_HELLO_ADDR;
      packet.bus = GATEWAY_BUS_CAR;
      packet.data_len_code = 8U;
      can_set_checksum(&packet);
      can_send(&packet, GATEWAY_BUS_CAR, true);
    }

    // nobody has to read the messages over USB: drop the oldest instead of filling up
    CANPacket_t oldest;
    while (can_slots_empty(&can_rx_q) < (CAN_RX_BUFFER_SIZE / 2U)) {
      (void)can_pop(&can_rx_q, &oldest);
    }
  }
  return 0;
}
