"""H6 combined trace tests through the external loader handshake."""
from pathlib import Path
import sys
import cocotb
from cocotb.triggers import ClockCycles, FallingEdge, Timer
from test import LoaderHost, event_read_word, event_read_capture
from test_waveform import read_capture
from uart_program import HALT, branch_pin, dual_trace_upload_nibbles, jump, load_byte, set_pins, wait_clocks

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"tools"))
from event_model import Window


async def read_event(host, stop=True):
    await host.send(8)
    return await event_read_capture(host,stop=stop)


async def read_wave(host, stop=False):
    await host.send(9)
    return await read_capture(host,stop=stop)


@cocotb.test()
async def test_h6_simultaneous_writes_and_full_isolation(dut):
    host=LoaderHost(dut,clock_ps=16666)
    await host.reset()
    # Both memories write on the same 256 consecutive source cycles.
    a=[0x01000000|set_pins(1,enables=1,levels=1),0x02000000|jump(0)]
    b=[0x40000000|set_pins(1,enables=1,levels=1),0x80000000|jump(0)]
    await host.start_frame(dual_trace_upload_nibbles(a,b,mode=1,divider=1,pre=0,event_mask=1))
    await ClockCycles(dut.clk,270,rising=False)
    wave,wave_words=await read_wave(host)
    assert wave.trigger==1 and wave.first==1 and wave.end==256 and len(wave.words)==256
    assert wave.flags&64 and wave.cause==1
    assert wave.words[0]&(1<<28)
    for i,w in enumerate(wave.words):
        assert (w>>8)&255==0x41 and (w>>16)&255==0x41
        assert bool(w&(1<<28))==(i==0)
    # The event bank filled, then continued detecting loss while waveform was read.
    event,event_words=await read_event(host)
    assert event.full and event.lost and event.end>270
    assert event.events==tuple((i+1,0x4001 if i%2==0 else 0x8002) for i in range(256))
    assert event.replay_end==256
    assert (await read_wave(host))[1]==wave_words
    assert (await read_event(host,stop=False))[1]==event_words


@cocotb.test()
async def test_h6_event_stops_while_waveform_runs(dut):
    host=LoaderHost(dut,clock_ps=16666)
    await host.reset()
    a=[0x01000000|load_byte(0),wait_clocks(500),
       0x02000000|set_pins(1,enables=1,levels=1),wait_clocks(50),
       set_pins(1,enables=1,levels=0),HALT]
    await host.start_frame(dual_trace_upload_nibbles(a,divider=6,pre=32,event_mask=2))
    await ClockCycles(dut.clk,20,rising=False)
    event,event_words=await read_event(host)
    assert event.events==((1,1),) and event.end<502
    # An active waveform read must be refused, without disturbing the frozen event bank.
    await host.send(9)
    assert await event_read_word(host,0xC)==0
    await host.send(0xE)
    await ClockCycles(dut.clk,2000,rising=False)
    wave,_=await read_wave(host)
    assert wave.trigger==502 and wave.cause==1 and wave.end==504+223*6
    assert len(wave.words)==256 and wave.words[32]&(1<<28)
    assert any(w&(1<<8) for w in wave.words)
    assert (await read_event(host,stop=False))[1]==event_words


@cocotb.test()
async def test_h6_interleaved_readback_and_reset(dut):
    host=LoaderHost(dut,clock_ps=16666)
    await host.reset()
    a=[0xA5000000|set_pins(1,enables=1,levels=1),HALT]
    await host.start_frame(dual_trace_upload_nibbles(a,divider=1,pre=0,event_mask=0xA5))
    await ClockCycles(dut.clk,280,rising=False)
    event,event_words=await read_event(host)
    wave,wave_words=await read_wave(host)
    assert event.events==((1,0xA5),) and wave.trigger==1
    # Stream cursors must survive bank switches at arbitrary nibble boundaries.
    async def nibble(cmd):
        await host.send(cmd)
        return (int(dut.uo_out.value)>>1)&15
    def nibbles(words):
        return [(w>>i)&15 for w in words for i in range(0,32,4)]
    e=[];w=[]
    await host.send(8)
    e.append(await nibble(0xC));e.append(await nibble(0xD))
    await host.send(9)
    w.append(await nibble(0xC))
    for _ in range(11):
        w.append(await nibble(0xD))
    await host.send(8)
    for _ in range(9):
        e.append(await nibble(0xD))
    await host.send(9)
    for _ in range(19):
        w.append(await nibble(0xD))
    assert e==nibbles(event_words)[:len(e)] and w==nibbles(wave_words)[:len(w)]
    await host.reset()
    await host.start_frame(dual_trace_upload_nibbles([HALT],event_enable=False,waveform_enable=False))
    event,_=await read_event(host);wave,_=await read_wave(host,stop=True)
    assert not event.enabled and not event.records and wave.flags==0 and not wave.words
    # Malformed enable nibble or incomplete image never launches either lane.
    frame=dual_trace_upload_nibbles(a)
    for bad in (frame[:3]+[4]+frame[4:],frame[:-1]):
        await host.reset()
        for n in bad:await host.send(n)
        await ClockCycles(dut.clk,10,rising=False)
        assert int(dut.uio_oe.value)==0


