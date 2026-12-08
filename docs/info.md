<!---

This file is used to generate your project datasheet. Please fill in the information below and delete any unused
sections.

You can also include images in this folder and reference them in the markdown. Each image must be less than
512 kb in size, and the combined size of all images must be less than 1 MB.
-->

## How it works

The starter circuit adds two 8-bit inputs, `ui_in` and `uio_in`, and puts the
result on the 8-bit output `uo_out`.

## How to test

Run the `test` workflow in GitHub Actions. The simulation sets `ui_in` to `20`
and `uio_in` to `30`. The test passes if `uo_out` reads `50` after one clock cycle.
