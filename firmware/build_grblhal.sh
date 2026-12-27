#!/usr/bin/env bash
# ============================================================================
# build_grblhal.sh - Build grblHAL for the ExtruH A3 pen plotter
#
#   Boards  : Raspberry Pi Pico (RP2040)  and  Raspberry Pi Pico 2 W (RP2350)
#   Drivers : TMC2209 on one shared single-wire UART (X = address 0, Y = address 1,
#             and an optional pen-lift stepper on Z = address 2)
#   Homing  : sensorless (StallGuard4). The DIAG pins are the X and Y limit inputs.
#   Result  : firmware/dist/extruh_grblhal_<board>.uf2
#
# The script gets the sources (pico-sdk and grblHAL/RP2040 with all plugins),
# writes my_machine.h and a pin map from docs/WIRING.md, then builds each board.
# It does not change anything outside its work folder and its output folder.
#
#   ./build_grblhal.sh                  # Build Pico and Pico 2 W
#   ./build_grblhal.sh -b pico2_w       # Build one board
#   ./build_grblhal.sh --help           # All options
#
# Flash:  hold BOOTSEL, plug in the USB cable, then run ./flash_pico2.sh <file.uf2>
#         (or copy the .uf2 file to the RPI-RP2 / RP2350 drive).
# ============================================================================
set -Eeuo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

# ----------------------------------------------------------------------------
# Pin map. These are the pins of docs/WIRING.md. Change them there and here.
#   STEP pins are the PIO block STEP_BASE .. STEP_BASE+2 (X, Y, Z).
#   DIR pins are the block DIR_BASE .. DIR_BASE+2 (X, Y, Z).
#   Z is the optional pen-lift stepper (a third driver). Without it the Z pins stay free.
#   There is no Z limit switch.
# ----------------------------------------------------------------------------
PIN_STEP_BASE=2     # X_STEP GP2, Y_STEP GP3, Z_STEP GP4 (pen-lift stepper, optional)
PIN_DIR_BASE=5      # X_DIR  GP5, Y_DIR  GP6, Z_DIR  GP7 (pen-lift stepper, optional)
PIN_ENABLE=14       # Shared active-low enable of all TMC2209
PIN_X_LIMIT=16      # DIAG of the X driver (10k pull-down to GND)
PIN_Y_LIMIT=17      # DIAG of the Y driver (10k pull-down to GND)
PIN_Z_LIMIT=18      # Not wired. The pin only has to exist for the Z axis.
PIN_PEN_PWM=15      # SG90 pen servo (spindle PWM)
PIN_SPINDLE_EN=19   # Not wired. The driver needs a spindle enable pin (M3/M5 switch it).
PIN_TMC_TX=8        # UART1 TX, through 1k to the shared PDN/UART line
PIN_TMC_RX=9        # UART1 RX, directly on the shared PDN/UART line
# --pen-28byj48: pen lift with a 28BYJ-48 motor on a ULN2003 board (IN1..IN4)
PIN_ULN_IN1=10
PIN_ULN_IN2=11
PIN_ULN_IN3=12
PIN_ULN_IN4=13

# ----------------------------------------------------------------------------
# Defaults
# ----------------------------------------------------------------------------
SDK_REF="2.1.1"                 # pico-sdk tag (the driver CMakeLists asks for 2.1.1)
DRIVER_REF=""                   # grblHAL/RP2040 branch, tag or commit. Empty = default branch
BOARDS="pico,pico2_w"
WORK_DIR="${SCRIPT_DIR}/.grblhal-build"
OUT_DIR="${SCRIPT_DIR}/dist"
JOBS=""
COREXY=1                        # The ExtruH is an H-Bot, so CoreXY kinematics are on
PEN_28BYJ48=0                   # 1 = add the plugin for a 28BYJ-48 pen motor
# Sleep mode ($SLP, $62=1) also starts by itself when M3 is on and nothing happens.
# grblHAL waits 5 minutes. That stops a job at a long pen change, so wait 24 hours.
SLEEP_MINUTES=1440
MOTOR_CURRENT=800               # mA RMS (default of $140/$141)
HOLD_PERCENT=50                 # Hold current in % (default of $210/$211)
PEN_CURRENT=400                 # mA RMS of the pen-lift stepper on Z (default of $142)
MICROSTEPS=256                  # Default of $150/$151. 256 = native TMC2209 resolution (MRES 0)
R_SENSE=110                     # mOhm. 110 = normal TMC2209 modules (BigTreeTech, Watterott)
STEALTHCHOP=1                   # StallGuard4 of the TMC2209 needs StealthChop
REFRESH=0
CLEAN=0
DRY_RUN=0

