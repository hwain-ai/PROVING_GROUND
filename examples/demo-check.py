from pathlib import Path
import sys
sys.exit(0 if Path("result.txt").read_text().startswith("완료") else 1)
