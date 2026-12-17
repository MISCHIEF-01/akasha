"""a short-lived `sleep 2.5` every second for 30s: birth + death animations on a loop"""

import signal
import subprocess
import time

signal.signal(signal.SIGCHLD, signal.SIG_IGN)
for _ in range(30):
    subprocess.Popen(["sleep", "2.5"])
    time.sleep(1.0)
