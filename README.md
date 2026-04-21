# WSPR Transmission Scheduler

Automated scheduler to control wsjtx transmissions at specific time slots.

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
