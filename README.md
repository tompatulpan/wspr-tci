# WSPR-2 TX Beacon

Standalone WSPR-2 beacon for **Expert Electronics ExpertSDR3** via TCI WebSocket,
or any soundcard with optional serial PTT. No WSJT-X required.

Transmits on the correct even-UTC-minute schedule with accurate timing,
correct 4-FSK modulation, and automatic sample-rate negotiation with ExpertSDR3.

## Features

- Phase-continuous 4-FSK at exact WSPR-2 symbol rate (12000/8192 ≈ 1.4648 baud)
- TX_CHRONO-driven audio at ExpertSDR3's native 48 kHz — no resampling artefacts
- Waits for even UTC minute, or custom time slots (e.g. every 10 minutes)
- Optional random ±80 Hz frequency offset per TX (spread load on the WSPR band)
- Soundcard backend with serial PTT (RTS/DTR) for non-TCI rigs

## Requirements

```
pip install websockets numpy pyaudio pyserial
```

Python 3.10 or later.

## Quick Start

### TCI (ExpertSDR3 / SunSDR)

Transmit once on 30 m at the next even UTC minute:

```bash
python3 wspr_tci.py SM0ONR JO89 33 30m --host 192.168.1.104 --port 40001
```

### TCI with custom time slots

Transmit every 10 minutes at :04, :14, :24, :34, :44, :54 past the hour:

```bash
python3 wspr_tci.py SM0ONR JO89 33 30m \
  --host 192.168.1.104 --port 40001 \
  --tx-minutes 4,14,24,34,44,54
```

`--tx-minutes` implies `--repeat` — runs indefinitely until Ctrl+C.

### Standard WSPR-2 schedule (every 2 minutes)

```bash
python3 wspr_tci.py SM0ONR JO89 33 30m \
  --host 192.168.1.104 --port 40001 \
  --repeat
```

### Random frequency offset

Adds a random ±80 Hz jitter to the dial frequency each transmission.
Useful to avoid always occupying the exact same spot on the WSPR sub-band:

```bash
python3 wspr_tci.py SM0ONR JO89 33 30m \
  --host 192.168.1.104 --port 40001 \
  --tx-minutes 4,14,24,34,44,54 \
  --offset
```

### Custom AF base frequency

`--af-offset` sets the audio frequency of tone 0. The dial is automatically
calculated as `dial = band_centre − af_offset`, so **tone 0 always lands at
band_centre** regardless of `--af-offset`. The VFO shifts to compensate.

```
30m, af-offset=1500 (default):
  dial   = 10 140 200 − 1500 = 10 138 700 Hz
  tone 0 = 10 138 700 + 1500 = 10 140 200 Hz  ← band centre
  tone 3 = 10 138 700 + 1504 = 10 140 204 Hz

30m, af-offset=1400:
  dial   = 10 140 200 − 1400 = 10 138 800 Hz
  tone 0 = 10 138 800 + 1400 = 10 140 200 Hz  ← still band centre
  tone 3 = 10 138 800 + 1404 = 10 140 204 Hz
```

The af-offset only matters when combined with `--offset` (random ±80 Hz dial
jitter), which shifts the RF away from band_centre. With `--offset`, tone 0
will land anywhere in ±80 Hz around centre. The 4 FSK tones span 4.4 Hz, so:

- **Safe range: 1400–1595 Hz** — at 1596 Hz, tone 3 exits the 200 Hz passband
  when `--offset` pushes the signal to the high edge

```bash
# Default: tone 0 at 10 140.200 kHz (30m band centre)
python3 wspr_tci.py SM0ONR JO89 33 30m \
  --host 192.168.1.104 --port 40001

# With random offset: tone 0 drifts ±80 Hz around 10 140.200 kHz each TX
python3 wspr_tci.py SM0ONR JO89 33 30m \
  --host 192.168.1.104 --port 40001 \
  --offset
```

### Transmit immediately (testing/debug)

Skip the even-minute wait and transmit right now:

```bash
python3 wspr_tci.py SM0ONR JO89 33 30m \
  --host 192.168.1.104 --port 40001 \
  --no-wait --verbose
```

