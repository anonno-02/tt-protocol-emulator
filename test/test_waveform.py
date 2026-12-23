"""H5 waveform-only pin-level tests. Run with VICARIUS_WAVEFORM_ONLY."""
from pathlib import Path
import sys
import cocotb
from cocotb.triggers import ClockCycles, FallingEdge
from test import LoaderHost, event_read_word
from uart_program import HALT, jump, load_byte, set_pins, wait_clocks, waveform_upload_nibbles

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
from waveform_capture import WaveformCapture


async def read_capture(host, stop=False):
    if stop:
        await host.send(0xB)
    header = await event_read_word(host, 0xC)
    assert header & 255 == 2, hex(header)
    words = [header]
    for _ in range(4 + (header >> 16)):
        words.append(await event_read_word(host))
    assert await event_read_word(host) == 0
    await host.send(0xE)
    return WaveformCapture.from_words(words), words


def marker_program(at):
    # First instruction commits at cycle 1. The tagged operation commits at 'at'.
    program = []
    left = at - 1
    while left:
        count = min(left, 65535)
        program.append(wait_clocks(count))
        left -= count
    program.extend([0x01000000 | set_pins(3, enables=3, levels=1), jump(len(program))])
    return program


async def observe_pins(host, clocks, *, vary_inputs=True):
    dut = host.dut
    raw, observed = [], {}
    # Final upload ACK precedes launch by one clock.
    for cycle in range(clocks):
        await FallingEdge(dut.clk)
        expected_input = raw[cycle-2] if cycle >= 2 else 0
        observed[cycle] = (expected_input | int(dut.uio_out.value) << 8 |
                           int(dut.uio_oe.value) << 16)
        value = ((cycle * 73) ^ (cycle >> 3)) & 255 if vary_inputs else 0
        raw.append(value)
        dut.uio_in.value = value
    return observed


