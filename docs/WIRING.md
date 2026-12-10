# Wiring (prototype v1, breadboard)

Pin numbers the firmware expects. ESP32-WROOM-32E dev boards, 3.3 V logic.
Soldered Dec 8, 2026 (Bench Session 1). Wiring is checked on the bench in Session 2; mark each row verified as it passes.

## Wearable
| Part | ESP32 pin | Note |
|---|---|---|
| I2C SDA (MAX30102, MLX90614, MPU-6050) | GPIO 21 | shared bus, **100 kHz** (MLX90614 is SMBus, rated 100 kHz max). Pull-ups come from the breakout boards; add no extra resistors |
| I2C SCL | GPIO 22 | |
| Battery sense | GPIO 35 | LiPo through a 1:1 divider (2 × 100 kΩ) |

I2C addresses: MAX30102 0x57, MLX90614 0x5A, MPU-6050 0x68. No conflicts. `i2c.scan()` returns `[87, 90, 104]`.

Power all three breakouts from the ESP32 **3V3** pin, never 5V/VIN. Before power-on, check that SDA and SCL idle near 3.3 V; if they sit near 1.8 V, the MAX30102 board is pulling up to its own 1.8 V regulator and needs its pull-ups moved to 3.3 V.

| Breakout | Board | Pins used |
|---|---|---|
| MAX30102 | HW-605 | VIN, GND, SDA, SCL (INT unused for now) |
| MLX90614 | GY-906 | VIN, GND, SDA, SCL |
| MPU-6050 | GY-521 | VCC, GND, SDA, SCL (AD0 low or open → 0x68; XDA, XCL, INT unused) |

## Bedside
| Part | ESP32 pin | Note |
|---|---|---|
| E-paper MOSI / SCK / CS | 23 / 18 / 5 | SPI, mcauser driver defaults |
| E-paper DC / RST / BUSY | 17 / 16 / 4 | |
| BP module TX → | GPIO 26 (UART2 RX) | 9600 baud; moved off 16/17, which the display uses |
| BP module RX ← | GPIO 27 (UART2 TX) | |
| Buzzer | GPIO 25 | through an NPN transistor |
