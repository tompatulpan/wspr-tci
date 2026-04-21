#!/usr/bin/env python3
"""
WSPR message encoder.

Encodes callsign, 4-character Maidenhead grid locator, and TX power (dBm)
into 162 WSPR-2 channel symbols (values 0-3).

Ported from WsprryPi wspr.cpp by James Peroulas (GPL v2),
which in turn is based on the WSPR encoding by F8CHK.

Reference: https://github.com/JamesP6000/WsprryPi
"""

# WSPR sync vector (162 bits)
_NPR3 = [
    1,1,0,0,0,0,0,0,1,0,0,0,1,1,1,0,0,0,1,0,0,1,0,1,1,1,1,0,0,0,0,0,
    0,0,1,0,0,1,0,1,0,0,0,0,0,0,1,0,1,1,0,0,1,1,0,1,0,0,0,1,1,0,1,0,
    0,0,0,1,1,0,1,0,1,0,1,0,1,0,0,1,0,0,1,0,1,1,0,0,0,1,1,0,1,0,1,0,
    0,0,1,0,0,0,0,0,1,0,0,1,0,0,1,1,1,0,1,1,0,0,1,1,0,1,0,0,0,1,1,1,
    0,0,0,0,0,1,0,1,0,0,1,1,0,0,0,0,0,0,0,1,1,0,1,0,1,1,0,0,0,1,1,0,
    0,0,
]

# Convolutional encoder polynomials (K=32, rate 1/2)
_POLY = [0xf2d05351, 0xe4613c47]

# Allowed WSPR power values (dBm). Others are rounded to nearest valid value.
_VALID_POWERS = [0, 3, 7, 10, 13, 17, 20, 23, 27, 30, 33, 37, 40, 43, 47, 50, 53, 57, 60]


def _round_power(p: int) -> int:
    """Round p to nearest valid WSPR power value."""
    corr = [0, -1, 1, 0, -1, 2, 1, 0, -1, 1]
    p = max(0, min(60, p + corr[p % 10]))
    return p


def _pack_callsign(call: str) -> tuple[int, int]:
    """
    Pack callsign into 28-bit integer n1 and prefix/suffix adjustment nadd.
    Handles standard callsigns (e.g. SM0ONR) as well as prefix/suffix variants
    (e.g. EA8/SM0ONR or SM0ONR/P).

    Returns (n1, nadd) where nadd is 0 (normal), 1 (prefix), or 2 (suffix/type2).
    """
    call = call.upper().strip()

    def char_val(c: str) -> int:
        """36-symbol alphabet for callsign prefix chars (before the digit)."""
        if c.isdigit():
            return ord(c) - ord('0')
        if c == ' ':
            return 36
        return ord(c) - ord('A') + 10

    def char_val_suffix(c: str) -> int:
        """27-symbol alphabet for callsign suffix chars (after the digit).
        WSPR standard: A=0 .. Z=25, space=26."""
        if c == ' ':
            return 26
        return ord(c) - ord('A')

    nadd = 0
    ng = 0

    if '/' in call:
        stroke = call.index('/')
        suffix = call[stroke + 1:]
        prefix_call = call[:stroke]
        n = len(suffix)

        if n == 1:
            # Suffix /A to /Z, /0 to /9
            ng = 60000 - 32768 + (
                ord(suffix[0]) - ord('0') if suffix[0].isdigit()
                else (38 if suffix[0] == ' ' else ord(suffix[0]) - ord('A') + 10)
            )
            nadd = 2
        elif n == 2:
            # Suffix /10 to /99
            ng = 60000 + 26 + 10 * (ord(suffix[0]) - ord('0')) + (ord(suffix[1]) - ord('0'))
            nadd = 2
        else:
            # Prefix EA8/ etc. — right align to 3 chars
            p = prefix_call
            ng = char_val(p[-3] if len(p) >= 3 else ' ')
            ng = 37 * ng + char_val(p[-2] if len(p) >= 2 else ' ')
            ng = 37 * ng + char_val(p[-1] if len(p) >= 1 else ' ')
            if ng < 32768:
                nadd = 1
            else:
                ng -= 32768
                nadd = 2
        call = suffix if n > 2 else prefix_call
        if n > 2:
            call = suffix

    # Find index of last digit in callsign prefix portion
    i = 2 if (len(call) > 2 and call[2].isdigit()) else \
        1 if (len(call) > 1 and call[1].isdigit()) else 0

    rest = call[i + 1:]  # characters after the digit

    def cval(s, idx):
        return char_val(s[idx]) if idx < len(s) else 36

    n1 = cval(call, i - 2) if i >= 2 else 36
    n1 = 36 * n1 + (cval(call, i - 1) if i >= 1 else 36)
    n1 = 10 * n1 + (ord(call[i]) - ord('0'))
    n1 = 27 * n1 + (char_val_suffix(rest[0]) if len(rest) > 0 else 26)
    n1 = 27 * n1 + (char_val_suffix(rest[1]) if len(rest) > 1 else 26)
    n1 = 27 * n1 + (char_val_suffix(rest[2]) if len(rest) > 2 else 26)

    return n1, nadd, ng


def _pack_grid_power(grid: str, power_dbm: int, nadd: int, ng: int) -> int:
    """Pack 4-char Maidenhead grid + power into 22-bit integer n2."""
    power_dbm = _round_power(power_dbm)

    if nadd == 0:
        g = grid.upper()
        ng = (180 * (179 - 10 * (ord(g[0]) - ord('A')) - (ord(g[2]) - ord('0')))
              + 10 * (ord(g[1]) - ord('A')) + (ord(g[3]) - ord('0')))

    n2 = (ng << 7) | (power_dbm + 64 + nadd)
    return n2


