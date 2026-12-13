// Motor spin test: Arduino Nano + CNC Shield V4 + A4988
// Each test turns a motor forward, then back. Serial Monitor: 115200 baud.

const int ENABLE_PIN = 8;        // LOW = drivers on
const int STEPS = 800;           // 1/16 step = 1/4 turn, full step = 4 turns
const int HALF_PERIOD_US = 1000; // Smaller number = faster

void spin(const char* name, int stepPin, int dirPin) {
  Serial.println(name);
  for (int pass = 0; pass < 2; pass++) {
    digitalWrite(dirPin, pass == 0 ? HIGH : LOW);
    delay(5);
    for (int i = 0; i < STEPS; i++) {
      digitalWrite(stepPin, HIGH);
      delayMicroseconds(HALF_PERIOD_US);
      digitalWrite(stepPin, LOW);
      delayMicroseconds(HALF_PERIOD_US);
    }
    delay(500);
  }
  delay(2000);                   // Pause before the next test
}

void setup() {
  Serial.begin(115200);
  for (int pin = 2; pin <= 7; pin++) pinMode(pin, OUTPUT);
  pinMode(ENABLE_PIN, OUTPUT);
  digitalWrite(ENABLE_PIN, LOW);
  delay(2000);
}

void loop() {
  spin("Test 2: X driver, STEP=D5 DIR=D2", 5, 2);
  spin("Test 4: Y driver, STEP=D6 DIR=D3", 6, 3);
}