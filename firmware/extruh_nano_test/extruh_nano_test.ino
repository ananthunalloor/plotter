/*
 * ExtruH A3 Pen Plotter — Arduino Nano + CNC Shield V4.0 + A4988 Test Firmware
 * Serial: 115200 baud, subset of the grbl 1.1 / grblHAL protocol.
 *
 * Assumptions:
 *  - Head is at the physical (0, 0) corner on power-up / board reset.
 *  - Soft safety limits clamp all motion to [0..MAX_X] and [0..MAX_Y] (machine coordinates).
 *  - No library is necessary. Files of this sketch: motion.h (queue, look-ahead,
 *    step timer) and pen_servo.h (servo pulses).
 *  - The board answers "ok" when a move is in the queue, not when it ends (like grbl).
 *    It does not stop between two lines. It slows down only for corners.
 *  - No G2/G3 arcs.
 *  - Pen lift: an SG90 servo (M3 / M5) or, with PEN_LIFT_STEPPER 1, a stepper motor
 *    on the Z socket of the shield. The stepper takes M3 / M5 and also Z moves.
 *
 * The pen stepper can also be a small 28BYJ-48 with a ULN2003 board
 * (PEN_STEPPER_ULN2003 1). It does not use the Z socket.
 *
 * Release the motors ($SLP), like grbl 1.1:
 *  - $SLP sets the enable pin high. The motors have no current, and you can move the
 *    carriage by hand. The pen stepper (Z) is released too: it shares the enable pin.
 *    The status shows "Sleep". G-code and jogs give error:9.
 *  - Ctrl-X (soft reset) wakes the board. The status shows "Alarm" then: the position
 *    is not safe after a hand move.
 *  - In Alarm, $X unlocks the board and keeps the position (you did not move the head).
 *    $H does not move the head. It takes the head as X0 Y0 (move it to the corner first).
 */

// ===================== USER CONFIGURATION =====================
#define COREXY_KINEMATICS 1     // 1 = H-Bot / CoreXY (ExtruH), 0 = Standard Cartesian X/Y

// CHECK YOUR SHIELD: many Nano CNC Shield V4 clones have STEP and DIR swapped.
// Motors only tick / buzz / hardly move  ->  change this value.
#define SHIELD_STEP_DIR_SWAPPED 1   // 0 = STEP on D2/D3, 1 = STEP on D5/D6

// CHECK YOUR SHIELD: on many V4 boards the microstep jumpers do NOT work (full step).
// Test: send "G91 G1 X10 F600". If the head moves 160 mm, set MICROSTEPS to 1.
#define MICROSTEPS        8
#define STEPS_PER_MM      (200.0f * MICROSTEPS / (20 * 2.0f)) // 1.8 deg motor, 20T GT2

#define MAX_X_MM          420.0f // A3 safety limit X (mm)
#define MAX_Y_MM          297.0f // A3 safety limit Y (mm)
#define DEFAULT_FEED_MM   2500.0f
#define MAX_FEED_MM       4500.0f
#define ACCELERATION      200.0f  // mm/s^2. Lower = softer start and stop
#define MAX_STEP_RATE     8000.0f // Steps/s limit of the step timer on a 16 MHz Nano
// Corners: a larger value goes faster around a corner and shakes the frame more
#define JUNCTION_DEVIATION_MM 0.05f
#define PEN_SETTLE_MS     150    // Time for the servo to move

// ---- Pen lift: SG90 servo (default) or a stepper motor on the Z socket ----
#define PEN_LIFT_STEPPER  1     // 0 = SG90 servo on D11, 1 = stepper motor on the Z socket
// With PEN_LIFT_STEPPER 1, choose the motor:
//   0 = bipolar motor with a driver in the Z socket
//   1 = 28BYJ-48 (5 V) with a ULN2003 board on four free pins of the Nano
#define PEN_STEPPER_ULN2003 0
// Stepper pen lift. Z = 0 is "pen up". Down is a negative Z (0 to -PEN_MAX_MM).
// The pen MUST be up when the Nano starts: the Nano takes this position as Z = 0.
#if PEN_STEPPER_ULN2003
  // ULN2003 IN1..IN4. Use any free pins: A0..A5, 9, 10, 12, 13 (not 11 = servo pin)
  #define ULN_IN1           A0
  #define ULN_IN2           A1
  #define ULN_IN3           A2
  #define ULN_IN4           A3
  // Pen travel for one turn of the output shaft. It depends on your pen mechanism.
  // Start with a large value: then a wrong value moves the pen too little, not too far.
  // Calibrate: send "G0 Z-3", measure the travel, new value = old value x travel / 3.
  #define ULN_MM_PER_TURN   30.0f
  #define ULN_STEP_RATE     800.0f  // Half steps/s. Lower it if the motor hums and does not turn
  #define ULN_HOLD          0       // 0 = coils off when idle (cool motor), 1 = always on
  #define PEN_STEPS_PER_MM  (4096.0f / ULN_MM_PER_TURN) // Half steps, 1:64 gear
  #define PEN_FEED_MM       (ULN_STEP_RATE * 60.0f / PEN_STEPS_PER_MM) // mm/min
  #define PEN_ACCEL         (4000.0f / PEN_STEPS_PER_MM)               // mm/s^2
