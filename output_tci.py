#!/usr/bin/env python3
"""
TCI output backend for WSPR transmitter.

Implements the WSPR output interface using Expert Electronics TCI protocol
via WebSocket. Streams audio directly to ExpertSDR3 and controls PTT and VFO.
"""

import asyncio
import logging
import numpy as np

from tci_client import TCIClient
from audio_gen import SAMPLE_RATE, SAMPLES_PER_SYMBOL, generate_wspr_audio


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
        self._reconnect_task: "asyncio.Task | None" = None
        self.logger = logging.getLogger("OutputTCI")

    async def setup(self):
        """Connect to TCI server and configure for WSPR transmission."""
        self.logger.info(f"Connecting to TCI server at {self.host}:{self.port}")
        ok = await self._client.connect(timeout=10.0)
        if not ok:
            raise ConnectionError(f"Failed to connect to TCI server at {self.host}:{self.port}")

        # Register auto-reconnect callback
        self._client.on_disconnect = self._schedule_reconnect

        # Start background receive loop (ignores incoming; keeps socket alive)
        asyncio.create_task(self._client.receive_loop())

        # Set buffering and notify ExpertSDR3 we will provide TX audio
        await self._client.set_audio_buffering(self.buffering_ms)
        await self._client.audio_start()
        self.logger.info(f"TCI ready. Buffering={self.buffering_ms} ms, mode={self.modulation}")

    async def set_frequency(self, dial_hz: int):
        """
        Set VFO dial frequency and DIGU mode.

        Args:
            dial_hz: USB dial frequency in Hz.
                     (dial = band_centre - af_base_offset, e.g. 14097100 - 1500 = 14095600)
        """
        await self._client.set_modulation(self.modulation)
        await asyncio.sleep(0.1)
        await self._client.set_vfo(dial_hz)
        await asyncio.sleep(0.2)   # let ExpertSDR3 process VFO before PTT
        self.logger.debug(f"VFO set to {dial_hz} Hz, mode={self.modulation}")

    async def ptt_on(self):
        """Enable PTT with TCI audio as signal source."""
        await self._client.set_trx_tci(True)
        self.logger.debug("PTT ON (TCI audio source)")

    async def ptt_off(self):
        """Disable PTT, return to RX."""
        await self._client.set_trx_tci(False)
        self.logger.debug("PTT OFF")

    async def stream_audio(self, audio: np.ndarray, src_rate: int = SAMPLE_RATE,
                           chunk_samples: int = 512):
        """
        Stream float32 audio to TCI.

        Waits for the first TX_CHRONO from ExpertSDR3 to learn the required
        sample rate, resamples if src_rate differs, then responds to each
        subsequent TX_CHRONO with exactly the requested sample count.

        Args:
            audio:        float32 numpy array at src_rate.
            src_rate:     Sample rate of the supplied audio (Hz).
            chunk_samples: Chunk size used only for the proactive fallback.
        """
        # ------------------------------------------------------------------ #
        # Wait for first TX_CHRONO to learn ExpertSDR3's required sample rate #
        # ------------------------------------------------------------------ #
        try:
            n_req, sr = await asyncio.wait_for(
                self._client.tx_chrono_queue.get(), timeout=5.0
            )
        except asyncio.TimeoutError:
            self.logger.warning("No TX_CHRONO after 5 s — proactive push")
            await self._stream_proactive(audio, src_rate, chunk_samples)
            return

        self.logger.debug(f"TX_CHRONO: ExpertSDR3 requests audio at {sr} Hz")

        # ------------------------------------------------------------------ #
        # Resample only if rates differ                                        #
        # ------------------------------------------------------------------ #
        if sr != src_rate:
            self.logger.debug(f"Resampling {src_rate} Hz → {sr} Hz")
            n_out = round(len(audio) * sr / src_rate)
            x_in  = np.arange(len(audio), dtype=np.float64)
            x_out = np.linspace(0.0, len(audio) - 1, n_out)
            src   = np.interp(x_out, x_in, audio).astype(np.float32)
        else:
            self.logger.debug(f"Audio rate matches TCI rate ({sr} Hz) — no resampling")
            src = audio.astype(np.float32)

        total = len(src)
        pos   = 0
        duration_s = total / sr

        async def _send(n: int) -> None:
            nonlocal pos
            end   = min(pos + n, total)
            chunk = src[pos:end]
            if len(chunk) < n:
                chunk = np.pad(chunk, (0, n - len(chunk)))
            await self._client.send_audio_chunk(chunk.astype(np.float32).tobytes(), n, sr)
            pos += n

        # Send the chunk requested by the first TX_CHRONO
        await _send(n_req)

        deadline = asyncio.get_event_loop().time() + duration_s + 30.0
        while pos < total:
            try:
                n_req, _ = await asyncio.wait_for(
                    self._client.tx_chrono_queue.get(), timeout=5.0
                )
                await _send(n_req)
            except asyncio.TimeoutError:
                if asyncio.get_event_loop().time() > deadline:
                    self.logger.warning("TX_CHRONO timeout — aborting")
                    break
                # ExpertSDR3 paused briefly; keep waiting
                continue

        self.logger.debug("Audio streaming complete (TX_CHRONO driven)")

    async def _stream_proactive(
        self, audio: np.ndarray, sample_rate: int, chunk_samples: int = 512
    ):
        """Push audio at real-time pace (fallback when TX_CHRONO never arrives)."""
        chunk_dur = chunk_samples / sample_rate
        total = len(audio)
        pos   = 0

        self.logger.debug(
            f"Streaming {total} samples ({total/sample_rate:.1f} s) proactively @ {sample_rate} Hz"
        )

        while pos < total:
            end = min(pos + chunk_samples, total)
            n   = end - pos
            raw = audio[pos:end].astype(np.float32).tobytes()
            await self._client.send_audio_chunk(raw, n, sample_rate)
            pos = end
            await asyncio.sleep(chunk_dur * 0.95)

        self.logger.debug("Audio streaming complete (proactive)")

    @property
    def is_connected(self) -> bool:
        """True if the TCI client is connected and ready."""
        return self._client.ready

    def _schedule_reconnect(self) -> None:
        """Called by on_disconnect — starts a background reconnect task if not already running."""
        if self._reconnect_task is None or self._reconnect_task.done():
            self.logger.warning("Connection lost — starting background reconnect")
            self._reconnect_task = asyncio.create_task(self._auto_reconnect())

    async def _auto_reconnect(self, max_retries: int = 12, retry_delay: float = 10.0) -> None:
        """
        Background reconnect loop.  Runs in an asyncio task so the scheduler
        countdown continues uninterrupted while reconnect attempts happen in
        parallel.
        """
        # Silence the callback on the dying client to prevent recursive re-entry
        self._client.on_disconnect = None
        await self._client.disconnect()

        for attempt in range(1, max_retries + 1):
            self.logger.warning(
                f"Reconnect attempt {attempt}/{max_retries} to {self.host}:{self.port}"
            )
            try:
                self._client = TCIClient(self.host, self.port, self.trx_number)
                ok = await self._client.connect(timeout=10.0)
                if ok:
                    self._client.on_disconnect = self._schedule_reconnect  # restore for next drop
                    asyncio.create_task(self._client.receive_loop())
                    await self._client.set_audio_buffering(self.buffering_ms)
                    await self._client.audio_start()
                    self.logger.info("Reconnected to TCI server")
                    return
            except Exception as e:
                self.logger.error(f"Reconnect attempt {attempt} failed: {e}")

            if attempt < max_retries:
                self.logger.warning(f"Retrying in {retry_delay:.0f} s …")
                await asyncio.sleep(retry_delay)

        self.logger.error("All reconnect attempts failed — will retry on next TX window check")

    async def close(self):
        """Disconnect from TCI server."""
        if self._reconnect_task and not self._reconnect_task.done():
            self._reconnect_task.cancel()
        await self._client.disconnect()
