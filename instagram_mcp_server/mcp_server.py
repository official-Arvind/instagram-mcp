"""
mcp_server.py
-------------
Instagram Control MCP Server — built with FastMCP + instagrapi.
Exposes 68 tools covering authentication, profiles, posts, reels, albums,
stories, highlights, engagement, relationships, DMs, search, and notifications.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

import requests
from fastmcp import FastMCP

from instagram_mcp_server.instagram_client import (
    InstagramClientWrapper,
    default_download_dir,
    default_session_path,
    format_client_error,
)

# ─────────────────────────────────────────────────────────────────────────────
# SERVER & CLIENT SETUP
# ─────────────────────────────────────────────────────────────────────────────

mcp = FastMCP(
    "Instagram Control",
    instructions=(
        "Full Instagram account control server (68 tools). "
        "Call instagram_get_login_status to verify authentication; if not logged in, "
        "prefer instagram_login_with_sessionid for the most reliable login. "
        "All structured responses are returned as JSON strings. "
        "Spread out write actions to respect Instagram rate limits."
    ),
)

ig = InstagramClientWrapper(session_path=default_session_path())

_MAX_DOWNLOAD_BYTES = 200 * 1024 * 1024  # 200 MB safety cap
_ALLOWED_EXTENSIONS = {".jpg", ".jpeg", ".png", ".webp", ".mp4", ".mov"}
_CONTENT_TYPE_EXT = {
    "video/mp4": ".mp4",
    "video/quicktime": ".mov",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
}


# ─────────────────────────────────────────────────────────────────────────────
# INTERNAL HELPERS
# ─────────────────────────────────────────────────────────────────────────────

def _json(data: Any) -> str:
    """Serialize tool output as clean, valid UTF-8 JSON."""
    return json.dumps(data, ensure_ascii=False, indent=2)


def _require_login() -> str | None:
    """Ensure session restore has run once and check local auth state.

    Uses ``verify=False`` so routine tool calls do not issue an extra
    ``get_timeline_feed()`` API request on every invocation.
    """
    ig.ensure_initialized()
    if not ig.is_logged_in(verify=False):
        return (
            "Error: Not logged in. Call instagram_login_with_sessionid "
            "or instagram_login_with_credentials first."
        )
    return None


def _clean_username(username: str) -> str:
    return username.strip().lstrip("@")


def _clean_hashtag(hashtag: str) -> str:
    return hashtag.strip().lstrip("#")


def _validate_positive_int(value: int, name: str = "amount") -> str | None:
    if value < 1:
        return f"Error: {name} must be at least 1 (got {value})."
    return None


def _validate_numeric_id(value: str, name: str) -> str:
    cleaned = str(value).strip()
    if not cleaned.isdigit():
        raise ValueError(f"Invalid {name}: expected numeric ID, got '{value}'.")
    return cleaned


def _build_caption(
    caption: str,
    hashtags: str | None = None,
    mentions: str | None = None,
) -> str:
    """Build a post caption by cleanly appending optional @mentions and #hashtags."""
    parts = []
    base = (caption or "").strip()
    if base:
        parts.append(base)
    if mentions:
        mention_tokens = [
            f"@{_clean_username(m)}"
            for m in mentions.split(",")
            if _clean_username(m)
        ]
        if mention_tokens:
            parts.append(" ".join(mention_tokens))
    if hashtags:
        tag_tokens = [
            f"#{_clean_hashtag(h)}"
            for h in hashtags.split(",")
            if _clean_hashtag(h)
        ]
        if tag_tokens:
            parts.append(" ".join(tag_tokens))
    return "\n\n".join(parts)


def _guess_extension(content_type: str, url: str, default: str) -> str:
    ct_base = content_type.split(";", 1)[0].strip().lower()
    if ct_base in _CONTENT_TYPE_EXT:
        return _CONTENT_TYPE_EXT[ct_base]
    ext = Path(urlparse(url).path).suffix.lower()
    if ext in _ALLOWED_EXTENSIONS:
        return ext
    return default


def _download_if_url(path_or_url: str, suffix: str = ".jpg") -> str:
    """Download an HTTP(S) URL to a temporary file or validate a local path."""
    target = path_or_url.strip()
    if target.startswith(("http://", "https://")):
        tmp_path: str | None = None
        try:
            with requests.get(target, stream=True, timeout=30) as resp:
                resp.raise_for_status()
                content_length = resp.headers.get("Content-Length")
                if content_length:
                    try:
                        if int(content_length) > _MAX_DOWNLOAD_BYTES:
                            raise ValueError(
                                f"Remote file exceeds {_MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB limit."
                            )
                    except ValueError as exc:
                        if "exceeds" in str(exc):
                            raise

                ext = _guess_extension(resp.headers.get("Content-Type", ""), target, suffix)
                fd, tmp_path = tempfile.mkstemp(prefix="ig_mcp_", suffix=ext)
                downloaded = 0
                with os.fdopen(fd, "wb") as fp:
                    for chunk in resp.iter_content(chunk_size=8192):
                        if not chunk:
                            continue
                        downloaded += len(chunk)
                        if downloaded > _MAX_DOWNLOAD_BYTES:
                            raise ValueError(
                                f"Remote file exceeds {_MAX_DOWNLOAD_BYTES // (1024 * 1024)} MB limit."
                            )
                        fp.write(chunk)
            return tmp_path
        except Exception:
            if tmp_path and os.path.exists(tmp_path):
                with contextlib.suppress(OSError):
                    os.remove(tmp_path)
            raise

    if target.startswith(("file://", "ftp://")):
        raise ValueError(f"Unsupported URI scheme in '{path_or_url}'. Provide a local path or http(s) URL.")

    if not os.path.exists(target):
        raise FileNotFoundError(f"Local file not found: {target}")
    return target


def _cleanup(local: str, original: str) -> None:
    if original.strip().startswith(("http://", "https://")):
        try:
            if os.path.exists(local):
                os.remove(local)
        except OSError:
            pass


def _to_user_short(user: Any) -> Any:
    """Convert an instagrapi User (or compatible object) to UserShort for Pydantic models."""
    from instagrapi.types import UserShort

    if isinstance(user, UserShort):
        return user
    return UserShort(
        pk=str(user.pk),
        username=user.username,
        full_name=getattr(user, "full_name", "") or "",
        profile_pic_url=getattr(user, "profile_pic_url", None),
        is_private=getattr(user, "is_private", None),
        is_verified=getattr(user, "is_verified", None),
    )


