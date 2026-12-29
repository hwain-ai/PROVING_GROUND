"""Safety and completeness of the public Terminal-Bench adapter (offline)."""

from pathlib import Path
import io
import json
from types import SimpleNamespace
import tarfile
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from skill_eval import tb_catalog as tb

FIXTURE = b"""artifacts = ["/project/result.py"]
[task]
name = "terminal-bench/demo"
version = "2.3"
[metadata]
category = "Software"
subcategory = "Systems"
tags = ["python"]
expert_time_estimate_hours = 4.5
[verifier]
environment_mode = "separate"
timeout_sec = 120
[environment]
cpus = 2
memory_mb = 4096
"""


class TBCatalogTests(unittest.TestCase):
    def setUp(self):
        d = TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.files = {
            "dataset.toml": b'[[tasks]]\nname="terminal-bench/demo"\n',
            "demo/task.toml": FIXTURE,
            "demo/instruction.md": b"Fix the failing task.",
            "demo/environment/docker-compose.yaml": b"services: {}",
            "demo/tests/test.sh": b"secret-grader",
            "demo/solution/solve.sh": b"secret-solution",
        }

    def _catalog(self):
        def read(repo, index, names):
            self.assertFalse(any("/solution/" in n or "/tests/" in n for n in names))
            return {k: index[k] for k in names}

        with (
            patch.object(tb, "_index", return_value=(self.root, self.files)),
            patch.object(tb, "_blobs", side_effect=read),
        ):
            return tb.catalog(self.root)

    def test_metadata_without_answers_or_contact_details(self):
        (sole,) = self._catalog()
        self.assertEqual(sole["minutes"], 270)
        self.assertEqual(sole["difficulty"], "")
        self.assertEqual(sole["tags"], ["python"])
        self.assertEqual(sole["version"], "2.3")
        self.assertTrue(sole["compose"] and sole["available"])
        self.assertIn(tb.h.RELEASE, sole["source"])
        self.assertNotIn("secret", json.dumps(sole))

    def test_manifest_drift_and_duplicate_ids_fail_closed(self):
        self.files["dataset.toml"] *= 2
        self.assertRaises(ValueError, self._catalog)
        self.files["dataset.toml"] = b'[[tasks]]\nname="terminal-bench/changed"\n'
        self.assertRaises(ValueError, self._catalog)

    def test_inventory_only_never_requests_restricted_prompt(self):
        del self.files["demo/instruction.md"]
        with patch.dict(tb._BLOCKED, {"demo": "unavailable"}):
            (record,) = self._catalog()
        self.assertFalse(record["available"])
        self.assertFalse(record["prompt"])

    def test_online_only_verifier_is_visible_but_cannot_run(self):
        with patch.dict(tb._REQUIRES_NETWORK, {"demo": "requires package downloads"}):
            (record,) = self._catalog()
        self.assertEqual(record["prompt"], "Fix the failing task.")
        self.assertEqual(record["reason"], "requires package downloads")
        self.assertFalse(record["available"])
        with (
            patch.object(tb.study_setup, "_runtime"),
            patch.object(tb, "catalog", return_value=[record]),
            patch.object(tb, "_index") as read,
        ):
            self.assertRaises(ValueError, tb._inputs, self.root, record)
            read.assert_not_called()

    def test_git_blob_validation_and_cache_drift(self):
        with patch.object(tb, "_git", side_effect=[b"x blob 3\n", b"x blob 3\nbad\n"]):
            self.assertRaises(
                ValueError, tb._blobs, self.root, {"a": ("100644", "x")}, ["a"]
            )
        (self.root / "terminal-bench/.git").mkdir(parents=True)
        with patch.object(tb, "_git", side_effect=[tb.h.RELEASE.encode(), b"changed"]):
            self.assertRaises(ValueError, tb._index, self.root)

    def test_image_build_context_contains_only_selected_tree(self):
        data = {
            "environment/app/run": b"run",
            "tests/test.sh": b"secret",
            "solution/solve.sh": b"gold",
        }
        body = tb._tar(data, {"environment/app/run": ("100755", "id")}, "environment/")
        with tarfile.open(fileobj=io.BytesIO(body)) as tar:
            self.assertEqual(tar.getnames(), ["app/run"])
            self.assertEqual(tar.getmember("app/run").mode, 0o755)
        self.assertNotIn(b"secret", body)
        self.assertNotIn(b"gold", body)

    def test_untrusted_composition_cannot_mount_host_or_expose_network(self):
        for bad in (
            {"ports": ["80:80"]},
            {"network_mode": "host"},
            {"volumes": ["/:/data"]},
            {"cap_add": ["SYS_ADMIN"]},
        ):
            config = json.dumps({"services": {"main": bad}}).encode()
            with patch.dict(
                "sys.modules", {"yaml": SimpleNamespace(safe_load=json.loads)}
            ):
                self.assertRaises(
                    ValueError,
                    tb._services,
                    {"environment/docker-compose.yaml": config},
                )

    def test_unsafe_paths_and_links_are_not_installed(self):
        cfg = {"artifacts": ["/app/src"]}
        for name, kind in [
            ("tmp/foo", tarfile.REGTYPE),
            ("app/src/../../../lost", tarfile.REGTYPE),
            ("app/src/x", tarfile.SYMTYPE),
            ("app/src/x", tarfile.LNKTYPE),
        ]:
            dest = self.root / "artifact.tar"
            with tarfile.open(dest, "w:") as f:
                m = tarfile.TarInfo(name)
                m.type = kind
                f.addfile(m)
            with (
                patch.object(tb.h, "docker") as docker,
                patch.object(tb.subprocess, "run") as other,
            ):
                self.assertRaises(ValueError, tb._install, cfg, "pg-test", dest)
                docker.assert_not_called()
                other.assert_not_called()

    def test_preflight_rejects_prompt_or_proof_change(self):
        (item,) = self._catalog()
        with (
            patch.object(tb.study_setup, "_runtime"),
            patch.object(tb, "catalog", return_value=[item]),
        ):
            self.assertRaises(
                ValueError,
                tb.prepare,
                self.root,
                dict(item, prompt="changed"),
                self.root,
            )
        proof = {"task": "demo", "release": tb.h.RELEASE}
        tb.h.save(self.root / "controls.json", dict(proof, task="different"))
        with (
            patch.object(tb, "_inputs", return_value=({}, {})),
            patch.object(tb, "_solver") as run,
        ):
            with self.assertRaises(ValueError):
                with tb.execution(self.root, item, self.root, proof, self.root):
                    self.fail()
            run.assert_not_called()

    def test_multiple_artifact_paths_and_service_sources(self):
        cfg = {
            "artifacts": [
                "/app/file.py",
                {
                    "source": "/db/traces",
                    "exclude": ["__pycache__"],
                    "service": "database",
                },
            ],
            "verifier": {"collect": [{"service": "database", "command": "capture"}]},
        }
        log = []

        def capture(node, path, out, exclude, seen):
            log.append((node, str(path), exclude))

        with (
            patch.object(tb, "_copy_from", side_effect=capture),
            patch.object(tb.h, "docker", side_effect=lambda *a, **kw: log.append(a)),
        ):
            tb._collect(
                cfg, {"main": "pg-main", "database": "pg-db"}, self.root / "result.tar"
            )
        self.assertEqual(log[0], ("pg-main", "/app/file.py", []))
        self.assertEqual(log[1], ("stop", "-t", "5", "pg-main"))
        self.assertEqual(log[2][0], "exec")
        self.assertEqual(log[3], ("pg-db", "/db/traces", ["__pycache__"]))

    def test_modified_archive_cannot_be_graded(self):
        tb.h.save(
            self.root / "capture.json", dict(task="demo", images={}, artifact="wrong")
        )
        (self.root / "artifact.tar").write_bytes(
            tb.h.as_tar({"app/task.py": b"changed"})
        )
        with (
            patch.object(tb, "_check", return_value=(self.root, {}, {})),
            patch.object(tb, "_verify") as run,
        ):
            self.assertRaises(
                ValueError,
                tb.grade,
                self.root,
                {"id": "demo"},
                self.root,
                {"images": {}},
                self.root,
            )
            run.assert_not_called()

    def test_requires_score_agreement_with_assertion_status(self):
        for status, score, passed in [(0, 1, 1), (0, 0.7, 0), (0, 0, 0), (1, 0, 0)]:
            self.assertEqual(tb._full_credit(score, status), passed)
        for status, score in [
            (1, 1),
            (2, 0),
            (None, 0),
            (0, None),
            (0, True),
            (0, -1),
            (0, float("nan")),
        ]:
            self.assertRaises(ValueError, tb._full_credit, score, status)

    def test_preflight_rejects_missing_or_changed_local_file(self):
        root = self.root
        key = "demo"
        iid = "sha256:" + "1" * 64
        files = {p: b"text" for p in tb._STAGED}
        metadata = tb._write_task(root, key, files)
        (root / "initial.tar").write_bytes(b"initial")
        proof = dict(
            task=key,
            release=tb.h.RELEASE,
            harness=tb.study_setup.HARBOR,
            tree=tb.h.digest(b"{}"),
            images={"main": iid},
            verifier=iid,
            initial=tb.h.digest(b"initial"),
            baseline={"verifier": iid, "reward": 0},
        )
        tb.h.save(root / "controls.json", proof)
        with (
            patch.object(tb, "_inputs", return_value=({}, files)),
            patch.object(tb, "_services", return_value={"main": {}}),
            patch.object(tb, "_image", return_value=iid),
        ):
            for content in (None, b"other"):
                f = metadata / "tests/test.sh"
                if content is None:
                    f.unlink()
                else:
                    f.write_bytes(content)
                with self.assertRaisesRegex(ValueError, "검증용"):
                    tb.verify(root, {"id": key}, root, proof)
