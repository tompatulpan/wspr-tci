#!/usr/bin/env python3
"""
TCI Protocol Client

WebSocket client for TCI (Transceiver Command Interface) protocol.
Handles connection, command sending, and response parsing.
"""

import asyncio
import struct
import websockets
import logging
from typing import Optional, Callable

# TCI Stream header constants
_STREAM_HEADER_FMT = '<8I8I'    # 16 uint32s = 64 bytes
_STREAM_HEADER_SIZE = struct.calcsize(_STREAM_HEADER_FMT)
_TX_CHRONO_TYPE = 3             # ExpertSDR3 requests audio at this type


class TCIClient:
    """Async WebSocket client for TCI protocol"""
    
    def __init__(self, host: str, port: int, trx_number: int = 0):
        """
        Initialize TCI client
        
        Args:
            host: TCI server hostname/IP
            port: TCI server port
            trx_number: Transceiver number (default 0)
        """
        self.host = host
        self.port = port
        self.trx_number = trx_number
        self.uri = f"ws://{host}:{port}"
        
        self.websocket: Optional[websockets.WebSocketClientProtocol] = None
        self.ready = False
        self.running = False
        
        # State tracking (read from TCI server on connect)
        self.drive_level = 0  # Drive level (%), set from server on connect
        self.current_mode = None  # Current modulation mode (CW, USB, LSB, etc.)

        # Queue for TX_CHRONO frames from ExpertSDR3: (n_samples, sample_rate)
        self.tx_chrono_queue: asyncio.Queue = asyncio.Queue()

        # Callbacks for events
        self.on_ready: Optional[Callable] = None
        self.on_disconnect: Optional[Callable] = None
        self.on_message: Optional[Callable[[str], None]] = None
        
        self.logger = logging.getLogger("TCIClient")
    
    async def connect(self, timeout: float = 5.0) -> bool:
        """
        Connect to TCI server and wait for READY
        
        Args:
            timeout: Connection timeout in seconds
            
        Returns:
            True if connected and ready, False otherwise
        """
        try:
            self.logger.info(f"Connecting to TCI server at {self.uri}")
            self.websocket = await asyncio.wait_for(
                websockets.connect(self.uri),
                timeout=timeout
            )
            self.logger.info("Connected to TCI server")
            
            # Wait for READY; message
            ready_timeout = 10.0
            start_time = asyncio.get_event_loop().time()
            
            while (asyncio.get_event_loop().time() - start_time) < ready_timeout:
                try:
                    message = await asyncio.wait_for(self.websocket.recv(), timeout=1.0)
                    # Handle both bytes and string from websocket
                    if isinstance(message, bytes):
                        message = message.decode('utf-8')
                    self.logger.debug(f"RX: {message.strip()}")
                    
                    if message.strip().upper() == "READY;":
                        self.ready = True
                        self.logger.info("TCI server is READY")
                        if self.on_ready:
                            self.on_ready()
                        return True
                    
                    # Process other initialization messages
                    if self.on_message:
                        self.on_message(message.strip())
                        
                except asyncio.TimeoutError:
                    continue
            
            self.logger.error("Timeout waiting for READY; message")
            await self.disconnect()
            return False
            
        except asyncio.TimeoutError:
            self.logger.error(f"Connection timeout after {timeout}s")
            return False
        except Exception as e:
            self.logger.error(f"Connection error: {e}")
            return False
    
    async def disconnect(self):
        """Disconnect from TCI server"""
        self.running = False
        self.ready = False
        
        if self.websocket:
            try:
                await self.websocket.close()
                self.logger.info("Disconnected from TCI server")
            except Exception as e:
                self.logger.debug(f"Error during disconnect: {e}")
            finally:
                self.websocket = None
        
        if self.on_disconnect:
            self.on_disconnect()
    
    async def send_command(self, command: str):
        """
        Send TCI command
        
        Args:
            command: TCI command string (without trailing semicolon)
        """
        if not self.websocket or not self.ready:
            self.logger.warning(f"Cannot send command (not ready): {command}")
            return
        
        try:
            # Ensure command ends with semicolon
            if not command.endswith(';'):
                command += ';'
            
            self.logger.debug(f"TX: {command}")
            await self.websocket.send(command)
            
        except Exception as e:
            self.logger.error(f"Error sending command: {e}")
            await self.disconnect()
    
    async def receive_loop(self):
        """Background task to receive and process TCI messages"""
        self.running = True
        
        while self.running and self.websocket:
            try:
                message = await asyncio.wait_for(self.websocket.recv(), timeout=1.0)
                
                # Check if this is a binary frame (IQ/audio stream)
                if isinstance(message, bytes):
                    if len(message) >= _STREAM_HEADER_SIZE:
                        try:
                            fields = struct.unpack_from('<8I', message[:32])
                            # fields: receiver, sample_rate, format, codec, crc, length, type, channels
                            stream_type = fields[6]
                            if stream_type == _TX_CHRONO_TYPE:
                                n_samples = fields[5]
                                sr        = fields[1]
                                self.logger.debug(
                                    f"TX_CHRONO: {n_samples} samples @ {sr} Hz"
                                )
                                await self.tx_chrono_queue.put((n_samples, sr))
                            # type=1 (RX_AUDIO_STREAM) arrives continuously — ignore silently
                        except Exception as e:
                            self.logger.debug(f"Error parsing binary frame: {e}")
                    continue
                
                # Process text command
                if not message:
                    continue
                    
                self.logger.debug(f"RX: {message.strip()}")
                
                if self.on_message:
                    self.on_message(message.strip())
                    
            except asyncio.TimeoutError:
                continue
            except websockets.exceptions.ConnectionClosed:
                self.logger.warning("Connection closed by server")
                await self.disconnect()
                break
            except Exception as e:
                self.logger.error(f"Error in receive loop: {e}")
                await self.disconnect()
                break
    
    # =========================================================================
    # TCI Command Methods
    # =========================================================================
    
    async def set_mode_cw(self, mode: str = "CW"):
        """
        Set radio to CW mode
        
        Args:
            mode: CW mode (CW, CWL, or CWU)
        """
        await self.send_command(f"MODULATION:{self.trx_number},{mode}")
        self.current_mode = mode.upper()
    
    def parse_modulation_from_message(self, message: str):
        """
        Parse MODULATION message and update current mode
        
        Args:
            message: TCI message like 'MODULATION:0,CW;'
        """
        # Ensure message is string
        if isinstance(message, bytes):
            message = message.decode('utf-8')
        try:
            # Format: MODULATION:trx,mode;
            parts = message.rstrip(';').split(':')
            if len(parts) >= 2:
                args = parts[1].split(',')
                if len(args) >= 2:
                    trx = int(args[0])
                    if trx == self.trx_number:
                        self.current_mode = args[1].upper()
                        self.logger.debug(f"Mode updated: {self.current_mode}")
        except Exception as e:
            self.logger.debug(f"Error parsing MODULATION: {e}")
    
    async def set_cw_speed(self, wpm: int):
        """
        Set CW speed in WPM
        
        Args:
            wpm: Speed in words per minute
        """
        await self.send_command(f"CW_MACROS_SPEED:{wpm}")
    
    async def send_cw_macros(self, text: str, force_ptt: bool = False):
        """
        Send CW text macro (text-to-morse conversion)
        
        Args:
            text: Text to send as CW
                  Special: > = faster, < = slower, |SK| = prosign
            force_ptt: If True, explicitly enable PTT before sending (workaround for focus issues)
        """
        # Escape reserved characters in TCI protocol
        text = text.replace(':', '^')  # : → ^
        text = text.replace(',', '~')  # , → ~
        text = text.replace(';', '*')  # ; → *
        
        # Workaround for ExpertSDR3 event loop bug:
        # The VFO query doesn't help - ExpertSDR3 doesn't process ANY websocket 
        # messages until a Windows UI event occurs. This is a bug in ExpertSDR3.
        
        # Workaround: Force PTT on if ExpertSDR3 requires focus
        if force_ptt:
            await self.send_command(f"TRX:{self.trx_number},true")
            await asyncio.sleep(0.05)  # Small delay for PTT to engage
        
        await self.send_command(f"cw_macros:{self.trx_number},{text}")
    
    async def stop_cw_macros(self):
        """Stop CW macro transmission immediately"""
        await self.send_command("cw_macros_stop")
    
    async def send_keyer(self, key_down: bool, previous_duration_ms: int, force_ptt: bool = False, settle_time_ms: int = 0):
        """
        Send manual keyer command (for physical paddle/key)
        
        Args:
            key_down: Current key state (True=down, False=up)
            previous_duration_ms: Duration of PREVIOUS state in milliseconds
            force_ptt: If True, send TRX command before KEYER (for Break-in workaround)
            settle_time_ms: Delay in ms after TRX command (only used if force_ptt=True and key_down=True)
        """
        # Force PTT on before KEYER command if requested
        if force_ptt and key_down:
            await self.send_command(f"TRX:{self.trx_number},true")
            # Wait for TX to settle before sending KEYER
            if settle_time_ms > 0:
                await asyncio.sleep(settle_time_ms / 1000.0)
        
        state = "true" if key_down else "false"
        await self.send_command(f"KEYER:{self.trx_number},{state},{previous_duration_ms}")
    
    async def set_trx(self, transmit: bool):
        """
        Set transmit/receive state
        
        Args:
            transmit: True for TX, False for RX
        """
        state = "true" if transmit else "false"
        self.logger.debug(f"Sending TRX command: TRX:{self.trx_number},{state}")
        await self.send_command(f"TRX:{self.trx_number},{state}")
    
    async def set_ptt(self, transmit: bool):
        """
        Set PTT (Push-To-Talk) state - alias for set_trx()
        
        Args:
            transmit: True for TX, False for RX
        """
        await self.set_trx(transmit)
    
    async def set_drive(self, level: int):
        """
        Set drive (power) level
        
        Args:
            level: Drive level 0-100 (%)
        """
        level = max(0, min(100, level))
        await self.send_command(f"DRIVE:{self.trx_number},{level}")
    
    def parse_drive_from_message(self, message: str):
        """
        Parse drive level from TCI message and update internal state
        
        Args:
            message: TCI message string (e.g., "drive:0,50;")
        """
        # Ensure message is string
        if isinstance(message, bytes):
            message = message.decode('utf-8')
        if message.lower().startswith(f"drive:{self.trx_number},"):
            try:
                # Parse "drive:0,50;" -> 50
                parts = message.rstrip(';').split(',')
                if len(parts) >= 2:
                    self.drive_level = int(parts[1])
                    self.logger.debug(f"Drive level updated: {self.drive_level}%")
            except (ValueError, IndexError):
                pass

    # =========================================================================
    # WSPR-specific extensions
    # =========================================================================

    async def set_vfo(self, freq_hz: int):
        """
        Set VFO A frequency.

        Args:
            freq_hz: Dial frequency in Hz.
        """
        await self.send_command(f"VFO:{self.trx_number},0,{round(freq_hz)}")

    async def set_modulation(self, mode: str):
        """
        Set modulation mode.

        Args:
            mode: Mode string, e.g. "DIGU", "USB", "LSB", "CW".
        """
        await self.send_command(f"MODULATION:{self.trx_number},{mode}")
        self.current_mode = mode.upper()

    async def set_trx_tci(self, transmit: bool):
        """
        Set PTT state with TCI audio stream as the signal source.

        When transmit=True, sends TRX:trx,true,tci; which tells ExpertSDR3
        to use the TCI audio stream (not the microphone) as input.
        When transmit=False, sends TRX:trx,false; to return to RX.

        Args:
            transmit: True for TX, False for RX.
        """
        if transmit:
            await self.send_command(f"TRX:{self.trx_number},true,tci")
        else:
            await self.send_command(f"TRX:{self.trx_number},false")

    async def audio_start(self, trx: int | None = None):
        """
        Notify ExpertSDR3 that we are ready to provide TX audio.

        Must be sent before the first TX_AUDIO_STREAM frame so ExpertSDR3
        opens the audio pipeline.  See TCI v2.0 and freedv-tci reference.

        Args:
            trx: Transceiver index (defaults to self.trx_number).
        """
        t = self.trx_number if trx is None else trx
        await self.send_command(f"AUDIO_START:{t}")

    async def set_audio_buffering(self, ms: int):
        """
        Set TX audio stream buffering timeout.

        A higher value gives more tolerance for network jitter but adds latency
        before TX starts. 150-200 ms is a good default for WSPR streaming.

        Args:
            ms: Buffering timeout in milliseconds (50-500).
        """
        ms = max(50, min(500, ms))
        await self.send_command(f"TX_STREAM_AUDIO_BUFFERING:{ms}")

    async def send_audio_chunk(self, samples: bytes, n_samples: int, sample_rate: int = 12000):
        """
        Send a chunk of TX audio to ExpertSDR3 as a binary TCI stream frame.

        The TCI Stream structure (all uint32, little-endian):
          receiver    - transceiver index
          sample_rate - sample rate in Hz
          format      - sample format: 3 = FLOAT32
          codec       - compression: 0 = none
          crc         - checksum: 0 = disabled
          length      - number of samples in this packet
          type        - stream type: 2 = TX_AUDIO_STREAM
          channels    - 1 = mono
          reserv[8]   - reserved, all zero
          data[]      - raw sample bytes (float32 little-endian)

        Args:
            samples:     Raw bytes of float32 samples (little-endian).
            n_samples:   Number of samples in this chunk.
            sample_rate: Sample rate in Hz (default 12000).
        """
        FLOAT32 = 3
        TX_AUDIO_STREAM = 2

        # Stream struct: 8 named uint32 fields + 8 reserved uint32 = 64 bytes total
        header = struct.pack(
            '<8I8I',
            self.trx_number,   # receiver
            sample_rate,       # sample_rate
            FLOAT32,           # format
            0,                 # codec
            0,                 # crc
            n_samples,         # length
            TX_AUDIO_STREAM,   # type
            1,                 # channels (mono)
            0, 0, 0, 0, 0, 0, 0, 0,  # reserv[0..7]
        )
        frame = header + samples

        if not self.websocket or not self.ready:
            self.logger.warning("Cannot send audio (not ready)")
            return
        try:
            await self.websocket.send(frame)
        except Exception as e:
            self.logger.error(f"Error sending audio chunk: {e}")
            await self.disconnect()