def _build_usertags(usernames_csv: str | None) -> tuple[list[Any], list[str]]:
    """Convert comma-separated @usernames into Usertag objects.

    Returns ``(usertags, skipped_usernames)``.
    """
    if not usernames_csv:
        return [], []
    from instagrapi.types import Usertag

    names = [_clean_username(u) for u in usernames_csv.split(",") if _clean_username(u)]
    tags = []
    skipped = []
    total = len(names)
    for i, name in enumerate(names):
        try:
            user_info = _to_user_short(ig.cl.user_info_by_username(name))
            x = round((i + 1) / (total + 1), 2)
            tags.append(Usertag(user=user_info, x=x, y=0.5))
        except Exception:  # noqa: BLE001 — skip individual unresolved tags and report them
            skipped.append(name)
    return tags, skipped


def _search_locations(location_name: str) -> list[Any]:
    """Search Instagram locations by text name using supported instagrapi methods."""
    query = location_name.strip()
    if not query:
        return []
    results = []
    if hasattr(ig.cl, "location_search_name"):
        try:
            results = ig.cl.location_search_name(query)
        except Exception:  # noqa: BLE001 — fall back to fbsearch_places
            results = []
    if not results and hasattr(ig.cl, "fbsearch_places"):
        results = ig.cl.fbsearch_places(query)
    return results


def _get_location(location_name: str | None) -> Any:
    """Search for a location name and return the first match or None."""
    if not location_name:
        return None
    try:
        results = _search_locations(location_name)
        return results[0] if results else None
    except Exception:  # noqa: BLE001 — optional location lookup should not block upload
        return None


def _build_story_stickers(
    mentions: str | None = None,
    hashtags: str | None = None,
    location_name: str | None = None,
    link_url: str | None = None,
) -> tuple[list[Any], list[Any], list[Any], list[Any], list[str]]:
    """Build Story mention/hashtag/location/link stickers and track any warnings."""
    from instagrapi.types import StoryHashtag, StoryLink, StoryLocation, StoryMention

    story_mentions: list[Any] = []
    story_hashtags: list[Any] = []
    story_locations: list[Any] = []
    story_links: list[Any] = []
    warnings: list[str] = []

    if mentions:
        for name in [_clean_username(m) for m in mentions.split(",") if _clean_username(m)]:
            try:
                user = _to_user_short(ig.cl.user_info_by_username(name))
                story_mentions.append(
                    StoryMention(user=user, x=0.5, y=0.5, width=0.5, height=0.1)
                )
            except Exception:  # noqa: BLE001
                warnings.append(f"Could not resolve mention @{name}")

    if hashtags:
        for tag in [_clean_hashtag(h) for h in hashtags.split(",") if _clean_hashtag(h)]:
            try:
                hinfo = ig.cl.hashtag_info(tag)
                story_hashtags.append(
                    StoryHashtag(hashtag=hinfo, x=0.5, y=0.7, width=0.3, height=0.08)
                )
            except Exception:  # noqa: BLE001
                warnings.append(f"Could not resolve hashtag #{tag}")

    if location_name:
        loc = _get_location(location_name)
        if loc:
            story_locations.append(
                StoryLocation(location=loc, x=0.5, y=0.85, width=0.4, height=0.08)
            )
        else:
            warnings.append(f"Could not resolve location '{location_name}'")

    if link_url:
        story_links.append(StoryLink(webUri=link_url.strip()))

    return story_mentions, story_hashtags, story_locations, story_links, warnings


def _disable_comments_safe(media_pk: str) -> bool:
    """Best-effort call to disable comments on an uploaded post."""
    try:
        ig.cl.private_request(
            f"media/{media_pk}/disable_comments/",
            data=ig.cl.with_action_data({}),
        )
        return True
    except Exception:  # noqa: BLE001
        return False


def _fmt_user(u: Any) -> dict[str, Any]:
    """Format an instagrapi User/UserShort model or raw dict into JSON-safe fields."""
    if isinstance(u, dict):
        return {
            "pk": str(u.get("pk", "")),
            "username": u.get("username"),
            "full_name": u.get("full_name"),
            "is_private": u.get("is_private"),
            "is_verified": u.get("is_verified"),
        }
    return {
        "pk": str(u.pk),
        "username": u.username,
        "full_name": u.full_name,
        "is_private": u.is_private,
        "is_verified": u.is_verified,
    }


def _fmt_media_url(code: str | None, product_type: str | None = None) -> str | None:
    if not code:
        return None
    kind = "reel" if product_type == "clips" else "p"
    return f"https://www.instagram.com/{kind}/{code}/"


def _fmt_media(m: Any) -> dict[str, Any]:
    return {
        "id": str(m.pk),
        "code": m.code,
        "url": _fmt_media_url(m.code, getattr(m, "product_type", None)),
        "type": m.media_type,
        "product_type": getattr(m, "product_type", None),
        "caption": (m.caption_text or "")[:200],
        "like_count": m.like_count,
        "comment_count": m.comment_count,
        "taken_at": str(m.taken_at) if m.taken_at else None,
        "user": m.user.username if m.user else None,
    }


def _media_pk_from_input(media_id_or_url: str) -> str:
    """Resolve a media URL, shortcode URL, media ID (pk_uid), or media PK to numeric PK."""
    raw = str(media_id_or_url).strip()
    if not raw:
        raise ValueError("media_id_or_url cannot be empty.")

    if "instagram.com" in raw or raw.startswith(("http://", "https://")):
        try:
            pk = ig.cl.media_pk_from_url(raw)
            if pk:
                return str(pk)
        except Exception:  # noqa: BLE001 — fall through to regex shortcode extraction
            pass
        match = re.search(r"/(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", raw)
        if match:
            return str(ig.cl.media_pk_from_code(match.group(1)))
        raise ValueError(f"Could not extract media ID from URL: '{raw}'.")

    pk = str(ig.cl.media_pk(raw)).strip()
    if not pk.isdigit():
        raise ValueError(
            f"Invalid media ID '{raw}'. Provide a numeric media ID or an Instagram post/reel URL."
        )
    return pk


def _dm_target_error(username: str | None, thread_id: str | None) -> str | None:
    if not username and not thread_id:
        return "Error: Provide either username or thread_id."
    if username and thread_id:
        return "Error: Provide either username or thread_id, not both."
    return None


def _media_extra_data(
    disable_comments: bool = False,
    hide_likes: bool = False,
    alt_text: str | None = None,
) -> dict[str, Any]:
    extra: dict[str, Any] = {}
    if disable_comments:
        extra["disable_comments"] = 1
    if hide_likes:
        extra["like_and_view_counts_disabled"] = 1
    if alt_text:
        extra["custom_accessibility_caption"] = alt_text
    return extra


# ─────────────────────────────────────────────────────────────────────────────
# 1. AUTHENTICATION
# ─────────────────────────────────────────────────────────────────────────────