#else
  #define PEN_MICROSTEPS    1     // Microstep jumpers of the Z driver. Like MICROSTEPS, they may not work (1)
  #define PEN_MM_PER_TURN   3.0f  // Pen travel for one turn of the motor (T8 lead screw: 8 mm)
  #define PEN_STEPS_PER_MM  (200.0f * PEN_MICROSTEPS / PEN_MM_PER_TURN) // 1.8 deg motor
  #define PEN_FEED_MM       150.0f // Pen speed (mm/min). Keep it below MAX_STEP_RATE
  #define PEN_ACCEL         100.0f // Pen acceleration (mm/s^2)
#endif
#define PEN_DOWN_MM       3.0f  // Pen travel from up to down (for M3 S below the midpoint)
#define PEN_MAX_MM        5.0f // Z limit. The pen motor can go from 0 down to -PEN_MAX_MM
#define PEN_DIR_INVERT    0     // 1 = turn the pen motor the other way
#define PEN_STEPPER_SETTLE_MS 30 // Short wait after a pen move
#if PEN_STEPPER_ULN2003 && !PEN_LIFT_STEPPER
  #error "PEN_STEPPER_ULN2003 needs PEN_LIFT_STEPPER 1"
#endif

// Arduino Nano CNC Shield V4.0 Pinout
#if SHIELD_STEP_DIR_SWAPPED
  #define PIN_X_STEP      5
  #define PIN_X_DIR       2
  #define PIN_Y_STEP      6
  #define PIN_Y_DIR       3
  #define PIN_Z_STEP      7     // Z socket (pen lift stepper)
  #define PIN_Z_DIR       4
#else
  #define PIN_X_STEP      2     // Motor A STEP
  #define PIN_X_DIR       5     // Motor A DIR
  #define PIN_Y_STEP      3     // Motor B STEP
  #define PIN_Y_DIR       6     // Motor B DIR
  #define PIN_Z_STEP      4     // Pen lift STEP
  #define PIN_Z_DIR       7     // Pen lift DIR
#endif
#define PIN_ENABLE        8     // Active LOW stepper enable
#define PIN_SERVO         11    // SG90 Pen Lift (D11)

// SG90 Servo mapping: M3 S below the midpoint = pen down, else pen up
#define SERVO_UP_S        120
#define SERVO_DOWN_S      40
#define SERVO_UP_DEG      95    // Pen lifted angle
#define SERVO_DOWN_DEG    45    // Pen touching paper angle
// ==============================================================

#define RX_SIZE           128
#define LINE_SIZE         96

#include "motion.h"
#if !PEN_LIFT_STEPPER
#include "pen_servo.h"
#endif

// Machine state
float curX = 0.0f, curY = 0.0f;   // Machine position at the end of the queue (mm)
float offX = 0.0f, offY = 0.0f;   // G92 offset: work = machine - offset
float offZ = 0.0f;                // Same for Z (pen stepper). A soft reset keeps it
long  planA = 0, planB = 0, planZ = 0;   // Motor steps at the end of the queue
float feedRate   = DEFAULT_FEED_MM;
float unitScale  = 1.0f;          // 1 = mm (G21), 25.4 = inch (G20)
uint8_t motionMode = 0;           // Modal G0 / G1
bool  absMode = true;
bool  penDown = false;
bool  isPaused = false;
bool  abortRequested = false;
bool  jogCancel = false;
uint8_t jogSkip = 0;              // Bytes in rxq that came before a jog cancel
bool  oldByte = false;            // The byte in work came before a jog cancel
bool  sleeping = false;           // $SLP: the motors are released
bool  alarmLock = false;          // After a wake-up: G-code is locked until $X or $H
const char* machineState = "Idle";

