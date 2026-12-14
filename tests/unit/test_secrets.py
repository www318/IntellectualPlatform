"""P0-6 / P2-6 回归：密钥启动校验、OAuth 密钥读取与 browser_runtime 鉴权。

纯内存：不连数据库、不起服务。所有密钥都通过 monkeypatch 注入；``clean_env``
先把 conftest 与开发者环境里已有的同名变量清掉，每个用例都从"什么都没配"开始。
"""
from __future__ import annotations

import pytest
from fastapi import HTTPException

from packages.connector_hub import oauth
from services.api import secrets
from services.browser_runtime.server import _authorize

#: 生产要求校验的三个密钥。
NAMES = ("IPX_SECRET_KEY", "IPX_JWT_SECRET", "IPX_INTERNAL_HMAC_SECRET")
#: 长度达标、且不是仓库里的开发默认值。
STRONG = "0123456789abcdef0123456789abcdef-strong"
SHORT = "too-short"
DEV_DEFAULT = "local-compose-hmac-change-this"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in NAMES:
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(f"{name}_FILE", raising=False)
    for name in ("IPX_ENV", "IPX_STRICT_SECRETS", "IPX_INTERNAL_TOKEN", "IPX_INTERNAL_TOKEN_FILE"):
        monkeypatch.delenv(name, raising=False)


def test_required_only_validates_the_named_secrets(monkeypatch):
    monkeypatch.setenv("IPX_SECRET_KEY", STRONG)
    monkeypatch.setenv("IPX_JWT_SECRET", SHORT)

    assert secrets.problems(required=("IPX_SECRET_KEY",)) == []
    assert secrets.problems(required=("IPX_JWT_SECRET",)) == [
        f"IPX_JWT_SECRET is shorter than {secrets.MIN_SECRET_LENGTH} characters"
    ]
    assert secrets.problems(required=("IPX_INTERNAL_HMAC_SECRET",)) == [
        "IPX_INTERNAL_HMAC_SECRET is not set"
    ]
    # 默认值不变：仍然校验三个生产密钥。
    assert len(secrets.problems()) == 2


@pytest.mark.parametrize("content", [None, "", "  \n"])
def test_strict_mode_rejects_an_unusable_secret_file(monkeypatch, tmp_path, content):
    path = tmp_path / "hmac"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    monkeypatch.setenv("IPX_ENV", "prod")
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET_FILE", str(path))
    # 环境变量里有可用值也不接受：生产要求密钥来自文件。
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", STRONG)

    found = secrets.problems(required=("IPX_INTERNAL_HMAC_SECRET",))

    assert len(found) == 1
    assert "IPX_INTERNAL_HMAC_SECRET_FILE" in found[0]
    with pytest.raises(RuntimeError):
        secrets.validate_startup(required=("IPX_INTERNAL_HMAC_SECRET",))


def test_strict_mode_rejects_an_unreadable_secret_file(monkeypatch, tmp_path):
    # 路径指向目录：open() 抛 IsADirectoryError（OSError）。
    monkeypatch.setenv("IPX_STRICT_SECRETS", "true")
    monkeypatch.setenv("IPX_SECRET_KEY_FILE", str(tmp_path))
    monkeypatch.setenv("IPX_SECRET_KEY", STRONG)

    found = secrets.problems(required=("IPX_SECRET_KEY",))

    assert len(found) == 1
    assert "could not be read" in found[0]


@pytest.mark.parametrize("content", [None, "", "  \n"])
def test_non_strict_mode_keeps_falling_back_to_the_environment(monkeypatch, tmp_path, content):
    path = tmp_path / "hmac"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET_FILE", str(path))
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET", STRONG)

    assert secrets.problems(required=("IPX_INTERNAL_HMAC_SECRET",)) == []
    assert secrets.validate_startup(required=("IPX_INTERNAL_HMAC_SECRET",)) == []


def test_strict_mode_accepts_a_readable_secret_file(monkeypatch, tmp_path):
    path = tmp_path / "hmac"
    path.write_text(f"  {STRONG}\n", encoding="utf-8")
    monkeypatch.setenv("IPX_ENV", "prod")
    monkeypatch.setenv("IPX_INTERNAL_HMAC_SECRET_FILE", str(path))

    assert secrets.problems(required=("IPX_INTERNAL_HMAC_SECRET",)) == []
    assert secrets.validate_startup(required=("IPX_INTERNAL_HMAC_SECRET",)) == []


