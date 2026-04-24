#!/usr/bin/env python3
"""
WSPR TX client — CLI entry point.

Encodes and transmits WSPR-2 beacons via:
  --output tci        Expert Electronics ExpertSDR3 via TCI WebSocket
  --output soundcard  Local audio device + optional serial PTT

Examples:
  # TCI (ExpertSDR3 on same machine)
  python3 wspr_tci.py SM0ONR JO89 10 20m

  # TCI, repeat every 2 minutes, random ±80 Hz offset
  python3 wspr_tci.py SM0ONR JO89 10 20m --repeat --offset

  # Soundcard, manual PTT
  python3 wspr_tci.py SM0ONR JO89 10 20m --output soundcard

  # Soundcard with serial RTS PTT on /dev/ttyUSB0
  python3 wspr_tci.py SM0ONR JO89 10 20m --output soundcard --ptt-port /dev/ttyUSB0 --ptt-type rts

  # List available audio devices and exit
  python3 wspr_tci.py --list-devices
"""

import argparse
import asyncio
import logging
import random
import sys
import time
from datetime import datetime, timezone

import numpy as np

from wspr_encode import wspr_encode, parse_frequency, BAND_FREQUENCIES
from audio_gen import generate_wspr_audio, SAMPLE_RATE, TOTAL_SAMPLES


# ---------------------------------------------------------------------------
# Terminal color helpers (ANSI, disabled when not a TTY)
# ---------------------------------------------------------------------------

_RESET  = "\033[0m"
_RED    = "\033[31m"
_YELLOW = "\033[33m"
_USE_COLOR = sys.stderr.isatty()


def _warn(msg: str) -> None:
    """Print a yellow warning line to stdout."""
    if _USE_COLOR:
        print(f"{_YELLOW}{msg}{_RESET}")
    else:
        print(msg)


def _error(msg: str) -> None:
    """Print a red error line to stdout."""
    if _USE_COLOR:
        print(f"{_RED}{msg}{_RESET}")
    else:
        print(msg)


class _ColorFormatter(logging.Formatter):
    """Logging formatter that colorizes WARNING and ERROR lines."""
    _LEVEL_COLORS = {
        logging.WARNING:  _YELLOW,
        logging.ERROR:    _RED,
        logging.CRITICAL: _RED,
    }

    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        if _USE_COLOR:
            color = self._LEVEL_COLORS.get(record.levelno, "")
            if color:
                return f"{color}{text}{_RESET}"
        return text


# ---------------------------------------------------------------------------
# Timing helpers
# ---------------------------------------------------------------------------

def seconds_to_next_even_minute() -> float:
    """Return seconds until the next even UTC minute boundary (00, 02, 04 ...)."""
    now = datetime.now(timezone.utc)
    total_seconds = now.minute * 60 + now.second + now.microsecond / 1e6
    # WSPR-2 windows start on every even minute
    remainder = total_seconds % 120
    wait = 120.0 - remainder
    if wait < 2.0:
        # Too close to current boundary — skip to the next one
        wait += 120.0
    return wait


def seconds_to_next_tx_minute(tx_minutes: list[int]) -> float:
    """
    Return seconds until the next UTC minute matching one of the values in
    tx_minutes (0-59).  Example: [4,14,24,34,44,54] fires at :04,:14, etc.
    """
    now = datetime.now(timezone.utc)
    cur_min = now.minute
    cur_sec = now.second + now.microsecond / 1e6

    # Find the soonest future minute in the list
    best = None
    for m in sorted(tx_minutes):
        # How many whole minutes from now until minute m?
        delta_min = (m - cur_min) % 60
        if delta_min == 0:
            # Same minute — only valid if we're more than 2 s before :00
            if cur_sec < 58.0:
                wait = -cur_sec  # negative means "current minute, 0 sec in"
                # Actually wait until the :00 of this minute = go back in time
                # → skip to next cycle instead
                delta_min = 60
            else:
                delta_min = 60  # too late, take next cycle
        wait = delta_min * 60.0 - cur_sec
        if best is None or wait < best:
            best = wait
    return best


# ---------------------------------------------------------------------------
# Main transmit coroutine
# ---------------------------------------------------------------------------

async def transmit_once(
    backend,
    audio: np.ndarray,
    audio_sr: int,
    dial_hz: int,
    is_async_backend: bool,
    loop: asyncio.AbstractEventLoop,
):
    """
    Execute one full WSPR transmission sequence:
        set_frequency → ptt_on → stream_audio → ptt_off
    """
    if is_async_backend:
        await backend.set_frequency(dial_hz)
        await backend.ptt_on()
        print(f"[{_now()}] TX start on {dial_hz/1e6:.6f} MHz")
        await backend.stream_audio(audio, src_rate=audio_sr)
        await backend.ptt_off()
    else:
        # Soundcard backend is synchronous — run blocking calls in executor
        await loop.run_in_executor(None, backend.set_frequency, dial_hz)
        await loop.run_in_executor(None, backend.ptt_on)
        print(f"[{_now()}] TX start on {dial_hz/1e6:.6f} MHz")
        await loop.run_in_executor(None, backend.stream_audio, audio)
        await loop.run_in_executor(None, backend.ptt_off)

    print(f"[{_now()}] TX done")


