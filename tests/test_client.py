"""Unit tests for instagram_mcp_server.instagram_client (fully offline)."""

from __future__ import annotations

import json
import os
import stat
from unittest.mock import MagicMock

from instagrapi.exceptions import (
    BadPassword,
    ChallengeRequired,
    ClientThrottledError,
    LoginRequired,
    MediaNotFound,
    RateLimitError,
    TwoFactorRequired,
    UserNotFound,
)

from instagram_mcp_server.instagram_client import (
    InstagramClientWrapper,
    default_download_dir,
    default_session_path,
    format_client_error,
)


def test_default_paths_respect_env(monkeypatch, tmp_path):
    session_file = tmp_path / "custom_session.json"
    download_dir = tmp_path / "dl"
    monkeypatch.setenv("INSTAGRAM_MCP_SESSION_PATH", str(session_file))
    monkeypatch.setenv("INSTAGRAM_MCP_DOWNLOAD_DIR", str(download_dir))
    assert default_session_path() == str(session_file)
    assert default_download_dir() == str(download_dir)


def test_save_and_load_session_permissions(tmp_path):
    session_path = tmp_path / "nested" / "session.json"
    wrapper = InstagramClientWrapper(session_path=str(session_path))
    wrapper.cl = MagicMock()
    wrapper.cl.get_settings.return_value = {"cookies": {"sessionid": "123:abc"}}

    assert wrapper.save_session() is True
    assert session_path.exists()
    mode = stat.S_IMODE(os.stat(session_path).st_mode)
    assert mode == 0o600
    assert json.loads(session_path.read_text(encoding="utf-8")) == {
        "cookies": {"sessionid": "123:abc"}
    }

    loader = InstagramClientWrapper(session_path=str(session_path))
    loader.cl = MagicMock()
    assert loader.load_session() is True
    loader.cl.load_settings.assert_called_once_with(str(session_path))


def test_load_session_does_not_delete_corrupt_file(tmp_path):
    session_path = tmp_path / "bad_session.json"
    session_path.write_text("{not valid json", encoding="utf-8")

    wrapper = InstagramClientWrapper(session_path=str(session_path))
    assert wrapper.load_session() is False
    assert session_path.exists()


def test_is_logged_in_local_vs_remote_verify(tmp_path):
    wrapper = InstagramClientWrapper(session_path=str(tmp_path / "s.json"))
    wrapper.cl = MagicMock()
    wrapper.cl.user_id = None
    assert wrapper.is_logged_in(verify=False) is False
    assert wrapper.is_logged_in(verify=True) is False
    wrapper.cl.get_timeline_feed.assert_not_called()

    wrapper.cl.user_id = "12345"
    assert wrapper.is_logged_in(verify=False) is True
    wrapper.cl.get_timeline_feed.assert_not_called()

    assert wrapper.is_logged_in(verify=True) is True
    wrapper.cl.get_timeline_feed.assert_called_once()

    wrapper.cl.get_timeline_feed.side_effect = LoginRequired("expired")
    assert wrapper.is_logged_in(verify=True) is False


def test_login_with_credentials_success_clears_password(tmp_path):
    wrapper = InstagramClientWrapper(session_path=str(tmp_path / "s.json"))
    wrapper.cl = MagicMock()
    wrapper.cl.username = "alice"
    wrapper.cl.get_settings.return_value = {"cookies": {}}

    result = wrapper.login_with_credentials("@alice", "secret-pass")
    assert result["status"] == "success"
    assert wrapper.username == "alice"
    assert wrapper._password is None
    assert wrapper.pending_2fa is False
    assert wrapper.pending_challenge is False
    wrapper.cl.login.assert_called_once_with("alice", "secret-pass")


def test_login_with_credentials_bad_password_clears_password(tmp_path):
    wrapper = InstagramClientWrapper(session_path=str(tmp_path / "s.json"))
    wrapper.cl = MagicMock()
    wrapper.cl.login.side_effect = BadPassword("wrong")

    result = wrapper.login_with_credentials("alice", "wrong-pass")
    assert result["status"] == "error"
    assert "Incorrect password" in result["message"]
    assert wrapper._password is None


