"""Only explicitly staged files cross a trial boundary. No .git history or auth."""

import base64
import json
import ntpath
import os
import re
import tempfile
from pathlib import Path, PurePosixPath, PureWindowsPath

LIMIT = 64 * 1024 * 1024
SKIP = {
    ".git",
    "__pycache__",
    "node_modules",
    ".venv",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".idea",
    ".vscode",
}
CONTROL = {
    ".codex",
    ".claude",
    ".gemini",
    ".agents",
    ".agent",
    ".mcp.json",
    ".cursor",
    "agents.md",
    "agent.md",
    "agents.override.md",
    "claude.md",
    "claude.local.md",
    "gemini.md",
    "skill.md",
}
SENSITIVE = {
    ".env",
    ".npmrc",
    ".netrc",
    ".ssh",
    "credentials.json",
    "auth.json",
    ".aws",
    ".git-credentials",
    ".pypirc",
    ".docker",
    ".gitmodules",
    ".envrc",
    ".gitconfig",
    "id_rsa",
    "id_ed25519",
    ".credentials.json",
    "service-account.json",
    "oauth_creds.json",
    ".kube",
    "access_tokens.db",
    "application_default_credentials.json",
}

_SECRET = re.compile(
    rb"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----|"
    rb"(?<![\w-])(?:sk-(?:proj-|ant-)?[a-zA-Z0-9_-]{25,}|gh[pousr]_[\w]{30,}|github_pat_[\w]{40,}|"
    rb"AKIA[0-9A-Z]{16}|AIza[0-9A-Za-z_-]{34,}|xox[baprs]-[A-Za-z0-9\-]{14,})"
)


def check_text(text):
    raw = text.encode("utf8") if isinstance(text, str) else text
    if _SECRET.search(raw):
        raise ValueError(
            "인증 정보처럼 보이는 내용이 있어 중단했습니다. 비밀값을 뺀 사본을 준비하세요."
        )


def check_filename(name):
    low = name.lower()
    if (
        low in SENSITIVE
        or low.startswith(".env.")
        or low.endswith((".pem", ".key", ".pfx", ".p12", ".keystore"))
    ):
        raise ValueError("인증 관련 파일을 뺀 과제 사본이 필요합니다.")


def local_directory(root):
    """Keep a fresh study out of a parent Git tree even with a custom output path."""
    root.mkdir(parents=True, exist_ok=False)
    with (root / ".gitignore").open("x", encoding="utf-8") as f:
        f.write("*\n")


def is_link(path):
    return (
        path.is_symlink()
        or getattr(path, "is_junction", lambda: False)()
        or (
            os.name == "nt"
            and bool(getattr(path.lstat(), "st_file_attributes", 0) & 0x400)
        )
    )


def _reserved(part):
    if hasattr(ntpath, "isreserved"):
        return ntpath.isreserved(part)
    return PureWindowsPath(part).is_reserved()


def safe_name(name):
    p = PurePosixPath(name)
    if (
        not p.parts
        or p.is_absolute()
        or ".." in p.parts
        or p.as_posix() != name
        or any(c in name for c in '\\:*?<>|"')
        or any(ord(c) < 32 for c in name)
        or any(s.endswith((" ", ".")) or _reserved(s) for s in p.parts)
    ):
        raise ValueError("허용되지 않는 상대 경로입니다.")
    return name


def _on_error(error):
    raise error


def pack(root, *, result=False, skill=False):
    if not root.is_dir() or is_link(root):
        raise ValueError(f"자료 폴더를 확인하세요. {root.name}")
    files, total = {}, 0
    for folder, dirs, names in os.walk(root, onerror=_on_error):
        dirs[:] = [d for d in dirs if d.lower() not in SKIP]
        for name in dirs + names:
            p = Path(folder) / name
            if is_link(p):
                raise ValueError("링크 없이 독립된 과제 사본이 필요합니다.")
            low = name.lower()
            check_filename(name)
            if low in CONTROL and not result and not (skill and p == root / "SKILL.md"):
                raise ValueError("과제에 별도 스킬 또는 지침이 섞여 있습니다. " + name)
        for name in names:
            p = Path(folder) / name
            if not p.is_file():
                raise ValueError("일반 파일만 전송할 수 있습니다.")
            total += p.stat().st_size
            if total > LIMIT or len(files) >= 10000:
                raise ValueError("시험용 사본은 64MiB, 1만 파일 이하로 준비하세요.")
            data = p.read_bytes()
            check_text(data)
            files[safe_name(p.relative_to(root).as_posix())] = base64.b64encode(
                data
            ).decode()
    return files


def unpack(files, root):
    for name, data in files.items():
        path = root / safe_name(name)
        if not path.resolve().is_relative_to(root.resolve()):
            raise ValueError("작업 경계 밖 경로")
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("xb") as f:
            f.write(base64.b64decode(data, validate=True))


def write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", dir=path.parent, encoding="utf-8", delete=False
    ) as f:
        f.write(
            data
            if isinstance(data, str)
            else json.dumps(data, ensure_ascii=False, indent=2)
        )
    os.replace(f.name, path)


def load(path):
    return json.loads(Path(path).read_text(encoding="utf-8-sig"))
