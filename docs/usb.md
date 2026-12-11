# Low-speed USB simulation

[Project overview](../README.md) · [Demo and bench guide](bench.md) · [Verification](../test/README.md)

These uploaded programs run on the frozen Vicarius RTL at 20 MHz. The cocotb host models the low-speed USB bus as digital pad signals. Physical USB requires a suitable electrical interface and remains unverified.

## Generate an upload file

Run from the repository root with Python 3.11 or later. Hex nibbles go to stdout and the instruction budget goes to stderr. In Windows PowerShell, use `| Set-Content -Encoding ascii FILE` in place of `> FILE`.

```sh
python test/usb_ls_program.py DATA1 FFFFFFFFFFFFFFFF > usb_data.nibbles
python test/usb_ls_rx_program.py > usb_receive.nibbles
python test/usb_ls_setup_program.py 8006000100000800 --address 0 > usb_setup.nibbles
python test/usb_ls_descriptor_program.py > usb_descriptor.nibbles
python test/usb_ls_descriptor_program.py --device > usb_device_descriptor.nibbles
```

| Program | Used of 128 slots | Free slots |
| --- | ---: | ---: |
| Low-speed USB packet transmitter | 65 | 63 |
| Low-speed USB packet receiver with clock recovery | 61 | 67 |
| Low-speed USB configured SETUP transaction | 124 | 4 |
| Low-speed USB GET_DESCRIPTOR language-ID control read | 101 | 27 |
| Low-speed USB GET_DESCRIPTOR 18-byte device control read | 128 | 0 |

## Packet transmission

`test/usb_ls_program.py` generates a single DATA0 or DATA1 packet with 0–8 payload bytes, or an ACK, NAK, or STALL handshake. The host generator writes SYNC, PID, and CRC-16 for data packets, inserts stuffed bits, and packs six wire bits per buffer byte. The 65-word program uses at most 19 of the 32 data bytes.