@mcp.tool()
def instagram_login_with_credentials(username: str, password: str) -> str:
    """
    Log in using username + password.
    Returns status 'needs_2fa' or 'needs_challenge' if verification is required.
    """
    return _json(ig.login_with_credentials(username, password))


@mcp.tool()
def instagram_login_with_sessionid(username: str, session_id: str) -> str:
    """
    Log in via browser sessionid cookie — most reliable, bypasses 2FA.
    Get it: Instagram.com → F12 → Application → Cookies → copy 'sessionid'.
    """
    return _json(ig.login_with_sessionid(username, session_id))


@mcp.tool()
def instagram_complete_2fa(code: str) -> str:
    """Submit the 2FA authenticator code after login returned 'needs_2fa'."""
    return _json(ig.complete_2fa(code))


@mcp.tool()
def instagram_complete_challenge(code: str) -> str:
    """Submit the email/SMS challenge code after login returned 'needs_challenge'."""
    return _json(ig.complete_challenge(code))


@mcp.tool()
def instagram_get_login_status(verify: bool = True) -> str:
    """Check if the server is authenticated and which account is active."""
    return _json(ig.get_login_status(verify=verify))


@mcp.tool()
def instagram_logout() -> str:
    """Log out and delete the saved session file from disk."""
    return _json(ig.logout())


# ─────────────────────────────────────────────────────────────────────────────
# 2. PROFILE
# ─────────────────────────────────────────────────────────────────────────────

@mcp.tool()
def instagram_get_profile(username: str | None = None) -> str:
    """
    Get full profile details for the logged-in account or any target username.
    Includes bio, follower/following counts, post count, website, verification status.
    """
    if err := _require_login():
        return err
    try:
        target = _clean_username(username) if username else ig.cl.username
        if not target:
            return "Error: Could not determine target username."
        u = ig.cl.user_info_by_username(target)
        return _json({
            "pk": str(u.pk),
            "username": u.username,
            "full_name": u.full_name,
            "biography": u.biography,
            "external_url": str(u.external_url) if u.external_url else None,
            "follower_count": u.follower_count,
            "following_count": u.following_count,
            "media_count": u.media_count,
            "is_private": u.is_private,
            "is_verified": u.is_verified,
            "is_business": u.is_business,
            "profile_pic_url": str(u.profile_pic_url) if u.profile_pic_url else None,
            "category": u.category,
        })
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_edit_profile(
    full_name: str | None = None,
    biography: str | None = None,
    external_url: str | None = None,
) -> str:
    """
    Edit the logged-in account's profile.
    - full_name: Display name
    - biography: Bio text (supports emojis, newlines, @mentions, #hashtags)
    - external_url: Website link in bio
    Only fields you provide (non-null) are updated; pass an empty string to clear a field.
    """
    if err := _require_login():
        return err
    try:
        u = ig.cl.user_info(ig.cl.user_id)
        ig.cl.account_edit(
            full_name=full_name if full_name is not None else u.full_name,
            biography=biography if biography is not None else u.biography,
            external_url=external_url if external_url is not None else str(u.external_url or ""),
        )
        return "Profile updated successfully."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "updating profile")


@mcp.tool()
def instagram_change_profile_picture(image_path_or_url: str) -> str:
    """Change the profile picture. Accepts local file path or image URL."""
    if err := _require_login():
        return err
    local: str | None = None
    try:
        local = _download_if_url(image_path_or_url, ".jpg")
        ig.cl.account_change_picture(Path(local))
        return "Profile picture changed successfully."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)
    finally:
        if local:
            _cleanup(local, image_path_or_url)


# ─────────────────────────────────────────────────────────────────────────────
# 3. FULL POST CREATION & MANAGEMENT
# ─────────────────────────────────────────────────────────────────────────────

@mcp.tool()
def instagram_post_photo(
    image_path_or_url: str,
    caption: str,
    hashtags: str | None = None,
    mentions: str | None = None,
    tag_users_in_photo: str | None = None,
    location_name: str | None = None,
    alt_text: str | None = None,
    disable_comments: bool = False,
    hide_likes: bool = False,
) -> str:
    """
    Post a photo to the Instagram feed with full control.

    Parameters:
    - image_path_or_url: Local file path or direct image URL
    - caption: Main post caption/description text
    - hashtags: Comma-separated hashtags to append (e.g. "#python, #ai, #coding")
    - mentions: Comma-separated @usernames to mention in caption (e.g. "@nasa, @google")
    - tag_users_in_photo: Comma-separated @usernames to physically TAG in the image
    - location_name: Location to tag (e.g. "New York, USA" or "Eiffel Tower")
    - alt_text: Accessibility alt text describing the image content
    - disable_comments: Set True to disable comments on this post
    - hide_likes: Set True to hide like and view counts from others
    """
    if err := _require_login():
        return err
    local: str | None = None
    try:
        local = _download_if_url(image_path_or_url, ".jpg")
        full_caption = _build_caption(caption, hashtags=hashtags, mentions=mentions)
        location = _get_location(location_name)
        usertags, skipped_tags = _build_usertags(tag_users_in_photo)
        extra_data = _media_extra_data(
            disable_comments=disable_comments,
            hide_likes=hide_likes,
            alt_text=alt_text,
        )

        media = ig.cl.photo_upload(
            Path(local),
            full_caption,
            location=location,
            usertags=usertags,
            extra_data=extra_data,
        )

        comments_disabled = bool(getattr(media, "comments_disabled", False))
        if disable_comments and not comments_disabled:
            comments_disabled = _disable_comments_safe(str(media.pk))

        result: dict[str, Any] = {
            "status": "success",
            "media_id": str(media.pk),
            "url": _fmt_media_url(media.code),
            "caption_preview": full_caption[:100],
            "location": location.name if location else None,
            "tagged_users": [ut.user.username for ut in usertags],
            "comments_disabled": comments_disabled,
            "hide_likes_requested": hide_likes,
        }
        warnings: list[str] = []
        if skipped_tags:
            warnings.append(f"Could not resolve user tags: {', '.join(skipped_tags)}")
        if location_name and not location:
            warnings.append(f"Could not resolve location: '{location_name}'")
        if warnings:
            result["warnings"] = warnings
        if alt_text:
            result["alt_text_requested"] = alt_text
        return _json(result)
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "posting photo")
    finally:
        if local:
            _cleanup(local, image_path_or_url)


