// Motion for the Nano: a queue of lines, look-ahead and a step timer (Timer1).
//
// The main program puts each line in the queue (queueLine, queuePen). It plans the
// speed at each corner, so the head does not stop between two lines. The Timer1
// interrupt makes the step pulses. It does not wait for the main program, so serial
// input and G-code parsing do not disturb the motion.
//
// All STEP and DIR pins of the shield are D2..D7: they are bits 2..7 of PORTD.
//
// This file is part of the sketch. It uses the settings of extruh_nano_test.ino.

#define BLOCKS        10        // Lines in the queue (about 50 bytes of RAM for each)
#define TIMER_HZ      2000000UL // Timer1: 16 MHz / 8
#define RATE_ONE      256UL     // Step rates in the interrupt are in 1/256 steps/s
#define START_RATE    100.0f    // Steps/s at the start and the end of a motion
#define MIN_RATE      40.0f     // Lowest step rate (the timer is 16 bit)
#define ACCEL_K       8.388608f // RATE_ONE * 65536 / TIMER_HZ

#define STEP_MASK_A   _BV(PIN_X_STEP)
#define STEP_MASK_B   _BV(PIN_Y_STEP)
#define STEP_MASK_Z   _BV(PIN_Z_STEP)
#define STEP_MASK     (STEP_MASK_A | STEP_MASK_B | STEP_MASK_Z)
#define DIR_MASK      (_BV(PIN_X_DIR) | _BV(PIN_Y_DIR) | _BV(PIN_Z_DIR))

enum { NEG_A = 1, NEG_B = 2, NEG_Z = 4, BLOCK_XY = 8, BLOCK_JOG = 16 };

struct Block {
  // Used by the step interrupt
  uint32_t a, b, z, total;      // Steps of each motor, and the largest of them
  uint32_t accelK;              // Acceleration, see ACCEL_K
  uint32_t decelAfter;          // Slow down after this number of steps
  uint16_t nominal, exitRate;   // Steps/s of the largest motor
  uint16_t carry;               // Rate change from the line before, 256 = none
  uint8_t  dirBits, flags;
  // Used by the planner
  float mm, accel, perMm;       // Length, mm/s^2, steps of the largest motor per mm
  float ux, uy;                 // Direction of the line
  float nomV2, maxEntryV2, entryV2;   // Speeds (mm/s) squared
};

Block blocks[BLOCKS];
volatile uint8_t qTail = 0, qCount = 0;    // qTail is the line that moves now
volatile bool qRunning = false;            // The step timer is on
volatile bool holdRequest = false;         // Slow down and stop (pause, jog cancel)
volatile uint32_t stepsDone = 0;           // Steps done of the line that moves now
volatile long posA = 0, posB = 0, posZ = 0;
uint32_t errA = 0, errB = 0, errZ = 0;
uint32_t rateQ8 = 0;                       // Step rate now, in 1/256 steps/s
uint8_t flushCount = 0;                    // Changes each time the queue is dropped

#if PEN_STEPPER_ULN2003
// ------------------- 28BYJ-48 pen motor on a ULN2003 -----------------------
// The motor has no STEP and DIR pins: the Nano switches the four coils itself.
static const uint8_t ULN_SEQUENCE[8] = { 0x1, 0x3, 0x2, 0x6, 0x4, 0xC, 0x8, 0x9 }; // Half steps
static const uint8_t ULN_PINS[4] = { ULN_IN1, ULN_IN2, ULN_IN3, ULN_IN4 };
static volatile uint8_t *ulnPort[4];
static uint8_t ulnBit[4];
static uint8_t ulnPhase = 0;
static volatile bool ulnOn = false;

static void ulnWrite(uint8_t coils) {
  for (uint8_t i = 0; i < 4; i++, coils >>= 1) {
    if (coils & 1) *ulnPort[i] |= ulnBit[i];
    else           *ulnPort[i] &= ~ulnBit[i];
  }
}

// One half step. Only the step interrupt calls this.
static void ulnStep(bool forward) {
  ulnPhase = (ulnPhase + (forward ? 1 : 7)) & 7;
  ulnWrite(ULN_SEQUENCE[ulnPhase]);
  ulnOn = true;
}

