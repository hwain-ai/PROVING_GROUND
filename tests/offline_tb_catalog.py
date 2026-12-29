"""Check a previously cached TB session with real Docker/Harbor, no model requests."""

from pathlib import Path
from tempfile import TemporaryDirectory
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from skill_eval import tb_catalog as tb, pg_server


def main():
    cache = Path("experiments/.catalog")
    key = sys.argv[1] if len(sys.argv) > 1 else "session-window-debug"
    catalog = tb.catalog(cache)
    assert len(catalog) == 66
    item = next(x for x in catalog if x["id"] == key)
    with TemporaryDirectory() as folder:
        work = Path(folder)
        proof = tb.prepare(cache, item, work)
        assert proof["baseline"]["reward"] == 0
        if key == "session-window-debug":
            assert proof["oracle"]["reward"] == 1
        tb.verify(cache, item, work, proof)
        trial = work / "probe"
        trial.mkdir()
        with tb.execution(cache, item, work, proof, trial) as node:
            assert pg_server.NAME.fullmatch(node)
            command = "true"
            if key == "session-window-debug":
                command = "printf '\\n# offline fixture\\n' >> /app/app/sessions.py"
            assert pg_server.run_in_container(node, command, 30)[0] == 0
        if key == "session-window-debug":
            assert b"offline fixture" in (trial / "change.diff").read_bytes()
            assert tb.h.load(trial / "quality.json")["added"] == 2
        score = tb.grade(cache, item, work, proof, trial)
        assert score["reward"] == 0, score
        print(
            key,
            "baseline, available oracle, execution and official grading OK",
            score["summary"],
        )


if __name__ == "__main__":
    main()