@cocotb.test()
async def test_h6_recording_modes_preserve_pins_and_feedback(dut):
    host=LoaderHost(dut,clock_ps=16666)
    baseline=None
    for event,wave in ((False,False),(True,False),(False,True),(True,True)):
        await host.reset()
        a=[0x01000000|load_byte(0),HALT]
        b=[0x01000000|wait_clocks(4),branch_pin(6,1,5),
           branch_pin(6,1,4),HALT,set_pins(1,enables=1,levels=1),HALT]
        frame=dual_trace_upload_nibbles(a,b,mode=1,event_enable=event,waveform_enable=wave,
           divider=1,pre=0,event_mask=1,rules=((1,0x100,0,0),None),feedback=(0,1))
        await host.start_frame(frame)
        trace=[]
        for _ in range(30):
            trace.append((int(dut.uio_out.value),int(dut.uio_oe.value),await host.sample_rule()))
            await FallingEdge(dut.clk)
        assert trace[-1]==(64,64,1)
        if baseline is None:baseline=trace
        else:assert trace==baseline
        ec,_=await read_event(host)
        wc,_=await read_wave(host,stop=True)
        assert ec.enabled==event and bool(wc.flags&1)==wave
        if event:assert ec.events==((1,0x101),)
        else:assert not ec.records
        if wave:
            assert wc.trigger==1 and wc.words[0]&(1<<28)
            assert any((word>>16)&255==64 for word in wc.words)
        else:assert not wc.words


@cocotb.test()
async def test_h6_correlated_reactive_signature(dut):
    from test import DhtHost,run_spi_peripheral
    from dual_program import spi_dht22_image
    from spi_program import MISO
    host=LoaderHost(dut,clock_ps=16666)
    inputs=0
    def drive_input(pin,level):
        nonlocal inputs
        inputs=(inputs&~(1<<pin))|(level<<pin)
        dut.uio_in.value=inputs
    sensor=DhtHost(dut,loader=host,pin=6,drive_input=lambda v:drive_input(6,v))
    watchers=[cocotb.start_soon(sensor.watch(pin)) for pin in (dut.uio_oe,dut.uio_out)]
    try:
        for gap,passed in ((900,False),(1500,True)):
            await host.reset();sensor.master(False)
            frame,_,_=spi_dht22_image(reactive=True,record_both=True)
            await host.start_frame(frame)
            assert await run_spi_peripheral(dut,0,b"\x35\xFF\xC2",half_bit=12,
                half_period_ps=200000,continuous=True,drive_miso=lambda bit:drive_input(MISO,bit)
                )==(b"\x96\x00\xA7",True)
            await Timer(gap-800,unit="us")
            if passed:assert await sensor.read(800)==bytes.fromhex("0292807b8f")
            else:await sensor.reject(800)
            live=[await host.sample_rule(i) for i in range(2)]
            wave,ww=await read_wave(host)
            event,ew=await read_event(host)
            assert wave.trigger==dict((mask,cycle) for cycle,mask in event.events)[0x100]
            assert wave.cause==1 and len(wave.words)==256
            assert wave.end<event.end and not event.lost
            assert live==([1,1] if passed else [2,3])
            for i,rule in enumerate((Window(1,0x100,60000,120000),Window(0x100,0x200,1740,1860))):
                results,_=event.replay(rule)
                assert len(results)==1 and results[0].status==("pass" if passed else ("early" if i==0 else "timeout"))
            oe=[bool(w&(1<<22)) for w in wave.words]
            if passed:
                preamble=dict((mask,cycle) for cycle,mask in event.events)[0x200]
                onset=next(cycle for cycle,w in wave.samples if w&(1<<22))
                assert preamble<=onset<preamble+60
                assert any(oe)
            else:
                assert not any(oe) and not any(mask&0x200 for _,mask in event.events)
            label="pass" if passed else "early"
            Path(f"dual_{label}_event.hex").write_text("".join(f"{w:08X}\n" for w in ew))
            Path(f"dual_{label}_wave.hex").write_text("".join(f"{w:08X}\n" for w in ww))
            event.write_csv(f"dual_{label}_event.csv")
            wave.write_vcd(f"dual_{label}_wave.vcd")
            dut._log.info("Dual %s: event end %d, wave end %d, trigger %d, events %s",
                          label,event.end,wave.end,wave.trigger,event.events)
    finally:
        for watcher in watchers:watcher.cancel()
