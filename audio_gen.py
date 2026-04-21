#!/usr/bin/env python3
"""
WSPR audio signal generator.

Converts 162 WSPR channel symbols into phase-continuous float32 PCM audio.

WSPR-2 signal parameters:
  - 4-FSK modulation, tones 0-3
  - Symbol rate: 12000/8192 ≈ 1.4648 baud
  - Tone spacing: 1.4648 Hz
  - Symbol duration: 8192 samples at 12 kHz = 0.682667 s
  - Total: 162 symbols × 8192 samples = 1,327,104 samples ≈ 110.6 s
  - Default AF base tone: 1500 Hz (USB dial = centre_freq - 1500 Hz)
"""

import numpy as np

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
SAMPLE_RATE = 12000          # Hz — supported by TCI AUDIO_SAMPLERATE
SAMPLES_PER_SYMBOL = 8192    # Exact integer: 8192/12000 = 0.682667 s
TONE_SPACING = SAMPLE_RATE / SAMPLES_PER_SYMBOL   # ≈ 1.4648 Hz
DEFAULT_AF_BASE = 1500.0     # Hz — AF frequency for symbol 0
TOTAL_SYMBOLS = 162
TOTAL_SAMPLES = TOTAL_SYMBOLS * SAMPLES_PER_SYMBOL  # 1,327,104


def generate_wspr_audio(
    symbols: list[int],
    af_base_hz: float = DEFAULT_AF_BASE,
    sample_rate: int = SAMPLE_RATE,
    amplitude: float = 0.9,
) -> np.ndarray:
    """
    Generate phase-continuous float32 PCM audio from 162 WSPR symbols.

    The signal is phase-continuous: the phase at the end of each symbol is
    carried over as the starting phase of the next, eliminating clicks at
    symbol boundaries.

    Args:
        symbols:     List of 162 channel symbols (values 0-3).
        af_base_hz:  AF frequency (Hz) of tone 0. Tones 1-3 are spaced
                     TONE_SPACING Hz apart. Default 1500 Hz.
        sample_rate: Output sample rate in Hz. Default 12000.
        amplitude:   Peak amplitude of the output signal (0.0-1.0).

    Returns:
        numpy float32 array of shape (N,) where N = 162 × samples_per_symbol.
    """
    if len(symbols) != TOTAL_SYMBOLS:
        raise ValueError(f"Expected {TOTAL_SYMBOLS} symbols, got {len(symbols)}")
    if not all(0 <= s <= 3 for s in symbols):
        raise ValueError("All symbols must be in range 0-3")

    tone_spacing = sample_rate / SAMPLES_PER_SYMBOL
    samples_per_sym = SAMPLES_PER_SYMBOL  # same regardless of rate (12 kHz assumed)

    # If a different sample rate is requested, recalculate
    if sample_rate != SAMPLE_RATE:
        # Keep symbol duration exactly 0.682667 s
        samples_per_sym = round(sample_rate * SAMPLES_PER_SYMBOL / SAMPLE_RATE)
        tone_spacing = SAMPLE_RATE / SAMPLES_PER_SYMBOL  # always 1.4648 Hz (WSPR spec)

    total = len(symbols) * samples_per_sym
    audio = np.empty(total, dtype=np.float32)

    phase = 0.0  # running phase (radians) — ensures continuity
    two_pi = 2.0 * np.pi

    for idx, sym in enumerate(symbols):
        freq = af_base_hz + sym * tone_spacing
        omega = two_pi * freq / sample_rate
        t = np.arange(samples_per_sym, dtype=np.float64)
        chunk = amplitude * np.sin(phase + omega * t).astype(np.float32)
        audio[idx * samples_per_sym : (idx + 1) * samples_per_sym] = chunk
        # Advance phase to ensure continuity at the symbol boundary
        phase = (phase + omega * samples_per_sym) % two_pi

    return audio


def resample(audio: np.ndarray, from_rate: int, to_rate: int) -> np.ndarray:
    """
    Resample audio from from_rate to to_rate using scipy polyphase resampling.
    Falls back to numpy linear interpolation if scipy is unavailable.

    Args:
        audio:     Input float32 audio array.
        from_rate: Source sample rate in Hz.
        to_rate:   Target sample rate in Hz.

    Returns:
        Resampled float32 audio array.
    """
    if from_rate == to_rate:
        return audio

    try:
        from scipy.signal import resample_poly
        from math import gcd
        g = gcd(from_rate, to_rate)
        up = to_rate // g
        down = from_rate // g
        return resample_poly(audio, up, down).astype(np.float32)
    except ImportError:
        # Fallback: linear interpolation via numpy
        n_out = int(len(audio) * to_rate / from_rate)
        x_old = np.linspace(0, 1, len(audio))
        x_new = np.linspace(0, 1, n_out)
        return np.interp(x_new, x_old, audio).astype(np.float32)


def audio_to_wav(audio: np.ndarray, sample_rate: int, path: str):
    """Write audio to a WAV file (for testing/verification)."""
    import wave
    import struct

    # Convert float32 [-1, 1] to int16
    pcm = (audio * 32767).astype(np.int16)
    with wave.open(path, 'w') as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)  # int16 = 2 bytes
        wf.setframerate(sample_rate)
        wf.writeframes(pcm.tobytes())
    print(f"Wrote {len(audio)} samples ({len(audio)/sample_rate:.1f} s) to {path}")


# ---------------------------------------------------------------------------
# Self-test
# ---------------------------------------------------------------------------
if __name__ == '__main__':
    import sys
    from wspr_encode import wspr_encode

    call = sys.argv[1] if len(sys.argv) > 1 else 'SM0ONR'
    grid = sys.argv[2] if len(sys.argv) > 2 else 'JO89'
    pwr  = int(sys.argv[3]) if len(sys.argv) > 3 else 10
    out  = sys.argv[4] if len(sys.argv) > 4 else 'wspr_test.wav'

    print(f"Encoding {call} {grid} {pwr} dBm ...")
    symbols = wspr_encode(call, grid, pwr)
    print(f"Generating audio ({TOTAL_SAMPLES} samples @ {SAMPLE_RATE} Hz) ...")
    audio = generate_wspr_audio(symbols)
    print(f"Sample min={audio.min():.3f}  max={audio.max():.3f}")
    audio_to_wav(audio, SAMPLE_RATE, out)
    print(f"Done. Verify spectrum in fldigi or WSPR decoder.")
    print(f"Expected tones near {DEFAULT_AF_BASE:.0f} Hz with {TONE_SPACING:.4f} Hz spacing.")