// Serial input queue (holds G-code that arrives while the machine moves)
char    rxq[RX_SIZE];
uint8_t rxHead = 0, rxTail = 0;

// Line assembly
char    lineBuf[LINE_SIZE];
uint8_t lineIdx = 0;
bool    lineOverflow = false;
bool    inParen = false;
bool    inSemi = false;
bool    lastWasCR = false;

// ---------------------- Position helpers ----------------------
// Where the motors are now (the queue can be ahead of this)
void readSteps(long &a, long &b, long &z) {
  noInterrupts();
  a = posA;
  b = posB;
  z = posZ;
  interrupts();
}

void stepsToXY(long a, long b, float &x, float &y) {
#if COREXY_KINEMATICS
  x = (a + b) / (2.0f * STEPS_PER_MM);
  y = (a - b) / (2.0f * STEPS_PER_MM);
#else
  x = a / STEPS_PER_MM;
  y = b / STEPS_PER_MM;
#endif
}

// Pen stepper position at the end of the queue (machine Z, mm). Always 0 with a servo.
float penZmm() {
  return planZ / PEN_STEPS_PER_MM;
}

// The queue was dropped: the end of the queue is where the motors are
void takeMotorPosition() {
  readSteps(planA, planB, planZ);
  stepsToXY(planA, planB, curX, curY);
}

// ---------------------- Serial handling -----------------------
void sendStatus() {
  long a, b, z;
  float x, y;
  readSteps(a, b, z);
  stepsToXY(a, b, x, y);
  Serial.print('<');
  if (isPaused) Serial.print("Hold");
  else if (motionPending()) Serial.print(jogQueued() ? "Jog" : "Run");
  else Serial.print(machineState);
  Serial.print("|MPos:");
  Serial.print(x, 3);
  Serial.print(',');
  Serial.print(y, 3);
  Serial.print(',');
  Serial.print(z / PEN_STEPS_PER_MM, 3);
  Serial.print("|WCO:");
  Serial.print(offX, 3);
  Serial.print(',');
  Serial.print(offY, 3);
  Serial.print(',');
  Serial.print(offZ, 3);
  Serial.print(">\n");
}

bool isRealtime(int c) {
  return c == '?' || c == '!' || c == '~' || c == 0x18 || c >= 0x80;
}

void softReset() {
  abortRequested = true;
  isPaused = false;
  jogCancel = false;
  flushMotion();                        // Stop at once and drop the queue
  takeMotorPosition();
#if PEN_LIFT_STEPPER
  queuePen(offZ, 0);                    // Lift the pen. The queue is empty: no wait
#else
  servoWrite(SERVO_UP_DEG);
#endif
  penDown = false;

  // Drop all pending input
  rxTail = rxHead;
  jogSkip = 0;
  lineIdx = 0;
  lineOverflow = inParen = inSemi = false;

  // Restore default modes
  offX = offY = 0.0f;
  absMode = true;
  motionMode = 0;
  unitScale = 1.0f;
  feedRate = DEFAULT_FEED_MM;
  if (sleeping) {                       // A soft reset wakes the board
    sleeping = false;
    alarmLock = true;                   // The head may have moved: lock G-code
    digitalWrite(PIN_ENABLE, LOW);
  }
  machineState = alarmLock ? "Alarm" : "Idle";

  Serial.println("\r\nGrbl 1.1h ['$' for help]");
}

// Call this often. Realtime bytes act at once; all other bytes are queued.
void pollSerial() {
  if (jogCancel && !qRunning) {         // The jog has stopped: drop the rest of it
    flushMotion();
    takeMotorPosition();
    jogCancel = false;
  }
  while (Serial.available() > 0) {
    int c = Serial.peek();
    if (isRealtime(c)) {
      Serial.read();
      if (c == '?') {
        sendStatus();
      } else if (c == '!') {
        isPaused = true;
        holdRequest = true;             // The motors slow down and stop
      } else if (c == '~') {
        isPaused = false;
        if (!jogCancel) {
          holdRequest = false;
          replanCurrent();
          startMotion();
        }
      } else if (c == 0x18) {
        softReset();
      } else if (c == 0x85 && jogQueued()) {
        jogCancel = true;
        // Jog lines that are already here must not run. They still get "ok".
        jogSkip = (uint8_t)(rxHead + RX_SIZE - rxTail) % RX_SIZE;
        isPaused = false;
        holdRequest = true;
      }
      continue;
    }
    uint8_t next = (rxHead + 1) % RX_SIZE;
    if (next == rxTail) break;          // Queue full: leave byte in UART buffer
    rxq[rxHead] = (char)Serial.read();
    rxHead = next;
  }
}

