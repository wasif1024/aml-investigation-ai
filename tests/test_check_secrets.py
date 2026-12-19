import os
from pathlib import Path

import pytest

from scripts.check_secrets import (
    check_local_file_permissions,
    check_repository,
    check_template,
)

ROOT = Path(__file__).resolve().parents[1]


def test_repository_secret_hygiene_policy_passes():
    assert check_repository(ROOT) == []


def test_template_rejects_values_without_echoing_them(tmp_path):
    template = tmp_path / ".env.example"
    secret_value = "do-not-print-this"
    template.write_text(
        "\n".join(
            (
                f"POSTGRES_PASSWORD={secret_value}",
                "KEYCLOAK_ADMIN_PASSWORD=",
                "ANTHROPIC_API_KEY=",
                "LANGSMITH_API_KEY=",
            )
        ),
        encoding="utf-8",
    )

    errors = check_template(template)

    assert errors == ["POSTGRES_PASSWORD must have an empty value in .env.example"]
    assert secret_value not in "\n".join(errors)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file permission bits are required")
def test_local_env_permissions_reject_group_or_world_access(tmp_path):
    env_file = tmp_path / ".env"
    env_file.write_text("secret=value", encoding="utf-8")
    env_file.chmod(0o640)

    assert check_local_file_permissions(env_file) == [".env permissions must be 0600 or stricter"]

    env_file.chmod(0o600)
    assert check_local_file_permissions(env_file) == []
