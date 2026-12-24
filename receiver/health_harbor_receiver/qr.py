"""A small QR code writer, so that pairing needs no typing and the receiver no further dependency.

Byte mode, error correction level M, versions 1 to 13 (up to 331 bytes), following ISO/IEC 18004.
The app tests decode what this module makes with the system's own QR reader.
"""

MAX_VERSION = 13
# Level M, by version: error correction bytes per block, and number of blocks.
ECC_BYTES_PER_BLOCK = (0, 10, 16, 26, 18, 24, 16, 18, 22, 22, 26, 30, 22, 22)
BLOCKS = (0, 1, 1, 1, 2, 2, 4, 4, 4, 5, 5, 5, 8, 9)
# The two bits that name level M in the format information.
LEVEL_M = 0
QUIET_ZONE = 4

Matrix = list[list[bool]]


class TooLongError(ValueError):
    """The text does not fit into the largest code this module makes."""


def _raw_modules(version: int) -> int:
    """Modules left for data and error correction once the fixed patterns are placed."""
    count = (16 * version + 128) * version + 64
    if version >= 2:
        aligns = version // 7 + 2
        count -= (25 * aligns - 10) * aligns - 55
        if version >= 7:
            count -= 36
    return count


def data_bytes(version: int) -> int:
    return _raw_modules(version) // 8 - ECC_BYTES_PER_BLOCK[version] * BLOCKS[version]


def capacity(version: int) -> int:
    """Bytes of text a code of this version holds."""
    header_bits = 4 + (8 if version <= 9 else 16)
    return (data_bytes(version) * 8 - header_bits) // 8


def _multiply(x: int, y: int) -> int:
    """Product in GF(2^8) with the polynomial 0x11D."""
    result = 0
    for bit in range(7, -1, -1):
        result = (result << 1) ^ ((result >> 7) * 0x11D)
        result ^= ((y >> bit) & 1) * x
    return result


def _divisor(degree: int) -> list[int]:
    """The Reed-Solomon generator polynomial, without its leading 1."""
    result = [0] * (degree - 1) + [1]
    root = 1
    for _ in range(degree):
        for index in range(degree):
            result[index] = _multiply(result[index], root)
            if index + 1 < degree:
                result[index] ^= result[index + 1]
        root = _multiply(root, 2)
    return result


def _remainder(data: list[int], divisor: list[int]) -> list[int]:
    result = [0] * len(divisor)
    for byte in data:
        factor = byte ^ result.pop(0)
        result.append(0)
        result = [
            value ^ _multiply(coefficient, factor)
            for value, coefficient in zip(result, divisor, strict=True)
        ]
    return result


def _codewords(text: bytes, version: int) -> list[int]:
    """The text as data bytes with padding, split into blocks, each with its error correction."""
    bits = [0, 1, 0, 0]
    count_bits = 8 if version <= 9 else 16
    bits += [(len(text) >> shift) & 1 for shift in range(count_bits - 1, -1, -1)]
    for byte in text:
        bits += [(byte >> shift) & 1 for shift in range(7, -1, -1)]
    room = data_bytes(version) * 8
    bits += [0] * min(4, room - len(bits))
    bits += [0] * (-len(bits) % 8)
    data = [int("".join(map(str, bits[index : index + 8])), 2) for index in range(0, len(bits), 8)]
    for pad in range(data_bytes(version) - len(data)):
        data.append(0x11 if pad % 2 else 0xEC)

    blocks, ecc_length = BLOCKS[version], ECC_BYTES_PER_BLOCK[version]
    total = _raw_modules(version) // 8
    short_length = total // blocks - ecc_length
    short_blocks = blocks - total % blocks
    divisor = _divisor(ecc_length)
    parts, eccs, start = [], [], 0
    for index in range(blocks):
        length = short_length + (0 if index < short_blocks else 1)
        part = data[start : start + length]
        start += length
        parts.append(part)
        eccs.append(_remainder(part, divisor))
    result = []
    for column in range(short_length + 1):
        result += [part[column] for part in parts if column < len(part)]
    for column in range(ecc_length):
        result += [ecc[column] for ecc in eccs]
    return result


def _alignment_positions(version: int) -> list[int]:
    if version == 1:
        return []
    count = version // 7 + 2
    step = (version * 4 + count * 2 + 1) // (count * 2 - 2) * 2
    size = version * 4 + 17
    return [6] + [size - 7 - index * step for index in range(count - 2, -1, -1)]


