"""SWE-Bench Pro V2 HARD: local metadata, immutable inputs and grade boundaries."""

from contextlib import nullcontext
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from skill_eval import swe_pro as swe


class SweProTests(unittest.TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ids = [f"instance_flipt-io__flipt-{n:040x}" for n in range(51)]
        self.path = self.root / swe.ARCHIVE
        self.data = {"hard51_ids.txt": "\n".join(self.ids).encode()}
        for uid in self.ids:
            prefix = f"tasks/{uid}/"
            for key in swe.FILES:
                self.data[prefix + key] = b"NEVER_IN_PROMPT"
            self.data[prefix + "instruction.md"] = (
                f"<pr_description>\n# Title: title-{uid[-3:]}\n".encode()
            )
            self.data[prefix + "task.toml"] = f'''[task]
name = "swebench-pro/{uid}"
[agent]
network_mode = "no-network"
[environment]
docker_image = "{swe.REGISTRY}:{uid}"
[verifier]
timeout_sec = 3000
'''.encode()
        self.manifest = "".join(
            f"{swe.h.digest(data)}  {k}\n" for k, data in self.data.items()
        ).encode()
        trusted = patch.object(swe, "MANIFEST", swe.h.digest(self.manifest))
        trusted.start()
        self.addCleanup(trusted.stop)
        self.pack()

    def pack(self):
        with ZipFile(self.path, "w") as z:
            z.writestr(swe.ROOT + "SHA256SUMS", self.manifest)
            for key, data in self.data.items():
                z.writestr(swe.ROOT + key, data)

    def test_catalog_covers_hard_only_and_cannot_expose_hidden_content(self):
        with (
            patch.object(swe.urllib.request, "urlopen") as network,
            patch.object(swe.h, "docker") as docker,
        ):
            catalog = swe.catalog(self.root)
            network.assert_not_called()
            docker.assert_not_called()
        self.assertEqual([x["id"] for x in catalog], self.ids)
        self.assertTrue(
            all(x["version"] == "2.0.0" and x["difficulty"] == "hard" for x in catalog)
        )
        self.assertIn("golang", catalog[0]["tags"])
        self.assertNotIn("NEVER_IN_PROMPT", json.dumps(catalog))

    def test_bad_catalog_and_changed_verifier_fail_before_execution(self):
        item = swe.catalog(self.root)[0]
        with patch.object(swe.h, "docker") as docker:
            for fields in (
                {"id": "unknown"},
                {"prompt": "replaced task"},
                {"image": "unapproved"},
            ):
                self.assertRaises(
                    ValueError, swe.prepare, self.root, {**item, **fields}, self.root
                )
            self.data[f"tasks/{item['id']}/tests/test.sh"] = b"mismatch"
            self.pack()
            self.assertRaises(ValueError, swe.prepare, self.root, item, self.root)
            self.data["hard51_ids.txt"] = b"wrong id"
            self.pack()
            self.assertRaises(ValueError, swe.catalog, self.root)
            docker.assert_not_called()

    def test_invalid_download_never_published(self):
        cache = self.root / "cache"
        with patch.object(
            swe.urllib.request, "urlopen", return_value=self.path.open("rb")
        ) as get:
            self.assertEqual(len(swe.catalog(cache)), 51)
            get.assert_called_once_with(swe.URL, timeout=120)
        self.manifest = b"wrong"
        self.pack()
        failing = self.root / "another"
        with patch.object(
            swe.urllib.request, "urlopen", return_value=self.path.open("rb")
        ):
            self.assertRaises(ValueError, swe.catalog, failing)
        self.assertFalse((failing / swe.ARCHIVE).exists())

    def test_reference_gate_must_pass(self):
        item = swe.catalog(self.root)[0]
        fail = {"repository": ["/app", "a" * 40], "reward": 0}
        with (
            patch.object(swe, "_image", return_value=("image", "digest")),
            patch.object(swe, "_verify", return_value=fail) as run,
        ):
            self.assertRaises(RuntimeError, swe.prepare, self.root, item, self.root)
            self.assertEqual(run.call_count, 2)
            self.assertTrue(run.call_args.kwargs["oracle"])
            self.assertFalse((self.root / "controls.json").exists())

    def test_cannot_launch_unknown_checkout(self):
        for directory in ["/app", "/testbed", "/home/not-the-project"]:
            stub = SimpleNamespace(stdout=(directory + "\n" + "f" * 40 + "\n").encode())
            with patch.object(swe.h, "docker", return_value=stub):
                if directory.startswith("/home"):
                    self.assertRaises(ValueError, swe._base, "fixture")
                else:
                    self.assertEqual(swe._base("fixture"), [directory, "f" * 40])

    def test_proof_rechecked_and_tampered_patch_denied(self):
        item = swe.catalog(self.root)[0]
        trial = self.root / "trial"
        trial.mkdir()
        data = swe._load(self.root, item)
        iid = "sha256:" + "b" * 64
        proof = swe._fingerprint(item["id"], data, iid, "pinned")
        proof.update(
            repository=["/app", "a" * 40], baseline={"reward": 0}, oracle={"reward": 1}
        )
        swe.h.save(self.root / "controls.json", proof)
        for key in ("baseline", "oracle"):
            swe.h.save(self.root / key / "grade.json", proof[key])
        with (
            patch.object(swe, "_image", return_value=(iid, "not-pinned")),
            patch.object(swe.h, "container") as start,
        ):
            with (
                self.assertRaises(ValueError),
                swe.execution(self.root, item, self.root, proof, trial),
            ):
                self.fail("Model should never be allowed to start")
            start.assert_not_called()
        with (
            patch.object(swe, "_image", return_value=(iid, "pinned")),
            patch.object(swe.h, "container", return_value=nullcontext("pg-test")),
            patch.object(swe, "_base", return_value=proof["repository"]),
            patch.object(swe.h, "docker"),
            patch.object(
                swe.h,
                "read_tree",
                return_value={
                    "model.patch": b"patch",
                    "before/lib/a.go": b"old",
                    "after/lib/a.go": b"new",
                },
            ),
            patch.object(swe, "_verify") as grade,
        ):
            with swe.execution(self.root, item, self.root, proof, trial) as ctr:
                self.assertEqual(ctr, "pg-test")
            self.assertEqual(swe.h.load(trial / "quality.json")["production_files"], 1)
            swe.grade(self.root, item, self.root, proof, trial)
            self.assertEqual(grade.call_args.args[2], b"patch")
            (trial / "change.diff").write_bytes(b"tampered")
            self.assertRaises(
                ValueError, swe.grade, self.root, item, self.root, proof, trial
            )
            self.assertEqual(grade.call_count, 1)


class SweVerdictTests(unittest.TestCase):
    CONFIG = b"""{"fail_to_pass":"['a']", "pass_to_pass":["b"]}"""
    LOG = b"Required tests: 2\nRequired tests that passed: 2\nRESULT: PASSED\n"
    OUTPUT = (
        b'{"tests":[{"name":"a","status":"PASSED"},{"name":"b","status":"PASSED"}]}'
    )

    def test_both_new_and_preserved_tests_are_required(self):
        self.assertEqual(
            swe._verdict(b"1", 0, self.LOG, self.CONFIG, self.OUTPUT),
            {"reward": 1, "summary": {"tests": 2, "passed": 2}},
        )
        log = self.LOG.replace(b"passed: 2", b"passed: 1").replace(b"PASSED", b"FAILED")
        output = self.OUTPUT.replace(b"PASSED", b"FAILED", 1)
        self.assertEqual(
            swe._verdict(b"0", 1, log, self.CONFIG, output),
            {"reward": 0, "summary": {"tests": 2, "passed": 1}},
        )

    def test_crash_or_contradictory_evidence_cannot_be_scored(self):
        for reward, code, log, output in (
            (b"0", 1, b"ERROR: Failed to apply test patch", b""),
            (b"0", 1, self.LOG, self.OUTPUT),
            (b"1", 0, self.LOG, b"{}"),
            (b"1", 0, self.LOG + self.LOG, self.OUTPUT),
            (b"1", 0, self.LOG, self.OUTPUT.replace(b'"a"', b'"other"')),
            (b"1", 137, self.LOG, self.OUTPUT),
        ):
            self.assertRaises(
                RuntimeError, swe._verdict, reward, code, log, self.CONFIG, output
            )
