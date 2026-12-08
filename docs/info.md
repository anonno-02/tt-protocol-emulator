<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

Vicarius stores up to 16 uploaded instructions and executes them at 20 MHz.
Timed instructions drive `uio[0]` high or low for a specified number of clocks.

Hold `LOAD_REQ` low during reset. For each nibble, set `LOAD_D[3:0]` first,
toggle `LOAD_REQ`, and hold the data until `LOAD_ACK` matches the new request
level. The upload starts with a one-byte word count (1–16), then six nibbles
per 24-bit word, then the run nibble `A`. Send the least significant nibble
first for both the count and the words. An acknowledgment confirms receipt
of a nibble. Only a complete image followed by `A` starts execution. Reset
releases the pin and lets the host load a new image.

| Instruction | Encoding | Effect |
| --- | --- | --- |
| DRIVE | Opcode `1` in bits 23–20, pin `0` in bits 19–17, output level in bit 16, and duration in bits 15–0 | Drive the pin for exactly 1–65,535 clocks. Consecutive instructions have no extra hold cycle between them. |
| HALT | `0x000000` | Stop executing and retain the pin level. |

Reaching the end of the uploaded program or encountering an unsupported
instruction also stops execution. A DRIVE with a duration of zero is invalid.

## How to test

Run the `test` workflow in GitHub Actions. The tests upload programs through
the loader pins and check a four-clock high pulse, a six-clock low period,
and UART frames for `0x55` and `0xA3`. The UART examples use 8N1 and 174
clocks per bit, approximately 115200 baud at 20 MHz.

Run `python test/uart_program.py 0x55` from the repository root to print the
complete upload frame as hexadecimal nibbles.