async def run(args):
    loop = asyncio.get_running_loop()

    # -----------------------------------------------------------------------
    # Resolve dial frequency
    # -----------------------------------------------------------------------
    centre_hz = parse_frequency(args.frequency)
    af_offset = args.af_offset
    dial_hz = round(centre_hz - af_offset)  # must be integer for TCI VFO command

    if args.offset:
        random.seed()

    # -----------------------------------------------------------------------
    # Encode WSPR message
    # -----------------------------------------------------------------------
    print(f"[{_now()}] Encoding WSPR: {args.callsign} {args.grid} {args.power} dBm  "
          f"centre={centre_hz/1e6:.4f} MHz  dial={dial_hz/1e6:.6f} MHz  AF base={af_offset} Hz")

    symbols = wspr_encode(args.callsign, args.grid, args.power)

    # -----------------------------------------------------------------------
    # Create output backend
    # -----------------------------------------------------------------------
    is_async_backend = (args.output == "tci")

    if args.output == "tci":
        from output_tci import OutputTCI
        backend = OutputTCI(
            host=args.host,
            port=args.port,
            trx_number=args.trx,
            buffering_ms=args.buffering,
        )
        await backend.setup()
    else:
        from output_soundcard import OutputSoundcard
        backend = OutputSoundcard(
            device=args.device,
            sample_rate=args.sample_rate,
            ptt_port=args.ptt_port,
            ptt_type=args.ptt_type,
        )
        await loop.run_in_executor(None, backend.setup)

    try:
        tx_count = 0

        while True:
            # ------------------------------------------------------------------
            # Wait for next TX window
            # ------------------------------------------------------------------
            if args.tx_minutes:
                wait = seconds_to_next_tx_minute(args.tx_minutes)
            else:
                wait = seconds_to_next_even_minute()
            next_tx = datetime.now(timezone.utc)
            await _countdown(wait)

            # ------------------------------------------------------------------
            # TCI: background reconnect runs automatically on disconnect;
            # if still not up when the TX window arrives, skip this window.
            # ------------------------------------------------------------------
            if is_async_backend and not backend.is_connected:
                _warn(f"[{_now()}] TCI not connected — skipping TX window")
                if not args.repeat:
                    break
                # Sleep past the current window boundary so the next
                # seconds_to_next_*() call returns a full 2-minute wait
                # instead of near-zero, which would cause a spin loop.
                await asyncio.sleep(5.0)
                continue

            # ------------------------------------------------------------------
            # Apply random frequency offset (±80 Hz) if requested
            # ------------------------------------------------------------------
            tx_dial_hz = dial_hz
            if args.offset:
                jitter = random.uniform(-80, 80)
                tx_dial_hz = int(dial_hz + jitter)
                print(f"[{_now()}] Frequency offset: {jitter:+.1f} Hz  dial={tx_dial_hz} Hz")

            # ------------------------------------------------------------------
            # Generate audio (TCI: 48 kHz native — no resampling needed)
            # ------------------------------------------------------------------
            if args.output == "tci":
                audio = generate_wspr_audio(symbols, af_base_hz=af_offset,
                                            sample_rate=48000)
                audio_sr = 48000
            else:
                audio = generate_wspr_audio(symbols, af_base_hz=af_offset)
                audio_sr = SAMPLE_RATE

            # ------------------------------------------------------------------
            # Transmit
            # ------------------------------------------------------------------
            try:
                await transmit_once(backend, audio, audio_sr, tx_dial_hz, is_async_backend, loop)
                tx_count += 1
            except Exception as e:
                _error(f"[{_now()}] TX error: {e}")
                if not args.repeat:
                    raise
                continue

            if not args.repeat:
                break

    finally:
        if is_async_backend:
            await backend.close()
        else:
            await loop.run_in_executor(None, backend.close)


def _now() -> str:
    return datetime.now(timezone.utc).strftime('%H:%M:%SZ')


async def _countdown(seconds: float) -> None:
    """Print a live countdown line, updated every second, then clear it."""
    remaining = seconds
    while remaining > 1.0:
        mins, secs = divmod(int(remaining), 60)
        bar_total = 30
        filled = bar_total - min(bar_total, int(remaining / seconds * bar_total))
        bar = "#" * filled + "-" * (bar_total - filled)
        print(f"\r[{_now()}] Next TX in {mins:02d}:{secs:02d}  [{bar}]", end="", flush=True)
        await asyncio.sleep(1.0)
        remaining -= 1.0
    print()  # newline after countdown clears


