import base64
import hashlib
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


SDK_REPOSITORY = "https://github.com/Optiply/optiply-integrations-sdk.git"
SDK_REF = "main"
SDK_PACKAGE = "optiply_etl"
SDK_STAMP = ".sdk_commit"  # "<commit> <content digest>", written inside the package


def _package_digest(package_dir: Path) -> str:
    """Hash the package files so local edits can be detected without Git metadata."""
    digest = hashlib.sha256()
    for path in sorted(package_dir.rglob("*")):
        rel = path.relative_to(package_dir)
        if path.is_dir() or rel.as_posix() == SDK_STAMP or "__pycache__" in rel.parts:
            continue
        digest.update(rel.as_posix().encode() + b"\0")
        digest.update(hashlib.sha256(path.read_bytes()).digest())
    return digest.hexdigest()


def select_sdk(root_dir: Path, *, test: bool, offline: bool) -> str | None:
    """Select the SDK source before import and return its commit SHA, if any."""
    sdk_dir = root_dir / SDK_PACKAGE  # the package itself, not a repo checkout
    stamp = sdk_dir / SDK_STAMP

    def _git(*args, cwd, env=None):
        result = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)
        if result.returncode != 0:
            # Git diagnostics may contain credentials supplied by the runner.
            raise RuntimeError(f"SDK git {args[0]} failed (exit {result.returncode})")
        return result.stdout.strip()

    if SDK_PACKAGE in sys.modules:
        raise RuntimeError("Restart the Python process before reloading the SDK")

    if not (test or offline):
        print("Optiply SDK: using the installed package")
        return None

    if (sdk_dir / ".git").is_dir():
        # Nested checkout (optiply_etl/optiply_etl) from the previous bootstrap.
        if offline:
            raise RuntimeError(f"{sdk_dir} uses the old nested layout; recreate it with a test run")
        if _git("status", "--porcelain", "--untracked-files=no", cwd=sdk_dir):
            raise RuntimeError(f"{sdk_dir} has local changes; refusing to overwrite them")
        shutil.rmtree(sdk_dir)

    if sdk_dir.exists():
        try:
            sdk_commit, recorded_digest = stamp.read_text().split()
        except (OSError, ValueError):
            raise RuntimeError(f"{sdk_dir} was not created by this bootstrap ({SDK_STAMP} missing)") from None
        if _package_digest(sdk_dir) != recorded_digest:
            raise RuntimeError(f"{sdk_dir} has local changes; refusing to overwrite them")
    elif offline:
        raise RuntimeError("Offline replay requires an SDK copy supplied with --sdk")

    if not offline:
        git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        token = os.environ.get("GITHUB_TOKEN_OPTIPLY_SDK", "")
        if token:
            # Keep the token out of URLs, argv, logs and persistent Git config.
            index = int(git_env.get("GIT_CONFIG_COUNT", "0"))
            git_env.update({
                "GIT_CONFIG_COUNT": str(index + 1),
                f"GIT_CONFIG_KEY_{index}": "http.https://github.com/.extraHeader",
                f"GIT_CONFIG_VALUE_{index}": "Authorization: Basic "
                + base64.b64encode(f"x-access-token:{token}".encode()).decode(),
            })
        # Clone into a throwaway dir on the same filesystem, then move only the package out.
        with tempfile.TemporaryDirectory(prefix=".optiply_sdk-", dir=root_dir) as tmp:
            repo = Path(tmp) / "repo"
            _git(
                "clone", "--quiet", "--no-checkout", "--depth", "1", "--filter=blob:none",
                "--single-branch", "--no-tags", "--branch", SDK_REF,
                SDK_REPOSITORY, str(repo), cwd=root_dir, env=git_env,
            )
            sdk_commit = _git("rev-parse", "--verify", "HEAD^{commit}", cwd=repo)
            _git("sparse-checkout", "set", "--no-cone", f"/{SDK_PACKAGE}/", cwd=repo, env=git_env)
            _git("checkout", "--quiet", "--detach", sdk_commit, cwd=repo, env=git_env)

            new_dir = repo / SDK_PACKAGE
            if not (new_dir / "__init__.py").is_file():
                raise RuntimeError(f"{SDK_REPOSITORY}@{sdk_commit} does not contain {SDK_PACKAGE}")
            (new_dir / SDK_STAMP).write_text(f"{sdk_commit} {_package_digest(new_dir)}\n")
            if sdk_dir.exists():
                sdk_dir.rename(Path(tmp) / "previous")  # removed with the temp dir
            new_dir.rename(sdk_dir)

    if not (sdk_dir / "__init__.py").is_file():
        raise RuntimeError(f"{sdk_dir} is not the {SDK_PACKAGE} package")
    sys.path.insert(0, str(root_dir))
    print(f"Optiply SDK {sdk_commit} from {sdk_dir}")
    return sdk_commit