### Soundcard output

```bash
# System default soundcard, manual PTT
python3 wspr_tci.py SM0ONR JO89 10 30m --output soundcard

# Specific device, RTS PTT on USB serial
python3 wspr_tci.py SM0ONR JO89 10 30m \
  --output soundcard \
  --device "USB Audio" \
  --ptt-port /dev/ttyUSB0 --ptt-type rts

# List available audio devices
python3 wspr_tci.py --list-devices
```

## Frequency Reference

Dial = band centre − AF offset (default 1500 Hz). Mode: DIGU (Upper Sideband).

| Band | Dial frequency   | WSPR passband             |
|------|-----------------|---------------------------|
| 160m | 1 836.6 kHz     | 1 838.0 – 1 838.2 kHz     |
| 80m  | 3 568.6 kHz     | 3 570.0 – 3 570.2 kHz     |
| 60m  | 5 287.2 kHz     | 5 288.6 – 5 288.8 kHz     |
| 40m  | 7 038.6 kHz     | 7 040.0 – 7 040.2 kHz     |
| 30m  | 10 138.7 kHz    | 10 140.1 – 10 140.3 kHz   |
| 20m  | 14 095.6 kHz    | 14 097.0 – 14 097.2 kHz   |
| 17m  | 18 104.6 kHz    | 18 106.0 – 18 106.2 kHz   |
| 15m  | 21 094.6 kHz    | 21 096.0 – 21 096.2 kHz   |
| 12m  | 24 924.6 kHz    | 24 926.0 – 24 926.2 kHz   |
| 10m  | 28 124.6 kHz    | 28 126.0 – 28 126.2 kHz   |
| 6m   | 50 293.0 kHz    | 50 294.4 – 50 294.6 kHz   |
| 2m   | 144 488.5 kHz   | 144 489.9 – 144 490.1 kHz |

Alternatively pass the frequency directly in Hz or kHz:

```bash
python3 wspr_tci.py SM0ONR JO89 33 10140200 --host 192.168.1.104 --port 40001
```

## All Options

```
positional arguments:
  callsign              Amateur callsign (e.g. SM0ONR)
  grid                  4-char Maidenhead grid (e.g. JO89)
  power                 TX power in dBm (e.g. 33)
  frequency             Band string (30m, 20m, ...) or centre frequency in Hz

TCI options:
  --host HOST           TCI server hostname/IP (default: localhost)
  --port PORT           TCI server port (default: 40001)
  --trx TRX             Transceiver index (default: 0)
  --buffering MS        TX audio buffering ms (default: 200)

Soundcard options:
  --output {tci,soundcard}
  --device DEVICE       Output device index or name substring
  --list-devices        List available audio devices and exit
  --sample-rate HZ      Output sample rate (default: 48000)
  --ptt-port PORT       Serial port for PTT (e.g. /dev/ttyUSB0)
  --ptt-type {rts,dtr,none}

Transmission options:
  --af-offset HZ        AF base tone for symbol 0 (default: 1500)
  --repeat              Repeat on standard 2-minute WSPR schedule
  --tx-minutes M[,M,…]  Custom UTC minute(s) to TX on, implies --repeat
                        Example: '4,14,24,34,44,54' → every 10 minutes
  --offset              Add random ±80 Hz frequency offset per TX
  --no-wait             TX immediately without waiting (testing)
  -v, --verbose         Enable debug logging
```

## Running as a systemd Service

```bash
sudo nano /etc/systemd/system/wspr-beacon.service
```

```ini
[Unit]
Description=WSPR-2 Beacon
After=network.target

[Service]
Type=simple
User=tomas
WorkingDirectory=/home/tomas/Documents/Projekt/Ham/WSPR
ExecStart=/usr/bin/python3 /home/tomas/Documents/Projekt/Ham/WSPR/wspr_tci.py \
  SM0ONR JO89 33 30m \
  --host 192.168.1.104 --port 40001 \
  --tx-minutes 4,14,24,34,44,54
Restart=always
RestartSec=30

[Install]
WantedBy=multi-user.target
```

