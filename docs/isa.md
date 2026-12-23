# Architecture and instruction set

[Project overview](../README.md) · [Demo and bench guide](bench.md) · [Verification](../test/README.md)

## Architecture

Vicarius V0.5 runs one uploaded program at a time. The [loader](../src/loader.v) receives nibbles from the host. The [engine](../src/engine.v) executes the uploaded words, reads synchronized pins, and updates output levels and directions. The [top-level wrapper](../src/project.v) connects them to the Tiny Tapeout pads.

The V1.0 H2 candidate instantiates the same engine twice and shares its loader. Each engine has a separate 256-word instruction memory and 64-byte packet buffer. The wrapper applies the upload-selected pin allocation and broadcasts the launch pulse. See [dual-image loading](#v10-dual-images-h2).

```mermaid
flowchart LR
    host["Host"] --> loader["Nibble loader"]
  loader --> program["256 × 24-bit program store"]
  loader --> data["64-byte data buffer"]
    program --> engine["Instruction engine"]
    engine <--> data
    engine <--> pads["8 bidirectional pins"]
```

The engine includes an 8-bit shift register, eight scratch bytes, a single return address, and an elapsed-time counter. Inputs pass through two synchronizer registers before the engine reads their level or detects edges. Open-drain instructions either pull a pin low or release it to an external pull-up. Legacy programs use a 20 MHz core clock (50 ns). The framed buffered USB programs use 60 MHz (16.667 ns). Program timing is expressed in core clocks. [Frozen RTL checkpoint](../test/README.md#framed-buffered-rtl-freeze-at-60-mhz)

## Upload frame

Hold `LOAD_REQ` low during reset. To send a nibble, set `ui_in[3:0]`, toggle `ui_in[4]`, then hold the nibble until `uo_out[0]` matches the new request level.

| Field | Size | Meaning |
| --- | --- | --- |
| Program length | 2 nibbles | 1–128 instruction words |
| Program words | 6 nibbles per word | 24-bit instructions |
| Optional buffer section | `B` + 2 count nibbles + 2 nibbles per byte | Preload 1–32 bytes at address zero |
| Run | `A` | Start after the complete frame |

Multi-nibble fields are sent least significant nibble first. The loader acknowledges each received nibble. Reset releases the eight pins and enables another upload. [Board loader](../examples/demoboard_loader.py)

An extended frame starts with the nibbles `0 0 1`, followed by two nibbles for the instruction count minus one, two for the data byte count, the instruction words, the data bytes, and the RUN nibble `A`. The limits are 256 instruction words and 64 data bytes. A zero data count omits the data bytes. The generator automatically uses this format for larger uploads. Use `extended=True` when a smaller upload needs extended instructions or the expanded data address space.

### V1.0 marked words (H1)

The single-engine development branch accepts version 2. The prefix is `0 0 2`, with the same word count minus one and data count fields as version 1. Each word has eight nibbles, least significant first. Bits 23–0 carry the existing instruction. Bits 31–24 carry eight independent event bits. Versions 0 (legacy) and 1 retain six nibbles per word and clear the marker byte on every write.

```python
from assembler import Assembler
from uart_program import drive, HALT, print_upload

program = Assembler()
program.label("output_started")
program.emit(drive(1, 5), HALT)
words = program.assemble(markers={"output_started": 0x81})
print_upload(words, marked=True)
```

The explicit `marked=True` selects version 2 even when all masks are zero. The existing encoders still accept 24-bit instructions. A marker belongs to a committed instruction, and the engine registers the mask on the execution edge. A timed drive emits on its first clock. A wait, shift or accepted burst emits on completion. A self-jump emits once on each executed clock. HALT, invalid instructions, rejected burst requests, reset and stalls produce zero. In H1, `ui_in[5]` selects the low (0) or high (1) nibble of the current registered mask on `uo_out[4:1]`. For adjacent committed instructions the output can be nonzero on consecutive clocks. Sample once per clock. This temporary pin interface supports observable RTL and future gate-level checks. H4 adds an event readout mode using the same output nibble.

### V1.0 dual images (H2)

Version 3 shares one nibble loader between two private engines. The format is:

| Field | Nibbles |
| --- | --- |
| Prefix | `0 0 3` |
| Locked pin mode | `1` for 6+2 or `2` for 4+4 |
| A image | Two count-minus-one nibbles, two data-count nibbles, eight nibbles per word, two per byte, `A` to arm |
| B image | Same fields, then final `A` to launch both engines |

The image fields use the version-2 representation. Each image has 1–256 words and 0–64 data bytes. A's arm delimiter switches the shared loader to B, resetting its address and data cursors. The final delimiter pulses RUN for both engines on the same core clock. Reset releases the eight physical pins and returns the loader to version detection. Bad modes, counts and delimiters lock the loader until reset. An incomplete image remains inactive while the loader awaits more nibbles.

| Mode | Lane A local pins | Lane B local pins |
| --- | --- | --- |
| Legacy or version 1/2 | 0–7 → physical 0–7 | Held reset |
| Version 3 mode 1 | 0–5 → physical 0–5 | 0–1 → physical 6–7 |
| Version 3 mode 2 | 0–3 → physical 0–3 | 0–1 → physical 6–7, 2–3 → physical 4–5 |

Unassigned logical inputs read zero. Outputs from unassigned local pins cannot drive another lane's physical pins. Ownership is fixed until reset. The engines have independent instruction and working memories, timers, program counters and buffered transfer hardware. For marker inspection, `ui_in[6]` selects A (0) or B (1) in split modes and `ui_in[5]` selects the low or high nibble on `uo_out[4:1]`.

Use `dual_upload_nibbles(program_a, program_b, mode=1, data_a=..., data_b=..., pins_a=..., pins_b=...)` from `uart_program.py`. Pin declarations are lane-local and checked against the chosen mode. The host parser validates both image lengths and delimiters. The board loader defaults version 3 to 60 MHz. Older images retain the 20 MHz default, with an explicit clock override available. The H2 format is for the V1.0 development revision.

### V1.0 programmable timing rules (H3)

Version 4 extends the dual-image frame. Each rule compares a pair of marked instruction events on the shared core-clock timeline.

| Field | Nibbles |
| --- | --- |
| Prefix and pin mode | `0 0 4`, then mode `1` or `2` |
| Feedback selectors | One nibble, bits 1–0 select the rule for A, bits 3–2 select for B |
| Rule 1 and rule 2 | For each, start mask (4), stop mask (4), minimum clocks (6), maximum clocks (6) |
| A and B images | Same counts, words, data and delimiters as version 3 |

Each multi-nibble field is least significant nibble first. Rule masks cover the 16-bit concatenation of B's tags (high byte) and A's tags (low byte). Any set bit in the mask matches. A disabled rule has all four fields zero. An enabled rule has both masks nonzero and 0 ≤ minimum ≤ maximum ≤ 0xffffff. Each feedback selector is 0 for disabled, 1 for rule 1, or 2 for rule 2. The loader checks configuration and rejects invalid fields or selections before launch.

| Status | Value |
| --- | --- |
| Idle or awaiting stop | `00` |
| Pass, inclusive timing window | `01` |
| Early stop | `10` |
| Timeout at maximum plus one | `11` |

A start and stop on the same commit edge measure zero clocks. The rule accepts one outstanding start, ignores subsequent starts until completion and sets a sticky overlap bit. A start at the expiry edge is also an overlap and is discarded. A new start clears the previous verdict. The 24-bit maximum is handled without wraparound. Results and overlap become visible four core clocks after the decision edge. A branch on the next edge sees the updated value.

In split mode with feedback selected, the chosen two-bit status appears on local inputs 7–6, bypassing the external pin synchronizers for those reserved virtual inputs. The physical outputs remain governed by the allocation. At the H3 observation interface, `ui_in[6]` selects rule 1 or rule 2. `uo_out[6:5]` carries its status and `uo_out[7]` its sticky overlap. The marker nibble and loader ACK retain their H2 meanings.

Use `timed_dual_upload_nibbles(..., rules=((start, stop, min, max), None), feedback=(0, 1), mode=1)` for one active rule observed by B. The two image arguments, data and pin declarations match version 3. Legacy and version 1–3 frames leave the rules disabled and preserve previous input behavior.

### V1.0 event capture (H4)

Version 5 adds a recorder configuration nibble to version 4 and allows a single marked engine as well as either split allocation.

| Field | Nibbles |
| --- | --- |
| Prefix | `0 0 5` |
| Event recorder configuration | One nibble, `0` disabled or `1` enabled |
| Pin mode | `0` (8+0), `1` (6+2), `2` (4+4) |
| Feedback selectors | Same as version 4, both zero in 8+0 mode |
| Timing rules | 40 nibbles, same as version 4 |
| Program images | One version-2 image body in 8+0 mode, two in split modes |

Use `event_upload_nibbles(program_a, program_b, mode=1, rules=..., feedback=...)` from [uart_program.py](../test/uart_program.py). In 8+0 mode omit program B. Legacy and version 1–4 uploads leave event capture disabled. A hardware study built with `VICARIUS_NO_EVENT_RECORDER` excludes the event SRAM and rejects version 5.

**Capture format.** Launch is source cycle zero. Markers emitted on source edge E are sampled on E+1 and recorded with timestamp E relative to launch. At most one 32-bit word is appended per source cycle, merging both tag bytes.

| Bits | Meaning |
| --- | --- |
| 31–16 | Unsigned elapsed cycles since launch or the previous record |
| 15–8 | Lane B marker mask |
| 7–0 | Lane A marker mask |

After 65,535 quiet cycles, append `FFFF0000`. A nonzero event at the same boundary takes that slot. At 256 records the bank becomes full and preserves all existing words. An additional event or due empty extension sets the sticky lost flag. The capture clock runs until an explicit stop or source cycle `FFFFFFFF`, when the range flag is set. Stop includes the source edge preceding the accepted stop command. The protocol engines run independently throughout capture, overflow and readback.

#### Event host readout

After a valid version-5 launch, send these commands over the existing request/ACK handshake. Keep data and request stable until ACK matches. The recorder delays ACK until the requested nibble is ready, including synchronous SRAM reads.

| Command | Meaning |
| --- | --- |
| `B` | Freeze the event capture. Protocol execution continues. Repeated stop is harmless. |
| `C` | Start or restart a read stream and return its first header nibble. If capture is active, return zero and an empty stream. |
| `D` | Advance to the next nibble, returning zero beyond the end of a stream. |
| `E` | End read mode and restore live marker observation. |

The response uses `uo_out[4:1]`. ACK remains on bit 0 and rule status and overlap remain on bits 7–5. The host reads nibbles least significant first, eight per word. Read the first nibble with `C`, then use `D` for the rest. The first two words are metadata, followed by exactly the valid count of chronological event records.

| Header word | Bits | Meaning |
| --- | --- | --- |
| 0 | 7–0 | Readout format identifier, `1` |
| 0 | 8 | Capture enabled |
| 0 | 9 | Full (256 records retained) |
| 0 | 10 | Lost record |
| 0 | 11 | Timestamp range exhausted |
| 0 | 15–12 | Reserved zero |
| 0 | 24–16 | Valid record count, 0–256 |
| 0 | 31–25 | Reserved zero |
| 1 | 31–0 | Last source cycle included in capture (zero if disabled) |

Reset invalidates the entire bank by clearing its count and flags. The host can reread a frozen bank from address zero. A new capture requires reset and another upload. Full without lost describes a complete interval through the end cycle. With lost set, offline replay is limited to the last retained record's source cycle. The [host decoder](../tools/event_capture.py) validates the header, exports timestamped CSV and replays timing windows.

### V1.0 waveform capture (H5)

The independent waveform-only build uses `VICARIUS_WAVEFORM_ONLY`. Version 6 loads either a single marked engine or two split engines, timing rules, and a waveform configuration. This build has three SRAMs and accepts versions 0–4 plus version 6. The event-only H4 candidate retains version 5.

| Field | Nibbles | Encoding |
| --- | ---: | --- |
| Prefix | 3 | `0 0 6` |
| Enable | 1 | 0 disabled, 1 enabled |
| Divider | 3 | D−1, D in 1–1,024, upper two bits zero |
| Pre-trigger history | 2 | P in 0–255 |
| Event trigger | 4 | 16-bit marker mask, B high byte, A low byte |
| Rule trigger | 1 | 0 disabled, 1/2/3 rule 1 pass/early/timeout, 5/6/7 rule 2 pass/early/timeout |
| Rising input edge mask | 2 | Eight physical input pins |
| Falling input edge mask | 2 | Eight physical input pins |
| Manual trigger enable | 1 | 0 or 1 |
| Pin mode | 1 | 0 (8+0), 1 (6+2), 2 (4+4) |
| Timing rules and feedback | 41 | Version-4 selector and masks/thresholds |
| Program images | Variable | One marked image body in 8+0, two in split modes |

All multi-nibble fields are least significant first. The [assembler helper](../test/uart_program.py) is `waveform_upload_nibbles(..., divider=60, pre=64, event_mask=0x100)`. Trigger sources are ORed, with simultaneous causes retained. A rule trigger matches a transition to the selected registered outcome. A pin trigger observes the synchronized physical input, independent of virtual feedback. The first trigger is latched at core-clock resolution and subsequent triggers are ignored until reset and a new upload.

Samples are taken at source cycles 0, D, 2D, and so on. Source cycle zero is launch. The recorder observes registered data on the following edge, aligned with the H4 event timestamp. Before the trigger the ring retains up to the most recent P scheduled samples. With P=0 it reserves all slots for the trigger and post-trigger samples. The trigger sample is the first scheduled sample at or after the trigger. Then the recorder saves exactly 255−P scheduled samples, unless stopped manually or by timestamp range exhaustion. An early trigger can retain fewer than P historical samples. The oldest address advances when pre-trigger history is replaced.

| Sample bits | Meaning |
| --- | --- |
| 7–0 | Synchronized physical inputs |
| 15–8 | Physical output latch values |
| 23–16 | Physical output enables |
| 25–24 | Rule 1 registered verdict |
| 27–26 | Rule 2 registered verdict |
| 28 | Trigger sample flag |
| 31–29 | Reserved zero |

The `B`, `C`, `D`, and `E` commands use the H4 stop/begin/next/exit handshake. `F` requests a manual trigger when enabled. A stop freezes the retained history without affecting the engines. A read before freeze returns zero. The host reads the five metadata words below followed by the valid sample count of chronological words, each least significant nibble first. An SRAM read may extend ACK until the requested nibble is ready.

| Header word | Bits | Meaning |
| --- | --- | --- |
| 0 | 7–0 | Format identifier 2 |
| 0 | 8 | Enabled |
| 0 | 9 | Trigger latched |
| 0 | 10 | Trigger sample retained |
| 0 | 11 | Timestamp range exhausted |
| 0 | 12 | Truncated pre/post interval (early trigger or incomplete post-trigger capture) |
| 0 | 13 | Pre-trigger history replaced |
| 0 | 14 | Full (256 samples) |
| 0 | 15 | Reserved zero |
| 0 | 24–16 | Valid sample count |
| 0 | 31–25 | Reserved zero |
| 1 | 31–0 | Last source cycle included in capture |
| 2 | 31–0 | First trigger cycle, zero if untriggered |
| 3 | 31–0 | First retained sample cycle, zero if no samples |
| 4 | 7–0 | Oldest physical SRAM address |
| 4 | 15–8 | Configured P |
| 4 | 25–16 | D−1 |
| 4 | 29–26 | Cause bits: event, rule, pin edge, manual (low to high) |
| 4 | 31–30 | Reserved zero |

Reset clears validity, metadata and the read session. No SRAM clear is required. The [VCD decoder](../tools/waveform_capture.py) validates metadata and reconstructs each absolute sample timestamp with integer rounding. It also exports the exact trigger edge between samples and the separate trigger-sample flag.

### V1.0 dual capture (H6)

The four-SRAM default build contains both independent recorders and accepts all previous upload formats. Version 5 selects the event bank and version 6 the waveform bank; both use their original frame format. Version 7 enables either, both, or neither recorder while preserving a single launch epoch.

| Field | Nibbles |
| --- | --- |
| Prefix | `0 0 7` |
| Enable flags | One nibble, bit 0 enables event capture, bit 1 enables waveform capture, bits 3–2 zero |
| Waveform configuration | 15 nibbles, same fields as version 6 following its enable nibble |
| Pin mode, feedback, timing rules and images | Same as version 6 |

Use `dual_trace_upload_nibbles(..., event_enable=True, waveform_enable=True, divider=60, pre=64, event_mask=0x100)`. The event bank logs merged tags and long gaps. The waveform bank independently writes according to its divider, trigger and history limits. Both observe the same registered source cycle. The shared timestamp advances while either bank remains active and saturates before wrap. Each bank preserves its own end cycle.

After a version-7 launch, commands `8` and `9` select the event and waveform banks respectively. The initial bank is the event recorder. The existing `B`, `C`, `D`, `E` commands act on the selected bank. `F` requests a manual trigger when the waveform bank is selected and manual triggering is enabled. Bank selection preserves both read cursors. A frozen bank can be read while its counterpart is still recording. The readout formats remain 1 (event) and 2 (waveform); only the selected recorder delays ACK to supply its nibble. Neither recorder owns the engines or their instruction/packet stores.

The independent event-only and waveform-only hardware study builds retain their original upload formats. The current source selects those builds with `VICARIUS_EVENT_ONLY` or `VICARIUS_WAVEFORM_ONLY`, respectively. `VICARIUS_NO_EVENT_RECORDER` excludes both recorders for the two-engine baseline study.

## Instruction set

Instructions are 24 bits wide. Bit 23 is the most significant instruction bit. Branch destinations are zero-based addresses within each uploaded program. Unsupported encodings and out-of-range destinations stop execution.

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
| DATA_READ_INDEXED / DATA_WRITE_INDEXED | Bits 23–16 are `0x8D`, bits 15–12 are zero, bits 11–6 select the base, bit 5 enables index advance, bit 4 is set, bit 3 selects write, and bits 2–0 select the scratch register. | Access the buffer at base plus the unsigned scratch byte. Extended frames only. |
| BURST_PERIOD | `0x8F0ppp`. | Set the serial period in core clocks. A generated clock uses this as a half-period. Timed TX and RX use it as one bit period. |
| BURST_PINS | `0x8F1ppp`. Bits 11:9 select clock, 8:6 TX, 5:3 RX, 2 idle high, 1 sample on the trailing edge, and 0 LSB first. | Map pins and choose the sample edge and bit order. Timed transfers use their data pin and bit order. |
| BURST_TRANSFER | `0x8F2000` plus bit 11 for RX clock recovery, bit 10 for USB bit stuffing, bit 9 for NRZI, bit 8 for timed RX, bit 7 for an external clock, bit 6 for timed TX, and bits 5:0 for byte count minus one. Clear all mode bits for a generated clock. | Transfer 1–64 payload bytes starting at the data pointer and wait for completion. Clocked modes and timed RX write captured bytes into the buffer. NRZI is available for timed TX and RX. USB bit stuffing and RX clock recovery require NRZI. |
| USB CRC5 and CRC16 transfers | `0x8F3000` for CRC5 or `0x8F4000` for CRC16, with the same low 12 bits as `BURST_TRANSFER`. | Generate and append the CRC on timed TX or check and discard it on timed RX. Both require LSB-first order, NRZI, and USB bit stuffing. |
| Framed USB transfers | `0x8F5000` without CRC, `0x8F6000` with CRC5, or `0x8F7000` with CRC16, with the same low 12 bits as `BURST_TRANSFER`. | TX appends EOP after all data, CRC and stuffing. RX uses both data pins and checks SYNC, PID complement and EOP. |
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

### Register-indexed data

Use `data_read_indexed(register, base=0, advance=False)` or `data_write_indexed(register, base=0, advance=False)` from `uart_program.py`. The base and index are added without wrapping. The selected scratch byte can point to a row shared by tables at different bases. With `advance=True`, an in-range access increments that scratch byte after the transfer. The ordinary data pointer keeps its position, so a program can gather indexed values into a sequential buffer.

The valid address range is 0–63. Reads of unwritten bytes and out-of-range reads return zero. Out-of-range writes leave the buffer intact, and an out-of-range access leaves the index unchanged. A successful write updates the buffer's written length just like DATA_WRITE.

### Buffered transfers

Use an extended upload frame for the burst instructions. The program configures the pins, seeks to the first buffer byte, and starts the transfer. Generated-clock exchanges use a half-period of 4–4095 core clocks. Timed TX uses one push-pull output and a period of 2–4095 core clocks. Either clocked mode requires three distinct pins. All modes use the existing writable data buffer. Uninitialized bytes transmit as zero.

For an external clock, use `configure_burst(None, clock=6, tx=2, rx=4)` and `burst_transfer(length, external_clock=True)`. This example mapping takes SCK on `uio[6]`, sends on `uio[2]`, and receives on `uio[4]` in mode 0 and MSB first. The external controller holds SCK at the configured idle level until the burst is armed, then supplies both edges of each bit. The clock and RX pins are inputs during the transfer. The engine advances on synchronized edges and can wait indefinitely while the clock pauses. The final trailing edge completes the burst. Keep the software clock and RX pins released before and after the transfer. The 60 MHz RTL tests use at least six core clocks between external edges and keep RX stable across the sampling edge.

The burst controls its selected pins until completion, then restores the program's previous pin state. For SPI, the program drives SCK to its selected idle level before starting and controls chip select separately. Clocked exchange samples the synchronized input and stores each received byte in place. Timed TX leaves the buffer intact. The software data pointer stays at the starting address.

For fixed-phase timed RX, use `configure_burst(period, rx=3)` and `burst_transfer(length, timed_rx=True)`. The receiver releases the selected pin and captures raw bits at a fixed cadence. With a period of 2–4095 core clocks, it samples the synchronized input after half the first bit period, rounded up, and then once per full period. The pad value at each sample is two core clocks older because of input synchronization. The program establishes the starting phase, for example by waiting for an edge before the burst. It can then read back the captured bytes at the original buffer address.

### NRZI

Set `nrzi=True` on a timed transfer. The `idle_high` setting seeds the initial line level at the start of each burst. TX toggles the line for a zero bit and holds it for a one. RX compares consecutive samples and stores a zero for a transition or a one for an unchanged level. The state carries across byte boundaries. [USB 2.0 specification, §7.1.8](https://www.usb.org/document-library/usb-20-specification)

For low-speed USB at a 60 MHz core clock, use a 40-clock period, `lsb_first=True`, and `idle_high=True` with D− as the primary line. In timed NRZI TX, `tx` drives D− and `clock` drives its complement on D+. Select distinct pins. In timed NRZI RX, set `rx` to D− and leave D+ released. RX decodes the sampled logical line level.

### RX clock recovery

Set `rx_recover=True` with `timed_rx=True` and `nrzi=True`. The receive period must be 8–4095 core clocks. Arm the burst while the line is idle. It waits for the first synchronized non-idle level and samples half a nominal bit period later. Subsequent transitions in the middle half of the interval between samples re-center the next sample half a period after the transition. During runs without a transition, sampling continues at the programmed nominal period.

Clock recovery can be combined with USB bit stuffing, either CRC width, and framed RX. It waits indefinitely for a start if the line stays idle. The program supplies the transfer length. [USB 2.0 specification, §7.1.15](https://www.usb.org/document-library/usb-20-specification)

### USB bit stuffing

Set `usb_stuff=True` with `nrzi=True` on a timed transfer. TX inserts a zero symbol after every six consecutive ones. RX requires a transition at that symbol and discards it before assembling bytes. The run starts at zero on each burst and carries across bytes. Include SYNC and the remaining packet bytes in one burst so the final one in SYNC counts toward the first run. The requested length counts buffer bytes. Each stuffed symbol adds one full bit period, including a required stuff bit after the final payload bit. [USB 2.0 specification, §7.1.9](https://www.usb.org/document-library/usb-20-specification)

### USB CRC

Pass `usb_crc=5` or `usb_crc=16` along with `nrzi=True` and `usb_stuff=True`. The first two buffer bytes are SYNC and PID. They pass through the burst and are excluded from the checksum. The checksum covers the following unstuffed bits. TX appends the CRC before stuffing and NRZI encoding. RX checks it after decoding and unstuffing. [USB 2.0 specification, §8.3.5](https://www.usb.org/document-library/usb-20-specification)

- **CRC5** uses exactly four buffer bytes. After SYNC and PID, use eight token bits in the third byte and the remaining three token bits in bits 2:0 of the fourth byte. TX ignores the upper five bits and RX clears them. The generated or checked CRC5 occupies those five bit times on the wire.
- **CRC16** uses 2–64 buffer bytes, including SYNC and PID. Length 2 sends or receives a zero-length data packet. The two CRC bytes are handled on the wire and consume zero buffer bytes.

### USB packet framing

Set `usb_frame=True` with `nrzi=True`, `usb_stuff=True`, and LSB-first pin configuration. Include SYNC `0x80` and the PID as the first two buffer bytes. Framed TX ends with two bit periods of SE0 (both lines low) and one bit period of J before restoring the software pin state. Leave the software pins released so that the end of TX returns the bus to high impedance. [USB 2.0 specification, §7.1.13](https://www.usb.org/document-library/usb-20-specification)

For framed RX, also set `rx_recover=True` and configure `rx` as D− and `clock` as D+. Both pins are released during reception. RX starts on a differential K, checks SYNC and the PID complement, and rejects SE0 or SE1 at a data sample. After the requested bytes, CRC and any trailing stuff bit, it checks two SE0 samples followed by a J sample. The upload chooses the expected packet length and validates the PID type, address, and endpoint. Successful RX completes during the final J symbol. The upload schedules any reply from that point. [USB 2.0 specification, §7.1.18](https://www.usb.org/document-library/usb-20-specification)

Burst status values are `0` for success, `1` for invalid configuration, `2` for a stuffing error, `4` for a CRC mismatch, and `8` for a framing error. A detected framing error takes precedence over a CRC mismatch. Completed bytes remain in the buffer on receive errors. Treat received bytes as unverified until status `0`. For transfers without CRC, RX commits a final byte followed by a required trailing stuff symbol only after validating that symbol. Reset stops the burst and releases the pins.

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