@cocotb.test()
async def test_h5_dividers_and_physical_pin_samples(dut):
    host = LoaderHost(dut, clock_ps=16666)
    # Prehistory wrap, exact trigger sample, early triggers, max divider, P=0.
    for divider, pre, trigger in ((1,0,19), (1,255,301), (6,128,904),
                                  (60,128,181), (600,255,2401), (1024,255,4097)):
        await host.reset()
        dut.uio_in.value = 0
        mode = 2 if divider == 6 else 1
        mask = 15 if mode == 2 else 3
        b = [set_pins(mask,enables=mask,levels=mask-1), wait_clocks(3),
             set_pins(mask,enables=1,levels=0), wait_clocks(2), jump(0)]
        await host.start_frame(waveform_upload_nibbles(marker_program(trigger), b, mode=mode,
                                                     divider=divider, pre=pre, event_mask=1))
        trigger_sample = ((trigger + divider - 1)//divider)*divider
        history = min(pre, trigger_sample//divider)
        first = trigger_sample - history*divider
        count = history + 1 + 255-pre
        end = trigger_sample + (255-pre)*divider
        observed = await observe_pins(host,end+4)
        cap, words = await read_capture(host)
        assert (cap.trigger,cap.first,cap.end,cap.cause,cap.divider,len(cap.words)) == (
            trigger,first,end,1,divider,count), (divider,cap)
        assert bool(cap.flags&16) == (history < pre)
        assert bool(cap.flags&64) == (count == 256)
        assert bool(cap.flags&32) == (pre != 0 and trigger_sample//divider > pre)
        for cycle, word in cap.samples:
            assert word == observed[cycle] | (int(cycle == trigger_sample)<<28), (divider,cycle,hex(word),hex(observed[cycle]))
        assert cap.oldest == (trigger_sample//divider-history)%256 if pre else cap.oldest == 0
        again,_ = await read_capture(host)
        assert again == cap
        if divider == 6:
            Path("waveform_ring.hex").write_text("".join(f"{w:08X}\n" for w in words))
            cap.write_vcd("waveform_ring.vcd")
        dut._log.info("D=%d P=%d trigger=%d, first=%d, end=%d, count=%d, flags=%02x",
                      divider,pre,cap.trigger,cap.first,cap.end,len(cap.words),cap.flags)


@cocotb.test()
async def test_h5_pin_rule_and_simultaneous_triggers(dut):
    host=LoaderHost(dut, clock_ps=16666)
    # Physical rise at cycle 8 (after a change following cycle 6).
    # A marker at cycle 8 and the rule-status PASS four cycles after source 4.
    rules=((2,2,0,0),None)
    for fall, mask, rule, cause in ((False,1,1,7),(True,0,0,4)):
        await host.reset()
        dut.uio_in.value = 0x80 if fall else 0
        a=[wait_clocks(3),0x02000000|load_byte(0),wait_clocks(3),0x01000000|load_byte(0),HALT]
        await host.start_frame(
            waveform_upload_nibbles(a, mode=0, divider=6, pre=255, event_mask=mask,
                                    rule=rule, rise=0 if fall else 128, fall=128 if fall else 0,
                                    rules=rules))
        for cycle in range(20):
            await FallingEdge(dut.clk)
            if cycle==6:
                dut.uio_in.value=0 if fall else 128
        cap,_=await read_capture(host)
        assert cap.trigger == 8 and cap.cause == cause, (cap,fall)
        assert cap.first==0 and cap.end==12 and len(cap.words)==3
        assert cap.words[-1] & (1<<28)
        assert (cap.words[-1]&255)==(0 if fall else 128)
        if rule:
            assert (cap.words[-1]>>24)&3 == 1
    # Timeout without a stop marker; rule B independently triggers at visible expiry.
    await host.reset()
    dut.uio_in.value=0
    a=[0x01000000|load_byte(0), HALT]
    await host.start_frame(waveform_upload_nibbles(a, divider=6, pre=255, rule=7,
        rules=(None,(1,2,0,5))))
    await ClockCycles(dut.clk,25,rising=False)
    cap,_=await read_capture(host)
    assert cap.trigger==11 and cap.cause==2 and cap.end==12
    assert (cap.words[-1]>>26)&3 == 3


@cocotb.test()
async def test_h5_manual_stop_trigger_and_retrigger(dut):
    host=LoaderHost(dut,clock_ps=16666)
    # Continuous pin activity keeps running during capture and readout.
    a=[set_pins(1,enables=1,levels=1),wait_clocks(2),
       set_pins(1,enables=1,levels=0),wait_clocks(3),jump(0)]
    for trigger in (False,True):
        await host.reset()
        dut.uio_in.value=0
        await host.start_frame(waveform_upload_nibbles(a,divider=6,pre=128,manual=True))
        await ClockCycles(dut.clk,800,rising=False)
        assert await event_read_word(host,0xC)==0
        await host.send(0xE)
        if trigger:
            await host.send(0xF)
            await ClockCycles(dut.clk,20,rising=False)
            await host.send(0xF)
            await ClockCycles(dut.clk,800,rising=False)
            cap,_=await read_capture(host)
            assert cap.cause==8 and cap.flags&2 and len(cap.words)==256
            assert cap.end==((cap.trigger+5)//6)*6+127*6
            assert cap.words[128]&(1<<28)
        else:
            cap,_=await read_capture(host,stop=True)
            assert cap.cause==0 and len(cap.words)==128 and cap.flags&32
        replay,_=await read_capture(host,stop=True)
        assert replay==cap
        # The waveform readout has never taken ownership of protocol pins.
        levels=[]
        for _ in range(30):
            await FallingEdge(dut.clk)
            assert int(dut.uio_oe.value)&1
            levels.append(int(dut.uio_out.value)&1)
        assert set(levels)=={0,1}


@cocotb.test()
async def test_h5_stop_pending_disabled_and_invalid_frames(dut):
    host=LoaderHost(dut,clock_ps=16666)
    for enable in (True,False):
        await host.reset()
        await host.start_frame(waveform_upload_nibbles([HALT],divider=1024,pre=0,
                                                       manual=True,enable=enable))
        await ClockCycles(dut.clk,10,rising=False)
        await host.send(0xF)
        cap,_=await read_capture(host,stop=True)
        assert len(cap.words)==0
        assert cap.flags==(0x13 if enable else 0)
        if enable:
            assert cap.cause==8 and cap.trigger<=cap.end<1024
    # Malformed fields and incomplete frames must not launch or allow drives.
    frame=waveform_upload_nibbles([set_pins(1,enables=1,levels=1)],divider=1)
    for bad in (frame[:3]+[2]+frame[4:], frame[:6]+[4]+frame[7:],
                frame[:13]+[4]+frame[14:], frame[:18]+[2]+frame[19:],frame[:-1]):
        await host.reset()
        for nibble in bad:
            await host.send(nibble)
        await ClockCycles(dut.clk,12,rising=False)
        assert int(dut.uio_oe.value)==0
    await host.reset()
    await host.start_frame(waveform_upload_nibbles([HALT],divider=1,pre=255,manual=True))
    await ClockCycles(dut.clk,300,rising=False)
    await host.send(0xB)
    await host.send(0xC)
    await host.reset()
    await host.start_frame(waveform_upload_nibbles([HALT],divider=1024,pre=0,enable=False))
    cap,_=await read_capture(host,stop=True)
    assert cap.flags==0 and not cap.words


@cocotb.test()
async def test_h5_reactive_waveform(dut):
    from cocotb.triggers import Timer
    from test import DhtHost, run_spi_peripheral
    from dual_program import spi_dht22_image
    from spi_program import MISO
    host=LoaderHost(dut,clock_ps=16666)
    inputs=0
    def drive_input(pin,level):
        nonlocal inputs
        inputs=(inputs&~(1<<pin)) | (level<<pin)
        dut.uio_in.value=inputs
    sensor=DhtHost(dut,loader=host,pin=6,drive_input=lambda level:drive_input(6,level))
    watchers=[cocotb.start_soon(sensor.watch(pin)) for pin in (dut.uio_oe,dut.uio_out)]
    try:
        for gap,passes in ((900,False),(1500,True)):
            await host.reset()
            sensor.master(False)
            frame,_,_=spi_dht22_image(reactive=True,record_waveform=True)
            await host.start_frame(frame)
            assert await run_spi_peripheral(dut,0,b"\x35\xFF\xC2",half_bit=12,
                half_period_ps=200000,continuous=True,drive_miso=lambda bit:drive_input(MISO,bit)
                )==(b"\x96\x00\xA7",True)
            await Timer(gap-800,unit="us")
            if passes:
                assert await sensor.read(800)==bytes.fromhex("0292807b8f")
            else:
                await sensor.reject(800)
            cap,words=await read_capture(host)
            assert cap.cause==1 and len(cap.words)==256 and cap.divider==60 and cap.pre==64
            assert cap.words[64]&(1<<28)
            assert cap.trigger in (54600,90601),cap.trigger
            oe=[bool(w&(1<<22)) for w in cap.words]
            assert not any(oe[:64])
            if passes:
                onset=next(i for i,x in enumerate(oe) if x)
                release=next(i for i in range(onset+1,len(oe)) if not oe[i])
                assert 29<=onset-64<=30 and 79<=release-onset<=81
                assert all(not (w&(1<<14)) for w in cap.words[onset:release])
                assert (cap.words[-1]>>26)&3==1
            else:
                assert not any(oe)
                assert (cap.words[-1]>>26)&3==3
            assert (cap.words[-1]>>24)&3==(1 if passes else 2)
            label="pass" if passes else "early"
            Path(f"waveform_{label}.hex").write_text("".join(f"{w:08X}\n" for w in words))
            cap.write_vcd(f"waveform_{label}.vcd")
            dut._log.info("Reactive %s: trigger %d, first %d, end %d",label,cap.trigger,cap.first,cap.end)
    finally:
        for watcher in watchers:
            watcher.cancel()
