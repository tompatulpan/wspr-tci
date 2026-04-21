#!/usr/bin/env python3
import subprocess
import time
from datetime import datetime, timedelta

TRANSMISSION_SLOTS = [4, 14, 24, 34, 44, 54]  # Minutes
TRANSMISSION_DURATION = 150  # seconds (2.5 minutes)

def get_next_slot():
    """Calculate seconds until next transmission slot"""
    now = datetime.now()
    current_minute = now.minute
    
    # Find next slot in current hour
    for slot in TRANSMISSION_SLOTS:
        if slot > current_minute:
            next_time = now.replace(minute=slot, second=0, microsecond=0)
            return (next_time - now).total_seconds()
    
    # No slot left this hour, use first slot of next hour
    next_time = (now + timedelta(hours=1)).replace(
        minute=TRANSMISSION_SLOTS[0], second=0, microsecond=0
    )
    return (next_time - now).total_seconds()

def main():
    print("WSPR Transmission Scheduler Started")
    print(f"Transmitting at minutes: {TRANSMISSION_SLOTS}")
    
    while True:
        # Wait until 30 seconds before next slot
        wait_seconds = get_next_slot() - 30
        if wait_seconds > 0:
            next_slot = datetime.now() + timedelta(seconds=wait_seconds + 30)
            print(f"\nWaiting until {next_slot.strftime('%H:%M:%S')} ({wait_seconds/60:.1f} min)...")
            time.sleep(wait_seconds)
        
        # Start wsjtx
        print(f"Starting wsjtx at {datetime.now().strftime('%H:%M:%S')}")
        process = subprocess.Popen(['wsjtx'])
        
        # Wait for transmission to complete
        time.sleep(TRANSMISSION_DURATION)
        
        # Terminate wsjtx
        print("Stopping wsjtx...")
        process.terminate()
        time.sleep(2)
        if process.poll() is None:
            print("Force killing wsjtx...")
            process.kill()
        
        print("Transmission cycle complete")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nScheduler stopped by user")
