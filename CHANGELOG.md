# Changelog

All notable changes to **instagram-mcp-server** will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.1.0] - 2026-12-29

### Security
- Removed a hardcoded Instagram `sessionid` from `live_test.py`; the manual smoke test now reads `INSTAGRAM_SESSION_ID` from the environment.
- Saved sessions are now written atomically with owner-only (`0o600`) file permissions.
- Cleared in-memory passwords immediately after login succeeds or fails without entering a pending 2FA/challenge flow.
- Corrected README documentation to accurately describe `~/.instagram_mcp_session.json` as local JSON protected with `0o600` permissions (not encrypted).

### Fixed
- Fixed `_media_pk_from_input` calling `media_id()` on shortcodes (which raised `AssertionError` for Instagram URLs); now uses `media_pk_from_url()` and `media_pk_from_code()`.
- Fixed `_get_location` and `instagram_get_location_posts` calling `location_search(name)` instead of `location_search_name(name)` (with `fbsearch_places()` fallback).
- Fixed `instagram_get_similar_accounts` iterating a raw `dict` from `user_suggested_profiles()`; now uses `fbsearch_suggested_profiles()` with safe dict fallback.
- Fixed `instagram_tag_users_in_post` sending Python dict `repr` strings to a nonexistent `update_media/` endpoint; now uses `instagrapi.Client.media_edit()`.
- Fixed `_build_usertags` and `_build_story_stickers` passing `User` instead of `UserShort` to `Usertag` and `StoryMention` (which silently failed under Pydantic v2 validation).
- Fixed `instagram_set_post_alt_text` calling a nonexistent `update_media/` endpoint; now targets `media/{id}/edit_media/` while preserving caption, location, and user tags.
- Fixed `instagram_post_photo` ignoring `hide_likes`, `instagram_post_video` ignoring `alt_text`, and `instagram_post_photo_story` / `instagram_post_video_story` ignoring `close_friends_only` (`audience="besties"`).
- Fixed `instagram_get_saved_posts` searching by collection type string instead of checking `collection.type == "ALL_MEDIA_AUTO_COLLECTION"` / `"All Posts"`.
- Fixed `instagram_download_post` crashing on carousel albums (`media_type == 8`); now dispatches to `album_download()`.
- Fixed `instagram_get_direct_messages` ignoring the `amount` parameter and failing on `None`/mixed timestamps.
- Fixed `instagram_delete_story` bypassing `instagrapi.Client.story_delete()` cache cleanup.
- Fixed `complete_challenge` passing challenge codes as 2FA `verification_code` instead of returning them through `challenge_code_handler`.
- Fixed `is_logged_in()` hitting `get_timeline_feed()` on every single tool call; routine checks now inspect local state while `instagram_get_login_status(verify=True)` probes remotely.
- Fixed `logout()` skipping local session cleanup when remote logout fails.
- Fixed `load_session()` deleting session files on transient or corrupt reads.
- Fixed `instagram_edit_profile` being unable to clear `full_name` or `external_url` with empty strings.
- Fixed `_download_if_url` leaking temp files when downloads fail mid-stream, and added scheme validation, extension inference, and a 200 MB download cap.
- Fixed `instagram_get_timeline_feed`, `instagram_get_notifications`, `instagram_get_post_comments`, and `instagram_get_profile` crashing on `None` nested fields.
- Fixed missing input validation for `@`/`#` prefixes, conflicting DM targets, `amount <= 0` (which triggered unlimited scraping in `instagrapi`), and non-numeric IDs.
- Fixed duplicate root `instagram_client.py` / `mcp_server.py` drift and aligned `requirements.txt` (`fastmcp>=3.0.0`) with `pyproject.toml`.

### Changed
- Structured tool outputs now return valid UTF-8 JSON instead of Python `repr` strings.
- Removed session auto-restore from module import time; sessions restore lazily on CLI start or first tool call.
- Added `INSTAGRAM_MCP_SESSION_PATH` and `INSTAGRAM_MCP_DOWNLOAD_DIR` environment variable support.
- Added `--version` flag to the `instagram-mcp` CLI and removed the `sys.path.insert` hack.
- Added PEP 561 `py.typed` marker, `tests/` offline pytest suite, and GitHub Actions CI workflow (Python 3.10–3.13).
- Updated `README.md` to document all 68 tools accurately and fix code snippets.

## [1.0.0] - 2026-06-20

### Added
- Initial PyPI release of `instagram-mcp-server` with 68 MCP tools built on FastMCP and `instagrapi`.
