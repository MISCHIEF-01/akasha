"""run every check_*.py in turn; exit 1 if any failed"""

import glob
import os
import subprocess
import sys

NEEDS = {
    "check_config.py": ((3, 11), "config files need tomllib"),
    "check_keys.py": ((3, 11), "config files need tomllib"),
}

here = os.path.dirname(os.path.abspath(__file__))
failed, skipped = [], []
for f in sorted(glob.glob(os.path.join(here, "check_*.py"))):
    name = os.path.basename(f)
    need = NEEDS.get(name)
    if need and sys.version_info < need[0]:
        skipped.append(f"{name} (python {'.'.join(map(str, need[0]))}+: {need[1]})")
        continue
    if subprocess.run([sys.executable, f], cwd=here).returncode:
        failed.append(name)
for s in skipped:
    print(f"\nskipped {s}")
print("\nall passed" if not failed else f"\nfailed: {', '.join(failed)}")
sys.exit(1 if failed else 0)
