# Instagram Control MCP Server

<div align="center">

[![PyPI version](https://img.shields.io/pypi/v/instagram-mcp-server.svg?color=orange&style=flat-square)](https://pypi.org/project/instagram-mcp-server/)
[![GitHub Release](https://img.shields.io/github/v/release/official-Arvind/instagram-mcp?color=blue&style=flat-square)](https://github.com/official-Arvind/instagram-mcp/releases)
[![CI](https://img.shields.io/github/actions/workflow/status/official-Arvind/instagram-mcp/ci.yml?branch=master&style=flat-square)](https://github.com/official-Arvind/instagram-mcp/actions/workflows/ci.yml)
[![License](https://img.shields.io/github/license/official-Arvind/instagram-mcp?style=flat-square)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue?style=flat-square)](https://www.python.org/)
[![MCP Compatible](https://img.shields.io/badge/MCP-Compatible-purple?style=flat-square)](https://modelcontextprotocol.io)

**A Model Context Protocol (MCP) server enabling AI agents (Claude Desktop, Cursor, and custom MCP clients) to control an Instagram account via 68 FastMCP tools backed by `instagrapi`.**

[Key Features](#key-features) • [Installation](#installation) • [Client Config](#client-configuration) • [Authentication](#authentication-flow) • [Tool Reference](#tool-reference) • [Development](#development) • [Safety Guide](#rate-limits--safety)

</div>

---

## Overview

The **Instagram Control MCP Server** bridges LLMs with Instagram's private mobile API through `instagrapi` and `FastMCP`, exposing **68 tools** covering authentication, profiles, posts, carousel albums, videos, Reels, stories with stickers, highlights, engagement, relationships, direct messages, search/explore, and notifications.

All structured tool outputs are returned as valid UTF-8 JSON for reliable parsing by AI agents and MCP clients.

---

## Key Features

- **68 MCP Tools** — Full coverage across posting, editing, DMs, stories, highlights, search, engagement, and profile management.
- **Reliable Auth Flow** — Supports browser `sessionid` cookies (including URL-encoded cookies), username/password login, 2FA, and email/SMS challenge codes.
- **Safe Session Persistence** — Stores local session JSON atomically with owner-only (`0o600`) file permissions and lazy startup restore (zero network calls on module import).
- **Full Post Control** — Photos, carousels (2–10 items), videos, Reels, captions, hashtags, `@mentions`, user tags, locations, alt text, comment toggles, hide-likes, archive, and pin.
- **Interactive Stories** — Photo and video stories with mention, hashtag, location, and link stickers plus Close Friends (`audience="besties"`).
- **Rate-Limit Aware** — Lightweight local auth checks on routine tool calls avoid redundant `get_timeline_feed()` requests.
- **Configurable Paths** — Override session and download locations with `INSTAGRAM_MCP_SESSION_PATH` and `INSTAGRAM_MCP_DOWNLOAD_DIR`.

---

## Installation

Requires **Python 3.10+**.

### Option A: Install from PyPI (Recommended)

Installs the package and registers the `instagram-mcp` CLI entry point:

```bash
pip install instagram-mcp-server
```

Verify the installation:

```bash
instagram-mcp --version
```

### Option B: Local Editable Install

```bash
git clone https://github.com/official-Arvind/instagram-mcp.git
cd instagram-mcp
python -m venv .venv

# macOS / Linux
.venv/bin/pip install -e ".[dev]"

# Windows
.venv\Scripts\pip install -e ".[dev]"
```

---

## Client Configuration

### Claude Desktop

Add this entry to `%APPDATA%\Claude\claude_desktop_config.json` (Windows) or `~/Library/Application Support/Claude/claude_desktop_config.json` (macOS):

```json
{
  "mcpServers": {
    "instagram-control": {
      "command": "instagram-mcp"
    }
  }
}
```

Optionally configure custom session and download paths via `env`:

```json
{
  "mcpServers": {
    "instagram-control": {
      "command": "instagram-mcp",
      "env": {
        "INSTAGRAM_MCP_SESSION_PATH": "/path/to/instagram_session.json",
        "INSTAGRAM_MCP_DOWNLOAD_DIR": "/path/to/downloads"
      }
    }
  }
}
```

### Cursor IDE

1. Open **Settings** → **Features** → **MCP**.
2. Click **+ Add New MCP Server**.
3. Set **Name** to `instagram-control`, **Type** to `command`, and **Command** to `instagram-mcp` (or the absolute path to your virtualenv executable).

---

## Authentication Flow

### Method 1: Browser `sessionid` Cookie (Recommended)

Avoids repeated password logins and triggers fewer security checkpoints.

1. Sign in to `https://www.instagram.com` in your browser.
2. Open DevTools (`F12`) → **Application** (Chrome) or **Storage** (Firefox) → **Cookies** → `https://www.instagram.com`.
3. Copy the `sessionid` cookie value (URL-encoded values such as `%3A` are decoded automatically).
4. Call:
   ```text
   instagram_login_with_sessionid(username="your_username", session_id="copied_cookie_value")
   ```

### Method 2: Username & Password

```text
instagram_login_with_credentials(username="your_username", password="your_password")
```

- If status is `needs_2fa`: call `instagram_complete_2fa(code="123456")`.
- If status is `needs_challenge`: call `instagram_complete_challenge(code="123456")`.

### Session Storage & Security

Sessions are saved locally as **unencrypted JSON** (by `instagrapi`) at `~/.instagram_mcp_session.json` by default (override with `INSTAGRAM_MCP_SESSION_PATH`). Files are written atomically with owner-only permissions (`0o600` on POSIX systems). Never commit or share session files. Call `instagram_logout()` to clear the session file and log out.

Passwords are never written to disk and are cleared from memory immediately after login completes or fails outside a pending 2FA/challenge flow.

---

## Environment Variables

| Variable | Default | Purpose |
| --- | --- | --- |
| `INSTAGRAM_MCP_SESSION_PATH` | `~/.instagram_mcp_session.json` | Where to read/write the saved session JSON |
| `INSTAGRAM_MCP_DOWNLOAD_DIR` | `~/instagram_mcp_downloads` | Default folder for `instagram_download_post` |
| `INSTAGRAM_SESSION_ID` | *(unset)* | Used only by the manual `live_test.py` smoke script |

---

## Tool Reference

All **68 tools** exposed by `instagram-mcp`:

<details>
<summary><b>1. Authentication (6 tools)</b></summary>

- `instagram_login_with_credentials` — Log in with username and password.
- `instagram_login_with_sessionid` — Log in via browser `sessionid` cookie.
- `instagram_complete_2fa` — Submit a 2FA authenticator code.
- `instagram_complete_challenge` — Submit an email/SMS verification challenge code.
- `instagram_get_login_status` — Check session status (supports `verify=True|False`).
- `instagram_logout` — Log out and always clear the local session file.

</details>

<details>
<summary><b>2. Profile (3 tools)</b></summary>

- `instagram_get_profile` — Fetch profile details for yourself or any username.
- `instagram_edit_profile` — Update display name, bio, or external URL (pass `""` to clear).
- `instagram_change_profile_picture` — Update profile photo from a local path or URL.

</details>

<details>
<summary><b>3. Post Creation & Management (20 tools)</b></summary>

- `instagram_post_photo` — Upload a photo with caption, hashtags, mentions, user tags, location, alt text, disable comments, and hide likes.
- `instagram_post_album` — Upload a 2–10 item carousel album with caption, hashtags, mentions, location, and disable comments.
- `instagram_post_video` — Upload a feed video with optional thumbnail, alt text, location, and disable comments.
- `instagram_post_reel` — Publish a Reel with caption, hashtags, mentions, location, and disable comments.
- `instagram_edit_post_caption` — Replace an existing post's caption, hashtags, and mentions.
- `instagram_tag_users_in_post` — Tag users in an existing post via `media_edit`.
- `instagram_set_post_alt_text` — Set accessibility alt text on an existing post via `edit_media/`.
- `instagram_disable_comments` — Disable comments on a post.
- `instagram_enable_comments` — Re-enable comments on a post.
- `instagram_archive_post` — Archive a post from the profile grid.
- `instagram_unarchive_post` — Restore an archived post to the profile grid.
- `instagram_pin_post` — Pin a post to the top of your profile grid.
- `instagram_unpin_post` — Unpin a pinned post.
- `instagram_delete_post` — Permanently delete a post.
- `instagram_get_user_feed` — List recent posts for yourself or any username.
- `instagram_get_timeline_feed` — Fetch posts from the home timeline feed.
- `instagram_get_media_info` — Get metadata for a post or Reel by ID or URL.
- `instagram_get_tagged_posts` — List posts where an account is tagged.
- `instagram_get_saved_posts` — List posts from your Saved (`All Posts`) collection.
- `instagram_download_post` — Download a photo, video, or carousel album to disk.

</details>

<details>
<summary><b>4. Stories (5 tools)</b></summary>

- `instagram_post_photo_story` — Upload a photo story with stickers and Close Friends support.
- `instagram_post_video_story` — Upload a video story with stickers and Close Friends support.
- `instagram_get_user_stories` — Fetch active stories for yourself or a target username.
- `instagram_delete_story` — Delete an active story (and clear cache).
- `instagram_get_story_viewers` — List viewers of one of your stories.

</details>

<details>
<summary><b>5. Highlights (3 tools)</b></summary>

- `instagram_get_highlights` — Fetch story highlights for yourself or a target username.
- `instagram_create_highlight` — Create a highlight collection from story IDs.
- `instagram_delete_highlight` — Delete a highlight collection by ID.

</details>

<details>
<summary><b>6. Engagement — Likes, Comments & Saves (10 tools)</b></summary>

- `instagram_like_post` — Like a post by ID or URL.
- `instagram_unlike_post` — Remove a like from a post.
- `instagram_save_post` — Save a post to your Saved collection.
- `instagram_unsave_post` — Remove a post from your Saved collection.
- `instagram_get_post_likers` — List users who liked a post.
- `instagram_comment_on_post` — Comment on a post or Reel.
- `instagram_reply_to_comment` — Reply to a specific comment ID.
- `instagram_delete_comment` — Delete a comment by ID.
- `instagram_like_comment` — Like a comment by ID.
- `instagram_get_post_comments` — Fetch comments with usernames, text, and timestamps.

</details>

<details>
<summary><b>7. Following & Relations (7 tools)</b></summary>

- `instagram_follow_user` — Follow a user by username.
- `instagram_unfollow_user` — Unfollow a user by username.
- `instagram_get_followers` — List followers for yourself or a target username.
- `instagram_get_following` — List accounts followed by yourself or a target username.
- `instagram_block_user` — Block a user by username.
- `instagram_unblock_user` — Unblock a user by username.
- `instagram_get_blocked_users` — List blocked accounts.

</details>

<details>
<summary><b>8. Direct Messages (6 tools)</b></summary>

- `instagram_get_direct_threads` — List recent DM threads.
- `instagram_get_direct_messages` — Fetch messages in a thread sorted chronologically.
- `instagram_send_direct_message` — Send a text DM by `username` or `thread_id`.
- `instagram_send_dm_photo` — Send a photo DM by `username` or `thread_id`.
- `instagram_send_dm_video` — Send a video DM by `username` or `thread_id`.
- `instagram_mark_thread_seen` — Mark a DM thread as read.

</details>

<details>
<summary><b>9. Search & Explore (6 tools)</b></summary>

- `instagram_search_users` — Search users by username or name.
- `instagram_search_hashtag` — Get recent posts for a hashtag.
- `instagram_get_hashtag_top_posts` — Get top posts for a hashtag.
- `instagram_get_hashtag_info` — Get post count and ID metadata for a hashtag.
- `instagram_get_similar_accounts` — Find suggested/similar accounts for a username.
- `instagram_get_location_posts` — Get recent posts tagged at a named location.

</details>

<details>
<summary><b>10. Notifications & Activity (2 tools)</b></summary>

- `instagram_get_notifications` — Read recent activity notifications and unread counts.
- `instagram_get_pending_follow_requests` — List pending incoming follow requests.

</details>

---

## Development

Run checks locally:

```bash
ruff check .
pytest -v
python -m build
twine check dist/*
```

Manual live smoke test (never commit session IDs):

```bash
export INSTAGRAM_SESSION_ID="<your-sessionid>"
python live_test.py path/to/image.png
```

---

## Rate Limits & Safety

Because this server wraps Instagram's private mobile API, automated traffic is subject to Instagram rate limits and anti-spam checks:

1. **Avoid rapid loops** — Space out posting, liking, commenting, following, and messaging.
2. **Use human-like delays** — When scripting around the client, sleep randomly, e.g. `time.sleep(random.uniform(20, 60))`.
3. **Prefer `sessionid` login** — Cookie authentication triggers far fewer security checks than repeated password logins.
4. **Warm up new accounts** — Brand-new accounts are much more likely to be challenged or restricted.

---

## Disclaimer

This software is provided for educational and personal automation purposes only. It uses Instagram's private API and is **not** endorsed by, affiliated with, or supported by Meta Platforms, Inc. Excessive or abusive automation can lead to temporary limits, shadowbans, or account suspension. Use responsibly at your own risk.

---

## License

Distributed under the **MIT License**. See [LICENSE](LICENSE) for details.
