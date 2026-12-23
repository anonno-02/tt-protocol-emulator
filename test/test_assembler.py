import pytest
import importlib.util
import sys
from types import SimpleNamespace
from pathlib import Path

from assembler import Assembler
from uart_program import (
    HALT, branch_byte, branch_eq, drive, jump, print_upload, upload_nibbles,
    dual_upload_nibbles, dual_trace_upload_nibbles, event_upload_nibbles, timed_dual_upload_nibbles, waveform_upload_nibbles,
)


def test_labels_resolve_forward_and_backward_without_using_slots():
    program = Assembler(pins={"TX": 7})
    program.label("start")
    program.target(branch_eq, "tail", 0x25)
    program.emit(*([HALT] * 63))
    program.label("tail")
    program.emit(drive(1, 1, pin=program.pin("TX")))
    program.target(jump, "start")
    words = program.assemble()
    assert len(words) == 66
    assert words[0] == branch_eq(0x25, 64)
    assert words[-2:] == [drive(1, 1, pin=7), jump(0)]


def test_assembler_reports_invalid_names_and_targets():
    program = Assembler()
    with pytest.raises(ValueError, match="Unknown pin 'CLK'"):
        program.pin("CLK")
    with pytest.raises(ValueError, match="must map to"):
        Assembler(pins={"CLK": 8})

    program.label("entry")
    with pytest.raises(ValueError, match="Duplicate label 'entry'"):
        program.label("entry")
    program.target(jump, "missing")
    with pytest.raises(ValueError, match="unknown label 'missing'"):
        program.assemble()
    program.label("missing")
    with pytest.raises(ValueError, match="does not point to an instruction"):
        program.assemble()

    limited = Assembler()
    limited.target(branch_byte, "far", 0xFF, 1)
    limited.emit(*([HALT] * 15))
    limited.label("far")
    limited.emit(HALT)
    with pytest.raises(ValueError, match="cannot target 'far'"):
        limited.assemble()


def test_slot_limit_and_stderr_report(capsys):
    program = Assembler()
    program.emit(*([HALT] * 256))
    assert len(program.assemble()) == 256
    program.emit(HALT)
    with pytest.raises(ValueError, match="257 instruction slots"):
        program.assemble()

    print_upload([HALT], data=b"\xF0")
    captured = capsys.readouterr()
    assert captured.err == "Instructions: 1/128 slots used (127 free)\n"
    assert captured.out == "1 0 0 0 0 0 0 0 B 1 0 0 F A\n"


def test_marked_frame_and_symbolic_tags():
    program = Assembler()
    program.label("entry")
    program.target(jump, "entry")
    assert program.assemble() == [jump(0)]
    marked = program.assemble(markers={"entry": 0xAB})
    assert marked == [0xAB000000 | jump(0)]
    frame = upload_nibbles(marked, marked=True, data=b"\xFE")
    assert frame == [0, 0, 2, 0, 0, 1, 0, 0, 0, 0, 0, 0, 0xA, 0xB, 0xA, 0xE, 0xF, 0xA]
    assert upload_nibbles([jump(0)], extended=True) == [0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0xA, 0xA]
    with pytest.raises(ValueError, match="24 bits"):
        upload_nibbles(marked)
    with pytest.raises(ValueError, match="32 bits"):
        upload_nibbles([1 << 32], marked=True)
    with pytest.raises(ValueError, match="eight-bit"):
        program.assemble(markers={"entry": 256})
    with pytest.raises(ValueError, match="Unknown instruction label"):
        program.assemble(markers={"missing": 1})


