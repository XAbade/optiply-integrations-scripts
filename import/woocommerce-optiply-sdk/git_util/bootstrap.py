import base64
import os
from pathlib import Path
import subprocess
import sys


SDK_REPOSITORY = "https://github.com/Optiply/optiply-integrations-sdk.git"
SDK_REF = "main"


def select_sdk(root_dir: Path, *, test: bool, offline: bool) -> str | None:
    """Select the SDK source before import and return its checkout SHA, if any."""
    sdk_dir = root_dir / "optiply-sdk"

    def _git(*args, env=None, cwd=sdk_dir):
        result = subprocess.run(["git", *args], cwd=cwd, env=env, capture_output=True, text=True)
        if result.returncode != 0:
            # Git diagnostics may contain credentials supplied by the runner.
            raise RuntimeError(f"SDK git {args[0]} failed (exit {result.returncode})")
        return result.stdout.strip()

    if "optiply_etl" in sys.modules:
        raise RuntimeError("Restart the Python process before reloading the SDK")

    if not (test or offline):
        print("Optiply SDK: using the installed package")
        return None

    if sdk_dir.exists():
        # A linked worktree would update metadata outside this job's checkout.
        if not (sdk_dir / ".git").is_dir():
            raise RuntimeError(f"{sdk_dir} must be a standalone Git checkout")
        if _git("status", "--porcelain", "--untracked-files=no"):
            raise RuntimeError(f"{sdk_dir} has local changes; refusing to overwrite them")
    elif offline:
        raise RuntimeError("Offline replay requires an SDK checkout supplied with --sdk")

    if offline:
        sdk_commit = _git("rev-parse", "--verify", "HEAD^{commit}")
    else:
        git_env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}
        # Hotglue environments name the variable in either case (production lower, dev upper).
        token = os.environ.get("github_token_optiply_sdk") or os.environ.get("GITHUB_TOKEN_OPTIPLY_SDK", "")
        if token:
            # Keep the token out of URLs, argv, logs and persistent Git config.
            index = int(git_env.get("GIT_CONFIG_COUNT", "0"))
            git_env.update({
                "GIT_CONFIG_COUNT": str(index + 1),
                f"GIT_CONFIG_KEY_{index}": "http.https://github.com/.extraHeader",
                f"GIT_CONFIG_VALUE_{index}": "Authorization: Basic "
                + base64.b64encode(f"x-access-token:{token}".encode()).decode(),
            })
        if not sdk_dir.exists():
            _git(
                "clone", "--quiet", "--no-checkout", "--depth", "1", "--filter=blob:none",
                "--single-branch", "--no-tags", "--branch", SDK_REF,
                SDK_REPOSITORY, str(sdk_dir), cwd=root_dir, env=git_env,
            )
            sdk_commit = _git("rev-parse", "--verify", "HEAD^{commit}")
        else:
            # Also accept standalone checkouts supplied by the previous bootstrap.
            _git("config", "remote.origin.url", SDK_REPOSITORY)
            _git("config", "remote.origin.promisor", "true")
            _git("config", "remote.origin.partialclonefilter", "blob:none")
            _git("fetch", "--quiet", "--depth", "1", "--filter=blob:none", "--no-tags",
                 "origin", SDK_REF, env=git_env)
            sdk_commit = _git("rev-parse", "--verify", "FETCH_HEAD^{commit}")
        _git("sparse-checkout", "set", "--no-cone", "/optiply_etl/", env=git_env)
        _git("checkout", "--quiet", "--detach", sdk_commit, env=git_env)

    if not (sdk_dir / "optiply_etl" / "__init__.py").is_file():
        raise RuntimeError(f"{sdk_dir} does not contain optiply_etl")
    if _git("rev-parse", "HEAD") != sdk_commit:
        raise RuntimeError(f"{sdk_dir} is not at {sdk_commit}")
    sys.path.insert(0, str(sdk_dir))
    print(f"Optiply SDK {sdk_commit} from {sdk_dir}")
    return sdk_commit
