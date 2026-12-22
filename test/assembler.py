"""Build Vicarius instruction words with named pins and symbolic targets."""

MAX_PROGRAM_WORDS = 256


class Assembler:
    def __init__(self, pins=None):
        self._pins = {} if pins is None else dict(pins)
        for name, number in self._pins.items():
            if not isinstance(name, str) or not name.isidentifier():
                raise ValueError(f"Invalid pin name {name!r}")
            if type(number) is not int or not 0 <= number < 8:
                raise ValueError(f"Pin {name!r} must map to uio[0]–uio[7]")
        self._words = []
        self._labels = {}
        self._fixups = []

    def pin(self, name):
        try:
            return self._pins[name]
        except KeyError:
            raise ValueError(f"Unknown pin {name!r}") from None

    def emit(self, *words):
        self._words.extend(words)

    def label(self, name):
        if not isinstance(name, str) or not name.isidentifier():
            raise ValueError(f"Invalid label {name!r}")
        if name in self._labels:
            raise ValueError(f"Duplicate label {name!r}")
        self._labels[name] = len(self._words)

    def target(self, encode, name, *operands):
        """Emit one instruction whose encoder takes the target address last."""
        self._fixups.append((len(self._words), encode, name, operands))
        self._words.append(None)

    def assemble(self, *, markers=None):
        """Optionally attach marker masks to instruction labels for version 2."""
        words = self._words.copy()
        if not 1 <= len(words) <= MAX_PROGRAM_WORDS:
            raise ValueError(
                f"Program uses {len(words)} instruction slots (requires 1–{MAX_PROGRAM_WORDS})"
            )
        for slot, encode, name, operands in self._fixups:
            if name not in self._labels:
                raise ValueError(f"Instruction {slot} refers to unknown label {name!r}")
            address = self._labels[name]
            if address >= len(words):
                raise ValueError(f"Label {name!r} does not point to an instruction")
            try:
                words[slot] = encode(*operands, address)
            except ValueError as error:
                raise ValueError(f"Instruction {slot} cannot target {name!r}: {error}") from error
        for slot, word in enumerate(words):
            if type(word) is not int or not 0 <= word <= 0xFFFFFF:
                raise ValueError(f"Instruction {slot} must be a 24-bit word")
        if markers is not None:
            for name, mask in markers.items():
                if name not in self._labels or self._labels[name] >= len(words):
                    raise ValueError(f"Unknown instruction label {name!r}")
                if type(mask) is not int or not 0 <= mask <= 255:
                    raise ValueError("Marker mask must be an eight-bit integer")
                words[self._labels[name]] |= mask << 24
        return words