def test_2fa_flow(tmp_path):
    wrapper = InstagramClientWrapper(session_path=str(tmp_path / "s.json"))
    wrapper.cl = MagicMock()
    wrapper.cl.username = "alice"
    wrapper.cl.get_settings.return_value = {}
    wrapper.cl.login.side_effect = [TwoFactorRequired("2fa"), True]

    first = wrapper.login_with_credentials("alice", "pw")
    assert first["status"] == "needs_2fa"
    assert wrapper.pending_2fa is True

    second = wrapper.complete_2fa(" 123456 ")
    assert second["status"] == "success"
    assert wrapper.pending_2fa is False
    assert wrapper._password is None
    wrapper.cl.login.assert_called_with("alice", "pw", verification_code="123456")


def test_challenge_flow_uses_challenge_code_handler(tmp_path):
    wrapper = InstagramClientWrapper(session_path=str(tmp_path / "s.json"))
    received_codes: list[str] = []

    def fake_login(username, password, verification_code=None):
        assert verification_code is None
        code = wrapper.cl.challenge_code_handler(username, "EMAIL")
        received_codes.append(code)
        return True

    wrapper.cl = MagicMock()
    wrapper.cl.username = "alice"
    wrapper.cl.get_settings.return_value = {}
    wrapper.cl.login.side_effect = fake_login

    first = wrapper.login_with_credentials("alice", "pw")
    assert first["status"] == "needs_challenge"
    assert wrapper.pending_challenge is True

    second = wrapper.complete_challenge(" 654321 ")
    assert second["status"] == "success"
    assert received_codes == ["654321"]
    assert wrapper.pending_challenge is False
    assert wrapper._password is None


def test_complete_2fa_and_challenge_without_pending_state(tmp_path):
    wrapper = InstagramClientWrapper(session_path=str(tmp_path / "s.json"))
    assert wrapper.complete_2fa("123456")["status"] == "error"
    assert wrapper.complete_challenge("123456")["status"] == "error"


def test_login_with_sessionid_decodes_and_preserves_state_on_failure(tmp_path, monkeypatch):
    wrapper = InstagramClientWrapper(session_path=str(tmp_path / "s.json"))
    wrapper.username = "existing"
    orig_client = wrapper.cl

    fake_candidate = MagicMock()
    fake_candidate.user_id = "99"
    fake_candidate.username = "decoded_user"
    fake_candidate.get_settings.return_value = {"cookies": {}}
    monkeypatch.setattr(InstagramClientWrapper, "_new_client", staticmethod(lambda: fake_candidate))

    res = wrapper.login_with_sessionid("@decoded_user", "99%3Aabc%3A29")
    assert res["status"] == "success"
    fake_candidate.login_by_sessionid.assert_called_once_with("99:abc:29")
    assert wrapper.username == "decoded_user"

    # Failure restores previous client & username
    failing_candidate = MagicMock()
    failing_candidate.login_by_sessionid.side_effect = RuntimeError("expired")
    monkeypatch.setattr(
        InstagramClientWrapper, "_new_client", staticmethod(lambda: failing_candidate)
    )
    prev_cl = wrapper.cl
    res2 = wrapper.login_with_sessionid("other", "bad")
    assert res2["status"] == "error"
    assert wrapper.cl is prev_cl
    assert wrapper.username == "decoded_user"
    assert orig_client is not prev_cl


def test_logout_clears_local_state_even_when_remote_fails(tmp_path):
    session_path = tmp_path / "s.json"
    session_path.write_text("{}", encoding="utf-8")

    wrapper = InstagramClientWrapper(session_path=str(session_path))
    wrapper.username = "alice"
    wrapper._password = "pw"
    wrapper.pending_2fa = True
    wrapper.cl = MagicMock()
    wrapper.cl.user_id = "123"
    wrapper.cl.logout.side_effect = RuntimeError("network down")

    res = wrapper.logout()
    assert res["status"] == "success"
    assert "remote logout warning" in res["message"]
    assert not session_path.exists()
    assert wrapper.username is None
    assert wrapper._password is None
    assert wrapper.pending_2fa is False
    assert wrapper.cl.user_id is None


def test_format_client_error_variants():
    assert "Session expired" in format_client_error(LoginRequired("x"))
    assert "rate limit" in format_client_error(RateLimitError("429"))
    assert "rate limit" in format_client_error(ClientThrottledError("throttled"))
    assert "User not found" in format_client_error(UserNotFound("bob"))
    assert "Media not found" in format_client_error(MediaNotFound("123"))
    assert "Security challenge" in format_client_error(ChallengeRequired("c"))
    assert "Two-factor" in format_client_error(TwoFactorRequired("t"))
    assert format_client_error(RuntimeError("boom"), "posting photo") == "Error posting photo: boom"
