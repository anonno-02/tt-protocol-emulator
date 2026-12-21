# Classic CAN simulation

[Project overview](../README.md) · [Instruction reference](isa.md) · [Bench guide](bench.md) · [Verification](../test/README.md#classic-can-verification)

Vicarius implements standard 11-bit identifier data frames with DLC 0–8 at **500 kbit/s and 1 Mbit/s** using the frozen 60 MHz RTL. Each bit occupies 120 or 60 core clocks respectively. Six firmware images cover raw transmission and capture, on-chip encoding and checking, and active bus participation.

All ten CAN tests passed on both memory implementations within the latest **109-test RTL regression**, with zero failures and zero skips. The active receiver's separate 1 Mbit/s SRAM waveform also passed. [CAN verification results](../test/README.md#classic-can-verification)

## Program catalog

| Program | Generator flags | Instructions | Data bytes |
| --- | --- | ---: | ---: |
| [Active transmitter](#classic-can-active-transactions) | `--active` | Up to 206 | 0 |
| [Live ACK receiver](#classic-can-active-transactions) | `--receive --active` | 238 | 62 |
| [On-chip transmitter](#classic-can-on-chip-framing) | `--on-chip` | 176 | 33 |
| [On-chip checked receiver](#classic-can-on-chip-framing) | `--receive --on-chip` | 252 | 48 |
| [Timed raw transmitter](#classic-can-transmit) | Identifier and payload | 6 | Up to 17 |
| [Raw receiver](#classic-can-receive) | `--receive` | 64 | 17 captured |

The active modes use TXD on `uio[0]` and RXD on `uio[1]`. The digital simulations model a CAN transceiver's dominant-low bus interface. A physical CAN connection requires an appropriate transceiver, termination and voltage-compatible logic. The loader supplied with the repository defaults to a 20 MHz clock; set the core to 60 MHz for these firmware images.

All generator commands below run from the repository root. In Windows PowerShell use `| Set-Content -Encoding ascii FILE` instead of `> FILE`.

## Classic CAN active transactions

Generate the active transmitter or live receiver for either verified bit rate.

```sh
python test/can_program.py 0x523 0x55 0xAA --active --bitrate 500000 > can_active_tx.nibbles
python test/can_program.py --receive --active --bitrate 1000000 > can_active_rx.nibbles
```

| Pin | Active transmitter | Active receiver |
| --- | --- | --- |
| `uio[0]` | TXD | TXD |
| `uio[1]` | RXD, monitored bus level | RXD |
| `uio[2]` | DONE | DONE |
| `uio[3]` | Arbitration lost | READY |
| `uio[4]` | Error | Error |
| `uio[5:6]` | Released | Logic-zero/one feedback |
| `uio[7]` | Successful transmit | Valid received frame |

The active TX image uses instructions generated from the stuffed frame. It samples RXD during each bit, yields to a dominant competitor at a recessive arbitration bit, and expects a dominant ACK. An unexpected bit level or absent ACK produces a six-dominant-bit error flag followed by eleven recessive bits. The separate on-chip encoding image calculates CRC and stuffing before its timed burst.

The active RX image qualifies bus idle, synchronizes at SOF and checks standard frame control bits and DLC. It validates stuff bits and updates a four-chunk CRC-15 state at each logical data bit. A shared 62-byte table holds the CRC transformations and DLC lookup. A valid CRC and recessive CRC delimiter produce one dominant ACK bit. CRC mismatch suppresses ACK and produces an error flag after the ACK delimiter. Stuffing or fixed-form errors produce an error flag after the offending bit. Unsupported header formats report a local error and halt.

These are single-transaction images. After completion or arbitration loss, TXD remains recessive. Reset and reload for the next transaction. In-frame synchronization, automatic retries, error delimiter monitoring and error confinement counters remain areas for further work. [Active test coverage](../test/README.md#classic-can-active-transactions)

## Classic CAN transmit

The [CAN upload generator](../test/can_program.py) accepts an 11-bit identifier and zero to eight payload bytes. Generate a 1 Mbit/s frame with a two-byte payload from the repository root.

```sh
python test/can_program.py 0x123 0x55 0xAA --bitrate 1000000 > can.nibbles
```

At a 60 MHz core clock, select 500 kbit/s (120 clocks per bit) or 1 Mbit/s (60 clocks per bit). The uploaded program holds TXD recessive for at least 11 bit periods, then transmits one frame MSB first. The generator calculates CRC-15 over the header and payload, inserts complementary stuff bits through the CRC sequence, and appends the fixed recessive trailer and intermission. The timed output burst packs the stream into at most 17 buffer bytes, padding its last byte with recessive bits. TXD remains high after completion and DONE asserts.

The demonstration drives the digital TXD input of a CAN transceiver, with low representing dominant and high representing recessive. The transmitter sends a recessive ACK slot for a receiver to acknowledge on the bus. Frame construction is performed before upload. Physical CANH/CANL signaling requires a suitable transceiver and bus termination. [CAN 2.0 specification](https://www.tekeye.uk/downloads/can2spec.pdf) · [Verification](../test/README.md#classic-can-transmission)

## Classic CAN receive

Generate the passive receive image for the selected 60 MHz bit timing.

```sh
python test/can_program.py --receive --bitrate 1000000 > can_rx.nibbles
```

| Pin | Function |
| --- | --- |
| `uio[0]` | TXD, held recessive |
| `uio[1]` | RXD, dominant low |
| `uio[2]` | DONE, high when raw capture completes |
| `uio[3]` | READY, high while waiting for SOF |
| `uio[4]` | MSB-first diagnostic readback, 5 Mbit/s |

The program verifies recessive idle at half-bit intervals for 11 bit periods. It then waits for the falling SOF edge and rejects a short dominant pulse. The raw timed receive burst samples about 5/8 into each bit, using 120 or 60 core clocks per bit. It captures 136 bits into 17 bytes, enough for the complete standard data frame and intermission. Shorter frames can leave idle bits or subsequent traffic in the capture window. The receiver halts after diagnostic readback and can be reset and reloaded for another capture.

Starting one core clock after DONE, sample the readback at 5 Mbit/s to obtain the 17 bytes. Pack those bits MSB first and pass the hex string to the host decoder.

```sh
python test/can_program.py --decode HEX
```

For the two-byte example with ID `0x123` and a recessive ACK slot, the 17-byte capture is `1230655aa212bfffffffffffffffffffff` when followed by idle.

The decoder extracts the first frame, removes stuff bits, validates CRC-15 and fixed-form fields, and reports its ID, DLC, payload and observed ACK. The chip captures the raw bits using SOF synchronization and fixed-phase sampling. The [on-chip framing modes](#classic-can-on-chip-framing) perform the CRC and stuffing work in firmware. [CAN synchronization](https://www.microchip.com/content/dam/mchp/documents/OTH/ApplicationNotes/ApplicationNotes/00754.pdf) · [Receive verification](../test/README.md#classic-can-reception)

## Classic CAN on-chip framing

Use the `--on-chip` flag for firmware that calculates CRC-15 and bit stuffing on the device.

```sh
python test/can_program.py 0x123 0x55 0xAA --on-chip --bitrate 1000000 > can_encoded.nibbles
python test/can_program.py --receive --on-chip --bitrate 1000000 > can_checked.nibbles
```

The transmit image preloads the unstuffed header and payload with five leading zero bits for byte alignment. The firmware calculates the 15-bit CRC using polynomial `0x4599`, inserts a complementary bit after every five consecutive equal wire bits, and packs the result into a 17-byte output region initially filled with recessive bits. The burst emits 136 bits, including the fixed-form trailer, intermission and any additional recessive idle.

The checked receiver uses the 136-bit receive window and then removes stuffing, extracts DLC, rejects malformed standard-frame fields, and verifies the CRC remainder. It checks the CRC delimiter, ACK delimiter, end of frame and intermission. The ACK slot may have either level. Two GPIO pads provide the feedback levels for shift instructions during processing.

| Additional pin | Function |
| --- | --- |
| `uio[5]` | Logic-zero feedback |
| `uio[6]` | Logic-one feedback |
| `uio[7]` | Frame valid, high after successful checking |

The feedback pins are driven during processing and released at completion. The checked receiver keeps TXD recessive. DONE asserts when validation finishes, and diagnostic readback starts two core clocks later at 5 Mbit/s. The readback comprises 14 bytes.

| Byte(s) | Meaning |
| --- | --- |
| 0 | Status, 0 = valid, 1 = stuffing error, 2 = CRC error, 3 = frame error |
| 1–13 | Decoded stream with five leading zeros, 19-bit header, payload, 15-bit CRC and one alignment zero. Unused bytes are zero for valid frames. |

This mode validates after the fixed capture window. The measured result latency and wire-rate verification are in the test guide. The [active receiver](#classic-can-active-transactions) validates before the ACK slot. [On-chip verification](../test/README.md#classic-can-on-chip-framing)