The program uses `uio[0]` for D− and `uio[1]` for D+. It reads the current pad state to produce NRZI transitions and updates both pins together. At 20 MHz, its 13/14/13-clock bit cadence averages 1.5 Mbit/s. It ends with 1.35 µs of SE0, drives J for 0.65 µs, and releases both outputs. The cocotb receiver starts on the first K transition, samples at the nominal bit centers, and checks the packet and edge timing. [USB 2.0 specification](https://www.usb.org/document-library/usb-20-specification)

## Packet reception and clock recovery

Load `usb_receive.nibbles` to capture one incoming packet. The receiver anchors its timing to the J-to-K start transition. For each following bit it polls D− for six system clocks around the predicted transition. An early transition advances the next poll window by up to two clocks, and a late transition delays it by up to three. A bit without a transition uses the nominal 13/13/14-clock cadence. The program decodes NRZI on Vicarius and detects packet end by sampling two SE0 cells followed by J. An invalid line state, malformed end sequence, or timeout raises the framing error.

| Receive signal | Pin | Meaning |
| --- | --- | --- |
| D− and D+ | `uio[0]`, `uio[1]` | Differential inputs represented by two digital signals in simulation |
| RX bit and strobe | `uio[2]`, `uio[3]` | Read one NRZI-decoded wire bit on each rising strobe |
| Done and framing error | `uio[4]`, `uio[5]` | Capture complete, with a separate line-framing status |
| Previous line state | `uio[6]` | Output fed back through the pad input for NRZI decoding |

Pass the strobed bits in capture order to `python test/usb_ls_rx_program.py --decode BITS`. The decoder removes USB stuffing, checks SYNC and the PID complement, validates CRC-16 for DATA0/DATA1 or CRC-5 for OUT/IN/SETUP, and returns the packet fields. ACK, NAK, and STALL have no CRC field.

The cocotb host model sends a full eight-byte payload at three initial phases. The receiver passes with ±1.5% source-rate error and up to ±20 ns of injected edge jitter, and at nominal rate with up to ±50 ns of jitter. The test also checks that the recovered strobe follows the source when a fixed nominal clock would slip by more than one bit over the packet.

## Endpoint-zero SETUP and ACK

Generate `usb_setup.nibbles` with the eight request bytes in wire order and the desired device address. The example configures address zero and the setup stage of a GET_DESCRIPTOR request. The generator preloads the expected J/K symbols for the SETUP token and its DATA0 packet, including their CRCs and stuffed bits. The program matches the two incoming packets and their end markers, adjusts sampling on transitions, and sends ACK directly if they match. It holds both bus pins in receive mode until its response.

In cocotb, ACK began 1.751–1.857 µs after the host DATA0 packet's SE0-to-J edge, across two configured requests and source rates at nominal and ±1.5%. The test checks an explicit two- to 6.5-bit-time turnaround window, decodes the ACK, and verifies bus release. Other requests, bad CRCs, DATA1, an orphan DATA0 packet, and a late data packet receive no ACK. [USB 2.0 specification, §7.1.18](https://www.usb.org/document-library/usb-20-specification)

The uploaded transaction program handles the configured request's setup stage once per load.

## GET_DESCRIPTOR control reads

### Four-byte language descriptor

The separate `usb_descriptor.nibbles` image uses 101 instruction slots and preloads 27 data bytes. It handles a GET_DESCRIPTOR request with `wValue=0x0300`, `wIndex=0`, and `wLength=4` at address zero, endpoint zero. Its complete USB language-ID descriptor is `04 03 09 04`, which advertises language ID `0x0409`.

| Stage | Host | Vicarius |
| --- | --- | --- |
| Setup | SETUP token and the eight-byte DATA0 request | ACK |
| Data | IN token, then ACK after receiving DATA1 | DATA1 with the four-byte descriptor |
| Status | OUT token followed by zero-length DATA1 | ACK, bus release, and completion on `uio[4]` |

The program compares received wire bytes, including their encoded CRC bits, to the fixed profile. It checks both USB pins at SOP and EOP and samples D− for the intervening wire data. Its byte sampler starts from SOP at a fixed cadence. The standalone USB receiver demonstrates transition-based clock recovery separately.

Cocotb completed the transfer at nominal host rate and at ±0.2% rate offset. Across all three stages, device responses began 2.41–2.72 µs after the preceding host EOP. A corrupted status CRC left the bus released and raised the error output on `uio[5]`. [USB control transfers](https://learn.microsoft.com/en-us/windows-hardware/drivers/usbcon/usb-control-transfer)

### Full 18-byte device descriptor

Use `usb_device_descriptor.nibbles` for the device descriptor request with `wValue=0x0100`, `wIndex=0`, and `wLength=18` at address zero, endpoint zero. The image uses all 128 instruction slots and preloads 31 of the 32 data-buffer bytes. Only the first data packet's wire template is preloaded. After each host ACK, Vicarius rewrites the parts of that template that differ in the next packet. The transmitter uses `uio[7]` as a low feedback pin for the software bit counter.

| Host IN transaction | Reply PID | Payload |
| --- | --- | --- |
| First | DATA1 | `12 01 00 01 00 00 00 08` |
| Second | DATA0 | `06 01 00 01 00 00 00 08` |
| Third | DATA1 | `06 01` |

The host ACKs each data packet. It then sends OUT and zero-length DATA1 for status. Vicarius replies with ACK, releases the bus, and raises completion on `uio[4]`. Cocotb reconstructs all 18 bytes, verifies each toggle and packet CRC, and measures all five device response turnarounds at 2.41–2.72 µs across nominal and ±0.2% host rates. An unexpected handshake raises the error output instead of advancing the scripted transfer.

Each descriptor upload handles one fixed control read. The device descriptor uses simulation fixture identifiers. Retries and general enumeration remain pending.
