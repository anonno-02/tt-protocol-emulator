# Architecture and instruction set

[Project overview](../README.md) · [Demo and bench guide](bench.md) · [Verification](../test/README.md)

## Architecture

Vicarius runs one uploaded program at a time. The [loader](../src/loader.v) receives nibbles from the host. The [engine](../src/engine.v) executes the uploaded words, reads synchronized pins, and updates output levels and directions. The [top-level wrapper](../src/project.v) connects them to the Tiny Tapeout pads.

```mermaid
flowchart LR
    host["Host"] --> loader["Nibble loader"]
  loader --> program["256 × 24-bit program store"]
  loader --> data["64-byte data buffer"]
    program --> engine["20 MHz instruction engine"]
    engine <--> data
    engine <--> pads["8 bidirectional pins"]
```

The engine includes an 8-bit shift register, eight scratch bytes, a single return address, and an elapsed-time counter. Inputs pass through two synchronizer registers before the engine reads their level or detects edges. Open-drain instructions either pull a pin low or release it to an external pull-up. The project clock period is 50 ns at the documented 20 MHz operating point.

## Upload frame

Hold `LOAD_REQ` low during reset. To send a nibble, set `ui_in[3:0]`, toggle `ui_in[4]`, then hold the nibble until `uo_out[0]` matches the new request level.

| Field | Size | Meaning |
| --- | --- | --- |
| Program length | 2 nibbles | 1–128 instruction words |
| Program words | 6 nibbles per word | 24-bit instructions |
| Optional buffer section | `B` + 2 count nibbles + 2 nibbles per byte | Preload 1–32 bytes at address zero |
| Run | `A` | Start after the complete frame |

Multi-nibble fields are sent least significant nibble first. The loader acknowledges each received nibble. Reset releases the eight pins and enables another upload. [Board loader](../examples/demoboard_loader.py)

An extended frame starts with the nibbles `0 0 1`, followed by two nibbles for the instruction count minus one, two for the data byte count, the instruction words, the data bytes, and the RUN nibble `A`. The limits are 256 instruction words and 64 data bytes. A zero data count omits the data bytes. The generator automatically uses this format for larger uploads. Use `extended=True` when a smaller upload needs the expanded data address space.

## Instruction set

Instructions are 24 bits wide. Bit 23 is the most significant bit. Branch destinations are zero-based addresses within the uploaded program. Unsupported encodings and out-of-range destinations stop execution.

Extended frames enable the following address bits. The low seven target bits stay in bits 6–0. The short forms of `BRANCH_BYTE` and `BRANCH_EQ` retain their existing ranges.

| Instruction | Bit carrying target bit 7 |
| --- | ---: |
| BRANCH_PIN, BRANCH_DATA_END, JUMP, CALL, BRANCH_TIMER, BRANCH_ELAPSED | 7 |
| BRANCH_EQ long form | 15 |
| BRANCH_SCRATCH | 10 |
| BRANCH_PINS | 9 |
| BRANCH_BIT | 11 |

Extended `DATA_SEEK` uses bits 5–0. The buffer pointer saturates at 64 in extended mode or 32 in legacy mode. Reads at that boundary return zero and writes have no effect.

### Pins and shifts

| Instruction | Encoding | Effect |
| --- | --- | --- |
| DRIVE | Opcode `1` in bits 23–20, pin 0–7 in bits 19–17, output level in bit 16, and duration in bits 15–0 | Drive the selected pin for exactly 1–65,535 clocks before the next instruction. Other pins retain their state. |
| OPEN_DRAIN | Opcode `2`, pin 0–7 in bits 19–17, pull-low flag in bit 16, and duration in bits 15–0 | With bit 16 set, pull the selected pin low. With bit 16 clear, release it. Hold for 1–65,535 clocks. |
| WAIT_EDGE | Opcode `4`, edge pin 0–7 in bits 19–17, new level in bit 16, zero in bits 15–2. For pin 0 or 1, bit 1 enables checking the other pin against bit 0. | Wait for the specified synchronized input transition and optional qualifier, then advance. |
| SHIFT_IN | Opcode `5`, using the shift format below. | Sample the selected data pin at each selected clock edge. MSB-first shifts left and inserts at bit 0. LSB-first shifts right and inserts at bit 7. Advance after the selected count. |
| SAMPLE_IN | Opcode `5`, input pin 0–7 in bits 19–17, bit 15 set, and bits 16 and 14–0 zero. | Shift in the selected synchronized input immediately and advance. |
| SHIFT_OUT | Opcode `9`, using the shift format below. | At each selected clock edge, drive the data pin low for a zero bit or release it for a one. MSB-first sends bit 7 and shifts left. LSB-first sends bit 0 and shifts right. Fill with zeros and advance after the selected count. |
| SET_PINS | Bits 23–16 are `0xD8`. Bits 15–0 carry one two-bit action per pin, starting with pin 0 in bits 1–0. | Apply all actions on one clock and advance. `00` preserves direction and level, `01` releases the pin and clears its output latch, `10` drives low, and `11` drives high. |