SDK_URL="https://github.com/raspberrypi/pico-sdk.git"
DRIVER_URL="https://github.com/grblHAL/RP2040.git"

# ----------------------------------------------------------------------------
# Helpers
# ----------------------------------------------------------------------------
if [[ -t 1 ]]; then
    C_BLUE=$'\033[1;34m'; C_YEL=$'\033[1;33m'; C_RED=$'\033[1;31m'; C_GRN=$'\033[1;32m'; C_OFF=$'\033[0m'
else
    C_BLUE=""; C_YEL=""; C_RED=""; C_GRN=""; C_OFF=""
fi
info() { printf '%s==>%s %s\n' "$C_BLUE" "$C_OFF" "$*"; }
warn() { printf '%sWARN:%s %s\n' "$C_YEL" "$C_OFF" "$*" >&2; }
die()  { printf '%sERROR:%s %s\n' "$C_RED" "$C_OFF" "$*" >&2; exit 1; }

# Run a command. With --dry-run only show it.
run() {
    if (( DRY_RUN )); then
        printf '    [dry-run] %s\n' "$*"
    else
        "$@"
    fi
}

usage() {
    cat <<EOF
Usage: $(basename "$0") [options]

Build grblHAL (RP2040 driver) with TMC2209 UART drivers and sensorless homing.

Boards:
  -b, --board LIST       Comma list or "all". Names: pico, pico_w, pico2, pico2_w
                         (default: ${BOARDS})

Folders:
  -o, --out DIR          Where the .uf2 files go      (default: ${OUT_DIR})
  -w, --work DIR         Sources and build folders    (default: ${WORK_DIR})

Sources:
      --sdk-ref REF      pico-sdk tag                 (default: ${SDK_REF})
      --driver-ref REF   grblHAL/RP2040 branch, tag or commit (default: newest)
      --refresh          Get the grblHAL sources again (new clone)

Machine:
      --corexy           CoreXY / H-Bot kinematics    (default: on)
      --no-corexy        Cartesian kinematics
      --current MA       Default motor current in mA RMS      (default: ${MOTOR_CURRENT})
      --hold PERCENT     Default hold current in percent      (default: ${HOLD_PERCENT})
      --pen-current MA   Default current of the pen-lift stepper (Z), mA RMS (default: ${PEN_CURRENT})
      --microsteps N     Default microsteps                   (default: ${MICROSTEPS})
      --rsense MOHM      Sense resistor of the TMC2209 module (default: ${R_SENSE})
      --stealthchop 0|1  1 = StealthChop (needed for StallGuard4) (default: ${STEALTHCHOP})
      --pen-28byj48      Pen lift with a 28BYJ-48 motor on a ULN2003 board (Z axis).
                         IN1..IN4 on GP${PIN_ULN_IN1}..GP${PIN_ULN_IN4}. The file name ends in _28byj48.

Other:
  -j, --jobs N          Parallel build jobs          (default: number of CPUs)
      --clean            Delete the build folders first
  -n, --dry-run          Show the commands. Do nothing.
  -h, --help             This text
EOF
}

is_uint() { [[ "$1" =~ ^[0-9]+$ ]]; }

