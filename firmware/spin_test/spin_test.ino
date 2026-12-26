// Arduino Nano CNC Shield V4 Pinout
// #define X_STEP_PIN 5
// #define X_DIR_PIN  2

// #define Y_STEP_PIN 6
// #define Y_DIR_PIN  3

#define Z_STEP_PIN 7
#define Z_DIR_PIN  4

#define EN_PIN     8  // Shared Enable pin (Active LOW)

// TMC2208 defaults to 1/8 microstepping when MS1 & MS2 are unconnected/LOW.
// For a standard 1.8\u00b0 (200 steps/rev) motor: 200 * 8 = 1600 steps per revolution.
const int STEPS_PER_REV = 1600; 

void setup() {
  // pinMode(X_STEP_PIN, OUTPUT);
  // pinMode(X_DIR_PIN, OUTPUT);
  // pinMode(Y_STEP_PIN, OUTPUT);
  // pinMode(Y_DIR_PIN, OUTPUT);
  pinMode(Z_STEP_PIN, OUTPUT);
  pinMode(Z_DIR_PIN, OUTPUT);
  
  pinMode(EN_PIN, OUTPUT);
  digitalWrite(EN_PIN, LOW); // Enable the TMC2208 drivers
}

void loop() {
  // Set direction to Clockwise
  // digitalWrite(X_DIR_PIN, HIGH);
  // digitalWrite(Y_DIR_PIN, HIGH);
  digitalWrite(Z_DIR_PIN, HIGH);
  
  spinMotors(STEPS_PER_REV);
  delay(1000);

  // Set direction to Counter-Clockwise
  // digitalWrite(X_DIR_PIN, LOW);
  // digitalWrite(Y_DIR_PIN, LOW);
  digitalWrite(Z_DIR_PIN, LOW);
  
  spinMotors(STEPS_PER_REV);
  delay(1000);
}

void spinMotors(int steps) {
  for (int i = 0; i < steps; i++) {
    // digitalWrite(X_STEP_PIN, HIGH);
    // digitalWrite(Y_STEP_PIN, HIGH);
    digitalWrite(Z_STEP_PIN, HIGH);
    delayMicroseconds(500); // Adjust to change speed (lower = faster)
    
    // digitalWrite(X_STEP_PIN, LOW);
    // digitalWrite(Y_STEP_PIN, LOW);
    digitalWrite(Z_STEP_PIN, LOW);
    delayMicroseconds(500);
  }
}