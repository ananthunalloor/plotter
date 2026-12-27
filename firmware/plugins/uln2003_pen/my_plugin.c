/*
 * my_plugin.c - grblHAL plugin of the ExtruH plotter: pen lift with a 28BYJ-48
 * motor on a ULN2003 board (Raspberry Pi Pico / Pico 2).
 *
 * The motor is the Z axis. grblHAL plans it like any Z motor. This plugin moves the
 * four coil pins one half step for each Z step. The Z STEP and DIR pins still work,
 * with nothing connected to them.
 *
 * firmware/build_grblhal.sh --pen-28byj48 copies this file into the driver sources
 * and sets the pins ULN_IN1_PIN .. ULN_IN4_PIN.
 *
 * Settings: firmware/extruh_pen_28byj48.gcode. $3 bit 2 turns the motor the other way.
 */

#include "driver.h"

#include "grbl/hal.h"
#include "grbl/report.h"

#include "pico.h"
#include "hardware/gpio.h"

#if !defined(ULN_IN1_PIN) || !defined(ULN_IN2_PIN) || !defined(ULN_IN3_PIN) || !defined(ULN_IN4_PIN)
#error "Set ULN_IN1_PIN .. ULN_IN4_PIN (build_grblhal.sh --pen-28byj48 does it)."
#endif

#define ULN_IDLE_MS 100 // Coils off this long after the last step, when the machine is idle

#define IN1 (1u << ULN_IN1_PIN)
#define IN2 (1u << ULN_IN2_PIN)
#define IN3 (1u << ULN_IN3_PIN)
#define IN4 (1u << ULN_IN4_PIN)
#define ULN_MASK (IN1 | IN2 | IN3 | IN4)

// Half steps. Not const: the table must be in RAM for the step interrupt.
static uint32_t coils[8] = { IN1, IN1 | IN2, IN2, IN2 | IN3, IN3, IN3 | IN4, IN4, IN4 | IN1 };

static uint8_t phase = 0;
static volatile bool stepped = false, energized = false;
static uint32_t last_step_ms = 0;

static stepper_pulse_start_ptr driver_pulse_start;
static on_execute_realtime_ptr on_execute_realtime;
static on_report_options_ptr on_report_options;

// Step interrupt
static void __not_in_flash_func(uln_pulse_start)(stepper_t *stepper)
{
    if(stepper->step_out.z) {
        // dir_out.z set = negative Z. $3 bit 2 turns the motor the other way.
        bool forward = !stepper->dir_out.z != !!settings.steppers.dir_invert.z;
        phase = (phase + (forward ? 1 : 7)) & 7;
        gpio_put_masked(ULN_MASK, coils[phase]);
        stepped = energized = true;
    }

    driver_pulse_start(stepper);
}

static void coils_off(void)
{
    energized = false;
    gpio_put_masked(ULN_MASK, 0);
}

// Main loop: the gear holds the pen, so the coils can be off when nothing moves
static void uln_execute_realtime(sys_state_t state)
{
    on_execute_realtime(state);

    if(stepped) {
        stepped = false;
        last_step_ms = hal.get_elapsed_ticks();
    } else if(energized) {
        if(state == STATE_SLEEP)
            coils_off();                        // $SLP releases all motors
        else if((state == STATE_IDLE || (state & (STATE_ALARM|STATE_ESTOP))) &&
                 hal.get_elapsed_ticks() - last_step_ms > ULN_IDLE_MS)
            coils_off();
    }
}

static void uln_report_options(bool newopt)
{
    on_report_options(newopt);

    if(!newopt)
        report_plugin("ULN2003 pen", "0.01");
}

void my_plugin_init(void)
{
    gpio_init_mask(ULN_MASK);
    gpio_set_dir_out_masked(ULN_MASK);
    gpio_put_masked(ULN_MASK, 0);

    driver_pulse_start = hal.stepper.pulse_start;
    hal.stepper.pulse_start = uln_pulse_start;

    on_execute_realtime = grbl.on_execute_realtime;
    grbl.on_execute_realtime = uln_execute_realtime;

    on_report_options = grbl.on_report_options;
    grbl.on_report_options = uln_report_options;
}