need_arg() { [[ $# -ge 2 && -n "${2:-}" ]] || die "Option $1 needs a value."; }

# ----------------------------------------------------------------------------
# Arguments
# ----------------------------------------------------------------------------
while [[ $# -gt 0 ]]; do
    case "$1" in
        -b|--board)      need_arg "$@"; BOARDS="$2"; shift 2 ;;
        -o|--out)        need_arg "$@"; OUT_DIR="$2"; shift 2 ;;
        -w|--work)       need_arg "$@"; WORK_DIR="$2"; shift 2 ;;
        --sdk-ref)       need_arg "$@"; SDK_REF="$2"; shift 2 ;;
        --driver-ref)    need_arg "$@"; DRIVER_REF="$2"; shift 2 ;;
        --refresh)       REFRESH=1; shift ;;
        --pen-28byj48)   PEN_28BYJ48=1; shift ;;
        --corexy)        COREXY=1; shift ;;
        --no-corexy)     COREXY=0; shift ;;
        --current)       need_arg "$@"; MOTOR_CURRENT="$2"; shift 2 ;;
        --hold)          need_arg "$@"; HOLD_PERCENT="$2"; shift 2 ;;
        --pen-current)   need_arg "$@"; PEN_CURRENT="$2"; shift 2 ;;
        --microsteps)    need_arg "$@"; MICROSTEPS="$2"; shift 2 ;;
        --rsense)        need_arg "$@"; R_SENSE="$2"; shift 2 ;;
        --stealthchop)   need_arg "$@"; STEALTHCHOP="$2"; shift 2 ;;
        -j|--jobs)       need_arg "$@"; JOBS="$2"; shift 2 ;;
        --clean)         CLEAN=1; shift ;;
        -n|--dry-run)    DRY_RUN=1; shift ;;
        -h|--help)       usage; exit 0 ;;
        *)               usage >&2; die "Unknown option: $1" ;;
    esac
done

for pair in "current:${MOTOR_CURRENT}" "hold:${HOLD_PERCENT}" "pen-current:${PEN_CURRENT}" "microsteps:${MICROSTEPS}" "rsense:${R_SENSE}"; do
    is_uint "${pair#*:}" || die "--${pair%%:*} needs a whole number, not '${pair#*:}'."
done
(( MOTOR_CURRENT >= 100 && MOTOR_CURRENT <= 2000 )) || die "--current must be 100..2000 mA."
(( HOLD_PERCENT >= 5 && HOLD_PERCENT <= 100 ))      || die "--hold must be 5..100 percent."
(( PEN_CURRENT >= 50 && PEN_CURRENT <= 2000 ))      || die "--pen-current must be 50..2000 mA."
(( MICROSTEPS >= 1 && MICROSTEPS <= 256 && (MICROSTEPS & (MICROSTEPS - 1)) == 0 )) \
    || die "--microsteps must be 1, 2, 4, 8, 16, 32, 64, 128 or 256."
[[ "$STEALTHCHOP" == "0" || "$STEALTHCHOP" == "1" ]] || die "--stealthchop must be 0 or 1."

if [[ -z "$JOBS" ]]; then
    JOBS="$(nproc 2>/dev/null || sysctl -n hw.ncpu 2>/dev/null || echo 4)"
fi
is_uint "$JOBS" && (( JOBS >= 1 )) || die "--jobs needs a number of 1 or more."

# Board list -> array of valid SDK board names
BOARD_LIST=()
if [[ "$BOARDS" == "all" ]]; then
    BOARDS="pico,pico2_w"
fi
IFS=',' read -r -a _requested <<< "$BOARDS"
for b in "${_requested[@]}"; do
    case "$b" in
        pico|pico_w|pico2|pico2_w) BOARD_LIST+=("$b") ;;
        *) die "Unknown board '$b'. Use pico, pico_w, pico2 or pico2_w." ;;
    esac