@mcp.tool()
def instagram_post_album(
    image_paths_or_urls: list[str],
    caption: str,
    hashtags: str | None = None,
    mentions: str | None = None,
    location_name: str | None = None,
    disable_comments: bool = False,
) -> str:
    """
    Post a carousel album (2-10 photos/videos) with full caption control.

    Parameters:
    - image_paths_or_urls: List of local paths or URLs (2 to 10 items)
    - caption: Main caption text
    - hashtags: Comma-separated hashtags (e.g. "#travel, #photography")
    - mentions: Comma-separated @mentions (e.g. "@friend1, @brand")
    - location_name: Location tag string
    - disable_comments: Set True to disable comments
    """
    if err := _require_login():
        return err
    if len(image_paths_or_urls) < 2:
        return "Error: Albums require at least 2 media items. Use instagram_post_photo or instagram_post_video for a single item."
    if len(image_paths_or_urls) > 10:
        return "Error: Instagram carousel albums support at most 10 items."

    locals_: list[tuple[str, str]] = []
    try:
        full_caption = _build_caption(caption, hashtags=hashtags, mentions=mentions)
        paths: list[Path] = []
        for item in image_paths_or_urls:
            local = _download_if_url(item, ".jpg")
            locals_.append((local, item))
            paths.append(Path(local))

        location = _get_location(location_name)
        extra_data = _media_extra_data(disable_comments=disable_comments)
        media = ig.cl.album_upload(paths, full_caption, location=location, extra_data=extra_data)

        comments_disabled = bool(getattr(media, "comments_disabled", False))
        if disable_comments and not comments_disabled:
            comments_disabled = _disable_comments_safe(str(media.pk))

        result: dict[str, Any] = {
            "status": "success",
            "media_id": str(media.pk),
            "url": _fmt_media_url(media.code),
            "items": len(paths),
            "caption_preview": full_caption[:100],
            "location": location.name if location else None,
            "comments_disabled": comments_disabled,
        }
        if location_name and not location:
            result["warnings"] = [f"Could not resolve location: '{location_name}'"]
        return _json(result)
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "posting album")
    finally:
        for local, orig in locals_:
            _cleanup(local, orig)


@mcp.tool()
def instagram_post_video(
    video_path_or_url: str,
    caption: str,
    hashtags: str | None = None,
    mentions: str | None = None,
    location_name: str | None = None,
    thumbnail_path_or_url: str | None = None,
    alt_text: str | None = None,
    disable_comments: bool = False,
) -> str:
    """
    Post a video to the feed with full caption control.

    Parameters:
    - video_path_or_url: Local path or URL to MP4 file
    - caption: Caption text
    - hashtags: Comma-separated hashtags
    - mentions: Comma-separated @mentions
    - location_name: Location to tag
    - thumbnail_path_or_url: Custom thumbnail image (optional)
    - alt_text: Accessibility description for the video
    - disable_comments: Set True to disable comments
    """
    if err := _require_login():
        return err
    local_v: str | None = None
    local_t: str | None = None
    try:
        full_caption = _build_caption(caption, hashtags=hashtags, mentions=mentions)
        local_v = _download_if_url(video_path_or_url, ".mp4")
        if thumbnail_path_or_url:
            local_t = _download_if_url(thumbnail_path_or_url, ".jpg")

        location = _get_location(location_name)
        extra_data = _media_extra_data(disable_comments=disable_comments, alt_text=alt_text)
        media = ig.cl.video_upload(
            Path(local_v),
            full_caption,
            thumbnail=Path(local_t) if local_t else None,
            location=location,
            extra_data=extra_data,
        )

        comments_disabled = bool(getattr(media, "comments_disabled", False))
        if disable_comments and not comments_disabled:
            comments_disabled = _disable_comments_safe(str(media.pk))

        result: dict[str, Any] = {
            "status": "success",
            "media_id": str(media.pk),
            "url": _fmt_media_url(media.code),
            "location": location.name if location else None,
            "comments_disabled": comments_disabled,
        }
        if alt_text:
            result["alt_text_requested"] = alt_text
        if location_name and not location:
            result["warnings"] = [f"Could not resolve location: '{location_name}'"]
        return _json(result)
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "posting video")
    finally:
        if local_v:
            _cleanup(local_v, video_path_or_url)
        if local_t and thumbnail_path_or_url:
            _cleanup(local_t, thumbnail_path_or_url)


@mcp.tool()
def instagram_post_reel(
    video_path_or_url: str,
    caption: str,
    hashtags: str | None = None,
    mentions: str | None = None,
    location_name: str | None = None,
    disable_comments: bool = False,
) -> str:
    """
    Post a Reel with full caption control. Reels have the highest organic reach.

    Parameters:
    - video_path_or_url: Local path or URL to MP4 video
    - caption: Caption text
    - hashtags: Comma-separated hashtags (crucial for Reel discovery)
    - mentions: Comma-separated @mentions
    - location_name: Location tag
    - disable_comments: Set True to disable comments
    """
    if err := _require_login():
        return err
    local_v: str | None = None
    try:
        full_caption = _build_caption(caption, hashtags=hashtags, mentions=mentions)
        local_v = _download_if_url(video_path_or_url, ".mp4")
        location = _get_location(location_name)
        extra_data = _media_extra_data(disable_comments=disable_comments)
        media = ig.cl.clip_upload(
            Path(local_v),
            full_caption,
            location=location,
            extra_data=extra_data,
        )

        comments_disabled = bool(getattr(media, "comments_disabled", False))
        if disable_comments and not comments_disabled:
            comments_disabled = _disable_comments_safe(str(media.pk))

        result: dict[str, Any] = {
            "status": "success",
            "media_id": str(media.pk),
            "url": _fmt_media_url(media.code, product_type="clips"),
            "caption_preview": full_caption[:100],
            "location": location.name if location else None,
            "comments_disabled": comments_disabled,
        }
        if location_name and not location:
            result["warnings"] = [f"Could not resolve location: '{location_name}'"]
        return _json(result)
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "posting Reel")
    finally:
        if local_v:
            _cleanup(local_v, video_path_or_url)


@mcp.tool()
def instagram_edit_post_caption(
    media_id_or_url: str,
    new_caption: str,
    hashtags: str | None = None,
    mentions: str | None = None,
) -> str:
    """
    Edit the caption of an existing post.

    Parameters:
    - media_id_or_url: Post media ID or full Instagram URL
    - new_caption: The new caption text (replaces the old one entirely)
    - hashtags: Hashtags to append to the new caption
    - mentions: @mentions to append to the new caption
    """
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        full_caption = _build_caption(new_caption, hashtags=hashtags, mentions=mentions)
        ig.cl.media_edit(pk, full_caption)
        return f"Caption updated successfully. New caption preview: '{full_caption[:100]}'"
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "editing caption")