void waitMs(unsigned long ms) {
  unsigned long t0 = millis();
  while (millis() - t0 < ms && !abortRequested) pollSerial();
}

void waitWhilePaused() {
  while (isPaused && !abortRequested) pollSerial();
}

// Wait until all moves in the queue are done
void syncMotion() {
  while ((motionPending() || jogCancel) && !abortRequested) pollSerial();
}

// --------------------------- Motion ---------------------------
// Wait for a free place in the queue. Return false after a soft reset.
bool waitForRoom() {
  while (queueFull() && !abortRequested) pollSerial();
  return !abortRequested;
}

#if PEN_LIFT_STEPPER
// Put a pen move (machine Z, mm) in the queue. Return true if the pen must move.
bool queuePen(float zMm, uint8_t flags) {
  zMm = constrain(zMm, -PEN_MAX_MM, 0.0f);
  long target = lroundf(zMm * PEN_STEPS_PER_MM);
  long dZ = target - planZ;
  if (dZ == 0) return false;
  planZ = target;
  addBlock(0, 0, dZ, labs(dZ) / PEN_STEPS_PER_MM, PEN_FEED_MM / 60.0f, PEN_ACCEL,
           0.0f, 0.0f, flags);
  return true;
}

// Move the pen after the moves in the queue. Wait until it is there.
bool movePenTo(float zMm, uint8_t flags) {
  syncMotion();
  if (abortRequested || !queuePen(zMm, flags)) return false;
  syncMotion();
  return true;
}
#endif

void setPenByS(float sVal) {
  bool down = sVal < ((SERVO_UP_S + SERVO_DOWN_S) * 0.5f);
#if PEN_LIFT_STEPPER
  penDown = down;                       // Always move: the pen can be at any Z
  if (movePenTo(offZ - (down ? PEN_DOWN_MM : 0.0f), 0)) waitMs(PEN_STEPPER_SETTLE_MS);
#else
  if (down == penDown) return;
  syncMotion();                         // The pen moves after the lines before it
  if (abortRequested) return;
  penDown = down;
  servoWrite(down ? SERVO_DOWN_DEG : SERVO_UP_DEG);
  waitMs(PEN_SETTLE_MS);                // Do not draw while the pen still moves
#endif
}

// Put a line in the queue. Target in machine coordinates (mm), feed in mm/min.
void moveTo(float targetX, float targetY, float fRate, uint8_t flags) {
  // Enforce soft safety limits
  targetX = constrain(targetX, 0.0f, MAX_X_MM);
  targetY = constrain(targetY, 0.0f, MAX_Y_MM);

  if (fRate <= 0.0f) fRate = feedRate;
  if (fRate > MAX_FEED_MM) fRate = MAX_FEED_MM;

  uint8_t before = flushCount;
  if (!waitForRoom()) return;
  if ((flags & BLOCK_JOG) && before != flushCount) return;   // The jog was cancelled

#if COREXY_KINEMATICS
  long targetA = lroundf((targetX + targetY) * STEPS_PER_MM);
  long targetB = lroundf((targetX - targetY) * STEPS_PER_MM);
#else
  long targetA = lroundf(targetX * STEPS_PER_MM);
  long targetB = lroundf(targetY * STEPS_PER_MM);
#endif

  float dx = targetX - curX;
  float dy = targetY - curY;
  curX = targetX;
  curY = targetY;
  long dA = targetA - planA;
  long dB = targetB - planB;
  if (dA == 0 && dB == 0) return;
  planA = targetA;
  planB = targetB;
  float dist = max(sqrtf(dx * dx + dy * dy), 1.0f / STEPS_PER_MM);
  addBlock(dA, dB, 0, dist, fRate / 60.0f, ACCELERATION, dx / dist, dy / dist,
           BLOCK_XY | flags);
}

