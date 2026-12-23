"""Generate the H2 concurrent SPI controller and DHT22 responder upload."""

import argparse
import sys

from dht_program import dht_sensor
from spi_program import spi_burst_packet
from uart_program import dual_upload_nibbles, dual_trace_upload_nibbles, event_upload_nibbles, timed_dual_upload_nibbles, waveform_upload_nibbles


def spi_dht22_image(*, mode=0, lsb_first=False, humidity_tenths=658,
                    temperature_tenths=-123, start_delay_clocks=None, reactive=False, record_events=False, record_waveform=False, record_both=False):
    if start_delay_clocks is None:
        start_delay_clocks = 0 if reactive else 51_240
    a, data_a = spi_burst_packet(
        b"\x96\x00\xA7", b"\x35\xFF\xC2", mode=mode, bus_hz=2_500_000,
        start=61, lsb_first=lsb_first, start_delay_clocks=start_delay_clocks,
        mark_match=reactive)
    b, data_b = dht_sensor(model="dht22", humidity_tenths=humidity_tenths,
                           temperature_tenths=temperature_tenths, reactive=reactive)
    options = dict(mode=1, data_a=data_a, data_b=data_b, pins_a=range(5), pins_b=(0,))
    if (record_events or record_waveform or record_both) and not reactive:
        raise ValueError("Recording requires --reactive")
    if sum((record_events, record_waveform, record_both)) > 1:
        raise ValueError("Select one recorder for the independent H4/H5 builds")
    if reactive:
        if record_waveform or record_both:
            upload = dual_trace_upload_nibbles if record_both else waveform_upload_nibbles
            options.update(divider=60, pre=64, event_mask=0x100)
        else:
            upload = event_upload_nibbles if record_events else timed_dual_upload_nibbles
        frame = upload(a, b, feedback=(0, 1),
                                         rules=((1, 0x100, 60_000, 120_000),
                                                (0x100, 0x200, 1740, 1860)), **options)
    else:
        frame = dual_upload_nibbles(a, b, **options)
    return frame, (len(a), len(data_a)), (len(b), len(data_b))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--spi-mode", type=int, choices=range(4), default=0)
    parser.add_argument("--lsb-first", action="store_true")
    parser.add_argument("--humidity-tenths", type=int, default=658)
    parser.add_argument("--temperature-tenths", type=int, default=-123)
    parser.add_argument("--reactive", action="store_true")
    recording = parser.add_mutually_exclusive_group()
    recording.add_argument("--record-events", action="store_true")
    recording.add_argument("--record-waveform", action="store_true")
    recording.add_argument("--record-both", action="store_true")
    args = parser.parse_args()
    try:
        frame, a, b = spi_dht22_image(mode=args.spi_mode, lsb_first=args.lsb_first,
                                     humidity_tenths=args.humidity_tenths,
                                     temperature_tenths=args.temperature_tenths,
                                     reactive=args.reactive, record_events=args.record_events, record_waveform=args.record_waveform, record_both=args.record_both)
    except ValueError as exc:
        parser.error(str(exc))
    print(f"Engine A: {a[0]}/256 words, {a[1]}/64 data bytes", file=sys.stderr)
    print(f"Engine B: {b[0]}/256 words, {b[1]}/64 data bytes", file=sys.stderr)
    print(" ".join(f"{n:X}" for n in frame))