@mcp.tool()
def instagram_tag_users_in_post(media_id_or_url: str, usernames: str) -> str:
    """
    Tag one or more users physically in an existing photo post via media_edit.

    Parameters:
    - media_id_or_url: Post media ID or Instagram URL
    - usernames: Comma-separated @usernames to tag in the photo
    """
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        usertags, skipped = _build_usertags(usernames)
        if not usertags:
            return "Error: Could not resolve any of the provided usernames."
        media = ig.cl.media_info(pk)
        ig.cl.media_edit(
            pk,
            caption=media.caption_text or "",
            usertags=usertags,
            location=media.location,
        )
        tagged = [ut.user.username for ut in usertags]
        result: dict[str, Any] = {
            "status": "success",
            "media_id": pk,
            "tagged_users": tagged,
        }
        if skipped:
            result["skipped_users"] = skipped
        return _json(result)
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "tagging users")


@mcp.tool()
def instagram_set_post_alt_text(media_id_or_url: str, alt_text: str) -> str:
    """
    Set accessibility alt text on an existing post via Instagram's edit_media endpoint.
    Alt text describes the image content for visually impaired users.

    Parameters:
    - media_id_or_url: Post media ID or full Instagram URL
    - alt_text: Text description of the image/video content
    """
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        media_id = ig.cl.media_id(pk)
        media = ig.cl.media_info(pk)
        existing_tags = [
            {"user_id": tag.user.pk, "position": [tag.x, tag.y]}
            for tag in (media.usertags or [])
        ]
        data = {
            "caption_text": media.caption_text or "",
            "container_module": "edit_media_info",
            "feed_position": "0",
            "location": ig.cl.location_build(media.location),
            "usertags": json.dumps({"in": existing_tags}),
            "is_carousel_bumped_post": "false",
            "custom_accessibility_caption": alt_text,
        }
        ig.cl._medias_cache.pop(pk, None)
        ig.cl.private_request(
            f"media/{media_id}/edit_media/",
            ig.cl.with_default_data(data),
        )
        return _json({"status": "success", "media_id": pk, "alt_text": alt_text})
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "setting alt text")


@mcp.tool()
def instagram_disable_comments(media_id_or_url: str) -> str:
    """Disable comments on a post."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        ig.cl.private_request(
            f"media/{pk}/disable_comments/",
            data=ig.cl.with_action_data({}),
        )
        return f"Comments disabled on post {pk}."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "disabling comments")


@mcp.tool()
def instagram_enable_comments(media_id_or_url: str) -> str:
    """Enable comments on a post (reverses a previous disable)."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        ig.cl.private_request(
            f"media/{pk}/enable_comments/",
            data=ig.cl.with_action_data({}),
        )
        return f"Comments enabled on post {pk}."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "enabling comments")


@mcp.tool()
def instagram_archive_post(media_id_or_url: str) -> str:
    """
    Archive a post (hides it from your profile grid, but keeps it saved).
    Archived posts can be found in your Archive section.
    """
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        ig.cl.media_archive(pk)
        return f"Post {pk} archived successfully."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "archiving post")


@mcp.tool()
def instagram_unarchive_post(media_id_or_url: str) -> str:
    """Unarchive a post (restores it to your profile grid)."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        ig.cl.media_unarchive(pk)
        return f"Post {pk} unarchived successfully."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "unarchiving post")


@mcp.tool()
def instagram_pin_post(media_id_or_url: str) -> str:
    """
    Pin a post to the top of your profile grid.
    You can pin up to 3 posts on your profile.
    """
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        ig.cl.media_pin(pk)
        return f"Post {pk} pinned to profile."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "pinning post")


@mcp.tool()
def instagram_unpin_post(media_id_or_url: str) -> str:
    """Remove a pinned post from the top of your profile grid."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        ig.cl.media_unpin(pk)
        return f"Post {pk} unpinned."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "unpinning post")


@mcp.tool()
def instagram_delete_post(media_id_or_url: str) -> str:
    """Permanently delete a post. This cannot be undone."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        ig.cl.media_delete(pk)
        return f"Post {pk} deleted permanently."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "deleting post")


@mcp.tool()
def instagram_get_user_feed(username: str | None = None, amount: int = 12) -> str:
    """Get recent posts from the logged-in account or any target username."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    try:
        target = _clean_username(username) if username else ig.cl.username
        if not target:
            return "Error: Could not determine target username."
        uid = ig.cl.user_id_from_username(target)
        medias = ig.cl.user_medias(uid, amount)
        return _json([_fmt_media(m) for m in medias])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_timeline_feed(amount: int = 10) -> str:
    """Get the home timeline feed — posts from accounts you follow."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    try:
        feed = ig.cl.get_timeline_feed()
        items = feed.get("feed_items") or []
        results = []
        for item in items:
            if len(results) >= amount:
                break
            mi = (item or {}).get("media_or_ad") or {}
            code = mi.get("code")
            if not code:
                continue
            cap = (mi.get("caption") or {}).get("text") or ""
            results.append({
                "id": str(mi.get("pk", "")),
                "url": _fmt_media_url(code, mi.get("product_type")),
                "user": (mi.get("user") or {}).get("username", ""),
                "caption": cap[:200],
                "like_count": mi.get("like_count", 0),
                "comment_count": mi.get("comment_count", 0),
            })
        return _json(results)
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_media_info(media_id_or_url: str) -> str:
    """Get detailed information about any post by ID or URL."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        m = ig.cl.media_info(pk)
        return _json(_fmt_media(m))
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_tagged_posts(username: str | None = None, amount: int = 12) -> str:
    """Get posts where the logged-in account (or a target username) is tagged."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    try:
        target = _clean_username(username) if username else ig.cl.username
        if not target:
            return "Error: Could not determine target username."
        uid = ig.cl.user_id_from_username(target)
        medias = ig.cl.usertag_medias(uid, amount)
        return _json([_fmt_media(m) for m in medias])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_saved_posts(amount: int = 20) -> str:
    """Get posts saved in your Saved collection."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    try:
        cols = ig.cl.collections()
        target_col = next(
            (
                c
                for c in cols
                if getattr(c, "type", None) == "ALL_MEDIA_AUTO_COLLECTION"
                or (getattr(c, "name", "") or "").lower() in {"all posts", "all_posts_auto_collection"}
            ),
            cols[0] if cols else None,
        )
        if not target_col:
            return _json([])
        medias = ig.cl.collection_medias(target_col.id, amount=amount)
        return _json([_fmt_media(m) for m in medias])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "fetching saved posts")


