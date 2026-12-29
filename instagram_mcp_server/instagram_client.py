"""
instagram_client.py
-------------------
Core Instagram client wrapper built on top of instagrapi.
Handles authentication, session persistence, 2FA/challenge flows,
and exposes a clean API for mcp_server.py to consume.
"""

from __future__ import annotations

import contextlib
import json
import logging
import os
import sys
import tempfile
from typing import Any
from urllib.parse import unquote

from instagrapi import Client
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

# Log to stderr only — never stdout (would corrupt stdio MCP transport).
logger = logging.getLogger("instagram_client")
if not logger.handlers:
    _handler = logging.StreamHandler(sys.stderr)
    _handler.setFormatter(logging.Formatter("[instagram_client] %(levelname)s: %(message)s"))
    logger.addHandler(_handler)
    logger.setLevel(logging.INFO)
    logger.propagate = False


def default_session_path() -> str:
    """Return the configured session file path."""
    return os.environ.get(
        "INSTAGRAM_MCP_SESSION_PATH",
        os.path.join(os.path.expanduser("~"), ".instagram_mcp_session.json"),
    )


def default_download_dir() -> str:
    """Return the configured media download directory."""
    return os.environ.get(
        "INSTAGRAM_MCP_DOWNLOAD_DIR",
        os.path.join(os.path.expanduser("~"), "instagram_mcp_downloads"),
    )


def format_client_error(exc: Exception, context: str = "") -> str:
    """Convert instagrapi exceptions into actionable messages for MCP callers."""
    prefix = f"Error {context}: " if context else "Error: "
    if isinstance(exc, LoginRequired):
        return (
            f"{prefix}Session expired or login required. "
            "Call instagram_login_with_sessionid or instagram_login_with_credentials."
        )
    if isinstance(exc, (RateLimitError, ClientThrottledError)):
        return (
            f"{prefix}Instagram rate limit reached ({exc}). "
            "Wait before retrying and avoid rapid-fire actions."
        )
    if isinstance(exc, UserNotFound):
        return f"{prefix}User not found ({exc})."
    if isinstance(exc, MediaNotFound):
        return f"{prefix}Media not found ({exc})."
    if isinstance(exc, ChallengeRequired):
        return (
            f"{prefix}Security challenge required. Complete verification on Instagram "
            "or authenticate with instagram_login_with_sessionid."
        )
    if isinstance(exc, TwoFactorRequired):
        return f"{prefix}Two-factor authentication required. Call instagram_complete_2fa."
    return f"{prefix}{exc}"