// All coils off. The gear holds the pen position.
void ulnOff() {
  noInterrupts();
  ulnWrite(0);
  ulnOn = false;
  interrupts();
}

void ulnSetup() {
  for (uint8_t i = 0; i < 4; i++) {
    pinMode(ULN_PINS[i], OUTPUT);
    ulnPort[i] = portOutputRegister(digitalPinToPort(ULN_PINS[i]));
    ulnBit[i] = digitalPinToBitMask(ULN_PINS[i]);
  }
  ulnOff();
}
#endif

// ----------------------------- Step interrupt -----------------------------
inline uint8_t queueIndex(uint8_t i) { return (uint8_t)(qTail + i) % BLOCKS; }

// Get the line at the tail of the queue ready to move
static void loadBlock() {
  Block &k = blocks[qTail];
  PORTD = (PORTD & ~DIR_MASK) | k.dirBits;
  errA = errB = errZ = k.total / 2;
  stepsDone = 0;
}

#ifdef __AVR__
typedef __uint24 uint24;       // A 24 bit division is much faster than a 32 bit one
#else
typedef uint32_t uint24;
#endif

// Time to the next step from the step rate
static void setInterval() {
  OCR1A = (uint16_t)((uint24)TIMER_HZ / (uint24)(rateQ8 >> 8) - 1);
}

static void stopTimer() {
  TIMSK1 &= ~_BV(OCIE1A);
  qRunning = false;
}

ISR(TIMER1_COMPA_vect) {
  Block &k = blocks[qTail];

  // 1. The step pulse (Bresenham: the three motors share the line)
  uint8_t pulse = 0;
  errA += k.a;
  if (errA >= k.total) { errA -= k.total; pulse |= STEP_MASK_A; posA += (k.flags & NEG_A) ? -1 : 1; }
  errB += k.b;
  if (errB >= k.total) { errB -= k.total; pulse |= STEP_MASK_B; posB += (k.flags & NEG_B) ? -1 : 1; }
  errZ += k.z;
  if (errZ >= k.total) {
    errZ -= k.total;
    posZ += (k.flags & NEG_Z) ? -1 : 1;
#if PEN_STEPPER_ULN2003
    ulnStep(((k.flags & NEG_Z) == 0) != (PEN_DIR_INVERT != 0));
#else
    pulse |= STEP_MASK_Z;
#endif
  }
  PORTD |= pulse;
  stepsDone++;

  // 2. The speed for the next step
  uint16_t ticks = OCR1A;
  if (ticks > 30000) ticks = 30000;
  uint32_t dv = (k.accelK * ticks) >> 16;
  uint32_t before = rateQ8;
  uint16_t base = k.nominal < (uint16_t)START_RATE ? k.nominal : (uint16_t)START_RATE;
  uint32_t low = (uint32_t)base * RATE_ONE;
  bool stopNow = false;
  if (holdRequest || stepsDone >= k.decelAfter) {
    uint32_t floorQ8 = low;
    if (!holdRequest && (uint32_t)k.exitRate * RATE_ONE > low) floorQ8 = (uint32_t)k.exitRate * RATE_ONE;
    if (rateQ8 > floorQ8) rateQ8 = (rateQ8 - floorQ8 > dv) ? rateQ8 - dv : floorQ8;
    stopNow = holdRequest && rateQ8 <= low;
  } else {
    rateQ8 += dv;
    uint32_t top = (uint32_t)k.nominal * RATE_ONE;
    if (rateQ8 > top) rateQ8 = top;
  }
  PORTD &= ~STEP_MASK;          // End of the pulse (it was some microseconds long)

  // 3. The end of the line
  if (stepsDone >= k.total) {
    qTail = queueIndex(1);
    qCount--;
    if (qCount == 0) {
      stopTimer();
      rateQ8 = 0;
      return;
    }
    loadBlock();
    // The largest motor of the new line has other steps per mm (CoreXY: a diagonal
    // has 1.41 times more than a straight line). Keep the speed of the head.
    rateQ8 = (rateQ8 >> 8) * blocks[qTail].carry;
    if (rateQ8 < (uint32_t)MIN_RATE * RATE_ONE) rateQ8 = (uint32_t)MIN_RATE * RATE_ONE;
  }
  if (rateQ8 != before) setInterval();     // At a constant speed there is no division
  if (stopNow) stopTimer();     // Held: the queue stays
}

