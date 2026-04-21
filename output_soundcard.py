#!/usr/bin/env python3
"""
Soundcard output backend for WSPR transmitter.

Plays WSPR audio through a local sound output device (via PyAudio).
Optionally controls PTT via a serial port RTS or DTR line, for radios
connected with a standard CAT/PTT interface cable.
"""

import logging
import time
import numpy as np

from audio_gen import SAMPLE_RATE, resample

_CHUNK_FRAMES = 1024   # PyAudio frames per write call


class OutputSoundcard:
    """
    WSPR output backend using a local soundcard + optional serial PTT.

    Usage:
        backend = OutputSoundcard(device=None, sample_rate=48000)
        backend.setup()
        backend.set_frequency(14094200)   # informational only — logged
        backend.ptt_on()
        backend.stream_audio(audio_float32_12k_array)
        backend.ptt_off()
        backend.close()

    Note: All methods are synchronous (blocking).  The async wrappers in
    wspr_tci.py run them in a thread executor so they integrate cleanly
    with the asyncio event loop.
    """

    def __init__(
        self,
        device: "int | str | None" = None,
        sample_rate: int = 48000,
        ptt_port: "str | None" = None,
        ptt_type: str = "none",   # "rts", "dtr", or "none"
    ):
        """
        Args:
            device:      PyAudio output device index (int), substring of device
                         name (str), or None to use the system default.
            sample_rate: Output sample rate in Hz (default 48000).
                         Audio generated at 12 kHz is resampled if needed.
            ptt_port:    Serial port path for PTT, e.g. "/dev/ttyUSB0".
                         None disables serial PTT (manual PTT / VOX).
            ptt_type:    How to key PTT via serial: "rts", "dtr", or "none".
        """
        self.device = device
        self.sample_rate = sample_rate
        self.ptt_port = ptt_port
        self.ptt_type = ptt_type.lower()

        self._pa = None          # pyaudio.PyAudio instance
        self._stream = None      # pyaudio output stream
        self._serial = None      # serial.Serial instance (PTT)
        self.logger = logging.getLogger("OutputSoundcard")

    # ------------------------------------------------------------------
    # Public interface
    # ------------------------------------------------------------------

    def setup(self):
        """Open audio output device and (optionally) serial PTT port."""
        try:
            import pyaudio
        except ImportError:
            raise ImportError("pyaudio is required for soundcard output. Install with: pip install pyaudio")

        self._pa = pyaudio.PyAudio()
        device_index = self._resolve_device(self._pa)

        info = self._pa.get_device_info_by_index(device_index)
        self.logger.info(f"Opening audio device [{device_index}]: {info['name']} @ {self.sample_rate} Hz")

        self._stream = self._pa.open(
            format=pyaudio.paFloat32,
            channels=1,
            rate=self.sample_rate,
            output=True,
            output_device_index=device_index,
            frames_per_buffer=_CHUNK_FRAMES,
        )

        if self.ptt_port and self.ptt_type != "none":
            self._setup_serial()

    def set_frequency(self, dial_hz: int):
        """Log the intended dial frequency. Soundcard backend cannot tune the radio."""
        self.logger.info(f"Dial frequency: {dial_hz} Hz  (tune radio manually or via CAT)")

    def ptt_on(self):
        """Assert PTT via serial RTS/DTR, if configured."""
        if self._serial and self.ptt_type != "none":
            if self.ptt_type == "rts":
                self._serial.rts = True
            elif self.ptt_type == "dtr":
                self._serial.dtr = True
            self.logger.info(f"PTT ON ({self.ptt_type.upper()} on {self.ptt_port})")
        else:
            self.logger.info("PTT ON — serial PTT not configured, use manual/VOX")

    def ptt_off(self):
        """Release PTT via serial RTS/DTR, if configured."""
        if self._serial and self.ptt_type != "none":
            if self.ptt_type == "rts":
                self._serial.rts = False
            elif self.ptt_type == "dtr":
                self._serial.dtr = False
            self.logger.info(f"PTT OFF ({self.ptt_type.upper()})")
        else:
            self.logger.info("PTT OFF")

    def stream_audio(self, audio: np.ndarray):
        """
        Resample (if needed) and write audio to the soundcard in blocking mode.

        Args:
            audio: float32 numpy array at 12 kHz (SAMPLE_RATE from audio_gen).
        """
        if self._stream is None:
            raise RuntimeError("setup() must be called before stream_audio()")

        # Resample from 12 kHz to device sample rate if needed
        if self.sample_rate != SAMPLE_RATE:
            self.logger.debug(f"Resampling {SAMPLE_RATE} Hz → {self.sample_rate} Hz")
            audio = resample(audio, SAMPLE_RATE, self.sample_rate)

        total = len(audio)
        self.logger.info(f"Playing {total} samples ({total/self.sample_rate:.1f} s) to soundcard")

        offset = 0
        while offset < total:
            end = min(offset + _CHUNK_FRAMES, total)
            chunk = audio[offset:end].astype(np.float32)
            self._stream.write(chunk.tobytes())
            offset = end

        self.logger.info("Audio playback complete")

    def close(self):
        """Stop the audio stream and close serial port."""
        if self._stream:
            try:
                self._stream.stop_stream()
                self._stream.close()
            except Exception as e:
                self.logger.debug(f"Error closing audio stream: {e}")
            self._stream = None

        if self._pa:
            self._pa.terminate()
            self._pa = None

        if self._serial:
            try:
                # Ensure PTT is released on exit
                if self.ptt_type == "rts":
                    self._serial.rts = False
                elif self.ptt_type == "dtr":
                    self._serial.dtr = False
                self._serial.close()
            except Exception as e:
                self.logger.debug(f"Error closing serial port: {e}")
            self._serial = None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _resolve_device(self, pa) -> int:
        """Return a PyAudio device index for self.device."""
        if self.device is None:
            # Use system default output device
            idx = pa.get_default_output_device_info()['index']
            self.logger.debug(f"Using default output device index {idx}")
            return int(idx)

        if isinstance(self.device, int):
            return self.device

        # String: find first device whose name contains the substring
        count = pa.get_device_count()
        needle = self.device.lower()
        for i in range(count):
            info = pa.get_device_info_by_index(i)
            if info['maxOutputChannels'] > 0 and needle in info['name'].lower():
                self.logger.debug(f"Matched device [{i}]: {info['name']}")
                return i

        raise ValueError(f"No output audio device matching {self.device!r}. Use --list-devices to see available devices.")

    def _setup_serial(self):
        """Open serial port for PTT control."""
        try:
            import serial
        except ImportError:
            raise ImportError("pyserial is required for serial PTT. Install with: pip install pyserial")

        self.logger.info(f"Opening serial PTT port {self.ptt_port} ({self.ptt_type.upper()})")
        self._serial = serial.Serial(self.ptt_port, baudrate=9600, timeout=1)
        # Ensure PTT starts de-asserted
        if self.ptt_type == "rts":
            self._serial.rts = False
        elif self.ptt_type == "dtr":
            self._serial.dtr = False


def list_audio_devices():
    """Print available PyAudio output devices to stdout."""
    try:
        import pyaudio
    except ImportError:
        print("pyaudio not installed. Run: pip install pyaudio")
        return

    pa = pyaudio.PyAudio()
    print(f"\n{'Index':<6} {'Name':<45} {'Out Ch':<8} {'Default Rate'}")
    print("-" * 75)
    for i in range(pa.get_device_count()):
        info = pa.get_device_info_by_index(i)
        if info['maxOutputChannels'] > 0:
            default = " ← default" if i == pa.get_default_output_device_info()['index'] else ""
            print(f"{i:<6} {info['name'][:44]:<45} {int(info['maxOutputChannels']):<8} {int(info['defaultSampleRate'])}{default}")
    pa.terminate()
    print()
