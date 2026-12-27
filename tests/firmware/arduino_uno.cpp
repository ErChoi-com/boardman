// An ordinary Arduino Uno sketch, for the unmodified Arduino AVR core: see tests/test_fwsim_avr.py.
#include <Arduino.h>
#include <EEPROM.h>
#include <SoftwareSerial.h>
SoftwareSerial soft(7, 8);
volatile unsigned n;
void isr() { n++; }
void setup() {
    Serial.begin(115200);
    soft.begin(9600);
    pinMode(13, OUTPUT);
    pinMode(2, INPUT_PULLUP);
    attachInterrupt(digitalPinToInterrupt(2), isr, FALLING);
    const int pin[] = {3, 5, 6, 9, 10, 11}, level[] = {1, 64, 128, 191, 254, 30};
    for (int i = 0; i < 6; i++) analogWrite(pin[i], level[i]);
    EEPROM.write(3, 42);
    Serial.println(EEPROM.read(3));
}
void loop() {
    digitalWrite(13, HIGH);
    delay(20);
    digitalWrite(13, LOW);
    delay(30);
    soft.print("Uz");
    Serial.print(micros());
    Serial.print(' ');
    Serial.print(analogRead(A0));
    Serial.print(' ');
    Serial.print(n);
    Serial.print(' ');
    Serial.println(Serial.available() ? (char)Serial.read() : '-');
}