@pytest.mark.parametrize("value", [DEV_DEFAULT, SHORT])
def test_strict_mode_rejects_weak_secrets(monkeypatch, value):
    monkeypatch.setenv("IPX_ENV", "prod")
    monkeypatch.setenv("IPX_SECRET_KEY", value)

    assert len(secrets.problems(required=("IPX_SECRET_KEY",))) == 1
    with pytest.raises(RuntimeError):
        secrets.validate_startup(required=("IPX_SECRET_KEY",))


@pytest.mark.parametrize("strict_env", [{}, {"IPX_ENV": "prod"}, {"IPX_STRICT_SECRETS": "true"}])
def test_empty_required_never_fails(monkeypatch, strict_env):
    for name, value in strict_env.items():
        monkeypatch.setenv(name, value)

    assert secrets.validate_startup(required=()) == []


def test_secret_semantics_are_unchanged_for_other_callers(monkeypatch, tmp_path):
    path = tmp_path / "sk"
    path.write_text(f"{STRONG}-from-file\n", encoding="utf-8")
    monkeypatch.setenv("IPX_SECRET_KEY", STRONG)
    monkeypatch.setenv("IPX_SECRET_KEY_FILE", str(path))
    assert secrets.secret("IPX_SECRET_KEY") == f"{STRONG}-from-file"

    # 读不到时回退环境变量，strict 模式也不例外（那是 problems() 的职责）。
    monkeypatch.setenv("IPX_STRICT_SECRETS", "true")
    monkeypatch.setenv("IPX_SECRET_KEY_FILE", str(tmp_path / "missing"))
    assert secrets.secret("IPX_SECRET_KEY") == STRONG


def test_oauth_secret_key_reads_the_file_first(monkeypatch, tmp_path):
    path = tmp_path / "sk"
    path.write_text(f" {STRONG}-from-file \n", encoding="utf-8")
    monkeypatch.setenv("IPX_SECRET_KEY", STRONG)
    monkeypatch.setenv("IPX_SECRET_KEY_FILE", str(path))
    monkeypatch.setenv("IPX_JWT_SECRET", "jwt-from-env")

    assert oauth.secret_key() == f"{STRONG}-from-file"


def test_oauth_secret_key_falls_back_to_jwt_file(monkeypatch, tmp_path):
    path = tmp_path / "jwt"
    path.write_text("jwt-from-file", encoding="utf-8")
    monkeypatch.setenv("IPX_JWT_SECRET_FILE", str(path))

    assert oauth.secret_key() == "jwt-from-file"

    monkeypatch.delenv("IPX_JWT_SECRET_FILE")
    with pytest.raises(oauth.OAuthError):
        oauth.secret_key()


def test_oauth_secret_key_falls_back_to_the_environment(monkeypatch, tmp_path):
    monkeypatch.setenv("IPX_SECRET_KEY", STRONG)
    monkeypatch.setenv("IPX_SECRET_KEY_FILE", str(tmp_path / "missing"))

    assert oauth.secret_key() == STRONG


@pytest.mark.parametrize("token", [None, "", "anything"])
def test_browser_runtime_rejects_when_no_token_is_configured(monkeypatch, token):
    with pytest.raises(HTTPException) as error:
        _authorize(token)

    assert error.value.status_code == 403


def test_browser_runtime_rejects_when_the_token_file_is_empty(monkeypatch, tmp_path):
    path = tmp_path / "token"
    path.write_text("  \n", encoding="utf-8")
    monkeypatch.setenv("IPX_INTERNAL_TOKEN_FILE", str(path))

    with pytest.raises(HTTPException) as error:
        _authorize("")

    assert error.value.status_code == 403


@pytest.mark.parametrize("source", ["env", "file"])
def test_browser_runtime_accepts_only_the_configured_token(monkeypatch, tmp_path, source):
    expected = "internal-token"
    if source == "env":
        monkeypatch.setenv("IPX_INTERNAL_TOKEN", f" {expected} ")
    else:
        path = tmp_path / "token"
        path.write_text(f"{expected}\n", encoding="utf-8")
        monkeypatch.setenv("IPX_INTERNAL_TOKEN_FILE", str(path))

    _authorize(expected)
    with pytest.raises(HTTPException) as error:
        _authorize("wrong")

    assert error.value.status_code == 403