### Registers and packet data

| Instruction | Encoding | Effect |
| --- | --- | --- |
| LOAD_BYTE | Opcode `8`, zero in bits 19–8, immediate byte in bits 7–0 | Load the shift register. |
| LOAD_PAIR | Opcode `8`, bits 19–18 set to `10`, register pair in bits 17–16, high and low bytes in bits 15–0. | Load adjacent scratch registers `2*pair` and `2*pair+1`. |
| DATA_SEEK | Bits 23–16 are `0x8C`, bits 15–5 are zero, and bits 4–0 select a buffer address. | Set the data pointer to address 0–31. |
| DATA_READ / DATA_WRITE | `0x8D0000` reads and `0x8D0001` writes. | Move a byte between the selected buffer address and the shift register, then advance the data pointer. |
| BURST_PERIOD | `0x8F0ppp`. | Set the serial period in core clocks. Clocked exchange uses this as a half-period. Timed TX uses it as one bit period. |
| BURST_PINS | `0x8F1ppp`. Bits 11:9 select clock, 8:6 TX, 5:3 RX, 2 idle high, 1 sample on the trailing edge, and 0 LSB first. | Map the serial pins and choose the sample edge and bit order. Timed TX uses the TX pin and bit order. |
| BURST_TRANSFER | `0x8F2000` plus bit 7 for an external clock, bit 6 for timed TX, and bits 5:0 for byte count minus one. Clear both mode bits for a generated clock. | Transfer 1–64 bytes starting at the data pointer and wait for completion. Either clocked mode writes received bytes back over transmitted bytes. Setting both mode bits reports a fault. |
| SCRATCH | Opcode `C`, bits 19–4 zero, store flag in bit 3, scratch register in bits 2–0. | Move a byte between the shift register and one of eight scratch registers. Set bit 3 to store. |

### Branches and timing

| Instruction | Encoding | Effect |
| --- | --- | --- |
| BRANCH_PIN | Opcode `3`, input pin 0–7 in bits 19–17, expected level in bit 16, zero in bits 15–7, and target address in bits 6–0 | Jump if the synchronized input matches. Otherwise advance. |
| BRANCH_BYTE | Opcode `6`, mask in bits 19–12, expected value in bits 11–4, and target in bits 3–0 | Jump if the masked receive byte equals the expected value. Otherwise advance. |
| BRANCH_EQ | Opcode `7`. With bit 19 clear, bits 18–14 are zero, byte in bits 13–6, target in bits 5–0. With bit 19 set, bits 18–15 are zero, byte in bits 14–7, target in bits 6–0. | Jump if the whole shift register equals the expected byte. Otherwise advance. |
| BRANCH_DATA_END | Bits 23–16 are `0x8E`, bits 15–7 are zero, and bits 6–0 select the branch target. | Jump if the data pointer is at or beyond the end of the written data. Otherwise advance. |
| JUMP / CALL / RETURN | Opcode `A`. Subcommand in bits 19–18 is `00` for jump, `10` for call, `01` for return. Bits 17–7 are zero. Target in bits 6–0, zero for return. | Jump, call with one saved return address, or return to that address. |
| TIMER_START / BRANCH_TIMER / BRANCH_ELAPSED | Opcode `B`. Start uses bits 19–16 zero and a deadline in bits 15–0. The branches use bits 19–18 `10` or `01`, respectively, bits 17–7 zero, and target bits 6–0. | Reset elapsed time and set a deadline, branch once that deadline passes, or branch on the result of COMPARE_ELAPSED. Time is counted in 256-clock units and saturates instead of wrapping. |
| WAIT_CLOCKS | Bits 23–16 are `0xB1`, and bits 15–0 hold a duration of 1–65,535 clocks. | Delay the next instruction by exactly that many system clocks, preserving pin levels and directions. |
| BRANCH_SCRATCH | Opcode `C`, bit 19 set, bits 18–10 zero, scratch register in bits 9–7, target in bits 6–0. | Jump if the selected scratch byte equals the shift register. |
| BRANCH_PINS | Opcode `D`, bits 19–9 zero, expected pin levels in bits 8–7, target in bits 6–0. | Jump if synchronized inputs 1 and 0 match. |
| BRANCH_BIT | Opcode `E`, bits 19–11 zero, bit index in bits 10–8, expected value in bit 7, target in bits 6–0. | Jump if the selected shift-register bit matches. |
| COMPARE_ELAPSED | Opcode `F`, threshold in bits 19–0, in 256-clock units. | Save whether elapsed time has reached the threshold, for BRANCH_ELAPSED. |
| HALT | `0x000000` | Stop executing and retain the pin level. |

Reaching the end of the uploaded program or encountering an unsupported
instruction also stops execution. Timed instructions require a nonzero duration.

## Shift instruction format