@mcp.tool()
def instagram_download_post(media_id_or_url: str, save_dir: str | None = None) -> str:
    """Download a post's photo, video, or carousel album to local disk."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        dest = save_dir or default_download_dir()
        os.makedirs(dest, exist_ok=True)
        m = ig.cl.media_info(pk)
        if m.media_type == 2:
            path = ig.cl.video_download(pk, folder=Path(dest))
            return _json({"status": "success", "media_id": pk, "paths": [str(path)]})
        if m.media_type == 8:
            paths = ig.cl.album_download(pk, folder=Path(dest))
            return _json({"status": "success", "media_id": pk, "paths": [str(p) for p in paths]})
        path = ig.cl.photo_download(pk, folder=Path(dest))
        return _json({"status": "success", "media_id": pk, "paths": [str(path)]})
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


# ─────────────────────────────────────────────────────────────────────────────
# 4. STORIES (WITH STICKERS)
# ─────────────────────────────────────────────────────────────────────────────

@mcp.tool()
def instagram_post_photo_story(
    image_path_or_url: str,
    mentions: str | None = None,
    hashtags: str | None = None,
    location_name: str | None = None,
    link_url: str | None = None,
    close_friends_only: bool = False,
) -> str:
    """
    Post a photo Story with full sticker support.

    Parameters:
    - image_path_or_url: Local path or image URL
    - mentions: Comma-separated @usernames to add as mention stickers
    - hashtags: Comma-separated hashtags for hashtag stickers
    - location_name: Location sticker text
    - link_url: Link sticker URL (the link button on story)
    - close_friends_only: Post only to your Close Friends list
    """
    if err := _require_login():
        return err
    local: str | None = None
    try:
        local = _download_if_url(image_path_or_url, ".jpg")
        s_mentions, s_hashtags, s_locations, s_links, warnings = _build_story_stickers(
            mentions=mentions,
            hashtags=hashtags,
            location_name=location_name,
            link_url=link_url,
        )
        extra_data = {"audience": "besties"} if close_friends_only else {}

        m = ig.cl.photo_upload_to_story(
            Path(local),
            mentions=s_mentions,
            hashtags=s_hashtags,
            locations=s_locations,
            links=s_links,
            extra_data=extra_data,
        )
        result: dict[str, Any] = {
            "status": "success",
            "media_id": str(m.pk),
            "close_friends_only": close_friends_only,
            "stickers": {
                "mentions": [s.user.username for s in s_mentions],
                "hashtags": [s.hashtag.name for s in s_hashtags],
                "location": s_locations[0].location.name if s_locations else None,
                "link": link_url,
            },
        }
        if warnings:
            result["warnings"] = warnings
        return _json(result)
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "posting story")
    finally:
        if local:
            _cleanup(local, image_path_or_url)


@mcp.tool()
def instagram_post_video_story(
    video_path_or_url: str,
    mentions: str | None = None,
    hashtags: str | None = None,
    location_name: str | None = None,
    link_url: str | None = None,
    close_friends_only: bool = False,
) -> str:
    """
    Post a video Story with full sticker support.

    Parameters:
    - video_path_or_url: Local path or URL to MP4
    - mentions: Comma-separated @usernames for mention stickers
    - hashtags: Comma-separated hashtags for hashtag stickers
    - location_name: Location sticker text
    - link_url: Link sticker URL
    - close_friends_only: Post only to Close Friends
    """
    if err := _require_login():
        return err
    local: str | None = None
    try:
        local = _download_if_url(video_path_or_url, ".mp4")
        s_mentions, s_hashtags, s_locations, s_links, warnings = _build_story_stickers(
            mentions=mentions,
            hashtags=hashtags,
            location_name=location_name,
            link_url=link_url,
        )
        extra_data = {"audience": "besties"} if close_friends_only else {}

        m = ig.cl.video_upload_to_story(
            Path(local),
            mentions=s_mentions,
            hashtags=s_hashtags,
            locations=s_locations,
            links=s_links,
            extra_data=extra_data,
        )
        result: dict[str, Any] = {
            "status": "success",
            "media_id": str(m.pk),
            "close_friends_only": close_friends_only,
            "stickers": {
                "mentions": [s.user.username for s in s_mentions],
                "hashtags": [s.hashtag.name for s in s_hashtags],
                "location": s_locations[0].location.name if s_locations else None,
                "link": link_url,
            },
        }
        if warnings:
            result["warnings"] = warnings
        return _json(result)
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "posting video story")
    finally:
        if local:
            _cleanup(local, video_path_or_url)


@mcp.tool()
def instagram_get_user_stories(username: str | None = None) -> str:
    """Get active stories for the logged-in account or a target username."""
    if err := _require_login():
        return err
    try:
        target = _clean_username(username) if username else ig.cl.username
        if not target:
            return "Error: Could not determine target username."
        uid = ig.cl.user_id_from_username(target)
        stories = ig.cl.user_stories(uid)
        return _json([
            {
                "pk": str(s.pk),
                "media_type": s.media_type,
                "taken_at": str(s.taken_at) if s.taken_at else None,
            }
            for s in stories
        ])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_delete_story(story_id: str) -> str:
    """Delete one of your active stories by media ID."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(story_id)
        ig.cl.story_delete(pk)
        return f"Story {pk} deleted."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_story_viewers(story_id: str) -> str:
    """Get the list of users who viewed one of your stories."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(story_id)
        viewers = ig.cl.story_viewers(pk)
        return _json([_fmt_user(v) for v in viewers])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


# ─────────────────────────────────────────────────────────────────────────────
# 5. HIGHLIGHTS
# ─────────────────────────────────────────────────────────────────────────────

@mcp.tool()
def instagram_get_highlights(username: str | None = None) -> str:
    """Get story highlights for the logged-in account or a target username."""
    if err := _require_login():
        return err
    try:
        target = _clean_username(username) if username else ig.cl.username
        if not target:
            return "Error: Could not determine target username."
        uid = ig.cl.user_id_from_username(target)
        highlights = ig.cl.user_highlights(uid)
        return _json([
            {"pk": str(h.pk), "title": h.title, "media_count": h.media_count}
            for h in highlights
        ])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_create_highlight(title: str, story_ids: list[str]) -> str:
    """Create a new story highlight collection from existing stories."""
    if err := _require_login():
        return err
    if not story_ids:
        return "Error: Provide at least one story ID."
    try:
        h = ig.cl.highlight_create(title, story_ids)
        return f"Highlight '{title}' created. ID: {h.pk}"
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_delete_highlight(highlight_id: str) -> str:
    """Delete a highlights collection by its ID."""
    if err := _require_login():
        return err
    try:
        ig.cl.highlight_delete(highlight_id.strip())
        return f"Highlight {highlight_id.strip()} deleted."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


# ─────────────────────────────────────────────────────────────────────────────
# 6. ENGAGEMENT — LIKES, COMMENTS, SAVES
# ─────────────────────────────────────────────────────────────────────────────

@mcp.tool()
def instagram_like_post(media_id_or_url: str) -> str:
    """Like a post by media ID or URL."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        ig.cl.media_like(pk)
        return f"Liked post {pk}."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_unlike_post(media_id_or_url: str) -> str:
    """Remove a like from a post."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        ig.cl.media_unlike(pk)
        return f"Unliked post {pk}."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_save_post(media_id_or_url: str) -> str:
    """Save a post to your Saved collection."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        ig.cl.media_save(pk)
        return f"Post {pk} saved."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_unsave_post(media_id_or_url: str) -> str:
    """Remove a post from your Saved collection."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        ig.cl.media_unsave(pk)
        return f"Post {pk} unsaved."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_post_likers(media_id_or_url: str) -> str:
    """Get the list of users who liked a post."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        likers = ig.cl.media_likers(pk)
        return _json([_fmt_user(u) for u in likers])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_comment_on_post(media_id_or_url: str, text: str) -> str:
    """Post a comment on any media item."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        c = ig.cl.media_comment(pk, text)
        return f"Comment posted. ID: {c.pk}"
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_reply_to_comment(media_id_or_url: str, comment_id: str, text: str) -> str:
    """Reply to a specific comment on a post."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        cid = int(_validate_numeric_id(comment_id, "comment_id"))
        c = ig.cl.media_comment(pk, text, replied_to_comment_id=cid)
        return f"Reply posted. ID: {c.pk}"
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_delete_comment(media_id_or_url: str, comment_id: str) -> str:
    """Delete a comment by media ID/URL and comment ID."""
    if err := _require_login():
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        cid = int(_validate_numeric_id(comment_id, "comment_id"))
        ig.cl.comment_bulk_delete(pk, [cid])
        return f"Comment {cid} deleted."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_like_comment(comment_id: str) -> str:
    """Like a comment on a post."""
    if err := _require_login():
        return err
    try:
        cid = int(_validate_numeric_id(comment_id, "comment_id"))
        ig.cl.comment_like(cid)
        return f"Comment {cid} liked."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_post_comments(media_id_or_url: str, amount: int = 20) -> str:
    """Get comments on a post with usernames, text, and timestamps."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    try:
        pk = _media_pk_from_input(media_id_or_url)
        comments = ig.cl.media_comments(pk, amount)
        return _json([
            {
                "pk": str(c.pk),
                "user": c.user.username if c.user else None,
                "text": c.text,
                "like_count": c.like_count,
                "created_at": str(c.created_at_utc) if c.created_at_utc else None,
            }
            for c in comments
        ])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


# ─────────────────────────────────────────────────────────────────────────────
# 7. FOLLOWING & RELATIONS
# ─────────────────────────────────────────────────────────────────────────────

@mcp.tool()
def instagram_follow_user(username: str) -> str:
    """Follow a user by username."""
    if err := _require_login():
        return err
    try:
        clean = _clean_username(username)
        uid = ig.cl.user_id_from_username(clean)
        ig.cl.user_follow(uid)
        return f"Followed @{clean}."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_unfollow_user(username: str) -> str:
    """Unfollow a user by username."""
    if err := _require_login():
        return err
    try:
        clean = _clean_username(username)
        uid = ig.cl.user_id_from_username(clean)
        ig.cl.user_unfollow(uid)
        return f"Unfollowed @{clean}."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_followers(username: str | None = None, amount: int = 50) -> str:
    """Get the followers list for the logged-in account or a target username."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    try:
        target = _clean_username(username) if username else ig.cl.username
        if not target:
            return "Error: Could not determine target username."
        uid = ig.cl.user_id_from_username(target)
        followers = ig.cl.user_followers(uid, amount=amount)
        return _json([_fmt_user(u) for u in followers.values()])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_following(username: str | None = None, amount: int = 50) -> str:
    """Get the accounts that the logged-in account (or target username) is following."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    try:
        target = _clean_username(username) if username else ig.cl.username
        if not target:
            return "Error: Could not determine target username."
        uid = ig.cl.user_id_from_username(target)
        following = ig.cl.user_following(uid, amount=amount)
        return _json([_fmt_user(u) for u in following.values()])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_block_user(username: str) -> str:
    """Block a user by username."""
    if err := _require_login():
        return err
    try:
        clean = _clean_username(username)
        uid = ig.cl.user_id_from_username(clean)
        ig.cl.user_block(uid)
        return f"Blocked @{clean}."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_unblock_user(username: str) -> str:
    """Unblock a previously blocked user."""
    if err := _require_login():
        return err
    try:
        clean = _clean_username(username)
        uid = ig.cl.user_id_from_username(clean)
        ig.cl.user_unblock(uid)
        return f"Unblocked @{clean}."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_blocked_users() -> str:
    """Get the full list of users you have blocked."""
    if err := _require_login():
        return err
    try:
        result = ig.cl.private_request("users/blocked_list/")
        users = result.get("blocked_list") or []
        return _json([
            {"pk": str(u.get("pk", "")), "username": u.get("username")}
            for u in users
        ])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "fetching blocked users")


# ─────────────────────────────────────────────────────────────────────────────
# 8. DIRECT MESSAGES
# ─────────────────────────────────────────────────────────────────────────────

@mcp.tool()
def instagram_get_direct_threads(amount: int = 20) -> str:
    """Get recent DM threads with thread IDs, participants, and last activity."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    try:
        threads = ig.cl.direct_threads(amount)
        return _json([
            {
                "thread_id": t.id,
                "title": t.thread_title or "",
                "participants": [u.username for u in (t.users or [])],
                "last_activity_at": str(t.last_activity_at) if t.last_activity_at else None,
                "muted": t.muted,
            }
            for t in threads
        ])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_direct_messages(thread_id: str, amount: int = 30) -> str:
    """Get messages in a DM thread, sorted chronologically."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    try:
        thread = ig.cl.direct_thread(thread_id.strip(), amount=amount)
        msgs = sorted(
            thread.messages or [],
            key=lambda m: (
                m.timestamp is not None,
                m.timestamp.timestamp() if m.timestamp is not None else 0.0,
            ),
        )[-amount:]
        return _json([
            {
                "id": m.id,
                "user_id": str(m.user_id),
                "type": m.item_type,
                "text": m.text,
                "timestamp": str(m.timestamp) if m.timestamp else None,
            }
            for m in msgs
        ])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_send_direct_message(
    text: str,
    username: str | None = None,
    thread_id: str | None = None,
) -> str:
    """
    Send a text DM. Provide either:
    - username: to start or continue a conversation with a user.
    - thread_id: to reply in an existing thread.
    """
    if err := _require_login():
        return err
    if err := _dm_target_error(username, thread_id):
        return err
    try:
        if thread_id:
            msg = ig.cl.direct_send(text, thread_ids=[thread_id.strip()])
        else:
            uid = ig.cl.user_id_from_username(_clean_username(username or ""))
            msg = ig.cl.direct_send(text, user_ids=[uid])
        return f"Message sent. ID: {msg.id}"
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_send_dm_photo(
    image_path_or_url: str,
    username: str | None = None,
    thread_id: str | None = None,
) -> str:
    """Send a photo via DM. Provide either username or thread_id."""
    if err := _require_login():
        return err
    if err := _dm_target_error(username, thread_id):
        return err
    local: str | None = None
    try:
        local = _download_if_url(image_path_or_url, ".jpg")
        if thread_id:
            msg = ig.cl.direct_send_photo(Path(local), thread_ids=[thread_id.strip()])
        else:
            uid = ig.cl.user_id_from_username(_clean_username(username or ""))
            msg = ig.cl.direct_send_photo(Path(local), user_ids=[uid])
        return f"Photo DM sent. ID: {msg.id}"
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)
    finally:
        if local:
            _cleanup(local, image_path_or_url)


@mcp.tool()
def instagram_send_dm_video(
    video_path_or_url: str,
    username: str | None = None,
    thread_id: str | None = None,
) -> str:
    """Send a video via DM. Provide either username or thread_id."""
    if err := _require_login():
        return err
    if err := _dm_target_error(username, thread_id):
        return err
    local: str | None = None
    try:
        local = _download_if_url(video_path_or_url, ".mp4")
        if thread_id:
            msg = ig.cl.direct_send_video(Path(local), thread_ids=[thread_id.strip()])
        else:
            uid = ig.cl.user_id_from_username(_clean_username(username or ""))
            msg = ig.cl.direct_send_video(Path(local), user_ids=[uid])
        return f"Video DM sent. ID: {msg.id}"
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)
    finally:
        if local:
            _cleanup(local, video_path_or_url)


@mcp.tool()
def instagram_mark_thread_seen(thread_id: str) -> str:
    """Mark a DM thread as seen/read."""
    if err := _require_login():
        return err
    try:
        tid = thread_id.strip()
        ig.cl.direct_send_seen(tid)
        return f"Thread {tid} marked as seen."
    except IndexError:
        return f"Error: Thread {thread_id.strip()} has no messages to mark as seen."
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


# ─────────────────────────────────────────────────────────────────────────────
# 9. SEARCH & EXPLORE
# ─────────────────────────────────────────────────────────────────────────────

@mcp.tool()
def instagram_search_users(query: str, count: int = 10) -> str:
    """Search for Instagram users by name or username."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(count, name="count"):
        return err
    try:
        results = ig.cl.search_users(query.strip())[:count]
        return _json([_fmt_user(u) for u in results])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_search_hashtag(hashtag: str, amount: int = 12) -> str:
    """Get recent posts for a hashtag. '#' prefix is stripped automatically."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    clean = _clean_hashtag(hashtag)
    if not clean:
        return "Error: Hashtag cannot be empty."
    try:
        medias = ig.cl.hashtag_medias_recent(clean, amount)
        return _json([_fmt_media(m) for m in medias])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_hashtag_top_posts(hashtag: str, amount: int = 9) -> str:
    """Get trending/top posts for a hashtag. '#' prefix is stripped automatically."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    clean = _clean_hashtag(hashtag)
    if not clean:
        return "Error: Hashtag cannot be empty."
    try:
        medias = ig.cl.hashtag_medias_top(clean, amount)
        return _json([_fmt_media(m) for m in medias])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_hashtag_info(hashtag: str) -> str:
    """Get information about a hashtag including total post count."""
    if err := _require_login():
        return err
    clean = _clean_hashtag(hashtag)
    if not clean:
        return "Error: Hashtag cannot be empty."
    try:
        info = ig.cl.hashtag_info(clean)
        return _json({"name": info.name, "media_count": info.media_count, "id": str(info.id)})
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_similar_accounts(username: str) -> str:
    """Find accounts similar to a given username (Instagram's 'suggested for you')."""
    if err := _require_login():
        return err
    try:
        uid = ig.cl.user_id_from_username(_clean_username(username))
        similar: Any
        if hasattr(ig.cl, "fbsearch_suggested_profiles"):
            try:
                similar = ig.cl.fbsearch_suggested_profiles(uid)
            except Exception:  # noqa: BLE001 — fall back to chaining endpoint
                raw = ig.cl.user_suggested_profiles(uid)
                similar = raw.get("users", []) if isinstance(raw, dict) else raw
        else:
            raw = ig.cl.user_suggested_profiles(uid)
            similar = raw.get("users", []) if isinstance(raw, dict) else raw
        return _json([_fmt_user(u) for u in (similar or [])])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "fetching similar accounts")


