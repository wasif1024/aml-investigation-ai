import os
import stat
import subprocess
from pathlib import Path, PurePosixPath

SECRET_TEMPLATE_KEYS = {
    "POSTGRES_PASSWORD",
    "KEYCLOAK_ADMIN_PASSWORD",
    "ANTHROPIC_API_KEY",
    "LANGSMITH_API_KEY",
}
TRACKED_ENV_TEMPLATE = ".env.example"


def check_template(path: Path) -> list[str]:
    if not path.is_file():
        return [".env.example is missing"]

    values: dict[str, str] = {}
    errors = []
    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue
        key, value = stripped.split("=", maxsplit=1)
        if key not in SECRET_TEMPLATE_KEYS:
            continue
        if key in values:
            errors.append(f"{key} is duplicated in .env.example")
        values[key] = value.strip()
        if value.strip():
            errors.append(f"{key} must have an empty value in .env.example")

    for key in sorted(SECRET_TEMPLATE_KEYS - values.keys()):
        errors.append(f"{key} is missing from .env.example")
    return errors


def check_local_file_permissions(path: Path) -> list[str]:
    if not path.exists() or os.name != "posix":
        return []
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        return [".env permissions must be 0600 or stricter"]
    return []


def check_git_environment_files(root: Path) -> list[str]:
    errors = []
    expected_ignore = {
        ".env": True,
        ".env.local": True,
        ".env.example": False,
    }
    for path, should_be_ignored in expected_ignore.items():
        result = subprocess.run(
            ["git", "check-ignore", "--quiet", "--no-index", path],
            cwd=root,
            check=False,
            capture_output=True,
        )
        if result.returncode not in {0, 1}:
            return ["Could not verify Git environment-file ignore rules"]
        if (result.returncode == 0) != should_be_ignored:
            errors.append(f"Git ignore rules do not handle {path} as required")

    tracked = subprocess.run(
        ["git", "ls-files", "--cached"],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
    )
    if tracked.returncode != 0:
        return errors + ["Could not verify tracked environment files"]

    unsafe_tracked = sorted(
        path
        for path in tracked.stdout.splitlines()
        if PurePosixPath(path).name.startswith(".env")
        and PurePosixPath(path).name != TRACKED_ENV_TEMPLATE
    )
    if unsafe_tracked:
        errors.append("Only .env.example may be tracked as an environment file")
    return errors


def check_dockerignore(path: Path) -> list[str]:
    if not path.is_file():
        return [".dockerignore is missing"]
    patterns = set(path.read_text(encoding="utf-8").splitlines())
    required = {".env", ".env.*", "!.env.example"}
    if not required <= patterns:
        return ["Docker build context must exclude .env files and retain .env.example"]
    return []


def check_repository(root: Path) -> list[str]:
    return (
        check_template(root / ".env.example")
        + check_local_file_permissions(root / ".env")
        + check_git_environment_files(root)
        + check_dockerignore(root / ".dockerignore")
    )


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    errors = check_repository(root)
    if errors:
        print("Local secret-hygiene check failed:")
        for error in errors:
            print(f"- {error}")
        return 1
    print("Local secret-hygiene check passed; no .env values were read.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