For both shift instructions, bits 19–17 select the clock pin, bit 16 selects
rising (`1`) or falling (`0`) edges, and bits 2–0 hold the edge count minus one
(1–8 edges). The engine uses synchronized pin inputs to detect the edges.

For programmable pin selection, bit 14 is set, bit 13 is set for LSB-first
or cleared for MSB-first, and bits 12–10 select a data pin distinct from the
clock pin. Bit 15 and bits 9–3 are zero. Legacy words with bits 15–3 all zero
shift MSB-first. Legacy SHIFT_IN uses pins 0 and 1 with the pin roles chosen
by the clock field. Legacy SHIFT_OUT uses clock pin 1 and data pin 0.

On a short receive, new bits occupy the low end of the register for MSB-first
or the high end for LSB-first. The shift register retains any older bits that
remain after shifting. SHIFT_OUT is open-drain, so use a pull-up on the selected
data pin and release it explicitly when the program needs it as an input again.

The Python encoder exposes the selectors as keyword arguments.

```python
from uart_program import shift_in, shift_out

shift_in(7, 1, bits=8, data_pin=5, lsb_first=True)
shift_out(0, bits=8, clock_pin=7, data_pin=5, lsb_first=True)
```

## Data buffer

The data pointer starts at zero on RUN. Preloaded bytes start at address 0.
Each DATA_READ or DATA_WRITE advances the pointer by one up to the frame's buffer limit. Writing to an address
extends the end of the written data if necessary. Unwritten addresses read as
zero, including gaps before the end. Reset empties the buffer.

### Buffered transfers

Use an extended upload frame for the burst instructions. The program configures the pins, seeks to the first buffer byte, and starts the transfer. Generated-clock exchanges use a half-period of 4–4095 core clocks. Timed TX uses one push-pull output and a period of 2–4095 core clocks. Either clocked mode requires three distinct pins. All modes use the existing writable data buffer. Uninitialized bytes transmit as zero.

For an external clock, use `configure_burst(None, clock=6, tx=2, rx=4)` and `burst_transfer(length, external_clock=True)`. This example mapping takes SCK on `uio[6]`, sends on `uio[2]`, and receives on `uio[4]` in mode 0 and MSB first. The external controller holds SCK at the configured idle level until the burst is armed, then supplies both edges of each bit. The clock and RX pins are inputs during the transfer. The engine advances on synchronized edges and can wait indefinitely while the clock pauses. The final trailing edge completes the burst. Keep the software clock and RX pins released before and after the transfer. The 60 MHz RTL tests use at least six core clocks between external edges and keep RX stable across the sampling edge.

The burst controls its selected pins until completion, then restores the program's previous pin state. For SPI, the program drives SCK to its selected idle level before starting and controls chip select separately. Clocked exchange samples the synchronized input and stores each received byte in place. Timed TX leaves the buffer intact. The software data pointer stays at the starting address.

On success, the shift register receives `0`. A transfer with missing pin configuration, invalid timing or pin assignments, or a range beyond the buffer receives `1` and leaves the pins and buffer alone. Reset stops the burst and releases the pins. Use the burst instructions only on the revised RTL.

This five-word upload sends 16 raw bits at 1.5 Mbit/s on `uio[6]` with a 60 MHz core clock. The output returns high after the final bit.

```python
from burst_program import burst_transfer, configure_burst
from uart_program import HALT, drive, print_upload

program = [drive(1, 8, pin=6), *configure_burst(40, tx=6),
           burst_transfer(2, timed_tx=True), HALT]
print_upload(program, data=b"\x52\xA6", extended=True)
```

## Assemble a program

The Python assembler resolves labels to instruction addresses. Declaring a
label consumes zero slots. Name pins in `Assembler(pins=...)`, look them up with
`pin()`, and pass them to the instruction encoders. Use `emit()` for encoded
words and `target()` for encoders that accept the destination as their last
argument. The assembler checks each branch's address range.

This six-instruction example sends each uploaded byte MSB-first from `uio[5]`
on falling edges of an external clock on `uio[7]`. It releases the data pin
and raises `uio[3]` after the last byte. Use a pull-up on the data pin.
Run the example from the `test` directory or add `test` to Python's import path.
`print_upload()` writes the frame to stdout and reports instruction usage on stderr.

```python
from assembler import Assembler
from uart_program import (
    HALT, branch_data_end, data_read, jump, print_upload, set_pins, shift_out,
)

program = Assembler(pins={"CLOCK": 7, "DATA": 5, "DONE": 3})
clock, data = program.pin("CLOCK"), program.pin("DATA")
done_mask, data_mask = 1 << program.pin("DONE"), 1 << data
program.label("next_byte")
program.target(branch_data_end, "done")
program.emit(
    data_read(),
    shift_out(0, clock_pin=clock, data_pin=data),
)
program.target(jump, "next_byte")
program.label("done")
program.emit(
    set_pins(done_mask | data_mask, enables=done_mask, levels=done_mask),
    HALT,
)
print_upload(program.assemble(), data=b"\xA6\x35")
```