// --------------------------- G-code ---------------------------
// Runs one G-code block. Returns 0 (ok) or a grbl error number.
uint8_t runGcode(const char* p, bool isJog) {
  bool  hasX = false, hasY = false, hasZ = false;
  float x = 0.0f, y = 0.0f, z = 0.0f, f = 0.0f, pSec = 0.0f, sVal = SERVO_UP_S;
  int   lWord = 0;
  bool  rel = !absMode;
  float scale = unitScale;
  uint8_t mode = motionMode;
  bool  dwell = false, setOffset = false, setG10 = false, clearOffset = false;
  bool  penCmd = false, penUp = false;

  // 1. Read every word on the line before any action
  while (*p) {
    char letter = *p++;
    if (letter == '%') continue;
    if (letter < 'A' || letter > 'Z') return 1;   // Expected command letter
    char* end;
    float v = strtod(p, &end);
    if (end == p || !isfinite(v)) return 2;       // Bad number, NAN or INF
    p = end;

    switch (letter) {
      case 'G':
        switch ((int)lroundf(v * 10)) {
          case 0:   mode = 0; break;
          case 10:  mode = 1; break;
          case 40:  dwell = true; break;
          case 100: setG10 = true; break;
          case 200: scale = 25.4f; break;
          case 210: scale = 1.0f; break;
          case 900: rel = false; break;
          case 910: rel = true; break;
          case 920: setOffset = true; break;
          case 921: clearOffset = true; break;
          case 170: case 400: case 490: case 540:
          case 610: case 800: case 940: break;    // Harmless: ignore
          default:  return 20;                    // Unsupported (G2, G3, G28...)
        }
        break;
      case 'M':
        if ((int)v == 3) penCmd = true;
        if ((int)v == 5 || (int)v == 2 || (int)v == 30) penUp = true;
        break;
      case 'X': x = v; hasX = true; break;
      case 'Y': y = v; hasY = true; break;
#if PEN_LIFT_STEPPER
      case 'Z': z = v; hasZ = true; break;    // Pen stepper (a servo ignores Z)
#endif
      case 'F': f = v; break;
      case 'P': pSec = v; break;
      case 'S': sVal = v; break;
      case 'L': lWord = (int)v; break;
      default:  break;                            // N, and Z with a servo
    }
  }

  if (setG10) {
    if (lWord != 20) return 20;
    setOffset = true;
  }
  if (isJog && !hasX && !hasY && !hasZ) return 3;

  // 2. Update modes (a jog does not change them)
  x *= scale;
  y *= scale;
  z *= scale;
  f *= scale;
  if (!isJog) {
    absMode = !rel;
    unitScale = scale;
    motionMode = mode;
    if (f > 0.0f) feedRate = f;
  }

  waitWhilePaused();
  if (abortRequested) return 0;

  // 3. Execute
  if (penUp)       setPenByS(SERVO_UP_S);
  else if (penCmd) setPenByS(sVal);

  if (clearOffset) {
    syncMotion();
    offX = offY = offZ = 0.0f;
  }

  if (dwell) {
    syncMotion();
    if (pSec > 0.0f) waitMs((unsigned long)(pSec * 1000.0f));
    return 0;
  }

  if (setOffset) {                                // Machine position stays the same
    syncMotion();
    if (hasX) offX = curX - x;
    if (hasY) offY = curY - y;
    if (hasZ) offZ = penZmm() - z;
    return 0;
  }

#if PEN_LIFT_STEPPER
  if (hasZ && !abortRequested) {                  // Z first, then X and Y
    syncMotion();                                 // penZmm() is then the real Z
    float tz = rel ? penZmm() + z : z + offZ;
    movePenTo(tz, isJog ? BLOCK_JOG : 0);
    penDown = (tz - offZ) < -PEN_DOWN_MM * 0.5f;  // Keep the M3 state in line with Z
  }
#endif

  if ((hasX || hasY) && !abortRequested) {
    float tx = curX, ty = curY;
    if (hasX) tx = rel ? curX + x : x + offX;
    if (hasY) ty = rel ? curY + y : y + offY;
    float speed = isJog ? f : (mode == 0 ? MAX_FEED_MM : feedRate);
    moveTo(tx, ty, speed, isJog ? BLOCK_JOG : 0);
  }
  return 0;
}

