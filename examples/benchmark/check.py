"""Run exclusively inside a network-disabled, read-only Docker container."""

import json
import os
from pathlib import Path
import random
import signal
import sys

if (
    not Path("/.dockerenv").exists()
    or os.getuid() == 0
    or len(list(Path("/sys/class/net").iterdir())) != 1
):
    raise SystemExit("This checker requires an isolated non-root Docker process.")


def alarm(*_):
    raise TimeoutError


def brute(a, b, busy, length, stride):
    return [
        t
        for t in range(a, b - length + 1, stride)
        if not any(
            left < right and t < right and t + length > left for left, right in busy
        )
    ]


def cases():
    yield "기본", (0, 10, [], 3, 1)
    yield "종료 시각 일치", (5, 10, [], 5, 1)
    yield "빈 구간", (3, 3, [], 1, 1)
    yield "뒤집힌 시간표", (5, -1, [(1, 3)], 5, 2)
    yield "긴 예약", (-4, 7, [], 21, 4)
    yield "맞닿는 구간", (0, 10, [(3, 7)], 3, 1)
    yield "시작 기준 정렬", (3, 29, [(4, 11), (20, 22)], 2, 5)
    yield "음수 시각", (-27, 3, [(-19, -15), (-10, 0)], 1, 3)
    yield "중복과 역순", (0, 21, [(10, 15), (7, 12), (3, 18), (3, 18), (2, 3)], 1, 1)
    yield "범위 밖", (4, 19, [(1, 7), (17, 30), (-1, 0)], 2, 3)
    yield "무효 구간 무시", (-5, 18, [(1, 1), (5, 4)], 4, 2)
    yield "한 번만 읽기", (0, 40, [(30, 32), (1, 7), (11, 19)], 3, 4)
    yield "예약 시간 0", (1, 4, [], 0, 1)
    yield "간격 0", (0, 4, [(0, 2)], 1, 0)
    yield "음수 예약 시간", (4, 11, [], -2, 1)
    yield "음수 간격", (2, 9, [], 2, -5)
    yield "입력 보존", (5, 31, [(18, 21), (4, 7), (6, 10)], 2, 5)
    yield "무작위 대조 200개", None
    yield "겹친 구간 10만 개", (0, 30, [(2, 25)] * 100000, 2, 1)
    yield "매우 넓은 범위", (1, 10**12 + 1, [(2, 10**12)], 1, 1)


def run(fn, label, args):
    if args is None:
        rng = random.Random(317)

        def pos():
            return rng.randint(-40, 40)

        for _ in range(200):
            case = (
                pos(),
                pos(),
                [(pos(), pos()) for _ in range(rng.randrange(12))],
                rng.randint(1, 8),
                rng.randint(1, 9),
            )
            if not run(fn, "random", case):
                return False
        return True
    a, b, busy, length, step = args
    original = busy[:]
    sample = iter(busy) if label == "한 번만 읽기" else busy
    try:
        actual = fn(a, b, sample, length, step)
    except ValueError:
        return length <= 0 or step <= 0
    if length <= 0 or step <= 0 or busy != original:
        return False
    expected = (
        [1, 10**12] if label == "매우 넓은 범위" else brute(a, b, busy, length, step)
    )
    return (
        type(actual) is list
        and actual == expected
        and all(type(t) is int for t in actual)
    )


def main():
    text = sys.stdin.read().strip()
    if text.startswith(("```python\n", "```py\n", "```\n")) and text.endswith("```"):
        text = text.split("\n", 1)[1][:-3]
    namespace = {}
    signal.signal(signal.SIGALRM, alarm)
    signal.alarm(2)
    try:
        # RISK(security): execute model code only inside the limited, disposable checker.
        exec(compile(text, "<submission>", "exec"), namespace)
    except Exception:
        print(json.dumps({"error": "invalid code"}))
        return
    finally:
        signal.alarm(0)
    results = {}
    for name, params in cases():
        signal.setitimer(signal.ITIMER_REAL, 1.0)
        try:
            results[name] = run(namespace["free_slots"], name, params)
        except Exception:
            results[name] = False
        finally:
            signal.alarm(0)
    print(json.dumps(results, ensure_ascii=False))


if __name__ == "__main__":
    main()