def _parity(n: int) -> int:
    """Return parity (number of 1-bits mod 2) of integer n."""
    result = 0
    while n:
        result ^= 1
        n &= n - 1
    return result


def _convolve(packed: bytes) -> list[int]:
    """
    Convolutional encoder K=32, rate 1/2.
    Polynomials: 0xf2d05351, 0xe4613c47
    Returns list of 176 bits (88 input bytes * 2 output bits each).
    """
    nstate = 0
    symbols = []
    for byte in packed:
        for i in range(7, -1, -1):
            bit = (byte >> i) & 1
            nstate = ((nstate << 1) | bit) & 0xffffffff
            for poly in _POLY:
                n = nstate & poly
                symbols.append(_parity(n))
    return symbols


def _build_interleave_table() -> list[int]:
    """
    Build the bit-reversal permutation table for 162 symbols.
    Returns a list of 162 indices: perm[i] = destination position of symbol i.
    This matches the wspr.cpp loop:
      for i in 0..161:
        find j0 = i-th value in the sequence of 8-bit bit-reversals that are < 162
        symbols[j0] = sync[j0] | (conv[i] << 1)
    """
    perm = []
    k = 0
    while len(perm) < 162:
        # 8-bit bit reversal of k
        j0 = 0
        for j in range(8):
            j0 = ((k >> j) & 1) | (j0 << 1)
        if j0 < 162:
            perm.append(j0)
        k += 1
    return perm


_INTERLEAVE_TABLE = _build_interleave_table()


def _interleave(conv_symbols: list[int], sync: list[int]) -> list[int]:
    """
    Bit-reversal interleave of 162 convolutional symbols, then XOR with sync vector.
    Returns 162 final channel symbols (0-3).
    """
    out = [0] * 162
    for i, j0 in enumerate(_INTERLEAVE_TABLE):
        out[j0] = sync[j0] | (conv_symbols[i] << 1)
    return out


def wspr_encode(callsign: str, grid: str, power_dbm: int) -> list[int]:
    """
    Encode a WSPR-2 message.

    Args:
        callsign: Amateur radio callsign (e.g. "SM0ONR")
        grid:     4-character Maidenhead locator (e.g. "JO89")
        power_dbm: TX power in dBm (0-60, rounded to nearest valid WSPR value)

    Returns:
        List of 162 channel symbols, each in range 0-3.
    """
    if len(grid) < 4:
        raise ValueError(f"Grid must be at least 4 characters, got: {grid!r}")

    n1, nadd, ng = _pack_callsign(callsign)
    n2 = _pack_grid_power(grid[:4], power_dbm, nadd, ng)

    # Pack n1 (28 bits) and n2 (22 bits) + zero tail into 11 bytes (88 bits)
    packed = bytearray(11)
    packed[0] = (n1 >> 20) & 0xff
    packed[1] = (n1 >> 12) & 0xff
    packed[2] = (n1 >> 4) & 0xff
    packed[3] = ((n1 & 0x0f) << 4) | ((n2 >> 18) & 0x0f)
    packed[4] = (n2 >> 10) & 0xff
    packed[5] = (n2 >> 2) & 0xff
    packed[6] = ((n2 & 0x03) << 6)
    # bytes 7-10 are zero (tail)

    conv = _convolve(bytes(packed))  # 176 bits
    symbols = _interleave(conv, _NPR3)
    return symbols


# ---------------------------------------------------------------------------
# Band centre frequencies (Hz) — matches WsprryPi
# ---------------------------------------------------------------------------
BAND_FREQUENCIES = {
    'lf':    137500,
    'lf-15': 137612,
    'mf':    475700,
    'mf-15': 475812,
    '160m':  1838100,
    '80m':   3594100,
    '60m':   5288700,
    '40m':   7040100,
    '30m':   10140200,
    '20m':   14097100,
    '17m':   18106100,
    '15m':   21096100,
    '12m':   24926100,
    '10m':   28126100,
    '6m':    50294500,
    '4m':    70092500,
    '2m':    144490500,
}


def parse_frequency(freq_str: str) -> int:
    """
    Parse frequency from band string (e.g. "20m") or Hz integer string.
    Returns centre frequency in Hz.
    """
    key = freq_str.lower().strip()
    if key in BAND_FREQUENCIES:
        return BAND_FREQUENCIES[key]
    try:
        return int(float(freq_str))
    except ValueError:
        raise ValueError(f"Unknown band/frequency: {freq_str!r}")


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------
if __name__ == '__main__':
    import sys

    call = sys.argv[1] if len(sys.argv) > 1 else 'SM0ONR'
    grid = sys.argv[2] if len(sys.argv) > 2 else 'JO89'
    pwr  = int(sys.argv[3]) if len(sys.argv) > 3 else 10

    print(f"Encoding: callsign={call}  grid={grid}  power={pwr} dBm")
    symbols = wspr_encode(call, grid, pwr)
    print(f"162 symbols: {symbols}")
    print(f"Min={min(symbols)}  Max={max(symbols)}  Unique={sorted(set(symbols))}")
    assert len(symbols) == 162, "Expected 162 symbols"
    assert all(0 <= s <= 3 for s in symbols), "Symbols must be in range 0-3"
    print("OK")