# ---------------------------------------------------------------------------
# Argument parsing
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        description="WSPR-2 TX beacon — TCI or soundcard output",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=__doc__,
    )

    # Positional (required unless --list-devices)
    p.add_argument("callsign", nargs="?", help="Amateur callsign (e.g. SM0ONR)")
    p.add_argument("grid",     nargs="?", help="4-char Maidenhead grid (e.g. JO89)")
    p.add_argument("power",    nargs="?", type=int, help="TX power in dBm (e.g. 10)")
    p.add_argument("frequency", nargs="?",
                   help="Band string (20m, 40m, ...) or frequency in Hz")

    # Output backend
    p.add_argument("--output", choices=["tci", "soundcard"], default="tci",
                   help="Output backend (default: tci)")

    # TCI options
    tci = p.add_argument_group("TCI options (--output tci)")
    tci.add_argument("--host", default="localhost", help="TCI server hostname (default: localhost)")
    tci.add_argument("--port", type=int, default=40001, help="TCI server port (default: 40001)")
    tci.add_argument("--trx",  type=int, default=0, help="Transceiver index (default: 0)")
    tci.add_argument("--buffering", type=int, default=200,
                     help="TX audio buffering timeout ms (default: 200)")

    # Soundcard options
    sc = p.add_argument_group("Soundcard options (--output soundcard)")
    sc.add_argument("--device", default=None,
                    help="Output device index or name substring (default: system default)")
    sc.add_argument("--list-devices", action="store_true",
                    help="List available audio output devices and exit")
    sc.add_argument("--sample-rate", type=int, default=48000,
                    help="Output sample rate in Hz (default: 48000)")
    sc.add_argument("--ptt-port", default=None,
                    help="Serial port for PTT (e.g. /dev/ttyUSB0)")
    sc.add_argument("--ptt-type", choices=["rts", "dtr", "none"], default="none",
                    help="Serial PTT line (default: none = manual/VOX)")

    # Transmission options
    tx = p.add_argument_group("Transmission options")
    tx.add_argument("--af-offset", type=float, default=1500.0,
                    help="AF base tone Hz for symbol 0 (default: 1500). "
                         "Dial freq = band_centre - af_offset")
    tx.add_argument("--repeat", action="store_true",
                    help="Transmit repeatedly on WSPR schedule (every 2 min)")
    tx.add_argument("--tx-minutes", type=str, default=None,
                    metavar="MIN[,MIN,...]",
                    help="Comma-separated UTC minute(s) to TX on, implies --repeat. "
                         "E.g. '4,14,24,34,44,54' fires at :04, :14, ... each hour")
    tx.add_argument("--offset", action="store_true",
                    help="Add random ±80 Hz frequency offset per transmission")

    # Misc
    p.add_argument("--no-wait", action="store_true",
                   help="Transmit immediately without waiting for even UTC minute (testing only)")
    p.add_argument("-v", "--verbose", action="store_true", help="Enable debug logging")

    return p


def main():
    parser = build_parser()
    args = parser.parse_args()

    # Parse --tx-minutes into a sorted list of ints
    if args.tx_minutes:
        try:
            args.tx_minutes = sorted({int(m.strip()) for m in args.tx_minutes.split(',')})
            if not all(0 <= m <= 59 for m in args.tx_minutes):
                raise ValueError
        except ValueError:
            parser.error("--tx-minutes must be comma-separated integers 0-59 (e.g. '4,14,24,34,44,54')")
        args.repeat = True  # --tx-minutes implies repeat
    else:
        args.tx_minutes = None

    # Logging
    level = logging.DEBUG if args.verbose else logging.INFO
    handler = logging.StreamHandler()
    handler.setFormatter(_ColorFormatter(
        fmt="%(asctime)s %(name)s %(levelname)s %(message)s",
        datefmt="%H:%M:%SZ",
    ))
    logging.Formatter.converter = time.gmtime
    logging.basicConfig(level=level, handlers=[handler])

    # --list-devices shortcut (no callsign needed)
    if args.list_devices:
        from output_soundcard import list_audio_devices
        list_audio_devices()
        sys.exit(0)

    # Validate required positional args
    missing = [n for n, v in [("callsign", args.callsign), ("grid", args.grid),
                               ("power", args.power), ("frequency", args.frequency)]
               if v is None]
    if missing:
        parser.error(f"Missing required arguments: {', '.join(missing)}")

    if len(args.grid) < 4:
        parser.error("Grid must be at least 4 characters (e.g. JO89)")

    # Patch: skip timing wait if --no-wait
    if args.no_wait:
        import wspr_tci as _self
        _self.seconds_to_next_even_minute = lambda: 0.5

    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        print(f"\n[{_now()}] Stopped by user")
        sys.exit(0)


if __name__ == "__main__":
    main()
