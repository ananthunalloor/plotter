// SG90 pen servo on D11, with Timer2. The Servo library is not used: it needs
// Timer1, and Timer1 makes the step pulses. The pulse widths are the same.
//
// Timer2 counts in 4 us steps. One frame is 20 ms (5000 counts): the pulse, then
// the rest, each in pieces of 100 to 200 counts. D11 is the OC2A output of Timer2:
// the timer hardware switches the pin at the exact time. The interrupt only sets up
// the next piece. So the step interrupt cannot make the servo shake.

#define SERVO_FRAME   5000U
#define SERVO_MIN_US  544
#define SERVO_MAX_US  2400
#define OC_CLEAR      (_BV(WGM21) | _BV(COM2A1))                 // CTC, low at the match
#define OC_SET        (_BV(WGM21) | _BV(COM2A1) | _BV(COM2A0))   // CTC, high at the match

volatile uint16_t servoPulse = 375;   // Counts of 4 us (1500 us)
uint16_t servoLeft = 0;               // Counts of this level after the running piece
bool servoHigh = false;               // Level of the pin during the running piece

// A piece has just started: choose its length and the level of the pin at its end
static void servoPiece() {
  uint8_t piece = servoLeft > 400 ? 200 : servoLeft > 200 ? servoLeft / 2 : servoLeft;
  OCR2A = piece - 1;
  servoLeft -= piece;
  bool nextHigh = servoLeft ? servoHigh : !servoHigh;
  TCCR2A = nextHigh ? OC_SET : OC_CLEAR;
}

ISR(TIMER2_COMPA_vect) {
  if (servoLeft == 0) {                 // The level of the pin has just changed
    servoHigh = !servoHigh;
    servoLeft = servoHigh ? servoPulse : SERVO_FRAME - servoPulse;
  }
  servoPiece();
}

void servoWrite(uint8_t degrees) {
  uint16_t us = SERVO_MIN_US + (uint32_t)degrees * (SERVO_MAX_US - SERVO_MIN_US) / 180;
  noInterrupts();
  servoPulse = us / 4;
  interrupts();
}

void servoBegin() {
  pinMode(PIN_SERVO, OUTPUT);
  servoHigh = false;
  servoLeft = 200;
  TCCR2A = OC_CLEAR;
  TCCR2B = _BV(CS22);                   // Clock / 64
  TCNT2 = 0;
  servoPiece();
  TIFR2 = _BV(OCF2A);
  TIMSK2 = _BV(OCIE2A);
}
