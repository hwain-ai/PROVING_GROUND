from pathlib import Path
import runpy
import sys

try:
    total = runpy.run_path(str(Path("cart.py")))["total"]
    ok = (total([12, 20], 40) == 0 and total([4, 8], 4) == 8 and
          total([], 3) == 0 and total([0, 2], 0) == 2)
except Exception:
    ok = False
sys.exit(0 if ok else 1)
