# Low-speed USB simulation

[Project overview](../README.md) · [Demo and bench guide](bench.md) · [Verification](../test/README.md)

The software-driven USB programs run in simulation at 20 MHz. The reusable framed buffered endpoint-zero responder runs at 60 MHz and serves repeated standard control requests from one upload. The cocotb host models the low-speed USB bus as digital pad signals. Physical USB requires a suitable electrical interface and remains unverified.

## Reusable endpoint-zero control responder

`usb_buffered_control.nibbles` uses all **256 instruction slots** and **60 buffer bytes** at 60 MHz. The program starts at address zero and serves successive requests as they arrive. It accepts SET_ADDRESS, device and configuration GET_DESCRIPTOR, SET_CONFIGURATION for values 0 and 1, GET_CONFIGURATION, device/interface/endpoint-zero GET_STATUS, GET_INTERFACE and SET_INTERFACE for interface 0 and alternate setting 0.

Generate the current responder from the repository root.

```sh
python test/usb_ls_buffered_control_program.py > usb_buffered_control.nibbles
```

The 50-byte preload contains two handshake packets, a ten-byte TX work area and the two raw 18-byte descriptors. The ten-byte RX work area is shared by token and data reception. During an IN transaction, the program copies up to eight descriptor bytes to the TX work area. An acknowledged data packet advances the DATA toggle and the next transfer position. A missing ACK leaves the current packet available for retransmission. The address and configuration update after the corresponding status ACK.

| Pin | Function |
| --- | --- |
| `uio[0:1]` | D−, D+ |
| `uio[4]` | Ready |
| `uio[5]` | SET_ADDRESS committed |
| `uio[6]` | Configuration 1 active |