def test_board_loader_frame_validation(tmp_path):
    path = Path(__file__).resolve().parents[1] / "examples" / "demoboard_loader.py"
    spec = importlib.util.spec_from_file_location("demoboard_loader", path)
    loader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loader)
    upload = tmp_path / "program.nibbles"
    for options in ({}, {"extended": True}, {"marked": True}):
        word = 0xAB000000 | drive(1, 1) if options.get("marked") else drive(1, 1)
        frame = upload_nibbles([word], data=b"\xFE", **options)
        upload.write_text(" ".join(f"{n:X}" for n in frame))
        assert loader._read_frame(upload) == frame
        upload.write_text(" ".join(f"{n:X}" for n in frame[:-2] + [0xA]))
        with pytest.raises(ValueError):
            loader._read_frame(upload)
    a, b = [drive(1, 1)], [0xAB000000 | drive(0, 1)]
    frame = dual_upload_nibbles(a, b, mode=1, data_a=b"\xA5", data_b=b"\x5A",
                               pins_a=(5,), pins_b=(1,))
    upload.write_text(" ".join(f"{n:X}" for n in frame))
    assert loader._read_frame(upload) == frame
    for partial in (frame[:-1], frame[:3] + [0] + frame[4:], frame + [0]):
        upload.write_text(" ".join(f"{n:X}" for n in partial))
        with pytest.raises(ValueError):
            loader._read_frame(upload)
    with pytest.raises(ValueError, match="allocation"):
        dual_upload_nibbles(a, b, mode=2, pins_a=(4,))
    with pytest.raises(ValueError, match="allocation"):
        dual_upload_nibbles(a, b, mode=1, pins_b=(2,))
    with pytest.raises(ValueError, match="Dual mode"):
        dual_upload_nibbles(a, b, mode=0)

    timed = timed_dual_upload_nibbles(a, b, mode=1,
                                     rules=((1, 0x100, 0, 0xFFFFFF), None),
                                     feedback=(0, 1))
    assert timed[:5] == [0, 0, 4, 1, 4]
    upload.write_text(" ".join(f"{n:X}" for n in timed))
    assert loader._read_frame(upload) == timed
    for bad in (timed[:-1], timed[:4] + [8] + timed[5:],
                timed[:5] + [0]*4 + timed[9:]):
        upload.write_text(" ".join(f"{n:X}" for n in bad))
        with pytest.raises(ValueError):
            loader._read_frame(upload)
    with pytest.raises(ValueError, match="timing rule"):
        timed_dual_upload_nibbles(a, b, mode=1, rules=((1, 2, 2, 1), None))
    with pytest.raises(ValueError, match="Feedback"):
        timed_dual_upload_nibbles(a, b, mode=1, rules=(None, None), feedback=(0, 1))


    for frame in (event_upload_nibbles(a, mode=0, enable=False, data_a=b"\xA5"),
                  event_upload_nibbles(a, b, mode=1, rules=((1, 0x100, 0, 3), None),
                                       feedback=(0, 1))):
        assert frame[:3] == [0, 0, 5]
        upload.write_text(" ".join(f"{n:X}" for n in frame))
        assert loader._read_frame(upload) == frame
        for malformed in (frame[:-1], frame[:3] + [2] + frame[4:],
                          frame[:4] + [3] + frame[5:], frame + [0]):
            upload.write_text(" ".join(f"{n:X}" for n in malformed))
            with pytest.raises(ValueError):
                loader._read_frame(upload)
    with pytest.raises(ValueError, match="Single-engine"):
        event_upload_nibbles(a, b)
    with pytest.raises(ValueError, match="Split mode"):
        event_upload_nibbles(a, mode=1)


