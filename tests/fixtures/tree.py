"""10 kids with 0-4 grandkids each, one burning cpu so the sort order churns. argv[1] = kid count"""

import subprocess
import sys
import time

kids = []
for i in range(int(sys.argv[1]) if len(sys.argv) > 1 else 10):
    code = (
        "import subprocess,time\n"
        + f"ps=[subprocess.Popen(['sleep','40']) for _ in range({i % 5})]\n"
        + ("t=time.time()\nwhile time.time()-t<40: pass\n" if i == 3 else "time.sleep(40)\n")
    )
    kids.append(subprocess.Popen([sys.executable, "-c", code]))
time.sleep(40)
