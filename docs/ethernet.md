# 10 Mbit/s Ethernet simulation

[Project overview](../README.md) · [Instruction reference](isa.md) · [Verification](../test/README.md) · [Demo and bench guide](bench.md)

Vicarius uses uploaded firmware to encode and decode digital Manchester signals at a 60 MHz core clock. All programs below fit the frozen 256-word RTL and 64-byte data buffer. Each Manchester bit occupies six core clocks, with three clocks per half-bit.

## Program catalog

| Upload | Instruction words | Purpose |
| --- | ---: | --- |
| [Configurable MAC responder](#ethernet-configurable-mac-responder) | 256 | Filter a local unicast MAC and reply to the received source address |
| [Arbitrary-payload responder](#ethernet-arbitrary-payload-responder) | 250–256 | Echo or edit payload bytes using a fixed MAC pair |
| [Repeated command responder](#ethernet-repeated-command-responder) | 256 | Two command-dependent replies using a fixed MAC pair |
| [FCS-validated responder](#ethernet-fcs-validated-frame-responder) | 256 | Receive a valid frame and send one fixed reply |
| [Full-frame transmitter](#ethernet-full-frame-transmission) | 224 | Transmit 60 body bytes with preamble, SFD and generated FCS |
| [CRC-32 and FCS validation](#ethernet-crc-32-generation-and-fcs-validation) | 120 / 247 | Generate an FCS or validate a received frame |
| [Preamble and SFD detection](#ethernet-preamble-and-start-frame-delimiter) | 130 | Find the start of a frame and capture data |
| [Manchester receiver](#ethernet-manchester-receiver-and-clock-recovery) | 82 | Capture up to 64 raw bytes |
| [Manchester transmitter](#ethernet-manchester-transmitter) | 112 | Encode up to 32 raw bytes |

### Current responder at a glance

| Parameter | Value |
| --- | --- |
| Core clock | 60 MHz |
| Digital line rate | 10 Mbit/s |
| Frame size | 64 bytes including FCS |
| Complete wire reply | 72 bytes including preamble and SFD, 57.6 µs |
| Instruction and data memory | 256/256 words, 64/64 bytes |
| Reply start latency | 3.87–4.27 ms after reception |
| Verification | 10 transactions across two uploads, 5 accepted and 5 rejected |

The simulation models an idle-low, single-ended digital Manchester line and feedback from the CRC pads. An external Ethernet electrical interface and physical PHY validation remain bench work.

## Generate and verify an upload

Run the commands in the following sections from the repository root. The generator writes hex nibbles to stdout and reports instruction usage on stderr. For Windows PowerShell, replace redirection with `| Set-Content -Encoding ascii FILE`.

The targeted configurable-MAC regression can be run from the repository root with the existing simulator runner.

```powershell
$env:COCOTB_TEST_FILTER = 'test_ethernet_configurable_mac_responder_60mhz$'
python test/run_rtl.py
Remove-Item Env:COCOTB_TEST_FILTER
```

See the [full regression](../test/README.md#run-the-suite) and [SRAM instructions](../test/README.md#layout-and-gate-level-checks) for both memory implementations.

## Ethernet configurable MAC responder

The 256-word responder matches all six bytes of an upload-configured unicast local MAC. It accepts any received source address without a fixed-peer comparison, preserves the received type and 46-byte payload, replies to the actual source MAC, uses the configured local MAC as its reply source, and generates the FCS on-chip. It accepts successive minimum-size frames without a reset or reload between transactions.

Generate an upload for a local address of `02:13:57:9B:DF:24`.

```sh
python test/ethernet_program.py --receive 64 --local-mac 02:13:57:9b:df:24 > ethernet_mac.nibbles
```

### Responder pin assignments

| Pin | Function |
| --- | --- |
| `uio[0]` | Shared digital Manchester receive and transmit pin |
| `uio[1]`, `uio[3]` | Temporary CRC low/high feedback |
| `uio[4]` | Receiver armed |
| `uio[6]` | SFD detected |
| `uio[7]` | CRC accepted when high |
| `uio[5]` | Transaction complete |

### Program flow

The address is part of the generated firmware. A shared six-byte sequence compares it with the request destination, remembers mismatches, and later writes the same octets into the reply source field. The compact receive loop reuses its first-bit paths. After the MAC matches, the program copies the incoming FCS into the checked destination field and places its CRC accumulator at bytes 60–63. The first pass uses the known local-address seed and processes the actual source, type and payload. The second pass starts from the CRC initial state and processes all 60 constructed reply bytes, leaving the generated FCS in place at bytes 60–63. Only the preamble and SFD use a fixed transmit loop; the byte transmitter streams both variable MAC fields and the entire remaining frame from the buffer.

### Verification results

`test_ethernet_configurable_mac_responder_60mhz` checks two different uploaded local MACs and four distinct source MACs. Seven transactions use the first upload and three use the second. Five accepted frames produce continuous 72-byte wire replies with dynamically addressed recipients, preserved type/payload, and an independently verified new FCS. Five frames are rejected, including three wrong-destination cases with valid FCS and two CRC corruptions. It checks rearming after failures, nominal and ±15,000 ppm bit-period drift, and 6 ns edge jitter. Both instruction-memory implementations passed.

Measured reply start latency is approximately 3.87–4.27 ms, and the wire transmission remains 57.6 µs. The new mode occupies all 256 words and 64 buffer bytes. It handles exact local-unicast destination matching and fixed-size frames. Broadcast/multicast matching, optional payload patches in the same configurable-MAC mode, larger frames, minimum-gap throughput, and physical PHY validation require further work. Reproduce with `COCOTB_TEST_FILTER='test_ethernet_configurable_mac_responder_60mhz$'`.

## Ethernet Manchester transmitter

The frozen RTL runs an uploaded 112-word encoder at 60 MHz. The program converts up to 32 raw bytes into 64 bytes of Manchester half-bit levels in-place, using two decision trees for the low and high nibbles. The existing timed TX burst emits the encoded data MSB first, preserving Ethernet's LSB-first raw byte order. Each half-bit lasts three core clocks (nominally 50 ns), and every bit lasts six clocks (100 ns). Under the IEEE Ethernet convention, zero falls and one rises at the midpoint. [Manchester encoding convention](https://www.iol.unh.edu/sites/default/files/knowledgebase/ethernet/10basetmau.pdf#page=8)

Generate a sample upload from the repository root.

```sh
python test/ethernet_program.py 0x55 0xD5 > ethernet.nibbles
```

The generator uploads raw bytes and zero-filled workspace. `test_ethernet_manchester_tx_60mhz` checks every possible raw byte value, single-byte and multi-byte uploads, a seven-byte preamble plus start delimiter byte sequence, and the full 64-byte buffer boundary. Cocotb samples every core clock on `uio[0]`, checks both half-bit levels and timing, decodes the original bytes, and confirms output release at the end of the burst. The targeted test passed with both SRAM and flip-flop instruction memory. Use `COCOTB_TEST_FILTER='test_ethernet_manchester_tx_60mhz$'` to run this checkpoint with the existing test runner.

This transmitter demonstrates buffered Manchester encoding of short streams. The [full-frame transmitter](#ethernet-full-frame-transmission) uses the direct pin instructions to avoid expanding the data buffer.

## Ethernet Manchester receiver and clock recovery

The 82-word receiver uses one digital input and captures up to 64 bytes at 10 Mbit/s with the 60 MHz core. It acquires the first rising midpoint from idle low, as in an Ethernet preamble starting with a one. The program ignores the optional bit-boundary transition and resynchronizes to the next midpoint, using the synchronized pad and the existing edge-wait and sample instructions.

| Core clock relative to a detected midpoint | Instruction action |
| --- | --- |
| 0 | Detect the expected rising or falling edge. |
| 1 | Sample the new line level to recover the bit. |
| 2 | Jump to the common path for both edge polarities. |
| 3 | Wait, store a byte, or check the receive length. |
| 4 | Inspect the level after the optional bit-boundary transition. |
| 5 | Arm the opposite edge and wait for the next midpoint. |

The byte-count check takes place at bit 6, allowing the final byte to be stored without introducing a gap. The buffer holds wire-order bits (the first bit is in bit 7). The diagnostic readback sends them MSB first so an external receiver reconstructs the original Ethernet byte in LSB-first order.

Generate a 64-byte receive upload.

```sh
python test/ethernet_program.py --receive 64 > ethernet_rx.nibbles
```

| Pin | Function |
| --- | --- |
| `uio[0]` | Manchester input, idle low |
| `uio[2]` | Diagnostic serial readback, 5 Mbit/s |
| `uio[4]` | Receiver armed |
| `uio[5]` | Capture complete |

`test_ethernet_manchester_rx_recovery_60mhz` received 334 bytes across eight transfers, including all 256 possible byte values and five 64-byte transfers. The test varies the initial phase, exercises alternating and repeated bits, and applies nominal and ±15,000 ppm bit-period drift with edge jitter up to 6 ns. Both instruction-memory implementations passed. Reproduce it using `COCOTB_TEST_FILTER='test_ethernet_manchester_rx_recovery_60mhz$'` with the existing test runner.

This raw receive mode assumes a known length and first rising midpoint. The [framed receiver](#ethernet-preamble-and-start-frame-delimiter) adds preamble and SFD search.

## Ethernet preamble and start-frame delimiter

The 130-word receiver starts with nine consecutive low samples to qualify idle. It waits for the second rising transition, then checks eight alternating midpoint pairs. Each subsequent candidate midpoint must arrive within five to seven core clocks of the preceding one. After qualification, a repeated one identifies the `0xD5` delimiter at the end of the alternating `0x55` preamble. A repeated zero, a missing midpoint, or a failed qualification returns the program to idle search. The SFD marker asserts before the first data midpoint, and the existing receive loop stores up to 64 configured bytes immediately after the delimiter. Preamble and SFD bytes consume no data buffer capacity.

Generate an upload to detect the SFD and capture 64 subsequent bytes.

```sh
python test/ethernet_program.py --receive 64 --detect-sfd > ethernet_frame_rx.nibbles
```

The receive pins retain their raw-mode assignments. `uio[6]` indicates SFD detection and stays asserted through readback. The program uses at most 63 preloaded zero bytes to communicate the expected capture length and fills the buffer with up to 64 wire-order data bytes.

`test_ethernet_manchester_preamble_sfd_60mhz` verifies four valid captures totaling 135 bytes. It tests the seven-byte preamble, a shortened two-byte preamble, reception starting on an odd bit of the preamble, and full-buffer capture with ±15,000 ppm bit-period drift and 6 ns jitter. The SFD marker appears within five core clocks (83.33 ns) after the final delimiter midpoint. Five invalid candidates cover an isolated SFD, insufficient preamble, missing SFD, incorrect SFD, and corrupted qualification. All are rejected, and a subsequent valid packet is captured in the same upload. Both memory implementations passed.

The detector expects an idle-low digital stream and a configured post-SFD receive length. Arbitrary frame length, payload transition-error handling, and physical Ethernet remain further checkpoints. To reproduce this test, use `COCOTB_TEST_FILTER='test_ethernet_manchester_preamble_sfd_60mhz$'`.

## Ethernet CRC-32 generation and FCS validation

The frozen instruction set calculates Ethernet's CRC-32 using the polynomial `0x04C11DB7`. The firmware keeps the complemented left-shifting remainder in four scratch registers, uses two more scratch registers for the current byte and bit marker, and rotates each byte through synchronized GPIO feedback to apply the polynomial. The buffer stores bytes in wire-bit order. A valid frame with its FCS included produces the complemented remainder `0x38FB2284`. [IEEE CRC-32 polynomial and FCS](https://www.my-wire.de/schnittstellenbeschreibung/ethernet.pdf#page=111)

| Program | Instruction words | Buffer use |
| --- | ---: | --- |
| CRC-32 generation | 120 | Up to 60 body bytes plus four generated FCS bytes |
| Manchester RX, SFD, and FCS validation | 247 | Up to 64 received bytes including FCS |

Generate the CRC-32 known-answer upload or the minimum-size frame validator.

```sh
python test/ethernet_program.py --crc32 0x31 0x32 0x33 0x34 0x35 0x36 0x37 0x38 0x39 > ethernet_crc.nibbles
python test/ethernet_program.py --receive 64 --validate-fcs > ethernet_fcs_rx.nibbles
```

The generator appends the computed FCS in the data buffer and sends its four bytes on `uio[2]` at the 5 Mbit/s diagnostic readback rate. The integrated validator receives the complete configured frame at 10 Mbit/s after SFD detection, then calculates the CRC over the captured body and FCS. `uio[7]` is the CRC result, valid when `uio[5]` (DONE) asserts. `uio[1]` and `uio[3]` are temporary low and high drive/readback pads used by the software CRC; cocotb models their input feedback, and the program releases them when complete. The validator retains the received bytes in the buffer.

`test_ethernet_crc32_generate_60mhz` compares five inputs against Python's independent CRC-32, including the standard `123456789` value `0xCBF43926` (wire bytes `26 39 F4 CB`) and two 60-byte bodies. `test_ethernet_crc32_fcs_validation_60mhz` accepts three valid minimum-size frames at nominal and ±15,000 ppm bit-period drift, and rejects five single-bit corruptions in the destination address, payload, and FCS. Both tests passed on the SRAM and flip-flop instruction-memory variants. The measured post-capture validation time spans approximately 857–880 µs. Run both with `COCOTB_TEST_FILTER='test_ethernet_crc32_.*_60mhz$'`.

These programs handle one configured frame per upload. The post-capture CRC latency prevents continuous minimum-gap frame processing. Physical PHY verification remains future work.

## Ethernet full-frame transmission

The 224-word transmitter generates the four-byte FCS from any uploaded 60-byte body and appends it to the 64-byte buffer. A shared preamble subroutine sends seven `0x55` bytes, followed by `0xD5`. The program reads the frame directly from the buffer and emits both Manchester half-bit levels through direct pin instructions on `uio[0]`. The first half uses a three-clock drive; the second half uses a one-clock drive plus two clocks for branching or fetching the next byte. It checks the end of the buffer during the penultimate bit so the last bit finishes with the same cadence.

| Field | Wire bytes |
| --- | ---: |
| Preamble | 7 |
| SFD | 1 |
| Destination, source and EtherType | 14 |
| Data and padding | 46 |
| Generated FCS | 4 |
| Total | 72 |

Generate a minimum-size frame with a 46-byte zero-filled payload. Supply exactly 60 body bytes; the firmware generates the FCS.

```sh
python test/ethernet_program.py --frame 0xff 0xff 0xff 0xff 0xff 0xff 0x02 0x00 0x00 0x00 0x00 0x01 0x88 0xb5 $(python -c "print('0x00 ' * 46)") > ethernet_frame.nibbles
```

The same program uses `uio[1]` and `uio[3]` for temporary CRC feedback, then releases them before transmission. `test_ethernet_full_frame_tx_60mhz` verifies three distinct 60-byte bodies, with zero-filled, increasing, and mixed alternating payloads and different addresses. It samples every core clock over the entire 72-byte transmission, checks all half-bit levels and boundaries, reconstructs the complete frame, verifies its generated FCS against Python's independent CRC-32, and confirms the output releases immediately after the final bit. Each frame takes 57.60 µs on the wire at the nominal 10 Mbit/s rate. Both SRAM and flip-flop instruction-memory variants passed.

This upload sends one frame after software CRC preparation. Repeated minimum-gap frames, larger frames, link pulses and the physical 10BASE-T interface remain future checkpoints. Reproduce with `COCOTB_TEST_FILTER='test_ethernet_full_frame_tx_60mhz$'`.

## Ethernet FCS-validated frame responder

The combined 256-word upload detects preamble and SFD, recovers Manchester timing, receives 64 bytes and computes CRC-32 over the body and FCS. It uses a marker bit in the shift register to count received bits, sharing the receive paths across each byte. If the residue matches, compressed six-clock output runs generate a fixed 72-byte wire reply containing the preamble, SFD, and a complete 64-byte frame with its precomputed FCS. This preserves the entire receive buffer and fits the 256-word instruction memory. An incorrect residue suppresses transmission.

```sh
python test/ethernet_program.py --receive 64 --respond > ethernet_responder.nibbles
```

The fixed responder uses the [shared responder pin assignments](#responder-pin-assignments).

The fixed test response has destination `AA:AA:AA:AA:AA:AA`, source `AA:AA:5A:55:55:55`, and lab fixture type `0x5555`. The received body may vary, and the on-chip CRC checks its actual bits. The reply waveform is fixed for this demonstration and the firmware accepts any FCS-valid 64-byte frame. It sends one reply per upload on the same digital pin, after the host releases the input.

The responder test `test_ethernet_frame_responder_60mhz` checks three valid frames with two distinct bodies at nominal and ±15,000 ppm bit-period drift and 6 ns jitter. It checks the complete fixed reply at three core clocks per half-bit, with 57.6 µs on-wire duration, and verifies silence for payload and FCS corruption. The receiver rejects a missing SFD and accepts the subsequent valid frame in the same upload. Valid replies start approximately 875–887 µs after reception. Both SRAM and flip-flop variants passed. Reproduce with `COCOTB_TEST_FILTER='test_ethernet_frame_responder_60mhz$'`.

This fixed-reply upload is retained as a simpler independent demonstration. The [repeated command responder](#ethernet-repeated-command-responder) adds MAC filtering, command-dependent replies and rearming.

## Ethernet repeated command responder

The reusable responder fits all 256 instruction words and uses the full 64-byte data buffer. It receives the complete minimum-size frame, matches both MAC addresses, validates the actual received CRC-32, and uses the first payload octet's low bit to select one of two complete reply bodies. The final payload octet is `0xE6` for command bit zero or `0xAF` for command bit one. The reply preserves the command bit in that octet and uses the corresponding precomputed four-byte FCS. Both replies have the same destination, source, EtherType and 45-byte payload prefix.

| Field | Request | Reply |
| --- | --- | --- |
| Destination | `AA:AA:AA:AA:AA:AA` | `AA:AA:AA:AA:AA:AB` |
| Source | `AA:AA:AA:AA:AA:AB` | `AA:AA:AA:AA:AA:AA` |
| Body | 60 bytes, including arbitrary payload | Fixed prefix, selected final payload octet |
| FCS | Computed on-chip from the received bits and checked for validity | Precomputed for the selected reply |

Generate the reusable upload.

```sh
python test/ethernet_program.py --receive 64 --repeat-responder > ethernet_repeated.nibbles
```

After checking the 12 MAC octets, the firmware seeds the CRC with their known remainder, overwrites those header bytes with a four-byte CRC state and polynomial workspace, then processes the remaining 52 actual frame bytes through a shared byte loop. The outgoing preamble and fixed frame prefix use compressed timed runs. The final five raw bytes (selected payload octet and FCS) occupy ten Manchester-encoded bytes in the reused buffer. A three-clock timed burst sends that tail continuously after the prefix. TX releases shortly after the final symbol as the burst completes.

The test `test_ethernet_repeated_dynamic_responder_60mhz` uses one upload for seven completed transactions: three valid requests with alternating command bits, two wrong-MAC frames with valid FCS, a corrupt body, and a corrupt FCS. An initial preamble with missing SFD is also rejected. Both memory implementations passed with nominal and ±15,000 ppm bit-period drift and 6 ns edge jitter. The 72-byte reply takes 57.6 µs on the wire, with measured response start latency of approximately 1.90–1.98 ms. The address mismatches finish without engaging the CRC pads. The CRC result pin indicates an accepted transaction, DONE remains asserted until the next SFD, and SFD clears at completion.

This response uses two payload/FCS variants and a configured MAC pair. It handles successive transactions after processing completes. The [arbitrary-payload responder](#ethernet-arbitrary-payload-responder) extends the reply construction. Reproduce with `COCOTB_TEST_FILTER='test_ethernet_repeated_dynamic_responder_60mhz$'`.

## Ethernet arbitrary-payload responder

The 250-word upload accepts arbitrary two-byte type and 46-byte payload data in the minimum-size frame. It requires the same exact local and peer MAC pair as the repeated command responder. It exchanges those addresses in the reply, echoes the received type and payload, computes a new FCS on-chip, and rearms after transmission or rejection. Up to two selected octets in the type/payload area can be replaced by uploaded constants, using three instruction words per replacement.

| Configuration | Instruction words | Buffer |
| --- | ---: | ---: |
| Arbitrary-payload echo | 250 | 64 bytes |
| One response edit | 253 | 64 bytes |
| Two response edits | 256 | 64 bytes |

Generate a pure echo or an upload that replaces the first and last payload bytes.

```sh
python test/ethernet_program.py --receive 64 --arbitrary-responder > ethernet_echo.nibbles
python test/ethernet_program.py --receive 64 --arbitrary-responder --patch 14 0x42 --patch 59 0xa7 > ethernet_patched.nibbles
```

After receiving and matching the MAC header, the program reuses the header as CRC workspace. The same bitwise CRC loop processes the 48 actual type/payload bytes twice. The first pass compares its four computed FCS bytes with the received FCS. Only after that comparison succeeds does firmware apply the optional edits, reseed for the swapped MAC addresses, and perform the second pass. It writes the generated FCS to bytes 60–63. The two seeds depend only on the known MACs. The variable data and outgoing FCS are processed on-chip.

The transmitter generates the preamble, SFD and fixed swapped header as compressed runs. Each remaining raw byte transmits its first bit and inserts a marker at the bottom of the shift register. A common loop shifts out the seven other bits and fetches the next byte at the last midpoint when it detects the marker. It preserves the three-clock half-bit cadence across every byte boundary and avoids Manchester expansion in the buffer. CRC feedback pads remain driven during TX for the shift instructions, then release with the Manchester pin at frame completion.

`test_ethernet_arbitrary_fcs_responder_60mhz` checks one pure echo and a separate two-edit upload across seven transactions. The patched upload replies to three different type/payload patterns and rejects wrong source, wrong destination, a corrupt body and a corrupt FCS. Cocotb verifies every half-bit of each complete 72-byte wire reply, the address exchange, the payload edits, and the new FCS against an independent CRC-32. Both instruction-memory implementations passed with nominal and ±15,000 ppm bit-period drift and 6 ns jitter. Reply start latency was approximately 3.21–3.46 ms, with 57.6 µs on the wire.

This responder constructs replies from any accepted 46-byte payload and its configured edits. It retains a fixed MAC pair and fixed 64-byte frame size. The [configurable MAC responder](#ethernet-configurable-mac-responder) supports variable peers. Reproduce with `COCOTB_TEST_FILTER='test_ethernet_arbitrary_fcs_responder_60mhz$'`.