class _Grid:
    def __init__(self, version: int) -> None:
        self.version = version
        self.size = version * 4 + 17
        self.dark = [[False] * self.size for _ in range(self.size)]
        self.fixed = [[False] * self.size for _ in range(self.size)]

    def put(self, x: int, y: int, dark: bool) -> None:
        self.dark[y][x] = dark
        self.fixed[y][x] = True

    def draw_fixed_patterns(self) -> None:
        size = self.size
        for index in range(size):
            self.put(6, index, index % 2 == 0)
            self.put(index, 6, index % 2 == 0)
        for center_x, center_y in ((3, 3), (size - 4, 3), (3, size - 4)):
            for dy in range(-4, 5):
                for dx in range(-4, 5):
                    x, y = center_x + dx, center_y + dy
                    if 0 <= x < size and 0 <= y < size:
                        self.put(x, y, max(abs(dx), abs(dy)) not in (2, 4))
        positions = _alignment_positions(self.version)
        last = len(positions) - 1
        for row, center_y in enumerate(positions):
            for column, center_x in enumerate(positions):
                if (row, column) in ((0, 0), (0, last), (last, 0)):
                    continue
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        self.put(center_x + dx, center_y + dy, max(abs(dx), abs(dy)) != 1)
        self.draw_format(0)
        if self.version >= 7:
            remainder = self.version
            for _ in range(12):
                remainder = (remainder << 1) ^ ((remainder >> 11) * 0x1F25)
            bits = self.version << 12 | remainder
            for index in range(18):
                dark = (bits >> index) & 1 == 1
                a, b = size - 11 + index % 3, index // 3
                self.put(a, b, dark)
                self.put(b, a, dark)

    def draw_format(self, mask: int) -> None:
        data = LEVEL_M << 3 | mask
        remainder = data
        for _ in range(10):
            remainder = (remainder << 1) ^ ((remainder >> 9) * 0x537)
        bits = (data << 10 | remainder) ^ 0x5412
        size = self.size

        def bit(index: int) -> bool:
            return (bits >> index) & 1 == 1

        for index in range(6):
            self.put(8, index, bit(index))
        self.put(8, 7, bit(6))
        self.put(8, 8, bit(7))
        self.put(7, 8, bit(8))
        for index in range(9, 15):
            self.put(14 - index, 8, bit(index))
        for index in range(8):
            self.put(size - 1 - index, 8, bit(index))
        for index in range(8, 15):
            self.put(8, size - 15 + index, bit(index))
        self.put(8, size - 8, True)

    def place(self, codewords: list[int]) -> None:
        """Data goes in two-module columns from the right, winding up and down."""
        index, size = 0, self.size
        right = size - 1
        while right >= 1:
            if right == 6:
                right = 5
            for step in range(size):
                for offset in range(2):
                    x = right - offset
                    upward = (right + 1) & 2 == 0
                    y = size - 1 - step if upward else step
                    if not self.fixed[y][x] and index < len(codewords) * 8:
                        self.dark[y][x] = (codewords[index >> 3] >> (7 - (index & 7))) & 1 == 1
                        index += 1
            right -= 2

    def apply_mask(self, mask: int) -> None:
        """Flips the data modules the mask names. Applying it twice undoes it."""
        rule = (
            lambda x, y: (x + y) % 2 == 0,
            lambda x, y: y % 2 == 0,
            lambda x, y: x % 3 == 0,
            lambda x, y: (x + y) % 3 == 0,
            lambda x, y: (x // 3 + y // 2) % 2 == 0,
            lambda x, y: x * y % 2 + x * y % 3 == 0,
            lambda x, y: (x * y % 2 + x * y % 3) % 2 == 0,
            lambda x, y: ((x + y) % 2 + x * y % 3) % 2 == 0,
        )[mask]
        for y in range(self.size):
            for x in range(self.size):
                if not self.fixed[y][x] and rule(x, y):
                    self.dark[y][x] = not self.dark[y][x]

    def penalty(self) -> int:
        """How hard this pattern is to read, by the four rules of the standard. Lower is better."""
        size, rows = self.size, self.dark
        columns = [[rows[y][x] for y in range(size)] for x in range(size)]
        result = 0
        for line in rows + columns:
            run = 1
            for index in range(1, size + 1):
                if index < size and line[index] == line[index - 1]:
                    run += 1
                    continue
                if run >= 5:
                    result += run - 2
                run = 1
            text = "".join("1" if dark else "0" for dark in line)
            for pattern in ("10111010000", "00001011101"):
                start = text.find(pattern)
                while start != -1:
                    result += 40
                    start = text.find(pattern, start + 1)
        for y in range(size - 1):
            for x in range(size - 1):
                if rows[y][x] == rows[y][x + 1] == rows[y + 1][x] == rows[y + 1][x + 1]:
                    result += 3
        dark = sum(sum(row) for row in rows)
        total = size * size
        result += ((abs(dark * 20 - total * 10) + total - 1) // total - 1) * 10
        return result


def encode(text: bytes) -> Matrix:
    """The smallest code that holds the text: rows of modules, True for dark, no quiet zone."""
    version = next((v for v in range(1, MAX_VERSION + 1) if len(text) <= capacity(v)), None)
    if version is None:
        raise TooLongError(f"{len(text)} bytes do not fit into a QR code of version {MAX_VERSION}")
    grid = _Grid(version)
    grid.draw_fixed_patterns()
    grid.place(_codewords(text, version))
    best, best_penalty = 0, None
    for mask in range(8):
        grid.apply_mask(mask)
        grid.draw_format(mask)
        penalty = grid.penalty()
        if best_penalty is None or penalty < best_penalty:
            best, best_penalty = mask, penalty
        grid.apply_mask(mask)
    grid.apply_mask(best)
    grid.draw_format(best)
    return grid.dark


def render(matrix: Matrix, color: bool) -> str:
    """The code as text, two modules per character cell in height, with its quiet zone.

    With `color` the cells are set to black on white, whatever the colours of the terminal.
    Without it a terminal with a dark background shows the code inverted.
    """
    size = len(matrix) + 2 * QUIET_ZONE

    def dark(x: int, y: int) -> bool:
        x, y = x - QUIET_ZONE, y - QUIET_ZONE
        return 0 <= x < len(matrix) and 0 <= y < len(matrix) and matrix[y][x]

    lines = []
    for y in range(0, size, 2):
        cells = "".join(" ▄▀█"[2 * dark(x, y) + dark(x, y + 1)] for x in range(size))
        lines.append(f"\x1b[38;5;16;48;5;231m{cells}\x1b[0m" if color else cells)
    return "\n".join(lines)
