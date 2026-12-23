"""Load a generated Vicarius program from a Tiny Tapeout board's filesystem."""

import time


PROJECT = "tt_um_top_ggly_frvr"
CLOCK_HZ = 20_000_000
REQUEST_BIT = 0x10
ACK_BIT = 0x01


def _extended_image(frame, offset, word_nibbles):
    if len(frame) < offset + 5:
        raise ValueError("Incomplete image header")
    words = 1 + (frame[offset] | (frame[offset + 1] << 4))
    data = frame[offset + 2] | (frame[offset + 3] << 4)
    end = offset + 4 + word_nibbles * words + 2 * data
    if data > 64 or end >= len(frame) or frame[end] != 0xA:
        raise ValueError("Invalid extended image length or delimiter")
    return end + 1, words


def _dual_image_offset(frame):
    trace = frame[2] in (5, 6, 7)
    extra = 16 if frame[2] in (6, 7) else int(trace)
    mode_offset = 3 + extra
    if trace and (len(frame) < 45 + extra or frame[3] > (3 if frame[2] == 7 else 1)):
        raise ValueError("Invalid trace recorder configuration")
    if frame[2] in (6, 7) and (frame[6] > 3 or frame[13] not in (0, 1, 2, 3, 5, 6, 7)
                           or frame[18] > 1):
        raise ValueError("Invalid waveform trigger configuration")
    if frame[mode_offset] not in ((0, 1, 2) if trace else (1, 2)):
        raise ValueError("Invalid engine pin mode")
    if frame[2] == 3:
        return 4
    if len(frame) < 45 + extra:
        raise ValueError("Incomplete timing rule configuration")
    enabled = []
    for offset in (5 + extra, 25 + extra):
        fields = []
        for count in (4, 4, 6, 6):
            fields.append(sum(frame[offset + i] << (4 * i) for i in range(count)))
            offset += count
        start, stop, minimum, maximum = fields
        active = bool(start and stop)
        if any(fields) and (not active or minimum > maximum):
            raise ValueError("Invalid timing rule")
        enabled.append(active)
    for selector in (frame[mode_offset + 1] & 3, frame[mode_offset + 1] >> 2):
        if selector == 3 or (selector and (not enabled[selector - 1] or frame[mode_offset] == 0)):
            raise ValueError("Invalid feedback selector")
    return 45 + extra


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
        if len(frame) < 8 or frame[2] not in (1, 2, 3, 4, 5, 6, 7):
            raise ValueError("Invalid extended frame header")
        if frame[2] in (3, 4, 5, 6, 7):
            end, _ = _extended_image(frame, _dual_image_offset(frame), 8)
            if frame[2] not in (5, 6, 7) or frame[19 if frame[2] in (6, 7) else 4] != 0:
                end, _ = _extended_image(frame, end, 8)
        else:
            end, _ = _extended_image(frame, 3, 8 if frame[2] == 2 else 6)
        if end != len(frame):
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


def load_vicarius(path, timeout_us=100_000, clock_hz=None):
    """Reset Vicarius, load the frame, and leave it running. Return the word count."""
    if not 1 <= timeout_us <= 1_000_000:
        raise ValueError("ACK timeout must be between 1 and 1,000,000 microseconds")
    frame = _read_frame(path)
    multi_format = frame[:2] == [0, 0] and frame[2] in (3, 4, 5, 6, 7)
    if clock_hz is None:
        clock_hz = 60_000_000 if multi_format else CLOCK_HZ
    if clock_hz not in (20_000_000, 60_000_000):
        raise ValueError("Select a 20 MHz or 60 MHz project clock")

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
        board.clock_project_PWM(clock_hz)
        actual_hz = board.auto_clocking_freq
        if actual_hz != clock_hz:
            raise RuntimeError("Expected %d Hz project clock, got %d Hz" % (clock_hz, actual_hz))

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

    if multi_format:
        end, count_a = _extended_image(frame, _dual_image_offset(frame), 8)
        if frame[2] in (5, 6, 7) and frame[19 if frame[2] in (6, 7) else 4] == 0:
            return count_a
        _, count_b = _extended_image(frame, end, 8)
        return count_a + count_b
    return 1 + (frame[3] | (frame[4] << 4)) if frame[:2] == [0, 0] else frame[0] | (frame[1] << 4)



def _trace_commands(timeout_us):
    from ttboard.demoboard import DemoBoard

    if not 1 <= timeout_us <= 1_000_000:
        raise ValueError("ACK timeout must be between 1 and 1,000,000 microseconds")
    board = DemoBoard.get()
    design = getattr(board.shuttle, PROJECT, None)
    if design is None or board.shuttle.enabled is not design:
        raise RuntimeError("Select and load Vicarius before accessing its recorder")
    request = int(board.uo_out.value) & ACK_BIT

    def command(nibble):
        nonlocal request
        board.ui_in = nibble | (request * REQUEST_BIT)
        time.sleep_us(1)
        request ^= 1
        board.ui_in = nibble | (request * REQUEST_BIT)
        deadline = time.ticks_add(time.ticks_us(), timeout_us)
        while (int(board.uo_out.value) & ACK_BIT) != request:
            if time.ticks_diff(deadline, time.ticks_us()) <= 0:
                raise RuntimeError("Trace ACK timed out")
            time.sleep_us(1)
        return (int(board.uo_out.value) >> 1) & 15

    return command


def _read_trace_capture(path, timeout_us, format_id, header_words):
    command = _trace_commands(timeout_us)
    command(8 if format_id == 1 else 9)

    def read_word(first=0xD):
        word = command(first)
        for shift in range(4, 32, 4):
            word |= command(0xD) << shift
        return word

    command(0xB)
    try:
        header = read_word(0xC)
        count = header >> 16
        reserved = 0xF000 if format_id == 1 else 0x8000
        if header & 255 != format_id or header & reserved or count > 256:
            raise RuntimeError("Invalid capture header; check the uploaded recorder format")
        words = [header]
        for _ in range(header_words - 1):
            words.append(read_word())
        for _ in range(count):
            words.append(read_word())
    finally:
        command(0xE)
    with open(path, "w") as capture:
        for word in words:
            capture.write("%08X\n" % word)
    return count



def read_event_capture(path, timeout_us=100_000):
    """Stop a version-5 recording and save its event capture."""
    return _read_trace_capture(path, timeout_us, 1, 2)


def trigger_waveform(timeout_us=100_000):
    """Send the manual waveform trigger to a version-6 session."""
    command = _trace_commands(timeout_us)
    command(9)
    command(0xF)


def read_waveform_capture(path, timeout_us=100_000):
    """Stop a version-6 recording and save its chronological waveform words."""
    return _read_trace_capture(path, timeout_us, 2, 5)
