// SPDX-License-Identifier: Apache-2.0
// XBPM UDM: ramię 4 serwa na ESP32. Protokół wierszowy po USB (115200), opis w README.
// XBPM UDM: 4 servo arm on ESP32, line protocol over USB serial. No external libraries.
//
// Komendy / commands: id, config, state, move base= shoulder= elbow= [speed=] [ease=0],
// grip 0..100, open, close, home, stop. Odpowiedź / reply: "ok ..." albo/or "err ...".

#include <Arduino.h>
#include <Preferences.h>

#include "config.h"

#define FW_VERSION "1.0"
#define SERVO_HZ 50
#define SERVO_BITS 14
#define TICK_MS 20
#define JOINTS 4  // base, shoulder, elbow, grip (grip w procentach / grip in percent)

const int PINS[JOINTS] = {PIN_BASE, PIN_SHOULDER, PIN_ELBOW, PIN_GRIP};
const char *const NAMES[JOINTS] = {"base", "shoulder", "elbow", "grip"};
const float LOW_LIMIT[JOINTS] = {BASE_MIN, SHOULDER_MIN, ELBOW_MIN, 0.0f};
const float HIGH_LIMIT[JOINTS] = {BASE_MAX, SHOULDER_MAX, ELBOW_MAX, 100.0f};

float pose[JOINTS] = {HOME_BASE, HOME_SHOULDER, HOME_ELBOW, 100.0f};
float startPose[JOINTS];
float goal[JOINTS];
unsigned long moveStart = 0;
unsigned long moveTime = 0;
bool easing = true;
bool moving = false;
unsigned long lastTick = 0;
Preferences memory;
char line[128];
size_t used = 0;
bool overflow = false;

float servoAngle(int joint, float value) {
  switch (joint) {
    case 0: return BASE_OFFSET + BASE_DIR * value;
    case 1: return SHOULDER_OFFSET_DEG + SHOULDER_DIR * value;
    case 2: return ELBOW_OFFSET + ELBOW_DIR * value;
    default: return GRIP_CLOSED_DEG + (GRIP_OPEN_DEG - GRIP_CLOSED_DEG) * value / 100.0f;
  }
}

uint32_t duty(float degrees) {
  degrees = constrain(degrees, 0.0f, 180.0f);
  float us = PULSE_MIN_US + (PULSE_MAX_US - PULSE_MIN_US) * degrees / 180.0f;
  return (uint32_t)(us * ((1UL << SERVO_BITS) - 1) / (1000000.0f / SERVO_HZ));
}

void writeJoint(int joint) {
  uint32_t value = duty(servoAngle(joint, pose[joint]));
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcWrite(PINS[joint], value);
#else
  ledcWrite(joint, value);
#endif
}

void attachJoint(int joint) {
#if ESP_ARDUINO_VERSION_MAJOR >= 3
  ledcAttach(PINS[joint], SERVO_HZ, SERVO_BITS);
#else
  ledcSetup(joint, SERVO_HZ, SERVO_BITS);
  ledcAttachPin(PINS[joint], joint);
#endif
  writeJoint(joint);
}

void savePose() {
  float stored[JOINTS];
  if (memory.getBytes("pose", stored, sizeof(stored)) == sizeof(stored) && memcmp(stored, pose, sizeof(pose)) == 0)
    return;
  memory.putBytes("pose", pose, sizeof(pose));
}

// Serwo hobbystyczne nie podaje pozycji, więc po starcie dostaje ostatnią zapisaną: wtedy się nie rusza.
// Hobby servos give no feedback, so at power up each gets the last stored pose and does not move.
void restorePose() {
  float stored[JOINTS];
  if (memory.getBytes("pose", stored, sizeof(stored)) != sizeof(stored)) return;
  for (int i = 0; i < JOINTS; i++)
    if (stored[i] >= LOW_LIMIT[i] && stored[i] <= HIGH_LIMIT[i]) pose[i] = stored[i];
}

// Płynny ruch: wszystkie stawy kończą razem, z łagodnym rozpędzeniem i hamowaniem.
unsigned long startMove(const float *target, float speed, bool ease) {
  float longest = 0;
  for (int i = 0; i < JOINTS - 1; i++) longest = max(longest, fabsf(target[i] - pose[i]));
  // szczyt prędkości krzywej 3t^2-2t^3 to 1,5 średniej / peak of the ease curve is 1.5x average
  unsigned long ms = (unsigned long)(longest / speed * (ease ? 1500.0f : 1000.0f));
  if (target[JOINTS - 1] != pose[JOINTS - 1]) ms = max(ms, (unsigned long)GRIP_TIME_MS);
  memcpy(startPose, pose, sizeof(pose));
  memcpy(goal, target, sizeof(goal));
  moveStart = millis();
  moveTime = ms;
  easing = ease;
  moving = ms > 0;
  return ms;
}

void tick() {
  if (!moving || millis() - lastTick < TICK_MS) return;
  lastTick = millis();
  float t = min(1.0f, (float)(millis() - moveStart) / moveTime);
  float k = easing ? t * t * (3.0f - 2.0f * t) : t;
  for (int i = 0; i < JOINTS; i++) {
    pose[i] = startPose[i] + (goal[i] - startPose[i]) * k;
    writeJoint(i);
  }
  if (t >= 1.0f) {
    moving = false;
    memcpy(pose, goal, sizeof(pose));
    // pośrednie punkty linii prostej nie są zapisywane, żeby nie zużywać pamięci
    if (easing) savePose();
  }
}