@mcp.tool()
def instagram_get_location_posts(location_name: str, amount: int = 12) -> str:
    """Get recent posts tagged at a specific location."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    try:
        results = _search_locations(location_name)
        if not results:
            return f"No location found for '{location_name}'"
        medias = ig.cl.location_medias_recent(results[0].pk, amount)
        return _json([_fmt_media(m) for m in medias])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


# ─────────────────────────────────────────────────────────────────────────────
# 10. NOTIFICATIONS & ACTIVITY
# ─────────────────────────────────────────────────────────────────────────────

@mcp.tool()
def instagram_get_notifications(amount: int = 20) -> str:
    """Get recent activity — likes, comments, follows, mentions, tags."""
    if err := _require_login():
        return err
    if err := _validate_positive_int(amount):
        return err
    try:
        activity = ig.cl.news_inbox_v1()
        counts = activity.get("counts") or {}
        stories = (activity.get("new_stories") or [])[:amount]
        items = [
            {
                "type": (s or {}).get("type"),
                "text": ((s or {}).get("args") or {}).get("text", ""),
                "timestamp": ((s or {}).get("args") or {}).get("timestamp"),
                "from": ((s or {}).get("args") or {}).get("profile_name"),
            }
            for s in stories
        ]
        return _json({"unread_counts": counts, "notifications": items})
    except Exception as e:  # noqa: BLE001
        return format_client_error(e)


@mcp.tool()
def instagram_get_pending_follow_requests() -> str:
    """Get pending follow requests for your account (relevant for private accounts)."""
    if err := _require_login():
        return err
    try:
        users = ig.cl.user_follow_requests()
        return _json([_fmt_user(u) for u in users])
    except Exception as e:  # noqa: BLE001
        return format_client_error(e, "fetching pending requests")


# ─────────────────────────────────────────────────────────────────────────────
# MAIN
# ─────────────────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    ig.ensure_initialized()
    mcp.run()
