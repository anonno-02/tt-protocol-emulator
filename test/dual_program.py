"""Generate the H2 concurrent SPI controller and DHT22 responder upload."""

import argparse
import sys

from dht_program import dht_sensor
from spi_program import spi_burst_packet
from uart_program import dual_upload_nibbles


def spi_dht22_image(*, mode=0, lsb_first=False, humidity_tenths=658,
                    temperature_tenths=-123, start_delay_clocks=51_240):
    a, data_a = spi_burst_packet(
        b"\x96\x00\xA7", b"\x35\xFF\xC2", mode=mode, bus_hz=2_500_000,
        start=61, lsb_first=lsb_first, start_delay_clocks=start_delay_clocks)
    b, data_b = dht_sensor(model="dht22", humidity_tenths=humidity_tenths,
                           temperature_tenths=temperature_tenths)
    frame = dual_upload_nibbles(a, b, mode=1, data_a=data_a, data_b=data_b,
                                pins_a=range(5), pins_b=(0,))
    return frame, (len(a), len(data_a)), (len(b), len(data_b))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spi-mode", type=int, choices=range(4), default=0)
    parser.add_argument("--lsb-first", action="store_true")
    parser.add_argument("--humidity-tenths", type=int, default=658)
    parser.add_argument("--temperature-tenths", type=int, default=-123)
    args = parser.parse_args()
    try:
        frame, a, b = spi_dht22_image(mode=args.spi_mode, lsb_first=args.lsb_first,
                                     humidity_tenths=args.humidity_tenths,
                                     temperature_tenths=args.temperature_tenths)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"Engine A: {a[0]}/256 words, {a[1]}/64 data bytes", file=sys.stderr)
    print(f"Engine B: {b[0]}/256 words, {b[1]}/64 data bytes", file=sys.stderr)
    print(" ".join(f"{n:X}" for n in frame))
