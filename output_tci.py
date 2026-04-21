#!/usr/bin/env python3
"""
TCI output backend for WSPR transmitter.

Implements the WSPR output interface using Expert Electronics TCI protocol
via WebSocket. Streams audio directly to ExpertSDR3 and controls PTT and VFO.
"""

import asyncio
import logging
import numpy as np
import struct

from tci_client import TCIClient
from audio_gen import SAMPLE_RATE, SAMPLES_PER_SYMBOL

# Number of float32 samples per TCI audio packet (~42 ms at 12 kHz)
_CHUNK_SAMPLES = 512


class OutputTCI:
    """
    WSPR output backend using TCI WebSocket protocol.

    Usage:
        backend = OutputTCI(host="localhost", port=40001)
        await backend.setup()
        await backend.set_frequency(14094200)   # dial Hz
        await backend.ptt_on()
        await backend.stream_audio(audio_float32_array)
        await backend.ptt_off()
        await backend.close()
    """

    def __init__(
        self,
        host: str = "localhost",
        port: int = 40001,
        trx_number: int = 0,
        modulation: str = "DIGU",
        buffering_ms: int = 200,
    ):
        self.host = host
        self.port = port
        self.trx_number = trx_number
        self.modulation = modulation
        self.buffering_ms = buffering_ms
        self._client = TCIClient(host, port, trx_number)
        self.logger = logging.getLogger("OutputTCI")

    async def setup(self):
        """Connect to TCI server and configure for WSPR transmission."""
        self.logger.info(f"Connecting to TCI server at {self.host}:{self.port}")
        ok = await self._client.connect(timeout=10.0)
        if not ok:
            raise ConnectionError(f"Failed to connect to TCI server at {self.host}:{self.port}")

        # Start background receive loop (ignores incoming; keeps socket alive)
        asyncio.create_task(self._client.receive_loop())

        # Set buffering before first TX
        await self._client.set_audio_buffering(self.buffering_ms)
        self.logger.info(f"TCI ready. Buffering={self.buffering_ms} ms, mode={self.modulation}")

    async def set_frequency(self, dial_hz: int):
        """
        Set VFO dial frequency and DIGU mode.

        Args:
            dial_hz: USB dial frequency in Hz.
                     (dial = band_centre - af_base_offset, e.g. 14097100 - 1500 = 14095600)
        """
        await self._client.set_modulation(self.modulation)
        await asyncio.sleep(0.05)
        await self._client.set_vfo(dial_hz)
        self.logger.info(f"VFO set to {dial_hz} Hz, mode={self.modulation}")

    async def ptt_on(self):
        """Enable PTT with TCI audio as signal source."""
        await self._client.set_trx_tci(True)
        self.logger.info("PTT ON (TCI audio source)")

    async def ptt_off(self):
        """Disable PTT, return to RX."""
        await self._client.set_trx_tci(False)
        self.logger.info("PTT OFF")

    async def stream_audio(self, audio: np.ndarray):
        """
        Stream float32 audio to the TCI server in chunks.

        Pacing: we sleep after each chunk to keep the send rate close to
        real-time (avoids flooding the server buffer).

        Args:
            audio: float32 numpy array at SAMPLE_RATE (12 kHz).
        """
        chunk = _CHUNK_SAMPLES
        chunk_duration = chunk / SAMPLE_RATE  # seconds
        total = len(audio)
        sent = 0

        self.logger.info(f"Streaming {total} samples ({total/SAMPLE_RATE:.1f} s) in {chunk}-sample chunks")

        while sent < total:
            end = min(sent + chunk, total)
            n = end - sent
            raw = audio[sent:end].astype(np.float32).tobytes()
            await self._client.send_audio_chunk(raw, n, SAMPLE_RATE)
            sent = end

            # Sleep proportionally so we don't overflow the radio's buffer.
            # We pace to slightly under real-time to keep the buffer gently filled.
            await asyncio.sleep(chunk_duration * 0.95)

        self.logger.info("Audio streaming complete")

    async def close(self):
        """Disconnect from TCI server."""
        await self._client.disconnect()
