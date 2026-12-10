import pytest

from assembler import Assembler
from uart_program import HALT, branch_byte, branch_eq, drive, jump, print_upload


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
    program.emit(*([HALT] * 128))
    assert len(program.assemble()) == 128
    program.emit(HALT)
    with pytest.raises(ValueError, match="129 instruction slots"):
        program.assemble()

    print_upload([HALT], data=b"\xF0")
    captured = capsys.readouterr()
    assert captured.err == "Instructions: 1/128 slots used (127 free)\n"
    assert captured.out == "1 0 0 0 0 0 0 0 B 1 0 0 F A\n"