void processLine(const char* line) {
  abortRequested = false;
  uint8_t err = 0;
  bool isSystem = line[0] == '$';
  bool isJog = strncmp(line, "$J=", 3) == 0;
  bool isHome = strcmp(line, "$H") == 0;

  if (strcmp(line, "$SLP") == 0) {
    syncMotion();                       // Sleep after the moves in the queue
    if (sleeping) {
      err = 9;
    } else if (!abortRequested) {
      digitalWrite(PIN_ENABLE, HIGH);   // Active LOW: HIGH = no current
#if PEN_STEPPER_ULN2003
      ulnOff();                         // The ULN2003 does not use the enable pin
#endif
      sleeping = true;
      machineState = "Sleep";
    }
  } else if (sleeping && (!isSystem || isJog || isHome || strcmp(line, "$X") == 0)) {
    err = 9;                            // The board sleeps. Only Ctrl-X wakes it
  } else if (alarmLock && (!isSystem || isJog)) {
    err = 9;                            // Alarm: G-code is locked until $X or $H
  } else if (isSystem) {
    if (isJog && oldByte) {
      // Cancelled with the jog before it
    } else if (isJog) {
      err = runGcode(line + 3, true);
    } else if (strcmp(line, "$X") == 0) {
      alarmLock = false;                // Unlock. The position stays
      machineState = "Idle";
    } else if (isHome && alarmLock) {
      // The head is in the corner (the user put it there). Take it as X0 Y0. No move.
      noInterrupts();
      posA = posB = 0;
      interrupts();
      planA = planB = 0;
      curX = curY = 0.0f;
      alarmLock = false;
      machineState = "Idle";
    } else if (isHome) {
      // No limit switches in test mode: lift pen and return to machine (0, 0)
      waitWhilePaused();
      setPenByS(SERVO_UP_S);
      if (!abortRequested) moveTo(0.0f, 0.0f, DEFAULT_FEED_MM, 0);
      syncMotion();                     // "ok" when the head is at home
    }
    // Other $ commands ($$, $1=255 ...) are only acknowledged
  } else {
    err = runGcode(line, false);
  }

  if (abortRequested) return;           // Soft reset already sent the banner
  if (err) {
    Serial.print("error:");
    Serial.println(err);
  } else {
    Serial.println("ok");
  }
}

// Builds a line: removes spaces and comments, converts to uppercase
void addChar(char c) {
  if (c == '\n' && lastWasCR) { lastWasCR = false; return; }  // CR+LF = one line end
  lastWasCR = (c == '\r');

  if (c == '\r' || c == '\n') {
    lineBuf[lineIdx] = '\0';
    if (lineOverflow) Serial.println("error:11");
    else processLine(lineBuf);
    lineIdx = 0;
    lineOverflow = inParen = inSemi = false;
    return;
  }

  if (inSemi) return;
  if (inParen) { if (c == ')') inParen = false; return; }
  if (c == '(') { inParen = true; return; }
  if (c == ';') { inSemi = true; return; }
  if (c == ' ' || c == '\t') return;

  if (lineIdx < LINE_SIZE - 1) lineBuf[lineIdx++] = toupper(c);
  else lineOverflow = true;
}

// -------------------------- Arduino ---------------------------
void setup() {
  Serial.begin(115200);

  pinMode(PIN_X_STEP, OUTPUT);
  pinMode(PIN_X_DIR, OUTPUT);
  pinMode(PIN_Y_STEP, OUTPUT);
  pinMode(PIN_Y_DIR, OUTPUT);
  pinMode(PIN_Z_STEP, OUTPUT);
  pinMode(PIN_Z_DIR, OUTPUT);
  pinMode(PIN_ENABLE, OUTPUT);

  digitalWrite(PIN_ENABLE, LOW); // Lock A4988 steppers (Active LOW)
#if PEN_STEPPER_ULN2003
  ulnSetup();
#endif

  setupStepTimer();
#if !PEN_LIFT_STEPPER
  servoWrite(SERVO_UP_DEG);             // With a stepper, the pen is up now: Z = 0
  servoBegin();
#endif

  delay(200);
  Serial.println("\r\nGrbl 1.1h ['$' for help]");
}

void loop() {
#if PEN_STEPPER_ULN2003
  ulnIdle();
#endif
  pollSerial();
  if (rxTail == rxHead) return;
  char c = rxq[rxTail];
  rxTail = (rxTail + 1) % RX_SIZE;
  oldByte = jogSkip > 0;                // Count before the line runs: a cancel can
  if (oldByte) jogSkip--;               // come while it runs
  addChar(c);                           // Runs the line at its end
}