The fixture supports repeated descriptor requests with positive `wLength`, including partial reads and lengths exceeding the descriptor size. Tests cover foreign addresses, malformed CRC, unsupported reads and zero-length control writes that return STALL on IN, missing IN-data ACK, duplicate zero-length OUT status, and idle bus reset followed by re-enumeration. The idle loop observes SE0 and returns to address zero without another upload. Further coverage includes bus reset during blocking receives, additional invalid request fields, unsupported OUT data stages, suspend/resume and physical USB. [Final test coverage](../test/README.md#buffered-control-responder-checkpoints)

## Generate an upload file

Run from the repository root with Python 3.11 or later. Hex nibbles go to stdout and the instruction budget goes to stderr. In Windows PowerShell, use `| Set-Content -Encoding ascii FILE` in place of `> FILE`.

```sh
python test/usb_ls_program.py DATA1 FFFFFFFFFFFFFFFF > usb_data.nibbles
python test/usb_ls_rx_program.py > usb_receive.nibbles
python test/usb_ls_setup_program.py 8006000100000800 --address 0 > usb_setup.nibbles
python test/usb_ls_buffered_setup_program.py 0 8006000100000800 > usb_buffered_setup.nibbles
python test/usb_ls_descriptor_program.py > usb_descriptor.nibbles
python test/usb_ls_descriptor_program.py --device > usb_device_descriptor.nibbles
python test/usb_ls_buffered_descriptor_program.py --address 0 --length 18 > usb_buffered_device_descriptor.nibbles
python test/usb_ls_buffered_descriptor_program.py --set-address-first --address 5 > usb_buffered_address_and_descriptor.nibbles
python test/usb_ls_buffered_descriptor_program.py --set-address-first --include-configuration --address 5 --length 18 > usb_buffered_address_and_both_descriptors.nibbles
python test/usb_ls_buffered_control_program.py > usb_buffered_control.nibbles
python test/usb_ls_descriptor_program.py --set-address 5 > usb_set_address.nibbles
python test/usb_ls_combined_program.py > usb_address_and_descriptor.nibbles
python test/usb_ls_combined_program.py --configuration > usb_both_descriptors.nibbles
python test/usb_ls_combined_program.py --set-configuration > usb_set_configuration.nibbles
python test/usb_ls_combined_program.py --get-configuration > usb_get_configuration.nibbles
python test/usb_ls_combined_program.py --get-status > usb_get_status.nibbles
python test/usb_ls_combined_program.py --get-interface > usb_get_interface.nibbles
python test/usb_ls_combined_program.py --set-interface > usb_set_interface.nibbles
python test/usb_ls_combined_program.py --get-interface-status > usb_get_interface_status.nibbles
python test/usb_ls_combined_program.py --get-endpoint-status > usb_get_endpoint_status.nibbles
```

| Program | Used of 128 slots | Free slots |
| --- | ---: | ---: |
| Low-speed USB packet transmitter | 65 | 63 |
| Low-speed USB packet receiver with clock recovery | 61 | 67 |
| Low-speed USB configured SETUP transaction | 124 | 4 |
| Low-speed USB GET_DESCRIPTOR language-ID control read | 101 | 27 |
| Low-speed USB GET_DESCRIPTOR 18-byte device control read | 128 | 0 |
| Low-speed USB SET_ADDRESS status and address switch | 107 | 21 |
| Low-speed USB SET_ADDRESS and 18-byte device descriptor in one upload | 128 | 0 |

| 60 MHz buffered upload | Instruction slots used | Buffer bytes used |
| --- | ---: | ---: |
| Configured SETUP transaction | 63 | 16 |
| Full device descriptor read | 132 | 36 |
| SET_ADDRESS and full device descriptor | 218 | 38 |
| SET_ADDRESS and both full descriptors | 254 | 62 |
| Reusable endpoint-zero control responder | 256 | 60 |

| 20 MHz software-driven upload ends after | Instruction slots used | Buffer bytes used |
| --- | ---: | ---: |
| Both descriptor reads | 211 | 32 |
| SET_CONFIGURATION | 242 | 32 |
| GET_CONFIGURATION | 245 | 59 |
| Device GET_STATUS | 256 | 59 |
| GET_INTERFACE | 254 | 64 |
| SET_INTERFACE and a second GET_INTERFACE | 256 | 64 |
| Interface GET_STATUS | 255 | 64 |
| Endpoint 0 GET_STATUS | 256 | 64 |

The [extended frame](isa.md#upload-frame) allows 256 instruction slots and 64 data bytes.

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

### Framed buffered device descriptor at 60 MHz

The buffered upload serves one endpoint-zero device descriptor request for the address and `wLength` chosen when generating the image. The 18-byte profile uses **132 of 256 instruction slots** and **36 of 64 buffer bytes**. The upload preloads 26 bytes for ACK and the three descriptor packets and reserves ten bytes for received packets. The RTL handles NRZI, bit stuffing, CRC, clock recovery, and packet framing. [Framed transfer instructions](isa.md#usb-packet-framing)

| Stage | Host | Vicarius |
| --- | --- | --- |
| SETUP | SETUP token and eight-byte DATA0 request | Checks endpoint, address and request, then sends ACK |
| Data | IN for each packet and ACK after receiving it | Sends DATA1, DATA0 and DATA1 with 8, 8 and 2 descriptor bytes |
| Status | OUT followed by zero-length DATA1 | Sends the final ACK, releases the bus, and raises completion on `uio[6]` |

The upload has `uio[0]` and `uio[1]` as D− and D+, `uio[4]` as ready, and `uio[7]` as error. It halts after one transfer or a detected packet error. At nominal and ±1.5% host rates, cocotb measured **1.82–2.13 µs** from the host's SE0-to-J transition to the device response across all three stages. The suite also checks an eight-byte request, a 64-byte request that ends with the 18-byte descriptor's short packet, and silence after an invalid host ACK or malformed status packet. [USB 2.0 specification, §§7.1.18 and 8.5.3](https://www.usb.org/document-library/usb-20-specification)

### Framed SET_ADDRESS followed by GET_DESCRIPTOR

The `--set-address-first` upload starts at address zero and serves the full device descriptor at the new address after SET_ADDRESS. With all 18 descriptor bytes, it uses **218 of 256 instruction slots** and **38 of 64 buffer bytes**, including 28 preload bytes and a ten-byte receive window.

The upload ACKs the SET_ADDRESS request and returns zero-length DATA1 for the status IN at address zero. It raises `uio[5]` and switches to the new address only after receiving the host's valid status ACK, including its EOP. A malformed status ACK leaves the switch pending and lets the host retry the status IN at zero. The cocotb test checks this sequence at addresses 5, 42, and 113, confirms silence for early probes of the new address and a later probe of address zero, and completes the 8+8+2-byte descriptor read at the new address at a 60 MHz core clock.

### Framed SET_ADDRESS and both descriptors

Add `--include-configuration` to serve both the 18-byte device descriptor and the 18-byte configuration descriptor in one upload. The combined program uses **254 of 256 instruction slots** and **62 of 64 buffer bytes**. The buffer holds 52 preloaded bytes for replies and one shared ten-byte receive window.

After SET_ADDRESS, the host can request the descriptors in either order at the new address. The upload dispatches on the descriptor type and uses the chosen `--length` for both requests. In the full-length profile, each descriptor is returned as 8+8+2 bytes over DATA1, DATA0, and DATA1. The completion signal on `uio[6]` is raised after both descriptor reads finish their status stages, including when the host repeats one read first. Cocotb verified the sequence at 60 MHz with nominal and ±1.5% host rates and measured **1.82–2.20 µs** response turnaround. [Frozen RTL checkpoint](../test/README.md#framed-buffered-rtl-freeze-at-60-mhz)

## SET_ADDRESS

The SET_ADDRESS upload uses **107 instruction slots and 25 of 32 buffer bytes**. It starts at address zero, endpoint zero, and accepts a SET_ADDRESS request for the destination chosen when building the image. For address 5, the request bytes are `00 05 05 00 00 00 00 00`.

| Stage | Host | Vicarius |
| --- | --- | --- |
| Setup | SETUP and request DATA0 at address zero | ACK |
| Status | IN at address zero | Zero-length DATA1 |
| Commit | ACK of the status DATA1 | Enables the new address and raises `uio[4]` |
| Address probe | IN at endpoint zero | Ignores address zero and replies with NAK at the new address |

The test uses addresses 5 and 42 and checks that early probes get no reply, a corrupt ACK leaves the change pending, and a valid ACK enables the new address. Responses began 2.46–2.77 µs after the host packet's SE0-to-J edge at nominal and ±0.2% host rates.

The generator can build images for 103 of the 127 nonzero addresses. The byte-oriented receiver requires byte-aligned reference packets and reserves two byte values for framing. The probe only checks address selection. Enumeration and hardware validation remain pending. [USB 2.0 specification, §§9.2.6.3 and 9.4.6](https://www.usb.org/document-library/usb-20-specification)

## SET_ADDRESS followed by the full device descriptor

The combined image uses **128 instruction slots and 32 buffer bytes**. One upload accepts SET_ADDRESS for address **113** at address zero, returns zero-length DATA1 at address zero, and switches its packet references after receiving the host ACK. Then it accepts the 18-byte GET_DESCRIPTOR at address 113 and completes its data and status stages without a reload.

| IN reply | PID | Descriptor bytes |
| --- | --- | --- |
| First | DATA1 | `12 01 00 01 00 00 00 08` |
| Second | DATA0 | `12 01 00 01 00 00 00 08` |
| Third | DATA1 | `12 01` |

The initial prototype required 147 instructions. In the compact version, a marker bit in the shift register counts the bits of each receive and transmit byte. The transmitter inserts the marker using high feedback on `uio[6]`, then shifts in zeros using low feedback on `uio[7]`. Both long descriptor packets share their payload and CRC bytes, so changing the toggle only requires changing the PID in the transmit template. The program still checks incoming wire references, including the token and data CRCs.

Cocotb verifies the full sequence at nominal and ±0.2% host rates. All seven device responses start 2.11–2.42 µs after the host packet's SE0-to-J edge. The final ACK ends the transfer, releases the bus, and leaves `uio[4]` high. The image handles a fixed address and descriptor fixture. An unexpected packet halts the script, and USB hardware and enumeration remain unverified.

## Both descriptors in one upload

Generate `usb_both_descriptors.nibbles` with `--configuration`. One extended upload serves SET_ADDRESS at address zero, then the 18-byte device descriptor and the 18-byte configuration descriptor at address **113**, endpoint zero. The device commits the address after the host ACKs the zero-length status reply. Each descriptor uses three IN replies of **8, 8, and 2 bytes** with DATA1, DATA0, and DATA1, then a final OUT status transaction. The completion pin rises after the configuration status ACK.

The configuration bytes are `09 02 12 00 01 01 00 80 01 09 04 00 00 00 FF 02 10 00`. They describe one vendor-specific interface with no extra endpoints. The firmware reuses one transmit buffer and advances its packet schedule on each host ACK. It supports the trailing single-symbol case produced by bit stuffing in this profile.

Cocotb runs the entire upload at a **20 MHz core clock** with nominal and ±0.2% host rates. It checks both descriptor payloads, CRCs, toggles, zero-length status, turnaround, and bus release. All 12 device responses started **2.11–2.42 µs** after the corresponding host packet's SE0-to-J edge. The profile expects these fixed requests in order.

## Selecting the configuration

Use `--set-configuration` to extend the same upload. After SET_ADDRESS and both 18-byte descriptor reads, the program accepts SET_CONFIGURATION for the advertised value `1` at address 113, endpoint zero. The host sends SETUP and DATA0 containing `00 09 01 00 00 00 00 00`. Vicarius ACKs the request and returns zero-length DATA1 in response to the status-stage IN. It raises `uio[4]` after the host ACKs that packet. A corrupt status ACK leaves the pin low. [USB 2.0 specification, §9.4.7](https://www.usb.org/document-library/usb-20-specification)

The complete image uses **242 instruction words and 32 buffer bytes**. It serves the fixed sequence above and halts after completion or a rejected packet.

## Reading back the configuration

The `--get-configuration` upload extends the sequence through a readback at address 113, endpoint zero. After the host ACKs SET_CONFIGURATION's status packet, Vicarius accepts GET_CONFIGURATION with request bytes `80 08 00 00 00 00 01 00`. On IN it returns a one-byte DATA1 payload of `01`. It waits for the host ACK and then ACKs the host's OUT and zero-length DATA1 status transaction. The completion pin rises after this final status stage. [USB 2.0 specification, §9.4.2](https://www.usb.org/document-library/usb-20-specification)

The image uses **245 instruction words and 59 buffer bytes**. Preloading separate SET_CONFIGURATION and GET_CONFIGURATION request templates saves instruction slots. The receiver checks the single trailing J symbol from bit stuffing in the GET_CONFIGURATION request before checking EOP. Cocotb verifies the full sequence at 20 MHz and checks that a corrupt SET_CONFIGURATION status ACK prevents readback.

### Device status after configuration readback

The `--get-status` upload continues the same sequence at address 113, endpoint zero. The device accepts the GET_STATUS request `80 00 00 00 00 00 02 00` after the GET_CONFIGURATION status stage. It returns DATA1 with payload `00 00`, consistent with a bus-powered device with remote wakeup disabled. The completion pin rises after it ACKs the host's OUT status stage. [USB 2.0 specification, §9.4.5](https://www.usb.org/document-library/usb-20-specification)

The image uses **256 instruction words and 59 buffer bytes**. It shares common receive entry points and overwrites the spent SET_CONFIGURATION request and descriptor reply templates with the GET_STATUS packets. Cocotb checks the full sequence at 20 MHz with nominal USB timing and ±2,000 ppm host rate offsets. It checks both status bytes, the DATA PID and CRC, turnaround timing, and bus release.

### Interface alternate setting after device status

The `--get-interface` upload continues the sequence at address 113, endpoint zero. After the device GET_STATUS status stage, it accepts GET_INTERFACE for interface 0 with request bytes `81 0A 00 00 00 00 01 00`. The device returns one byte, `00`, as DATA1. This matches alternate setting 0 in the configuration descriptor. The completion pin rises after the device ACKs the final OUT status transaction. [USB 2.0 specification, §9.4.4](https://www.usb.org/document-library/usb-20-specification)

The image uses **254 instruction words and 64 buffer bytes**. It shares the configuration readback handler and rewrites its expected SETUP data for the interface request. The interface response is preloaded. Cocotb checks the full sequence at 20 MHz with nominal USB timing and ±2,000 ppm host rate offsets, including the exact payload, CRC, turnaround, and the final status handshake.

### Select and read back interface 0

The `--set-interface` upload continues after the first GET_INTERFACE. The host sends SET_INTERFACE request bytes `01 0B 00 00 00 00 00 00` to select interface 0, alternate setting 0. The device ACKs the SETUP data and returns a zero-length DATA1 in the IN status stage. After the host ACK, a second GET_INTERFACE returns `00`. The completion pin rises when the device ACKs that readback's OUT status stage. [USB 2.0 specification, §9.4.10](https://www.usb.org/document-library/usb-20-specification)

This upload uses **256 instruction words and 64 buffer bytes**. It shares the control write handler with SET_CONFIGURATION and reuses the GET_INTERFACE handler for the second read. Cocotb verifies the original descriptor bytes, both interface readbacks, packet CRCs, the status handshakes, and turnaround at 20 MHz with nominal USB timing and ±2,000 ppm host rate offsets. The host model leaves 2.4 µs of idle time after the first GET_INTERFACE's final ACK releases the bus for the SET_INTERFACE template rewrite.

### Interface status after the second GET_INTERFACE

The `--get-interface-status` upload extends the sequence with the interface-recipient GET_STATUS request `81 00 00 00 00 00 02 00` for interface 0. On IN the device returns DATA1 with payload `00 00`. The completion pin rises after the device ACKs the host's OUT status stage. [USB 2.0 specification, §9.4.5](https://www.usb.org/document-library/usb-20-specification)

This upload uses **255 instruction words and 64 buffer bytes**. This profile changes the vendor-defined `bInterfaceProtocol` from `0x10` to `0x00`, so the last DATA1 packet of the full configuration descriptor can also serve both GET_STATUS replies. Cocotb verifies the sequence at 20 MHz and at nominal and ±2,000 ppm host rates, including both GET_INTERFACE readbacks, the two status bytes, CRC, turnaround, and the final status handshake. The host model allows 56 system clocks after each descriptor data ACK and an extra eight clocks before the final interface GET_STATUS to accommodate the packed template writes.

### Endpoint 0 status after interface status

The `--get-endpoint-status` upload continues with the endpoint-recipient GET_STATUS request `82 00 00 00 00 00 02 00` for endpoint address `0x00`. The device returns DATA1 with payload `00 00`, with the endpoint halt bit clear. The completion pin rises after the device ACKs the host's OUT status stage. [USB 2.0 specification, §9.4.5](https://www.usb.org/document-library/usb-20-specification)

This upload uses **256 instruction words and 64 buffer bytes**. The three GET_STATUS requests share a handler and response record. The transmitter uses one bit loop and primes the shift marker through synchronized pad feedback before each byte. Cocotb checks the full sequence at 20 MHz with nominal USB timing and ±2,000 ppm host rate offsets, including each status payload, CRC, turnaround, and the final handshake.

## Configuration descriptor fit check

The following experiments were made against the original 128-word capacity.

The trial added an 18-byte GET_DESCRIPTOR request for configuration index zero at address 113, after the device descriptor's status stage. The response contained a nine-byte configuration descriptor and one nine-byte vendor-specific interface descriptor with zero additional endpoints. The trial budget covered all three data packets and the status handshake. Two of the configuration packets needed one partial wire byte after USB bit stuffing. [USB 2.0 specification, §§9.6.3 and 9.6.5](https://www.usb.org/document-library/usb-20-specification)

| Combined layout | Instruction slots | Preload bytes |
| --- | ---: | ---: |
| Verified SET_ADDRESS and device descriptor | 128 | 32 |
| Configuration extension with in-place template updates | 210 | 32 |
| Configuration extension with packed pairs of writes | 187 | 32 |
| Configuration extension with optimized writes and overlapping packet storage | 182 | 32 |

The packed prototype reused the receiver, transmitter, and descriptor control flow. It repurposed the device descriptor buffer for the configuration packets and used two reserved values to encode a final single wire symbol.

The overlap trial placed the short last packet within the preceding long packet's buffer and searched configurations and placements for the cheapest sequence of byte writes. It let the generator rewrite an unchanged byte when doing so removed a seek or enabled a paired write. The best of 2,801 measured layouts needed **182 instruction words**, 54 above the hardware limit. A host-side decoder validated all six encoded data packets and CRCs for that fixture. The assembler rejected the combined layout, so the full sequence has no cocotb result.

### Streaming the packets from program memory

The streaming trial replaced the six descriptor transmit templates with literal groups in the instruction stream. The generator precomputed CRC-16 and bit stuffing for the fixed descriptors. At runtime, the engine used pad feedback to generate the NRZI line transitions and sent the end-of-packet sequence. The receive side still updated the request references when the expected address or request changed.

| Combined streaming layout | Instruction slots | Preload bytes |
| --- | ---: | ---: |
| Six-bit groups | 229 | 29 |
| Seven-bit groups with one shared literal pair | 216 | 28 |

Cocotb decoded an ACK and all six descriptor packets in isolation for both layouts. It checked the payloads, PIDs, CRCs, and end-of-packet waveforms. The full seven-bit program was **88 instructions over budget** and was rejected by the assembler. Streaming saved buffer space, but the instructions that supply the packet bits cost more than the in-place updates in the 182-word prototype.

### Table-driven control sequence

The table-driven trial reused one receive-IN, transmit-data, receive-ACK loop for both descriptor reads. SET_ADDRESS kept its zero-length IN status stage. The smallest version packed the descriptor selection and packet schedule into one scratch byte. Each valid host ACK shifted the schedule to select the next data packet or the OUT status stage. The receive references and transmit packet bytes still shared the same 32-byte buffer.

| Combined sequencer | Instruction slots | Preload bytes |
| --- | ---: | ---: |
| Two-bit command table | 190 | 32 |
| One-bit advance with a separate descriptor flag | 184 | 32 |
| One-bit advance with the descriptor flag packed into the schedule | 181 | 32 |

A 119-word descriptor-only probe verified the shared loop in cocotb. It returned 8+8+2 bytes as DATA1, DATA0, DATA1, then ACKed the status packet. The full prototype still exceeded the limit by **53 words**. The assembler rejected it, so the three-transfer sequence has no cocotb result.
