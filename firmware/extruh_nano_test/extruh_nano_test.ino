/*
 * ExtruH A3 Pen Plotter — Arduino Nano + CNC Shield V4.0 + A4988 Test Firmware
 * Serial: 115200 baud, subset of the grbl 1.1 / grblHAL protocol.
 *
 * Assumptions:
 *  - Head is at the physical (0, 0) corner on power-up / board reset.
 *  - Soft safety limits clamp all motion to [0..MAX_X] and [0..MAX_Y] (machine coordinates).
 *  - Needs the AccelStepper library: Arduino IDE > Library Manager > "AccelStepper".
 *  - Every move speeds up and slows down (no look-ahead between lines).
 *  - No G2/G3 arcs.
 *  - Pen lift: an SG90 servo (M3 / M5) or, with PEN_LIFT_STEPPER 1, a stepper motor
 *    on the Z socket of the shield. The stepper takes M3 / M5 and also Z moves.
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

#include <Servo.h>
#include <AccelStepper.h>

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
#define MAX_STEP_RATE     4000.0f // Steps/s limit of AccelStepper on a 16 MHz Nano
#define PEN_SETTLE_MS     150    // Time for the servo to move

// ---- Pen lift: SG90 servo (default) or a stepper motor on the Z socket ----
#define PEN_LIFT_STEPPER  0     // 0 = SG90 servo on D11, 1 = stepper motor on the Z socket
// Stepper pen lift. Z = 0 is "pen up". Down is a negative Z (0 to -PEN_MAX_MM).
// The pen MUST be up when the Nano starts: the Nano takes this position as Z = 0.
#define PEN_MICROSTEPS    1     // Microstep jumpers of the Z driver. Like MICROSTEPS, they may not work (1)
#define PEN_MM_PER_TURN   8.0f  // Pen travel for one turn of the motor (T8 lead screw: 8 mm)
#define PEN_STEPS_PER_MM  (200.0f * PEN_MICROSTEPS / PEN_MM_PER_TURN) // 1.8 deg motor
#define PEN_DOWN_MM       3.0f  // Pen travel from up to down (for M3 S below the midpoint)
#define PEN_MAX_MM        10.0f // Z limit. The pen motor can go from 0 down to -PEN_MAX_MM
#define PEN_FEED_MM       400.0f // Pen speed (mm/min). Keep it below MAX_STEP_RATE
#define PEN_ACCEL         100.0f // Pen acceleration (mm/s^2)
#define PEN_DIR_INVERT    0     // 1 = turn the pen motor the other way
#define PEN_STEPPER_SETTLE_MS 30 // Short wait after a pen move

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

#if PEN_LIFT_STEPPER
AccelStepper penStepper(AccelStepper::DRIVER, PIN_Z_STEP, PIN_Z_DIR);
#else
Servo penServo;
#endif

// Machine state
float curX = 0.0f, curY = 0.0f;   // Commanded machine position (mm)
float offX = 0.0f, offY = 0.0f;   // G92 offset: work = machine - offset
float offZ = 0.0f;                // Same for Z (pen stepper). A soft reset keeps it
long  stepA = 0, stepB = 0;       // Motor A/B step counters (or X/Y in Cartesian)
float feedRate   = DEFAULT_FEED_MM;
float unitScale  = 1.0f;          // 1 = mm (G21), 25.4 = inch (G20)
uint8_t motionMode = 0;           // Modal G0 / G1
bool  absMode = true;
bool  penDown = false;
bool  isPaused = false;
bool  abortRequested = false;
bool  jogging = false;
bool  jogCancel = false;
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

// --------------- Line stepping (AccelStepper) -----------------
// AccelStepper makes ONE speed ramp for the longer motor travel. Each of its
// steps calls these functions, which share the step between motors A and B.
long   lineSteps = 0, lineA = 0, lineB = 0, errA = 0, errB = 0;
int8_t incA = 1, incB = 1;

void stepMotors(bool a, bool b, int8_t sense) {
  if (a) digitalWrite(PIN_X_DIR, (incA * sense > 0) ? HIGH : LOW);
  if (b) digitalWrite(PIN_Y_DIR, (incB * sense > 0) ? HIGH : LOW);
  if (a) { digitalWrite(PIN_X_STEP, HIGH); stepA += incA * sense; }
  if (b) { digitalWrite(PIN_Y_STEP, HIGH); stepB += incB * sense; }
  delayMicroseconds(3);
  if (a) digitalWrite(PIN_X_STEP, LOW);
  if (b) digitalWrite(PIN_Y_STEP, LOW);
}

void stepForward() {
  errA += lineA;
  bool a = errA >= lineSteps;
  if (a) errA -= lineSteps;
  errB += lineB;
  bool b = errB >= lineSteps;
  if (b) errB -= lineSteps;
  stepMotors(a, b, 1);
}

void stepBackward() {   // Exact reverse, in case the ramp overshoots a step
  bool a = errA < lineA;
  errA += (a ? lineSteps : 0) - lineA;
  bool b = errB < lineB;
  errB += (b ? lineSteps : 0) - lineB;
  stepMotors(a, b, -1);
}

AccelStepper ramp(stepForward, stepBackward);

// Slow down and stop on the line (pause and jog cancel)
void brake(float accel) {
  float v = ramp.speed();
  long stopAt = ramp.currentPosition() + (long)(v * v / (2.0f * accel)) + 1;
  if (stopAt < lineSteps) ramp.moveTo(stopAt);
}

// ---------------------- Position helpers ----------------------
float stepsX() {
#if COREXY_KINEMATICS
  return (stepA + stepB) / (2.0f * STEPS_PER_MM);
#else
  return stepA / STEPS_PER_MM;
#endif
}

float stepsY() {
#if COREXY_KINEMATICS
  return (stepA - stepB) / (2.0f * STEPS_PER_MM);
#else
  return stepB / STEPS_PER_MM;
#endif
}

// Pen stepper position (machine Z, mm). Always 0 with a servo.
float penZmm() {
#if PEN_LIFT_STEPPER
  return penStepper.currentPosition() / PEN_STEPS_PER_MM;
#else
  return 0.0f;
#endif
}

// ---------------------- Serial handling -----------------------
void sendStatus() {
  Serial.print('<');
  Serial.print(isPaused ? "Hold" : machineState);
  Serial.print("|MPos:");
  Serial.print(stepsX(), 3);
  Serial.print(',');
  Serial.print(stepsY(), 3);
  Serial.print(',');
  Serial.print(penZmm(), 3);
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
#if PEN_LIFT_STEPPER
  penStepper.moveTo(lroundf(constrain(offZ, -PEN_MAX_MM, 0.0f) * PEN_STEPS_PER_MM));
#else
  penServo.write(SERVO_UP_DEG);
#endif
  penDown = false;

  // Drop all pending input
  rxTail = rxHead;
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
#if PEN_LIFT_STEPPER
  penStepper.run();                     // Moves the pen motor, if it has a target
#endif
  while (Serial.available() > 0) {
    int c = Serial.peek();
    if (isRealtime(c)) {
      Serial.read();
      if (c == '?')       sendStatus();
      else if (c == '!')  isPaused = true;
      else if (c == '~')  isPaused = false;
      else if (c == 0x18) softReset();
      else if (c == 0x85 && jogging) { jogCancel = true; isPaused = false; }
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

// --------------------------- Motion ---------------------------
#if PEN_LIFT_STEPPER
// Move the pen motor to a machine Z (mm). Wait until it is there.
// Return true if the pen had to move. Serial bytes are still read while it moves.
bool movePenTo(float zMm) {
  zMm = constrain(zMm, -PEN_MAX_MM, 0.0f);
  long target = lroundf(zMm * PEN_STEPS_PER_MM);
  if (target == penStepper.currentPosition() && penStepper.distanceToGo() == 0) return false;
  penStepper.setMaxSpeed(min(PEN_FEED_MM / 60.0f * PEN_STEPS_PER_MM, MAX_STEP_RATE));
  penStepper.setAcceleration(PEN_ACCEL * PEN_STEPS_PER_MM);
  penStepper.moveTo(target);
  machineState = jogging ? "Jog" : "Run";
  while (penStepper.distanceToGo() != 0 && !abortRequested) pollSerial();
  machineState = "Idle";
  return true;
}
#endif

void setPenByS(float sVal) {
  bool down = sVal < ((SERVO_UP_S + SERVO_DOWN_S) * 0.5f);
#if PEN_LIFT_STEPPER
  penDown = down;                       // Always move: the pen can be at any Z
  if (movePenTo(offZ - (down ? PEN_DOWN_MM : 0.0f))) waitMs(PEN_STEPPER_SETTLE_MS);
#else
  if (down == penDown) return;
  penDown = down;
  penServo.write(down ? SERVO_DOWN_DEG : SERVO_UP_DEG);
  waitMs(PEN_SETTLE_MS);                // Do not draw while the pen still moves
#endif
}

// Target is in machine coordinates (mm), feed in mm/min
void moveTo(float targetX, float targetY, float fRate) {
  // Enforce soft safety limits
  targetX = constrain(targetX, 0.0f, MAX_X_MM);
  targetY = constrain(targetY, 0.0f, MAX_Y_MM);

  if (fRate <= 0.0f) fRate = feedRate;
  if (fRate > MAX_FEED_MM) fRate = MAX_FEED_MM;

#if COREXY_KINEMATICS
  long targetA = lroundf((targetX + targetY) * STEPS_PER_MM);
  long targetB = lroundf((targetX - targetY) * STEPS_PER_MM);
#else
  long targetA = lroundf(targetX * STEPS_PER_MM);
  long targetB = lroundf(targetY * STEPS_PER_MM);
#endif

  long dA = targetA - stepA;
  long dB = targetB - stepB;
  lineA = labs(dA);
  lineB = labs(dB);
  lineSteps = max(lineA, lineB);
  if (lineSteps == 0) {
    curX = targetX;
    curY = targetY;
    return;
  }
  incA = (dA >= 0) ? 1 : -1;
  incB = (dB >= 0) ? 1 : -1;
  errA = errB = 0;

  // Convert speed and acceleration from "mm along the line" to ramp steps
  float dx = targetX - curX;
  float dy = targetY - curY;
  float dist = max(sqrtf(dx * dx + dy * dy), 1.0f / STEPS_PER_MM);
  float perMm = lineSteps / dist;
  float speed = min(fRate / 60.0f * perMm, MAX_STEP_RATE);
  float accel = ACCELERATION * perMm;

  ramp.setCurrentPosition(0);           // Each line starts from rest
  ramp.setMaxSpeed(speed);
  ramp.setAcceleration(accel);
  ramp.moveTo(lineSteps);
  machineState = jogging ? "Jog" : "Run";
  bool braking = false;

  while (true) {
    pollSerial();
    if (abortRequested) break;                  // ABORT: stop at once
    if ((isPaused || jogCancel) && !braking) {
      brake(accel);
      braking = true;
    }
    if (!ramp.run()) {                          // Motors are at rest
      if (jogCancel || ramp.currentPosition() >= lineSteps) break;
      if (!isPaused) {                          // Resume after a pause
        ramp.moveTo(lineSteps);
        braking = false;
      }
    }
  }
  bool stopped = ramp.currentPosition() != lineSteps;

  curX = stopped ? stepsX() : targetX;
  curY = stopped ? stepsY() : targetY;
  machineState = "Idle";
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

  if (clearOffset) offX = offY = offZ = 0.0f;

  if (dwell) {
    if (pSec > 0.0f) waitMs((unsigned long)(pSec * 1000.0f));
    return 0;
  }

  if (setOffset) {                                // Machine position stays the same
    if (hasX) offX = curX - x;
    if (hasY) offY = curY - y;
    if (hasZ) offZ = penZmm() - z;
    return 0;
  }

#if PEN_LIFT_STEPPER
  if (hasZ && !abortRequested) {                  // Z first, then X and Y
    float tz = rel ? penZmm() + z : z + offZ;
    jogging = isJog;
    movePenTo(tz);
    jogging = false;
    jogCancel = false;
    penDown = (tz - offZ) < -PEN_DOWN_MM * 0.5f;  // Keep the M3 state in line with Z
  }
#endif

  if ((hasX || hasY) && !abortRequested) {
    float tx = curX, ty = curY;
    if (hasX) tx = rel ? curX + x : x + offX;
    if (hasY) ty = rel ? curY + y : y + offY;
    float speed = isJog ? f : (mode == 0 ? MAX_FEED_MM : feedRate);
    jogging = isJog;
    moveTo(tx, ty, speed);
    jogging = false;
    jogCancel = false;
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
    if (sleeping) {
      err = 9;
    } else {
      digitalWrite(PIN_ENABLE, HIGH);   // Active LOW: HIGH = no current
      sleeping = true;
      machineState = "Sleep";
    }
  } else if (sleeping && (!isSystem || isJog || isHome || strcmp(line, "$X") == 0)) {
    err = 9;                            // The board sleeps. Only Ctrl-X wakes it
  } else if (alarmLock && (!isSystem || isJog)) {
    err = 9;                            // Alarm: G-code is locked until $X or $H
  } else if (isSystem) {
    if (isJog) {
      err = runGcode(line + 3, true);
    } else if (strcmp(line, "$X") == 0) {
      alarmLock = false;                // Unlock. The position stays
      machineState = "Idle";
    } else if (isHome && alarmLock) {
      // The head is in the corner (the user put it there). Take it as X0 Y0. No move.
      curX = curY = 0.0f;
      stepA = stepB = 0;
      alarmLock = false;
      machineState = "Idle";
    } else if (isHome) {
      // No limit switches in test mode: lift pen and return to machine (0, 0)
      waitWhilePaused();
      setPenByS(SERVO_UP_S);
      if (!abortRequested) moveTo(0.0f, 0.0f, DEFAULT_FEED_MM);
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
  pinMode(PIN_ENABLE, OUTPUT);

  digitalWrite(PIN_ENABLE, LOW); // Lock A4988 steppers (Active LOW)

#if PEN_LIFT_STEPPER
  penStepper.setPinsInverted(PEN_DIR_INVERT != 0, false, false);
  penStepper.setMinPulseWidth(3);
  penStepper.setMaxSpeed(min(PEN_FEED_MM / 60.0f * PEN_STEPS_PER_MM, MAX_STEP_RATE));
  penStepper.setAcceleration(PEN_ACCEL * PEN_STEPS_PER_MM);
  penStepper.setCurrentPosition(0);     // The pen is up now. This is Z = 0
#else
  penServo.attach(PIN_SERVO);
  penServo.write(SERVO_UP_DEG);
#endif

  delay(200);
  Serial.println("\r\nGrbl 1.1h ['$' for help]");
}

void loop() {
  pollSerial();
  if (rxTail == rxHead) return;
  char c = rxq[rxTail];
  rxTail = (rxTail + 1) % RX_SIZE;
  addChar(c);
}