<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

Vicarius stores up to 128 uploaded instructions and executes them at 20 MHz.
Timed instructions drive `uio[0]` high or low or release it for a specified
number of clocks. Programs can branch on the synchronized level of
`uio[0]` or `uio[1]`. For the input-response demo, `uio[1]` is the SCL
input and `uio[0]` is SDA. Use an external pull-up on SDA in open-drain mode.

Hold `LOAD_REQ` low during reset. For each nibble, set `LOAD_D[3:0]` first,
toggle `LOAD_REQ`, and hold the data until `LOAD_ACK` matches the new request
level. The upload starts with a one-byte word count (1–128), then six nibbles
per 24-bit word, then the run nibble `A`. Send the least significant nibble
first for both the count and the words. An acknowledgment confirms receipt
of a nibble. Only a complete image followed by `A` starts execution. Reset
releases the pin and lets the host load a new image.

| Instruction | Encoding | Effect |
| --- | --- | --- |
| DRIVE | Opcode `1` in bits 23–20, pin `0` in bits 19–17, output level in bit 16, and duration in bits 15–0 | Drive the pin for exactly 1–65,535 clocks. Consecutive instructions have no extra hold cycle between them. |
| OPEN_DRAIN | Opcode `2`, pin `0`, pull-low flag in bit 16, and duration in bits 15–0 | With bit 16 set, pull `uio[0]` low. With bit 16 clear, release it. Hold for 1–65,535 clocks. |
| BRANCH_PIN | Opcode `3`, input pin `0` or `1` in bits 19–17, expected level in bit 16, zero in bits 15–7, and target address in bits 6–0 | Jump if the synchronized input matches. Otherwise advance. |
| WAIT_EDGE | Opcode `4`, edge pin in bits 19–17, new level in bit 16, zero in bits 15–2. Bit 1 enables checking the other pin against bit 0. | Wait for the specified input transition and optional qualifier, then advance. |
| SHIFT_IN | Opcode `5`, clock pin in bits 19–17, new clock level in bit 16, zero in bits 15–3, and edge count minus one in bits 2–0 | Shift the other synchronized pin into bit 0 of the 8-bit shift register on each specified clock edge. Older bits shift left. Advance after the selected count. |
| BRANCH_BYTE | Opcode `6`, mask in bits 19–12, expected value in bits 11–4, and target in bits 3–0 | Jump if the masked receive byte equals the expected value. Otherwise advance. |
| BRANCH_EQ | Opcode `7`. With bit 19 clear, bits 18–14 are zero, byte in bits 13–6, target in bits 5–0. With bit 19 set, bits 18–15 are zero, byte in bits 14–7, target in bits 6–0. | Jump if the whole shift register equals the expected byte. Otherwise advance. |
| LOAD_BYTE | Opcode `8`, zero in bits 19–8, immediate byte in bits 7–0 | Load the shift register. |
| LOAD_PAIR | Opcode `8`, bits 19–18 set to `10`, register pair in bits 17–16, high and low bytes in bits 15–0. | Load adjacent scratch registers `2*pair` and `2*pair+1`. |
| SHIFT_OUT | Opcode `9`, clock pin `1` in bits 19–17, new clock level in bit 16, zero in bits 15–3, and edge count minus one in bits 2–0 | On each selected edge, drive SDA low for a zero MSB or release it for a one. Shift the register left. Advance after the selected count. |
| JUMP / CALL / RETURN | Opcode `A`. Subcommand in bits 19–18 is `00` for jump, `10` for call, `01` for return. Bits 17–7 are zero. Target in bits 6–0, zero for return. | Jump, call with one saved return address, or return to that address. |
| TIMER_START / BRANCH_TIMER / BRANCH_ELAPSED | Opcode `B`. Start uses bits 19–16 zero and a deadline in bits 15–0. The branches use bits 19–18 `10` or `01`, respectively, bits 17–7 zero, and target bits 6–0. | Reset elapsed time and set a deadline, branch once that deadline passes, or branch on the result of COMPARE_ELAPSED. Time is counted in 256-clock units and saturates instead of wrapping. |
| SCRATCH | Opcode `C`, bits 19–4 zero, store flag in bit 3, scratch register in bits 2–0. | Move a byte between the shift register and one of eight scratch registers. Set bit 3 to store. |
| BRANCH_SCRATCH | Opcode `C`, bit 19 set, bits 18–10 zero, scratch register in bits 9–7, target in bits 6–0. | Jump if the selected scratch byte equals the shift register. |
| BRANCH_PINS | Opcode `D`, bits 19–9 zero, expected pin levels in bits 8–7, target in bits 6–0. | Jump if both synchronized inputs match. |
| BRANCH_BIT | Opcode `E`, bits 19–11 zero, bit index in bits 10–8, expected value in bit 7, target in bits 6–0. | Jump if the selected shift-register bit matches. |
| COMPARE_ELAPSED | Opcode `F`, threshold in bits 19–0, in 256-clock units. | Save whether elapsed time has reached the threshold, for BRANCH_ELAPSED. |
| HALT | `0x000000` | Stop executing and retain the pin level. |