// ------------------------------- Planner ----------------------------------
// Where the line must start to slow down. e2 and x2 are speeds (mm/s) squared.
// fromStep and mm describe the part of the line that is still to do.
static void trapezoid(const Block &k, float e2, float x2, float mm, uint32_t fromStep,
                      uint32_t &decelAfter, uint16_t &exitRate) {
  float up = (k.nomV2 - e2) / (2.0f * k.accel);
  float down = (k.nomV2 - x2) / (2.0f * k.accel);
  float start;
  if (up + down > mm) start = (2.0f * k.accel * mm + x2 - e2) / (4.0f * k.accel);
  else start = mm - down;
  start = constrain(start, 0.0f, mm);
  decelAfter = fromStep + (uint32_t)(start * k.perMm);
  exitRate = (uint16_t)min(sqrtf(x2) * k.perMm, (float)k.nominal);
}

// Give each line in the queue the highest safe speed at its ends
static void recalculate() {
  noInterrupts();
  uint8_t tail = qTail, n = qCount;
  interrupts();
  if (n == 0) return;

  // Backwards: each line must be able to stop at the end of the queue
  float next = 0.0f;
  for (uint8_t i = n - 1; i > 0; i--) {
    Block &k = blocks[(uint8_t)(tail + i) % BLOCKS];
    k.entryV2 = min(k.maxEntryV2, next + 2.0f * k.accel * k.mm);
    next = k.entryV2;
  }
  // Forwards: each line must be able to reach the speed of the next one
  for (uint8_t i = 0; i + 1 < n; i++) {
    Block &k = blocks[(uint8_t)(tail + i) % BLOCKS];
    Block &m = blocks[(uint8_t)(tail + i + 1) % BLOCKS];
    float reach = k.entryV2 + 2.0f * k.accel * k.mm;
    if (m.entryV2 > reach) m.entryV2 = reach;
  }
  for (uint8_t i = 0; i < n; i++) {
    uint8_t at = (uint8_t)(tail + i) % BLOCKS;
    Block &k = blocks[at];
    float exitV2 = (i + 1 < n) ? blocks[(uint8_t)(tail + i + 1) % BLOCKS].entryV2 : 0.0f;
    uint32_t decelAfter;
    uint16_t exitRate;
    trapezoid(k, k.entryV2, exitV2, k.mm, 0, decelAfter, exitRate);
    noInterrupts();
    // Do not change a line that already slows down for its end
    if (!(at == qTail && qRunning && stepsDone >= k.decelAfter)) {
      k.decelAfter = decelAfter;
      k.exitRate = exitRate;
    }
    interrupts();
  }
}

// Start or continue the motion (not while paused)
void startMotion() {
  noInterrupts();
  if (qRunning || qCount == 0 || holdRequest) {
    interrupts();
    return;
  }
  Block &k = blocks[qTail];
  if (rateQ8 == 0) loadBlock();                 // A new motion, not a resume
  float start = min(START_RATE, (float)k.nominal);
  rateQ8 = (uint32_t)(start * RATE_ONE);
  setInterval();
  TCNT1 = 0;
  TIFR1 = _BV(OCF1A);
  qRunning = true;
  TIMSK1 |= _BV(OCIE1A);
  interrupts();
}

// Plan again the line that moves now, from its position and speed (after a pause)
void replanCurrent() {
  noInterrupts();
  if (qCount == 0 || rateQ8 == 0) {
    interrupts();
    return;
  }
  Block &k = blocks[qTail];
  uint32_t done = stepsDone;
  float v = (qRunning ? rateQ8 / (float)RATE_ONE : 0.0f) / k.perMm;
  interrupts();
  float x = k.exitRate / k.perMm;
  uint32_t decelAfter;
  uint16_t exitRate;
  trapezoid(k, v * v, x * x, (k.total - done) / k.perMm, done, decelAfter, exitRate);
  noInterrupts();
  k.decelAfter = decelAfter;
  interrupts();
}