done
(( ${#BOARD_LIST[@]} > 0 )) || die "No board selected."

SDK_DIR="${WORK_DIR}/pico-sdk"
DRIVER_DIR="${WORK_DIR}/RP2040"

# ----------------------------------------------------------------------------
# Tools
# ----------------------------------------------------------------------------
check_tools() {
    local missing=()
    local t
    for t in git cmake python3 arm-none-eabi-gcc arm-none-eabi-g++; do
        command -v "$t" >/dev/null 2>&1 || missing+=("$t")
    done
    if ! command -v ninja >/dev/null 2>&1 && ! command -v make >/dev/null 2>&1; then
        missing+=("ninja or make")
    fi
    if (( ${#missing[@]} > 0 )); then
        warn "Missing tools: ${missing[*]}"
        cat >&2 <<'EOF'

  Debian / Ubuntu / Raspberry Pi OS:
    sudo apt install git cmake ninja-build python3 build-essential pkg-config libusb-1.0-0-dev \
                     gcc-arm-none-eabi libnewlib-arm-none-eabi libstdc++-arm-none-eabi-newlib
  macOS (Homebrew):
    brew install git cmake ninja python pkg-config libusb picotool
    brew install --cask gcc-arm-embedded
EOF
        (( DRY_RUN )) && { warn "Dry run: go on anyway."; return 0; }
        exit 1
    fi

    # RP2350 builds need picotool. The SDK builds it from source if it is not installed.
    local needs_picotool=0 b
    for b in "${BOARD_LIST[@]}"; do [[ "$b" == pico2* ]] && needs_picotool=1; done
    if (( needs_picotool )) && ! command -v picotool >/dev/null 2>&1; then
        if ! pkg-config --exists libusb-1.0 2>/dev/null; then
            warn "picotool is not installed and libusb-1.0 was not found."
            warn "The SDK builds picotool for the Pico 2. Install libusb-1.0-0-dev (Debian) or libusb (Homebrew)."
        else
            info "picotool is not installed. The SDK will build it (this takes a minute)."
        fi
    fi
}

# ----------------------------------------------------------------------------
# Sources
# ----------------------------------------------------------------------------
# Get URL at REF into DIR (shallow) with all submodules.
fetch_repo() {
    local url="$1" dir="$2" ref="$3"
    run mkdir -p "$dir"
    run git -C "$dir" init -q
    run git -C "$dir" remote add origin "$url" 2>/dev/null || run git -C "$dir" remote set-url origin "$url"
    if [[ -n "$ref" ]]; then
        run git -C "$dir" fetch -q --depth 1 origin "$ref"
    else
        run git -C "$dir" fetch -q --depth 1 origin HEAD
    fi
    run git -C "$dir" checkout -q --force FETCH_HEAD
    run git -C "$dir" submodule update --init --recursive --depth 1 --jobs 4
}

get_sources() {
    run mkdir -p "$WORK_DIR"

    if [[ -f "${SDK_DIR}/pico_sdk_init.cmake" ]]; then
        info "pico-sdk ${SDK_REF}: found in ${SDK_DIR}"
    else
        info "pico-sdk ${SDK_REF}: download (about 200 MB, only the first time)"
        run rm -rf "$SDK_DIR"
        fetch_repo "$SDK_URL" "$SDK_DIR" "$SDK_REF"
    fi

    if (( REFRESH )) && [[ -d "$DRIVER_DIR" ]]; then
        info "grblHAL/RP2040: delete the old copy (--refresh)"
        run rm -rf "$DRIVER_DIR"
    fi
    if [[ -f "${DRIVER_DIR}/CMakeLists.txt" ]]; then
        info "grblHAL/RP2040: found in ${DRIVER_DIR} (use --refresh to get new sources)"
    else
        info "grblHAL/RP2040 ${DRIVER_REF:-(newest)}: download with plugins"
        run rm -rf "$DRIVER_DIR"
        fetch_repo "$DRIVER_URL" "$DRIVER_DIR" "$DRIVER_REF"
    fi
}

# ----------------------------------------------------------------------------
# Machine configuration: my_machine.h and the pin map
# ----------------------------------------------------------------------------
write_config() {
    local cfg="${DRIVER_DIR}/my_machine.h"
    local map="${DRIVER_DIR}/boards/my_machine_map.h"

    if (( DRY_RUN )); then
        info "Write ${cfg}"
        info "Write ${map}"
        return 0
    fi

    [[ -f "${cfg}.orig" ]] || cp "$cfg" "${cfg}.orig"

    # The driver CMakeLists removes PICO_BOARD from the cache at the end. When CMake
    # configures again by itself (during "cmake --build"), PICO_BOARD falls back to
    # "pico" and clashes with the cached PICO_PLATFORM of a Pico 2 build folder.
    # Keep PICO_BOARD in the cache, so each build folder keeps its own board.
    local cml="${DRIVER_DIR}/CMakeLists.txt"
    if grep -q '^[[:space:]]*unset(PICO_BOARD CACHE)' "$cml"; then
        [[ -f "${cml}.orig" ]] || cp "$cml" "${cml}.orig"
        grep -v '^[[:space:]]*unset(PICO_BOARD CACHE)' "${cml}.orig" > "$cml"
    fi

    cat > "$cfg" <<EOF
/*
 * my_machine.h - ExtruH A3 pen plotter
 * Written by firmware/build_grblhal.sh. Do not edit: the script writes it again.
 * The original file of the driver is my_machine.h.orig.
 */
#pragma once

#define BOARD_MY_MACHINE            // Pin map: boards/my_machine_map.h

#ifndef USB_SERIAL_CDC
#define USB_SERIAL_CDC          1   // Host link over native USB (Pi Zero W)
#endif

// --- TMC2209 on a shared single-wire UART (UART1, see the pin map) ---------
#define TRINAMIC_ENABLE         2209
#define TRINAMIC_UART_ENABLE    1
#define TMC_STEALTHCHOP         ${STEALTHCHOP}   // StallGuard4 of the TMC2209 works in StealthChop
#define TRINAMIC_DEFAULT_MICROSTEPS ${MICROSTEPS}
#define R_SENSE                 ${R_SENSE}  // mOhm

// Default motor currents. The settings \$140/\$141 (current) and \$210/\$211 (hold) change them later.
#define TMC_X_CURRENT           ${MOTOR_CURRENT}
#define TMC_Y_CURRENT           ${MOTOR_CURRENT}
#define TMC_X_HOLD_CURRENT_PCT  ${HOLD_PERCENT}
#define TMC_Y_HOLD_CURRENT_PCT  ${HOLD_PERCENT}
// The pen-lift stepper is the Z axis. A servo build does not use it. \$142 changes the current later.
#define TMC_Z_CURRENT           ${PEN_CURRENT}
#define TMC_Z_HOLD_CURRENT_PCT  ${HOLD_PERCENT}

// Sensorless homing needs no more options here: turn it on with \$339=3 (X and Y)
// and set the StallGuard thresholds with \$200/\$201 (fast) and \$220/\$221 (slow).

// COREXY is not set here. The core files of grblHAL do not read this file, so the
// build script passes -DCOREXY=${COREXY} to the compiler for all files.

// The pen servo is a PWM spindle without a direction pin. A pen-lift stepper does not
// use it: it is the Z axis (G0 Z0 = pen up, G0 Z-3 = pen down). Both can be in one build.
#define SPINDLE0_ENABLE         SPINDLE_PWM0_NODIR

// Nothing is wired to these inputs
#define PROBE_ENABLE            0
#define CONTROL_ENABLE          0
EOF

    cat > "$map" <<EOF
/*
 * my_machine_map.h - ExtruH A3 pen plotter, Pico / Pico 2 (W)
 * Written by firmware/build_grblhal.sh. Pins are from docs/WIRING.md.
 */
#if N_ABC_MOTORS
#error "Axis configuration is not supported!"
#endif

#if TRINAMIC_ENABLE != 2209 || !TRINAMIC_UART_ENABLE
#error "This pin map needs TRINAMIC_ENABLE 2209 with TRINAMIC_UART_ENABLE 1."
#endif

#define BOARD_NAME "ExtruH A3 plotter"

// TMC2209 single-wire UART bus (UART1)
#define SERIAL1_PORT            1
#define UART_1_TX_PIN           ${PIN_TMC_TX}
#define UART_1_RX_PIN           ${PIN_TMC_RX}

// Step pulses. X, Y, Z use ${PIN_STEP_BASE}, $((PIN_STEP_BASE + 1)), $((PIN_STEP_BASE + 2)) (PIO state machine)
#define STEP_PORT               GPIO_PIO
#define STEP_PINS_BASE          ${PIN_STEP_BASE}

// Directions. X, Y, Z use ${PIN_DIR_BASE}, $((PIN_DIR_BASE + 1)), $((PIN_DIR_BASE + 2))
#define DIRECTION_PORT          GPIO_OUTPUT
#define X_DIRECTION_PIN         ${PIN_DIR_BASE}
#define Y_DIRECTION_PIN         $((PIN_DIR_BASE + 1))
#define Z_DIRECTION_PIN         $((PIN_DIR_BASE + 2))
#define DIRECTION_OUTMODE       GPIO_SHIFT${PIN_DIR_BASE}

// Shared enable of all drivers (active low)
#define ENABLE_PORT             GPIO_OUTPUT
#define STEPPERS_ENABLE_PIN     ${PIN_ENABLE}

// DIAG outputs of the TMC2209 are the limit inputs (sensorless homing)
#define X_LIMIT_PIN             ${PIN_X_LIMIT}
#define Y_LIMIT_PIN             ${PIN_Y_LIMIT}
#define Z_LIMIT_PIN             ${PIN_Z_LIMIT}
#define LIMIT_INMODE            GPIO_MAP

// Pen servo on the spindle PWM output
#define AUXOUTPUT0_PORT         GPIO_OUTPUT
#define AUXOUTPUT0_PIN          ${PIN_PEN_PWM}

// The driver code needs a spindle enable pin too. Nothing is wired to it.
#define AUXOUTPUT1_PORT         GPIO_OUTPUT
#define AUXOUTPUT1_PIN          ${PIN_SPINDLE_EN}

#if DRIVER_SPINDLE_ENABLE
#define SPINDLE_PORT            GPIO_OUTPUT
#endif
#if DRIVER_SPINDLE_ENABLE & SPINDLE_ENA
#define SPINDLE_ENABLE_PIN      AUXOUTPUT1_PIN
#endif
#if DRIVER_SPINDLE_ENABLE & SPINDLE_PWM
#define SPINDLE_PWM_PIN         AUXOUTPUT0_PIN
#endif
EOF
}

# ----------------------------------------------------------------------------
# The plugin of the 28BYJ-48 pen motor (my_plugin.c of the driver)
# ----------------------------------------------------------------------------
write_plugin() {
    local src="${SCRIPT_DIR}/plugins/uln2003_pen/my_plugin.c"
    (( PEN_28BYJ48 )) || return 0
    [[ -f "$src" ]] || die "Plugin not found: ${src}"
    info "Add the 28BYJ-48 pen plugin"
    run cp "$src" "${DRIVER_DIR}/my_plugin.c"
}

# ----------------------------------------------------------------------------
# Build
# ----------------------------------------------------------------------------
build_board() {
    local board="$1"
    local suffix="" plugin="OFF" pins=""
    if (( PEN_28BYJ48 )); then
        suffix="_28byj48"
        plugin="ON"
        pins="ULN_IN1_PIN=${PIN_ULN_IN1} ULN_IN2_PIN=${PIN_ULN_IN2} ULN_IN3_PIN=${PIN_ULN_IN3} ULN_IN4_PIN=${PIN_ULN_IN4}"
    fi
    local bdir="${WORK_DIR}/build-${board}${suffix}"
    local out="${OUT_DIR}/extruh_grblhal_${board}${suffix}.uf2"
    local generator=()

    info "Build ${board}"
    if (( CLEAN )); then
        run rm -rf "$bdir"
    fi
    command -v ninja >/dev/null 2>&1 && generator=(-G Ninja)

    # The core of grblHAL does not read my_machine.h, so the kinematics option goes
    # to the compiler for every file. A CMake include file does this. (Setting
    # CMAKE_C_FLAGS would remove the CPU flags of the Pico SDK.)
    local options_cmake="${WORK_DIR}/extruh_options.cmake"
    if (( ! DRY_RUN )); then
        mkdir -p "$WORK_DIR"
        cat > "$options_cmake" <<EOF
# Made by build_grblhal.sh
if(PROJECT_NAME STREQUAL CMAKE_PROJECT_NAME)
    add_compile_definitions(COREXY=${COREXY} SLEEP_DURATION=${SLEEP_MINUTES}.0f ${pins})
endif()
EOF
    fi

    run cmake -S "$DRIVER_DIR" -B "$bdir" \
        ${generator[@]+"${generator[@]}"} \
        -DCMAKE_BUILD_TYPE=Release \
        -DCMAKE_PROJECT_INCLUDE="$options_cmake" \
        -DPICO_SDK_PATH="$SDK_DIR" \
        -DPICO_BOARD="$board" \
        -DAddMyPlugin="$plugin"
    run cmake --build "$bdir" --parallel "$JOBS"

    if (( DRY_RUN )); then
        info "Copy ${bdir}/grblHAL.uf2 to ${out}"
        return 0
    fi

    [[ -f "${bdir}/grblHAL.uf2" ]] || die "Build of ${board} made no grblHAL.uf2."
    verify_features "${bdir}/grblHAL.elf" "$board"
    mkdir -p "$OUT_DIR"
    cp "${bdir}/grblHAL.uf2" "$out"
    printf '    %s%s%s  (%s bytes)\n' "$C_GRN" "$out" "$C_OFF" "$(wc -c < "$out" | tr -d ' ')"
}

# Look for the text of the TMC2209 settings in the firmware. If they are there, the
# Trinamic plugin and the sensorless homing settings are in the build.
verify_features() {
    local elf="$1" board="$2" text missing=()
    [[ -f "$elf" ]] || { warn "No ELF file to check for ${board}."; return 0; }
    for text in "Sensorless homing" "StallGuard4 fast threshold" "Trinamic driver"; do
        grep -a -q -- "$text" "$elf" || missing+=("$text")
    done
    if (( ${#missing[@]} > 0 )); then
        die "${board}: the firmware has no '${missing[*]}'. The Trinamic plugin is not in the build."
    fi
    info "${board}: TMC2209 and sensorless homing settings are in the firmware"
    if (( PEN_28BYJ48 )); then
        grep -a -q -- "ULN2003 pen" "$elf" || die "${board}: the 28BYJ-48 pen plugin is not in the firmware."
        info "${board}: the 28BYJ-48 pen plugin is in the firmware"
    fi

    # With CoreXY on, the kinematics code (corexy_init) must be in the firmware.
    if (( COREXY )) && command -v arm-none-eabi-nm >/dev/null 2>&1; then
        local symbols
        symbols="$(arm-none-eabi-nm "$elf" 2>/dev/null || true)"
        grep -q ' corexy_init$' <<<"$symbols" \
            || die "${board}: COREXY is on, but the firmware has no CoreXY code."
        info "${board}: CoreXY kinematics are in the firmware"
    fi
}

write_build_info() {
    local info_file="${OUT_DIR}/BUILD_INFO.txt"
    if (( DRY_RUN )); then info "Write ${info_file}"; return 0; fi
    mkdir -p "$OUT_DIR"
    {
        echo "ExtruH grblHAL build"
        echo "Date         : $(date -u '+%Y-%m-%d %H:%M:%S UTC')"
        echo "Boards       : ${BOARD_LIST[*]}"
        echo "pico-sdk     : ${SDK_REF} ($(git -C "$SDK_DIR" rev-parse --short HEAD 2>/dev/null || echo '?'))"
        echo "grblHAL/RP2040: $(git -C "$DRIVER_DIR" rev-parse --short HEAD 2>/dev/null || echo '?')"
        echo "Options      : TMC2209 UART, sensorless homing, COREXY=${COREXY}, StealthChop=${STEALTHCHOP}"
        echo "Defaults     : ${MOTOR_CURRENT} mA, hold ${HOLD_PERCENT}%, 1/${MICROSTEPS} microsteps, R_SENSE ${R_SENSE} mOhm, pen stepper (Z) ${PEN_CURRENT} mA"
        echo "Pins         : STEP ${PIN_STEP_BASE}/$((PIN_STEP_BASE + 1))/$((PIN_STEP_BASE + 2)), DIR ${PIN_DIR_BASE}/$((PIN_DIR_BASE + 1))/$((PIN_DIR_BASE + 2)), EN ${PIN_ENABLE}, DIAG ${PIN_X_LIMIT}/${PIN_Y_LIMIT}, PWM ${PIN_PEN_PWM}, TMC UART TX ${PIN_TMC_TX} RX ${PIN_TMC_RX}"
        echo
        echo "Source versions (git submodule status):"
        git -C "$DRIVER_DIR" submodule status 2>/dev/null | sed 's/^/  /' || true
    } > "$info_file"
}

# ----------------------------------------------------------------------------
# Main
# ----------------------------------------------------------------------------
info "ExtruH grblHAL build: ${BOARD_LIST[*]}"
check_tools
get_sources
write_config
write_plugin
for board in "${BOARD_LIST[@]}"; do
    build_board "$board"
done
write_build_info

info "Done. Files in ${OUT_DIR}:"
if (( ! DRY_RUN )); then ls -1 "$OUT_DIR"/*.uf2; fi
cat <<'EOF'

Next steps:
  1. Flash:   hold BOOTSEL, plug in USB, then  ./flash_pico2.sh dist/extruh_grblhal_<board>.uf2
  2. Settings: ../scripts/push_grbl_config.sh   (or send firmware/extruh_a3_grblhal.gcode)
     With a pen-lift stepper on Z:  ../scripts/push_grbl_config.sh --pen-stepper
     With a 28BYJ-48 pen motor:     ../scripts/push_grbl_config.sh --pen-28byj48
  3. Check the settings with $$  - sensorless homing is $339, StallGuard thresholds are
     $200/$201 (fast) and $220/$221 (slow), hold current is $210/$211.
EOF
