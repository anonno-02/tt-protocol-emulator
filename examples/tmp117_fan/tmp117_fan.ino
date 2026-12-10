#include <Adafruit_TMP117.h>
#include <Wire.h>

Adafruit_TMP117 sensor;
constexpr float fanThresholdC = 50.0f;
constexpr uint32_t i2cClockHz = 400000;

void setup() {
  pinMode(LED_BUILTIN, OUTPUT);
  digitalWrite(LED_BUILTIN, LOW);
  Serial.begin(115200);
  if (!sensor.begin()) {
    Serial.println("TMP117 not found");
    for (;;) {
      delay(1000);
    }
  }
  // Set the polling clock after the driver's Wire initialization.
  Wire.setClock(i2cClockHz);
}

void loop() {
  sensors_event_t reading;
  if (sensor.getEvent(&reading)) {
    const bool fanOn = reading.temperature >= fanThresholdC;
    digitalWrite(LED_BUILTIN, fanOn ? HIGH : LOW);
    Serial.print(reading.temperature);
    Serial.println(fanOn ? " C, fan ON" : " C, fan OFF");
  }
  delay(100);
}
