#!/usr/bin/env python3
"""Test version of WSPR scheduler - runs quickly for testing"""
import subprocess
import time
from datetime import datetime, timedelta

TRANSMISSION_SLOTS = [4, 14, 24, 34, 44, 54]  # Minutes
TEST_MODE = True  # Set to False for real operation
TRANSMISSION_DURATION = 5 if TEST_MODE else 150  # 5 seconds for testing

def get_next_slot():
    """Calculate seconds until next transmission slot"""
    now = datetime.now()
    current_minute = now.minute
    
    # Find next slot in current hour
    for slot in TRANSMISSION_SLOTS:
        if slot > current_minute:
            next_time = now.replace(minute=slot, second=0, microsecond=0)
            return (next_time - now).total_seconds()
    
    # No slot found this hour, use first slot of next hour
    next_time = (now + timedelta(hours=1)).replace(
        minute=TRANSMISSION_SLOTS[0], second=0, microsecond=0
    )
    return (next_time - now).total_seconds()

def test_timing():
    """Test the next slot calculation"""
    print("=== Testing Timing Calculations ===")
    now = datetime.now()
    print(f"Current time: {now.strftime('%H:%M:%S')}")
    print(f"Current minute: {now.minute}")
    
    wait_seconds = get_next_slot()
    next_slot = datetime.now() + timedelta(seconds=wait_seconds)
    print(f"Next transmission slot: {next_slot.strftime('%H:%M:%S')}")
    print(f"Wait time: {wait_seconds/60:.2f} minutes ({wait_seconds:.0f} seconds)")
    
    # Show next few slots
    print("\nNext 6 transmission slots:")
    test_time = now
    for i in range(6):
        # Simulate advancing time
        current_minute = test_time.minute
        for slot in TRANSMISSION_SLOTS:
            if slot > current_minute:
                next_time = test_time.replace(minute=slot, second=0, microsecond=0)
                break
        else:
            next_time = (test_time + timedelta(hours=1)).replace(
                minute=TRANSMISSION_SLOTS[0], second=0, microsecond=0
            )
        print(f"  {i+1}. {next_time.strftime('%H:%M:%S')}")
        test_time = next_time + timedelta(seconds=1)

def test_wsjtx_launch():
    """Test launching and stopping wsjtx (or echo command if wsjtx not installed)"""
    print("\n=== Testing wsjtx Launch ===")
    
    # Check if wsjtx exists
    try:
        result = subprocess.run(['which', 'wsjtx'], capture_output=True, text=True, timeout=2)
        wsjtx_path = result.stdout.strip()
        if wsjtx_path:
            print(f"Found wsjtx at: {wsjtx_path}")
            use_real = input("Launch real wsjtx for test? (y/n): ").lower() == 'y'
        else:
            print("wsjtx not found in PATH, using 'sleep' command for simulation")
            use_real = False
    except:
        print("Could not check for wsjtx, using 'sleep' for simulation")
        use_real = False
    
    if use_real:
        print(f"Starting wsjtx at {datetime.now().strftime('%H:%M:%S')}")
        process = subprocess.Popen(['wsjtx'])
        print(f"wsjtx started with PID: {process.pid}")
        print(f"Waiting {TRANSMISSION_DURATION} seconds...")
        time.sleep(TRANSMISSION_DURATION)
        
        print("Stopping wsjtx...")
        process.terminate()
        time.sleep(2)
        if process.poll() is None:
            print("Force killing wsjtx...")
            process.kill()
        print("wsjtx stopped")
    else:
        # Simulate with sleep command
        print(f"Simulating wsjtx launch at {datetime.now().strftime('%H:%M:%S')}")
        process = subprocess.Popen(['sleep', '1000'])
        print(f"Test process started with PID: {process.pid}")
        print(f"Waiting {TRANSMISSION_DURATION} seconds...")
        time.sleep(TRANSMISSION_DURATION)
        
        print("Stopping test process...")
        process.terminate()
        time.sleep(1)
        if process.poll() is None:
            process.kill()
        print("Test process stopped successfully")

def main():
    print("WSPR Scheduler Test Suite")
    print("=" * 50)
    
    # Test timing calculations
    test_timing()
    
    # Test process launch
    test_wsjtx_launch()
    
    print("\n" + "=" * 50)
    print("All tests completed!")

if __name__ == "__main__":
    try:
        main()
    except KeyboardInterrupt:
        print("\nTest stopped by user")