// Stop the step timer at once and drop all lines
void flushMotion() {
  noInterrupts();
  stopTimer();
  qCount = 0;
  rateQ8 = 0;
  flushCount++;
  holdRequest = false;
  PORTD &= ~STEP_MASK;
  interrupts();
}

bool motionPending();
#if PEN_STEPPER_ULN2003
// Call this from loop(): coils off a short time after the last move
void ulnIdle() {
  static unsigned long busyAt = 0;
  if (motionPending()) busyAt = millis();
  else if (!ULN_HOLD && ulnOn && millis() - busyAt > 100) ulnOff();
}
#endif

bool queueFull() { return qCount >= BLOCKS; }
bool motionPending() { return qCount > 0; }
bool jogQueued() { return qCount > 0 && (blocks[qTail].flags & BLOCK_JOG); }

// Add one line. The caller makes sure that the queue is not full.
// dA, dB, dZ: motor steps with a sign. mm: length. speed: mm/s. ux, uy: direction.
void addBlock(long dA, long dB, long dZ, float mm, float speed, float accel,
              float ux, float uy, uint8_t flags) {
  noInterrupts();
  uint8_t n = qCount;
  uint8_t at = queueIndex(n);
  uint8_t prev = queueIndex((uint8_t)(n + BLOCKS - 1) % BLOCKS);
  interrupts();

  Block &k = blocks[at];
  k.a = labs(dA);
  k.b = labs(dB);
  k.z = labs(dZ);
  k.total = max(k.a, max(k.b, k.z));
  k.flags = flags | (dA < 0 ? NEG_A : 0) | (dB < 0 ? NEG_B : 0) | (dZ < 0 ? NEG_Z : 0);
  k.dirBits = (dA >= 0 ? _BV(PIN_X_DIR) : 0) | (dB >= 0 ? _BV(PIN_Y_DIR) : 0) |
              (((dZ >= 0) != (PEN_DIR_INVERT != 0)) ? _BV(PIN_Z_DIR) : 0);
  k.mm = mm;
  k.perMm = k.total / mm;
  k.accel = accel;
  k.ux = ux;
  k.uy = uy;
  float rate = constrain(speed * k.perMm, MIN_RATE, MAX_STEP_RATE);
  k.nominal = (uint16_t)rate;
  float v = rate / k.perMm;
  k.nomV2 = v * v;
  k.accelK = (uint32_t)(accel * k.perMm * ACCEL_K);

  // The speed at the corner between the line before and this line
  float corner = 0.0f;
  k.carry = RATE_ONE;
  if (n > 0 && (flags & BLOCK_XY) && (blocks[prev].flags & BLOCK_XY)) {
    const Block &p = blocks[prev];
    k.carry = (uint16_t)(k.perMm / p.perMm * RATE_ONE);
    float c = -(p.ux * ux + p.uy * uy);          // -1 = straight on, 1 = turn back
    float limit = min(p.nomV2, k.nomV2);
    if (c < -0.999f) {
      corner = limit;
    } else if (c < 0.999f) {
      float s = sqrtf(0.5f * (1.0f - c));
      corner = min(limit, accel * JUNCTION_DEVIATION_MM * s / (1.0f - s));
    }
  }
  k.maxEntryV2 = corner;
  k.entryV2 = 0.0f;
  trapezoid(k, 0.0f, 0.0f, mm, 0, k.decelAfter, k.exitRate);

  noInterrupts();
  qCount++;
  // If the line before ended in this moment, this line is the first one
  if (qCount == 1) {
    stopTimer();
    rateQ8 = 0;
    k.maxEntryV2 = 0.0f;
  }
  interrupts();
  recalculate();
  startMotion();
}

void setupStepTimer() {
  TCCR1A = 0;
  TCCR1B = _BV(WGM12) | _BV(CS11);     // CTC mode, clock / 8
  TIMSK1 = 0;
}