Reaching the end of the uploaded program or encountering an unsupported
instruction also stops execution. Timed instructions require a nonzero duration.

## How to test

Run the `test` workflow in GitHub Actions. The tests upload programs through
the loader pins and check a four-clock high pulse, a six-clock low period,
and UART frames for `0x55` and `0xA3`. The UART examples use 8N1 and 174
clocks per bit, approximately 115200 baud at 20 MHz.

The input-response test starts with SCL high, brings it low, then raises it
again. The uploaded program pulls SDA low on the fourth system-clock rising
edge after the test raises SCL, holds it for four clocks, and releases it.

The I²C address demo uses 16 instruction slots. It waits for START,
receives one address byte, and ACKs either direction for the configured
7-bit address. It starts pulling SDA low during the low phase before the
ninth clock and releases SDA after the ninth falling edge. Reset and reload
for each demonstration transaction.

The TMP117 ID demo accepts a pointer write of `0x0F` at I²C address `0x48`.
After the repeated START and read address, it sends `0x01` and `0x17` at
100 kHz. The controller ACKs the first byte and NACKs the second. The test
also checks that the program NACKs an unsupported register pointer. A new
transaction with this ID-only image requires reset and reload.

The TMP117 startup image continues serving requests after STOP. It accepts
the driver's address-only probe, reads device ID, and supports the config
read-modify-write that sets Soft_Reset. On upload or software reset, it
starts a simulated conversion (125 ms by default). While conversion is
pending it returns config `0x0220` and temperature `0x8000`. When the
conversion finishes, config bit 13 reports Data_Ready and temperature
returns `0x0C80` (25 °C) in the startup image. A config or temperature read
clears Data_Ready for the current reading.

The scripted image uses the same register interface. Each step supplies a
temperature and a time relative to the first completed reading. A read reports
the most recent due step. Each new step sets Data_Ready, and soft reset
restarts the timeline. This model supports the register behavior exercised by
the startup and fan demos.

Run `python test/i2c_program.py 0x48` to print the upload frame for the
address-ACK program.
Run `python test/i2c_program.py --tmp117-id` for the combined ID-read program.
Run `python test/tmp117_program.py` for the startup image. The startup
cocotb test uses an 8 ms conversion and a bounded poll loop to keep CI fast.

Run `python test/tmp117_program.py --scenario examples/fan_cycle.toml` to
generate the scripted upload frame. The example gives 25 °C, then 80 °C at
three seconds, then 25 °C at six seconds, measured from the first completed
conversion. The fan test uses the same temperatures with shortened times,
reads them across I²C, and checks the controller's 50 °C threshold gives
off, on, then off. For a hardware demonstration, the
`examples/tmp117_fan/tmp117_fan.ino` sketch uses the stock Adafruit TMP117
library and shows the fan state on the Arduino's built-in LED.

Run `python test/uart_program.py 0x55` from the repository root to print the
complete upload frame as hexadecimal nibbles.