@pytest.mark.parametrize("format_id", (1, 2))
def test_board_event_readback(tmp_path, monkeypatch, format_id):
    path = Path(__file__).resolve().parents[1] / "examples" / "demoboard_loader.py"
    spec = importlib.util.spec_from_file_location("demoboard_loader", path)
    loader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loader)
    words = ([0x00020101, 100, 0x00010001, 0x00200100] if format_id == 1 else
             [0x00021702, 100, 91, 90, 0x20050100, 0x00010001, 0x10010100])
    nibbles = [(word >> shift) & 15 for word in words for shift in range(0, 32, 4)]

    class Board:
        def __init__(self):
            design = object()
            self.shuttle = SimpleNamespace(enabled=design, **{loader.PROJECT: design})
            self.uo_out = SimpleNamespace(value=1)
            self.request = 1  # The upload may finish with either request polarity.
            self.commands = []
            self.cursor = 0
            self.stopped = False

        @property
        def ui_in(self):
            return self.request << 4

        @ui_in.setter
        def ui_in(self, value):
            request, cmd = (value >> 4) & 1, value & 15
            if request == self.request:
                return
            self.request = request
            self.commands.append(cmd)
            reply = 0
            if cmd == 0xB:
                self.stopped = True
            elif cmd == 0xC:
                assert self.stopped
                self.cursor = 1
                reply = nibbles[0]
            elif cmd == 0xD:
                reply = nibbles[self.cursor]
                self.cursor += 1
            self.uo_out.value = (reply << 1) | request

    board = Board()
    monkeypatch.setitem(sys.modules, "ttboard.demoboard",
                        SimpleNamespace(DemoBoard=SimpleNamespace(get=lambda: board)))
    monkeypatch.setattr(loader.time, "sleep_us", lambda _: None, raising=False)
    monkeypatch.setattr(loader.time, "ticks_us", lambda: 0, raising=False)
    monkeypatch.setattr(loader.time, "ticks_add", lambda a, b: a + b, raising=False)
    monkeypatch.setattr(loader.time, "ticks_diff", lambda a, b: a - b, raising=False)
    output = tmp_path / "events.hex"
    if format_id == 1:
        assert loader.read_event_capture(output) == 2
        prefix = [8]
    else:
        loader.trigger_waveform()
        assert loader.read_waveform_capture(output) == 2
        prefix = [9,0xF,9]
    assert [int(word, 16) for word in output.read_text().split()] == words
    assert board.commands == prefix + [0xB, 0xC] + [0xD] * (len(nibbles)-1) + [0xE]



def test_waveform_frame_validation(tmp_path):
    path = Path(__file__).resolve().parents[1] / "examples" / "demoboard_loader.py"
    spec = importlib.util.spec_from_file_location("demoboard_loader", path)
    loader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loader)
    upload = tmp_path/"waveform.nibbles"
    for mode in (0,1,2):
        args = ([HALT], [HALT]) if mode else ([HALT],)
        frame=waveform_upload_nibbles(*args,mode=mode,divider=1024,pre=255,
                                      event_mask=0x1234,rule=7,rise=255,fall=128,manual=True)
        assert frame[:4]==[0,0,6,1] and frame[19]==mode
        upload.write_text(" ".join(f"{n:X}" for n in frame))
        assert loader._read_frame(upload)==frame
        for index, bad in ((3,2),(6,4),(13,4),(18,2),(19,3)):
            wrong=list(frame);wrong[index]=bad
            upload.write_text(" ".join(f"{n:X}" for n in wrong))
            with pytest.raises(ValueError):
                loader._read_frame(upload)
    for kw in ({"divider":0},{"divider":1025},{"pre":256},{"event_mask":65536},
               {"rule":4},{"rise":256},{"manual":1}):
        with pytest.raises(ValueError):
            waveform_upload_nibbles([HALT],**kw)



def test_dual_trace_frame_validation(tmp_path):
    path = Path(__file__).resolve().parents[1] / "examples" / "demoboard_loader.py"
    spec = importlib.util.spec_from_file_location("demoboard_loader", path)
    loader = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(loader)
    upload = tmp_path/"dual.nibbles"
    for event in (False,True):
        for wave in (False,True):
            frame=dual_trace_upload_nibbles([HALT],[HALT],mode=1,event_enable=event,waveform_enable=wave)
            assert frame[:4]==[0,0,7,int(event)|int(wave)<<1]
            upload.write_text(" ".join(f"{n:X}" for n in frame))
            assert loader._read_frame(upload)==frame
            frame[3]=4
            upload.write_text(" ".join(f"{n:X}" for n in frame))
            with pytest.raises(ValueError):
                loader._read_frame(upload)