class InstagramClientWrapper:
    """Stateful wrapper around instagrapi.Client with safe session persistence."""

    def __init__(self, session_path: str | None = None):
        self.cl = self._new_client()
        self.session_path = session_path or default_session_path()
        self.username: str | None = None
        self._password: str | None = None
        self.pending_2fa: bool = False
        self.pending_challenge: bool = False
        self._initialized: bool = False

    @staticmethod
    def _new_client() -> Client:
        client = Client()
        client.delay_range = [1, 3]  # human-like delays between requests
        return client

    def _clear_pending_auth(self) -> None:
        self._password = None
        self.pending_2fa = False
        self.pending_challenge = False

    # ------------------------------------------------------------------
    # SESSION MANAGEMENT
    # ------------------------------------------------------------------

    def load_session(self) -> bool:
        """Attempt to load a saved session from disk without deleting it on transient errors."""
        if not os.path.exists(self.session_path):
            return False
        try:
            logger.info("Loading session from %s", self.session_path)
            self.cl.load_settings(self.session_path)
            return True
        except (json.JSONDecodeError, ValueError) as exc:
            logger.warning("Saved session at %s is corrupted: %s", self.session_path, exc)
            return False
        except OSError as exc:
            logger.error("Could not read session file %s: %s", self.session_path, exc)
            return False
        except Exception as exc:  # noqa: BLE001 — instagrapi may raise custom validation errors
            logger.error("Failed to load session from %s: %s", self.session_path, exc)
            return False

    def save_session(self) -> bool:
        """Atomically save the current session JSON with owner-only (0o600) permissions."""
        parent = os.path.dirname(os.path.abspath(self.session_path))
        tmp_path: str | None = None
        try:
            os.makedirs(parent, exist_ok=True)
            fd, tmp_path = tempfile.mkstemp(prefix=".ig_session_", suffix=".tmp", dir=parent)
            os.chmod(tmp_path, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fp:
                json.dump(self.cl.get_settings(), fp, indent=2)
            os.replace(tmp_path, self.session_path)
            os.chmod(self.session_path, 0o600)
            tmp_path = None
            logger.info("Session saved to %s (mode 0600)", self.session_path)
            return True
        except OSError as exc:
            logger.error("Failed to save session to %s: %s", self.session_path, exc)
            return False
        finally:
            if tmp_path and os.path.exists(tmp_path):
                with contextlib.suppress(OSError):
                    os.unlink(tmp_path)

    def is_logged_in(self, verify: bool = False) -> bool:
        """Check whether the client has an active session.

        When ``verify=False`` (default), performs a fast local check so routine
        tool calls do not trigger an extra ``get_timeline_feed()`` request on
        every action. Pass ``verify=True`` to probe Instagram remotely.
        """
        if not self.cl.user_id:
            return False
        if not verify:
            return True
        try:
            self.cl.get_timeline_feed()
            return True
        except Exception as exc:  # noqa: BLE001 — any auth/network failure means not verified
            logger.debug("Remote session verification failed: %s", exc)
            return False

    def init_from_saved_session(self) -> dict[str, Any]:
        """Try restoring and verifying an existing session from disk."""
        self._initialized = True
        if self.load_session() and self.is_logged_in(verify=True):
            self.username = self.cl.username
            return {
                "status": "success",
                "message": f"Auto-restored session for @{self.username}",
            }
        return {"status": "not_logged_in", "message": "No valid saved session found."}

    def ensure_initialized(self) -> None:
        """Lazily restore a saved session once (never runs at module import time)."""
        if not self._initialized:
            self.init_from_saved_session()

    # ------------------------------------------------------------------
    # LOGIN METHODS
    # ------------------------------------------------------------------

    def login_with_credentials(
        self,
        username: str,
        password: str,
        verification_code: str | None = None,
        challenge_code: str | None = None,
    ) -> dict[str, Any]:
        """Log in using username + password, with optional 2FA or challenge code."""
        clean_user = username.strip().lstrip("@")
        if not clean_user or not password:
            return {"status": "error", "message": "Username and password are required."}

        self._initialized = True
        self.username = clean_user
        self._password = password
        self.pending_2fa = False
        self.pending_challenge = False

        remaining_challenge_code = challenge_code.strip() if challenge_code else None

        def challenge_code_handler(uname: str, choice: Any) -> str:
            nonlocal remaining_challenge_code
            if remaining_challenge_code:
                code_to_use = remaining_challenge_code
                remaining_challenge_code = None
                logger.info("Submitting provided challenge code for %s (%s)", uname, choice)
                return code_to_use
            logger.warning("Challenge triggered for %s via %s", uname, choice)
            self.pending_challenge = True
            raise ChallengeRequired("Challenge code required.")

        self.cl.challenge_code_handler = challenge_code_handler

        try:
            logger.info("Logging in as @%s...", clean_user)
            if verification_code:
                self.cl.login(clean_user, password, verification_code=verification_code.strip())
            else:
                self.cl.login(clean_user, password)

            self.username = self.cl.username or clean_user
            self._clear_pending_auth()
            self.save_session()
            return {"status": "success", "message": f"Logged in as @{self.username}"}

        except TwoFactorRequired:
            self.pending_2fa = True
            self.pending_challenge = False
            return {
                "status": "needs_2fa",
                "message": (
                    "2FA required. Call instagram_complete_2fa with the code "
                    "from your authenticator app."
                ),
            }
        except ChallengeRequired:
            self.pending_challenge = True
            self.pending_2fa = False
            return {
                "status": "needs_challenge",
                "message": (
                    "Security challenge triggered. Call instagram_complete_challenge "
                    "with the code sent to your email/SMS."
                ),
            }
        except BadPassword:
            self._clear_pending_auth()
            return {"status": "error", "message": "Incorrect password."}
        except Exception as exc:  # noqa: BLE001 — return clean MCP-safe error dict
            self._clear_pending_auth()
            logger.error("Login error: %s", exc)
            return {"status": "error", "message": str(exc)}

    def login_with_sessionid(self, username: str, session_id: str) -> dict[str, Any]:
        """Log in using a browser sessionid cookie (handles URL-encoded values)."""
        clean_user = username.strip().lstrip("@")
        clean_sid = unquote(session_id.strip())
        if not clean_sid:
            return {"status": "error", "message": "session_id cannot be empty."}

        self._initialized = True
        self._clear_pending_auth()
        prev_username = self.username
        prev_client = self.cl

        candidate = self._new_client()
        try:
            logger.info("Logging in via session ID for @%s...", clean_user or "unknown")
            candidate.login_by_sessionid(clean_sid)
            self.cl = candidate

            if self.is_logged_in(verify=True):
                self.username = self.cl.username or clean_user
                self.save_session()
                return {
                    "status": "success",
                    "message": f"Authenticated as @{self.username} via session ID.",
                }

            self.cl = prev_client
            self.username = prev_username
            return {
                "status": "error",
                "message": "Session ID login verification failed. The session may be expired.",
            }
        except Exception as exc:  # noqa: BLE001 — return clean MCP-safe error dict
            self.cl = prev_client
            self.username = prev_username
            logger.error("Session ID login error: %s", exc)
            return {"status": "error", "message": str(exc)}

    def complete_2fa(self, code: str) -> dict[str, Any]:
        """Complete a pending 2FA login using the authenticator code."""
        clean_code = code.strip()
        if not clean_code:
            return {"status": "error", "message": "2FA code cannot be empty."}
        if not self.pending_2fa or not self.username or not self._password:
            return {
                "status": "error",
                "message": "No pending 2FA login. Call instagram_login_with_credentials first.",
            }
        return self.login_with_credentials(
            self.username,
            self._password,
            verification_code=clean_code,
        )

    def complete_challenge(self, code: str) -> dict[str, Any]:
        """Complete a pending email/SMS security challenge via challenge_code_handler."""
        clean_code = code.strip()
        if not clean_code:
            return {"status": "error", "message": "Challenge code cannot be empty."}
        if not self.pending_challenge or not self.username or not self._password:
            return {
                "status": "error",
                "message": (
                    "No pending security challenge. Call instagram_login_with_credentials first."
                ),
            }
        return self.login_with_credentials(
            self.username,
            self._password,
            challenge_code=clean_code,
        )

    def logout(self) -> dict[str, Any]:
        """Log out remotely and always clear the local session state and file."""
        remote_error: str | None = None
        try:
            if self.cl.user_id:
                self.cl.logout()
        except Exception as exc:  # noqa: BLE001 — still wipe local session on remote failure
            remote_error = str(exc)
            logger.warning("Remote logout failed (local session will still be cleared): %s", exc)
        finally:
            self._clear_pending_auth()
            self.username = None
            self.cl = self._new_client()
            if os.path.exists(self.session_path):
                try:
                    os.remove(self.session_path)
                except OSError as exc:
                    logger.error("Failed to remove session file %s: %s", self.session_path, exc)

        if remote_error:
            return {
                "status": "success",
                "message": f"Local session cleared (remote logout warning: {remote_error}).",
            }
        return {"status": "success", "message": "Logged out and session cleared."}

    def get_login_status(self, verify: bool = True) -> dict[str, Any]:
        """Return current authentication status, verifying remotely by default."""
        self.ensure_initialized()
        logged = self.is_logged_in(verify=verify)
        return {
            "logged_in": logged,
            "username": self.cl.username if logged else None,
            "user_id": str(self.cl.user_id) if logged else None,
            "pending_2fa": self.pending_2fa,
            "pending_challenge": self.pending_challenge,
            "session_path": self.session_path,
        }