```bash
sudo systemctl daemon-reload
sudo systemctl enable wspr-beacon
sudo systemctl start wspr-beacon
sudo journalctl -u wspr-beacon -f
```

## Files

| File                  | Purpose                                              |
|-----------------------|------------------------------------------------------|
| `wspr_tci.py`         | CLI entry point, timing scheduler                    |
| `wspr_encode.py`      | WSPR-2 message encoder (callsign → 162 symbols)      |
| `audio_gen.py`        | Phase-continuous 4-FSK audio generator               |
| `tci_client.py`       | TCI WebSocket client, TX_CHRONO handshake            |
| `output_tci.py`       | TCI output backend (ExpertSDR3)                      |
| `output_soundcard.py` | Soundcard output backend (pyaudio + serial PTT)      |
| `test_scheduler.py`   | Timing unit tests                                    |


## Overview

This scheduler starts and stops `wsjtx` to transmit only at specific minute slots:
- **04**, **14**, **24**, **34**, **44**, **54** minutes past each hour

Since wsjtx doesn't support granular slot control, this script works around it by:
1. Waiting until 30 seconds before the desired slot
2. Starting wsjtx
3. Letting it transmit for 2.5 minutes
4. Stopping wsjtx
5. Repeating for the next slot

## Files

- `wspr_scheduler.py` - Main scheduler script
- `test_scheduler.py` - Test suite to verify timing and process control

## Prerequisites

- Python 3
- wsjtx installed and accessible via command `wsjtx`
- wsjtx must be pre-configured with your callsign, frequency, power, etc.

## Usage

### Run the scheduler manually:

```bash
./wspr_scheduler.py
```

Or:

```bash
python3 wspr_scheduler.py
```

### Stop the scheduler:

Press `Ctrl+C` to stop gracefully.

## Running as a System Service

To have the scheduler start automatically on boot:

1. Create systemd service file:

```bash
sudo nano /etc/systemd/system/wspr-scheduler.service
```

2. Add this content:

```ini
[Unit]
Description=WSPR Transmission Scheduler
After=network.target

[Service]
Type=simple
User=tomas
WorkingDirectory=/home/tomas/Documents/Projekt/Ham/WSPR
ExecStart=/usr/bin/python3 /home/tomas/Documents/Projekt/Ham/WSPR/wspr_scheduler.py
Restart=always
RestartSec=10

[Install]
WantedBy=multi-user.target
```

3. Enable and start the service:

```bash
sudo systemctl daemon-reload
sudo systemctl enable wspr-scheduler
sudo systemctl start wspr-scheduler
```

4. Check status:

```bash
sudo systemctl status wspr-scheduler
```

5. View logs:

```bash
sudo journalctl -u wspr-scheduler -f
```

## Configuration

To change transmission slots, edit `TRANSMISSION_SLOTS` in `wspr_scheduler.py`:

```python
TRANSMISSION_SLOTS = [4, 14, 24, 34, 44, 54]  # Minutes
```

To adjust how long wsjtx runs (default 2.5 minutes):

```python
TRANSMISSION_DURATION = 150  # seconds
```

## Testing

Run the test suite to verify timing calculations and process control:

```bash
./test_scheduler.py
```

The test will:
- Show next transmission slots
- Simulate starting/stopping wsjtx (or use real wsjtx if you choose)

## Troubleshooting

**wsjtx doesn't start:**
- Check that wsjtx is installed: `which wsjtx`
- Verify wsjtx works manually: `wsjtx`

**wsjtx doesn't stop properly:**
- The script uses `terminate()` then `kill()` if needed
- Check process list: `ps aux | grep wsjtx`

**Service doesn't start:**
- Check service status: `sudo systemctl status wspr-scheduler`
- View logs: `sudo journalctl -u wspr-scheduler -xe`
- Verify Python path: `which python3`

## Notes

- wsjtx must be pre-configured before running the scheduler
- The scheduler starts wsjtx 30 seconds before each slot to ensure it's ready
- Transmission duration is set to 2.5 minutes to ensure complete WSPR cycle
- The script will continuously run, cycling through all configured slots
