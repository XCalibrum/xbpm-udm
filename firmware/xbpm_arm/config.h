// SPDX-License-Identifier: Apache-2.0
// Ustawienia ramienia. ZESTAW NIE JEST ZNANY: sprawdź każdą wartość po rozpakowaniu i popraw przed użyciem.
// Settings of the arm. THE KIT IS UNKNOWN: check every value when it arrives and fix it before use.
#pragma once

// --- Piny sygnałowe serw / servo signal pins (GPIO) ---------------------------------------------
#define PIN_BASE 13
#define PIN_SHOULDER 12   // GPIO12 wpływa na start ESP32: jeśli płytka nie startuje, użyj np. 27
#define PIN_ELBOW 14
#define PIN_GRIP 15

// --- Długości w mm (zmierz linijką, od osi do osi) / lengths in mm, axis to axis -----------------
#define BASE_HEIGHT 55.0f    // oś barku nad blatem / shoulder axis above the table
#define SHOULDER_OFFSET 0.0f // oś barku przed osią obrotu podstawy / shoulder axis ahead of base axis
#define UPPER_ARM 80.0f      // bark -> łokieć / shoulder to elbow
#define FOREARM 80.0f        // łokieć -> nadgarstek / elbow to wrist
#define TOOL_LENGTH 60.0f    // nadgarstek -> punkt chwytu, poziomo / wrist to grasp point
#define TOOL_Z (-15.0f)      // punkt chwytu względem nadgarstka w pionie (tylko LINKAGE 1)

// 1 = mechanizm dźwigniowy (typ MeArm): kąt przedramienia liczony od poziomu, chwytak zawsze poziomo.
// 0 = serwa szeregowo: kąt łokcia liczony względem ramienia.
// 1 = parallel linkage (MeArm style): elbow angle is measured from horizontal. 0 = serial chain.
#define LINKAGE 1

// --- Zakresy kątów w stopniach (kąty kinematyczne, nie serwa) / joint ranges, kinematic degrees --
// base: 0 = prosto do przodu, dodatnie w lewo. shoulder: od poziomu, 90 = pionowo.
#define BASE_MIN (-90.0f)
#define BASE_MAX 90.0f
#define SHOULDER_MIN 0.0f
#define SHOULDER_MAX 150.0f
#define ELBOW_MIN (-90.0f)
#define ELBOW_MAX 45.0f

// --- Montaż serw: kąt serwa = OFFSET + DIR * kąt / servo angle = OFFSET + DIR * angle -------------
#define BASE_OFFSET 90.0f
#define BASE_DIR 1.0f
#define SHOULDER_OFFSET_DEG 0.0f
#define SHOULDER_DIR 1.0f
#define ELBOW_OFFSET 90.0f
#define ELBOW_DIR 1.0f
#define GRIP_OPEN_DEG 100.0f   // kąt serwa chwytaka otwartego / servo angle, gripper open
#define GRIP_CLOSED_DEG 40.0f  // i zamkniętego: nie dociskaj na siłę / closed: do not stall the servo

// Impulsy serwa dla 0 i 180 stopni w mikrosekundach / pulse widths for 0 and 180 degrees
#define PULSE_MIN_US 500
#define PULSE_MAX_US 2400

// --- Ruch / motion ----------------------------------------------------------------------------
#define MAX_SPEED 60.0f  // stopnie na sekundę, szczyt / peak degrees per second
#define GRIP_TIME_MS 500

// Pozycja spoczynkowa / home pose
#define HOME_BASE 0.0f
#define HOME_SHOULDER 100.0f
#define HOME_ELBOW 0.0f

#define SERIAL_BAUD 115200
