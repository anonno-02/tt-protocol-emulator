"""Load a generated Vicarius program from a Tiny Tapeout board's filesystem."""

import time


PROJECT = "tt_um_top_ggly_frvr"
CLOCK_HZ = 20_000_000
REQUEST_BIT = 0x10
ACK_BIT = 0x01


def _read_frame(path):
    with open(path) as program:
        tokens = program.read().split()

    if not all(len(token) == 1 and token in "0123456789abcdefABCDEF" for token in tokens):
        raise ValueError("Expected single hexadecimal nibbles separated by whitespace")
    frame = [int(token, 16) for token in tokens]
    if len(frame) < 3:
        raise ValueError("Missing word count or run nibble")
    word_count = frame[0] | (frame[1] << 4)
    if word_count == 0:
        if len(frame) < 8 or frame[2] not in (1, 2):
            raise ValueError("Invalid extended frame header")
        word_count = 1 + (frame[3] | (frame[4] << 4))
        data_count = frame[5] | (frame[6] << 4)
        word_nibbles = 8 if frame[2] == 2 else 6
        if data_count > 64 or len(frame) != 8 + word_nibbles * word_count + 2 * data_count or frame[-1] != 0xA:
            raise ValueError("Invalid extended frame length or RUN nibble")
        return frame
    program_end = 2 + 6 * word_count
    if not 1 <= word_count <= 128 or len(frame) <= program_end:
        raise ValueError("Expected a count of 1–128 words followed by six nibbles per word")
    if frame[-1] != 0xA:
        raise ValueError("The last nibble must be A (RUN)")
    if len(frame) != program_end + 1:
        if frame[program_end] != 0xB or len(frame) < program_end + 4:
            raise ValueError("Expected B and a byte count before the optional data section")
        count = frame[program_end + 1] | (frame[program_end + 2] << 4)
        if not 1 <= count <= 32 or len(frame) != program_end + 4 + 2 * count:
            raise ValueError("Expected 1–32 data bytes followed by A (RUN)")
    return frame


def _hold_reset(board):
    board.clock_project_stop()
    board.reset_project(True)
    board.ui_in = 0
    for _ in range(4):
        board.clock_project_once()


def load_vicarius(path, timeout_us=100_000):
    """Reset Vicarius, load the frame, and leave it running. Return the word count."""
    if not 1 <= timeout_us <= 1_000_000:
        raise ValueError("ACK timeout must be between 1 and 1,000,000 microseconds")
    frame = _read_frame(path)

    from ttboard.demoboard import DemoBoard
    from ttboard.mode import RPMode

    board = DemoBoard.get()
    design = getattr(board.shuttle, PROJECT, None)
    if design is None:
        raise RuntimeError("Vicarius is unavailable on the installed shuttle")

    board.mode = RPMode.ASIC_RP_CONTROL
    board.uio_oe_pico = 0
    # The loader owns clock, reset and pin directions for this session.
    apply_configs = board.apply_configs
    try:
        board.apply_configs = False
        design.enable()
    finally:
        board.apply_configs = apply_configs
    if board.shuttle.enabled is not design:
        raise RuntimeError("Could not select Vicarius on the demo board")
    board.uio_oe_pico = 0
    try:
        _hold_reset(board)
        if int(board.uo_out.value) & ACK_BIT:
            raise RuntimeError("LOAD_ACK stayed high during reset")

        board.reset_project(False)
        board.clock_project_PWM(CLOCK_HZ)
        clock_hz = board.auto_clocking_freq
        if clock_hz != CLOCK_HZ:
            raise RuntimeError("Expected a 20 MHz project clock, got %d Hz" % clock_hz)

        request = 0
        for index, nibble in enumerate(frame, 1):
            board.ui_in = nibble | (request * REQUEST_BIT)
            time.sleep_us(1)
            request ^= 1
            board.ui_in = nibble | (request * REQUEST_BIT)
            deadline = time.ticks_add(time.ticks_us(), timeout_us)
            while (int(board.uo_out.value) & ACK_BIT) != request:
                if time.ticks_diff(deadline, time.ticks_us()) <= 0:
                    raise RuntimeError("LOAD_ACK timed out at nibble %d of %d" % (index, len(frame)))
                time.sleep_us(1)
    except (Exception, KeyboardInterrupt):
        try:
            _hold_reset(board)
        except Exception as reset_error:
            print("Could not reset Vicarius after upload failure:", reset_error)
        raise

    return 1 + (frame[3] | (frame[4] << 4)) if frame[:2] == [0, 0] else frame[0] | (frame[1] << 4)
