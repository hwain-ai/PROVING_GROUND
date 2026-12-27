"""Score one saved answer in a disposable, offline container. Never import it locally."""

import json
from pathlib import Path
import subprocess
import sys


def grade(source):
    check = Path(__file__).resolve().with_name("check.py")
    # RISK(security): the submission is stdin, not a command or a mounted host folder.
    cmd = [
        "docker",
        "run",
        "--rm",
        "--pull",
        "never",
        "-i",
        "--network",
        "none",
        "--user",
        "1000:1000",
        "--cap-drop=ALL",
        "--security-opt=no-new-privileges",
        "--read-only",
        "--memory=256m",
        "--pids-limit=24",
        "--cpus=1",
        "--mount",
        f"type=bind,src={check},dst=/check.py,readonly",
        "skill-eval:local",
        "python3",
        "-I",
        "/check.py",
    ]
    proc = subprocess.run(
        cmd, input=source.read_bytes(), capture_output=True, timeout=40, check=True
    )
    result = json.loads(proc.stdout)
    if len(result) != 20 or any(type(v) is not bool for v in result.values()):
        raise ValueError("채점 결과가 20개 항목과 일치하지 않습니다.")
    return result


if __name__ == "__main__":
    for name in sys.argv[1:]:
        path = Path(name)
        checks = grade(path)
        path.with_suffix(".checks.json").write_text(
            json.dumps(checks, ensure_ascii=False, indent=2), encoding="utf8"
        )
        print(
            path.name,
            sum(checks.values()),
            "/",
            len(checks),
            [k for k, v in checks.items() if not v],
        )