void stopMove() {
  moving = false;
  savePose();
}

bool number(const char *text, float &out) {
  char *end = nullptr;
  out = strtof(text, &end);
  return end != text && *end == '\0' && isfinite(out);
}

void reportLimit(int joint) {
  Serial.printf("err limit joint=%s min=%.1f max=%.1f\n", NAMES[joint], LOW_LIMIT[joint], HIGH_LIMIT[joint]);
}

void replyMove(const float *target, float speed, bool ease) {
  Serial.printf("ok t=%lu\n", startMove(target, speed, ease));
}

void handle(char *command) {
  char *word = strtok(command, " ");
  if (!word) return;
  if (!strcmp(word, "id")) {
    Serial.println("ok id=xbpm-arm proto=1 fw=" FW_VERSION);
  } else if (!strcmp(word, "config")) {
    Serial.printf(
        "ok linkage=%d base_h=%.1f shoulder_r=%.1f upper=%.1f fore=%.1f tool=%.1f tool_z=%.1f "
        "base=%.1f:%.1f shoulder=%.1f:%.1f elbow=%.1f:%.1f speed=%.1f home=%.1f:%.1f:%.1f\n",
        LINKAGE, BASE_HEIGHT, SHOULDER_OFFSET, UPPER_ARM, FOREARM, TOOL_LENGTH, TOOL_Z, BASE_MIN, BASE_MAX,
        SHOULDER_MIN, SHOULDER_MAX, ELBOW_MIN, ELBOW_MAX, MAX_SPEED, HOME_BASE, HOME_SHOULDER, HOME_ELBOW);
  } else if (!strcmp(word, "state")) {
    Serial.printf("ok base=%.1f shoulder=%.1f elbow=%.1f grip=%.0f moving=%d\n", pose[0], pose[1], pose[2], pose[3],
                  moving ? 1 : 0);
  } else if (!strcmp(word, "stop")) {
    stopMove();
    Serial.println("ok");
  } else if (!strcmp(word, "home")) {
    float target[JOINTS] = {HOME_BASE, HOME_SHOULDER, HOME_ELBOW, pose[3]};
    replyMove(target, MAX_SPEED, true);
  } else if (!strcmp(word, "open") || !strcmp(word, "close") || !strcmp(word, "grip")) {
    float value = !strcmp(word, "open") ? 100.0f : 0.0f;
    if (!strcmp(word, "grip")) {
      char *arg = strtok(nullptr, " ");
      if (!arg || !number(arg, value)) {
        Serial.println("err syntax");
        return;
      }
    }
    if (value < 0 || value > 100) {
      reportLimit(3);
      return;
    }
    float target[JOINTS] = {pose[0], pose[1], pose[2], value};
    replyMove(target, MAX_SPEED, true);
  } else if (!strcmp(word, "move")) {
    float target[JOINTS];
    memcpy(target, pose, sizeof(pose));
    float speed = MAX_SPEED;
    bool ease = true;
    int given = 0;
    for (char *arg = strtok(nullptr, " "); arg; arg = strtok(nullptr, " ")) {
      char *value = strchr(arg, '=');
      float parsed;
      if (!value || !number(value + 1, parsed)) {
        Serial.println("err syntax");
        return;
      }
      *value = '\0';
      if (!strcmp(arg, "speed")) {
        speed = constrain(parsed, 1.0f, MAX_SPEED);
        continue;
      }
      if (!strcmp(arg, "ease")) {
        ease = parsed != 0;
        continue;
      }
      int joint = 0;
      while (joint < JOINTS - 1 && strcmp(arg, NAMES[joint])) joint++;
      if (joint == JOINTS - 1) {
        Serial.println("err syntax");
        return;
      }
      // poza zakresem nic się nie rusza / out of range moves nothing
      if (parsed < LOW_LIMIT[joint] || parsed > HIGH_LIMIT[joint]) {
        reportLimit(joint);
        return;
      }
      target[joint] = parsed;
      given++;
    }
    if (!given) {
      Serial.println("err syntax");
      return;
    }
    replyMove(target, speed, ease);
  } else {
    Serial.println("err unknown");
  }
}

void setup() {
  Serial.begin(SERIAL_BAUD);
  memory.begin("xbpm-arm", false);
  restorePose();
  memcpy(goal, pose, sizeof(pose));
  // serwa po kolei, żeby prąd rozruchowy nie zresetował płytki / one by one to limit inrush current
  for (int i = 0; i < JOINTS; i++) {
    attachJoint(i);
    delay(300);
  }
}

void loop() {
  while (Serial.available()) {
    char c = (char)Serial.read();
    if (c == '\n' || c == '\r') {
      line[used] = '\0';
      if (overflow) Serial.println("err syntax");
      else if (used) handle(line);
      used = 0;
      overflow = false;
    } else if (used < sizeof(line) - 1) {
      line[used++] = c;
    } else {
      overflow = true;
    }
  }
  tick();
}
