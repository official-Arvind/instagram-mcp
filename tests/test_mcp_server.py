"""Unit tests for instagram_mcp_server.mcp_server tools and helpers (fully offline)."""

from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from instagram_mcp_server import __version__
from instagram_mcp_server import mcp_server as srv


def _make_user(pk: str = "1", username: str = "alice", full_name: str = "Alice"):
    return SimpleNamespace(
        pk=pk,
        username=username,
        full_name=full_name,
        is_private=False,
        is_verified=True,
        biography="bio",
        external_url="https://example.com",
        follower_count=10,
        following_count=5,
        media_count=3,
        is_business=False,
        profile_pic_url=None,
        category=None,
    )


def _make_media(
    pk: str = "123456",
    code: str = "ABC123",
    media_type: int = 1,
    product_type: str = "feed",
    caption_text: str = "hello",
    usertags=None,
    location=None,
    comments_disabled: bool = False,
):
    return SimpleNamespace(
        pk=pk,
        code=code,
        media_type=media_type,
        product_type=product_type,
        caption_text=caption_text,
        like_count=42,
        comment_count=7,
        taken_at=datetime(2026, 1, 1, 12, 0, tzinfo=timezone.utc),
        user=SimpleNamespace(username="alice"),
        usertags=usertags or [],
        location=location,
        comments_disabled=comments_disabled,
    )


@pytest.fixture
def logged_in_client(monkeypatch):
    mock_cl = MagicMock()
    mock_cl.user_id = "999"
    mock_cl.username = "me"
    mock_cl._medias_cache = {}
    mock_cl.media_pk.side_effect = lambda val: str(val).split("_")[0]
    mock_cl.media_id.side_effect = lambda val: f"{str(val).split('_')[0]}_999"
    mock_cl.location_build.return_value = ""
    mock_cl.with_default_data.side_effect = lambda d: d
    mock_cl.with_action_data.side_effect = lambda d: d

    monkeypatch.setattr(srv.ig, "cl", mock_cl)
    monkeypatch.setattr(srv.ig, "_initialized", True)
    return mock_cl


def test_import_has_no_network_side_effect_and_cli_version():
    proc = subprocess.run(
        [sys.executable, "-m", "instagram_mcp_server", "--version"],
        check=True,
        capture_output=True,
        text=True,
    )
    assert __version__ in proc.stdout


def test_all_68_tools_registered_and_documented():
    tools = asyncio.run(srv.mcp.list_tools())
    names = [t.name for t in tools]
    assert len(names) == 68
    assert len(names) == len(set(names))

    readme = Path(__file__).resolve().parent.parent.joinpath("README.md").read_text(encoding="utf-8")
    missing = [name for name in names if name not in readme]
    assert missing == [], f"Tools missing from README.md: {missing}"


def test_build_caption():
    assert srv._build_caption("Hello", "#ai, python", "@nasa, google") == (
        "Hello\n\n@nasa @google\n\n#ai #python"
    )
    assert srv._build_caption("  ", " , ", " , ") == ""


def test_media_pk_from_input_handles_urls_and_ids(logged_in_client):
    logged_in_client.media_pk_from_url.return_value = "321654987"
    assert srv._media_pk_from_input("https://www.instagram.com/p/CxYz123/") == "321654987"

    logged_in_client.media_pk_from_url.side_effect = RuntimeError("parse error")
    logged_in_client.media_pk_from_code.return_value = "777888999"
    assert srv._media_pk_from_input("https://www.instagram.com/reel/AbCdEf/") == "777888999"

    assert srv._media_pk_from_input("12345_67890") == "12345"
    with pytest.raises(ValueError):
        srv._media_pk_from_input("not-a-valid-id")


def test_download_if_url_validates_scheme_and_cleans_up_on_error(monkeypatch, tmp_path):
    with pytest.raises(ValueError, match="Unsupported URI scheme"):
        srv._download_if_url("file:///etc/passwd")

    with pytest.raises(FileNotFoundError):
        srv._download_if_url(str(tmp_path / "missing.jpg"))

    created: list[Path] = []
    orig_mkstemp = srv.tempfile.mkstemp

    def tracking_mkstemp(*args, **kwargs):
        fd, path = orig_mkstemp(*args, **kwargs)
        created.append(Path(path))
        return fd, path

    monkeypatch.setattr(srv.tempfile, "mkstemp", tracking_mkstemp)

    class BrokenResponse:
        headers = {"Content-Type": "image/png"}

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def raise_for_status(self):
            return None

        def iter_content(self, chunk_size=8192):
            yield b"partial"
            raise RuntimeError("connection dropped")

    monkeypatch.setattr(srv.requests, "get", lambda *a, **k: BrokenResponse())
    with pytest.raises(RuntimeError, match="connection dropped"):
        srv._download_if_url("https://example.com/photo.png")

    assert created and not created[0].exists()


def test_require_login_does_not_call_remote_verify(monkeypatch):
    mock_cl = MagicMock()
    mock_cl.user_id = "123"
    monkeypatch.setattr(srv.ig, "cl", mock_cl)
    monkeypatch.setattr(srv.ig, "_initialized", True)

    assert srv._require_login() is None
    mock_cl.get_timeline_feed.assert_not_called()


def test_post_photo_wires_hide_likes_alt_text_location_and_disable_comments(
    logged_in_client, tmp_path
):
    img = tmp_path / "photo.jpg"
    img.write_bytes(b"fake")
    loc = SimpleNamespace(pk=42, name="Mumbai")
    logged_in_client.location_search_name.return_value = [loc]
    logged_in_client.user_info_by_username.return_value = _make_user("55", "bob")
    logged_in_client.photo_upload.return_value = _make_media(comments_disabled=False)

    out = json.loads(
        srv.instagram_post_photo(
            image_path_or_url=str(img),
            caption="Sunset",
            hashtags="travel, #india",
            mentions="bob",
            tag_users_in_photo="@bob",
            location_name="Mumbai",
            alt_text="Orange sunset over sea",
            disable_comments=True,
            hide_likes=True,
        )
    )
    assert out["status"] == "success"
    assert out["location"] == "Mumbai"
    assert out["tagged_users"] == ["bob"]
    assert out["hide_likes_requested"] is True
    assert out["alt_text_requested"] == "Orange sunset over sea"

    _, kwargs = logged_in_client.photo_upload.call_args
    assert kwargs["location"] is loc
    assert kwargs["extra_data"] == {
        "disable_comments": 1,
        "like_and_view_counts_disabled": 1,
        "custom_accessibility_caption": "Orange sunset over sea",
    }
    logged_in_client.private_request.assert_called_once()


def test_post_album_validates_item_count(logged_in_client, tmp_path):
    img = tmp_path / "a.jpg"
    img.write_bytes(b"x")
    assert "at least 2" in srv.instagram_post_album([str(img)], "one")
    assert "at most 10" in srv.instagram_post_album([str(img)] * 11, "too many")


def test_post_video_wires_alt_text(logged_in_client, tmp_path):
    vid = tmp_path / "v.mp4"
    vid.write_bytes(b"mp4")
    logged_in_client.video_upload.return_value = _make_media(media_type=2)

    out = json.loads(srv.instagram_post_video(str(vid), "Clip", alt_text="Demo video"))
    assert out["status"] == "success"
    assert out["alt_text_requested"] == "Demo video"
    _, kwargs = logged_in_client.video_upload.call_args
    assert kwargs["extra_data"] == {"custom_accessibility_caption": "Demo video"}


def test_stories_pass_close_friends_audience(logged_in_client, tmp_path):
    from instagrapi.types import Hashtag, Location, User

    img = tmp_path / "s.jpg"
    vid = tmp_path / "s.mp4"
    img.write_bytes(b"img")
    vid.write_bytes(b"vid")
    logged_in_client.user_info_by_username.return_value = User(
        pk="55",
        username="bob",
        full_name="Bob",
        is_private=False,
        profile_pic_url="https://example.com/bob.jpg",
        is_verified=False,
        media_count=1,
        follower_count=2,
        following_count=3,
        biography="",
        is_business=False,
    )
    logged_in_client.hashtag_info.return_value = Hashtag(id="10", name="python", media_count=100)
    logged_in_client.location_search_name.return_value = [Location(pk=7, name="Delhi")]
    logged_in_client.photo_upload_to_story.return_value = SimpleNamespace(pk="11")
    logged_in_client.video_upload_to_story.return_value = SimpleNamespace(pk="12")

    p_out = json.loads(
        srv.instagram_post_photo_story(
            str(img),
            mentions="@bob",
            hashtags="#python",
            location_name="Delhi",
            link_url="https://example.com",
            close_friends_only=True,
        )
    )
    v_out = json.loads(srv.instagram_post_video_story(str(vid), close_friends_only=True))
    assert p_out["close_friends_only"] is True
    assert p_out["stickers"] == {
        "mentions": ["bob"],
        "hashtags": ["python"],
        "location": "Delhi",
        "link": "https://example.com",
    }
    assert "warnings" not in p_out
    assert v_out["close_friends_only"] is True
    assert logged_in_client.photo_upload_to_story.call_args.kwargs["extra_data"] == {
        "audience": "besties"
    }
    assert logged_in_client.video_upload_to_story.call_args.kwargs["extra_data"] == {
        "audience": "besties"
    }


def test_tag_users_and_alt_text_use_edit_media(logged_in_client):
    logged_in_client.user_info_by_username.return_value = _make_user("55", "bob")
    logged_in_client.media_info.return_value = _make_media(caption_text="keep me")

    tag_out = json.loads(srv.instagram_tag_users_in_post("123456", "@bob"))
    assert tag_out == {"status": "success", "media_id": "123456", "tagged_users": ["bob"]}
    logged_in_client.media_edit.assert_called_once()
    assert logged_in_client.media_edit.call_args.kwargs["caption"] == "keep me"

    alt_out = json.loads(srv.instagram_set_post_alt_text("123456", "A sunny beach"))
    assert alt_out["status"] == "success"
    endpoint, payload = logged_in_client.private_request.call_args.args
    assert endpoint == "media/123456_999/edit_media/"
    assert payload["custom_accessibility_caption"] == "A sunny beach"
    assert payload["caption_text"] == "keep me"


def test_delete_story_uses_story_delete(logged_in_client):
    assert srv.instagram_delete_story("987654") == "Story 987654 deleted."
    logged_in_client.story_delete.assert_called_once_with("987654")


def test_get_saved_posts_picks_all_media_auto_collection(logged_in_client):
    cols = [
        SimpleNamespace(id="1", name="Memes", type="MEDIA"),
        SimpleNamespace(id="2", name="All Posts", type="ALL_MEDIA_AUTO_COLLECTION"),
    ]
    logged_in_client.collections.return_value = cols
    logged_in_client.collection_medias.return_value = [_make_media(pk="5")]

    out = json.loads(srv.instagram_get_saved_posts(amount=10))
    assert out[0]["id"] == "5"
    logged_in_client.collection_medias.assert_called_once_with("2", amount=10)


def test_download_post_handles_album_video_and_photo(logged_in_client, tmp_path):
    logged_in_client.media_info.return_value = _make_media(media_type=8)
    logged_in_client.album_download.return_value = [tmp_path / "1.jpg", tmp_path / "2.jpg"]
    album_out = json.loads(srv.instagram_download_post("123", save_dir=str(tmp_path)))
    assert len(album_out["paths"]) == 2
    logged_in_client.album_download.assert_called_once()

    logged_in_client.media_info.return_value = _make_media(media_type=2)
    logged_in_client.video_download.return_value = tmp_path / "v.mp4"
    video_out = json.loads(srv.instagram_download_post("123", save_dir=str(tmp_path)))
    assert video_out["paths"] == [str(tmp_path / "v.mp4")]

    logged_in_client.media_info.return_value = _make_media(media_type=1)
    logged_in_client.photo_download.return_value = tmp_path / "p.jpg"
    photo_out = json.loads(srv.instagram_download_post("123", save_dir=str(tmp_path)))
    assert photo_out["paths"] == [str(tmp_path / "p.jpg")]


def test_direct_messages_passes_amount_and_handles_none_timestamps(logged_in_client):
    m1 = SimpleNamespace(id="1", user_id="1", item_type="text", text="a", timestamp=None)
    m2 = SimpleNamespace(id="2", user_id="1", item_type="text", text="b", timestamp=None)
    m3 = SimpleNamespace(
        id="3",
        user_id="2",
        item_type="text",
        text="c",
        timestamp=datetime(2026, 2, 1, 0, 0, tzinfo=timezone.utc),
    )
    logged_in_client.direct_thread.return_value = SimpleNamespace(messages=[m3, m1, m2])

    out = json.loads(srv.instagram_get_direct_messages("thread1", amount=25))
    logged_in_client.direct_thread.assert_called_once_with("thread1", amount=25)
    assert [m["id"] for m in out][-1] == "3"


def test_send_dm_rejects_both_targets_and_strips_at(logged_in_client):
    assert "not both" in srv.instagram_send_direct_message("hi", username="a", thread_id="1")
    logged_in_client.user_id_from_username.return_value = "55"
    logged_in_client.direct_send.return_value = SimpleNamespace(id="msg1")
    assert "msg1" in srv.instagram_send_direct_message("hi", username="@bob")
    logged_in_client.user_id_from_username.assert_called_once_with("bob")


def test_similar_accounts_uses_fbsearch_and_dict_fallback(logged_in_client):
    logged_in_client.user_id_from_username.return_value = "10"
    logged_in_client.fbsearch_suggested_profiles.return_value = [_make_user("2", "bob")]
    out = json.loads(srv.instagram_get_similar_accounts("@alice"))
    assert out[0]["username"] == "bob"

    logged_in_client.fbsearch_suggested_profiles.side_effect = RuntimeError("fail")
    logged_in_client.user_suggested_profiles.return_value = {
        "users": [{"pk": 3, "username": "carol", "full_name": "Carol", "is_private": False, "is_verified": False}]
    }
    fallback_out = json.loads(srv.instagram_get_similar_accounts("alice"))
    assert fallback_out[0]["username"] == "carol"


def test_location_posts_uses_location_search_name(logged_in_client):
    logged_in_client.location_search_name.return_value = [SimpleNamespace(pk=77, name="Tokyo")]
    logged_in_client.location_medias_recent.return_value = [_make_media(pk="9")]

    out = json.loads(srv.instagram_get_location_posts("Tokyo", amount=5))
    assert out[0]["id"] == "9"
    logged_in_client.location_search_name.assert_called_once_with("Tokyo")
    logged_in_client.location_medias_recent.assert_called_once_with(77, 5)


def test_timeline_notifications_and_input_guards(logged_in_client):
    logged_in_client.get_timeline_feed.return_value = {
        "feed_items": [
            {"media_or_ad": {"code": None}},  # ad / missing code skipped
            {
                "media_or_ad": {
                    "pk": "10",
                    "code": "XYZ",
                    "product_type": "clips",
                    "user": None,
                    "caption": None,
                    "like_count": 3,
                    "comment_count": 1,
                }
            },
        ]
    }
    tl = json.loads(srv.instagram_get_timeline_feed(amount=5))
    assert len(tl) == 1
    assert tl[0]["url"] == "https://www.instagram.com/reel/XYZ/"
    assert tl[0]["user"] == ""

    logged_in_client.news_inbox_v1.return_value = {
        "counts": {"likes": 1},
        "new_stories": [{"type": 1, "args": None}],
    }
    notes = json.loads(srv.instagram_get_notifications(amount=5))
    assert notes["notifications"][0]["text"] == ""

    assert "at least 1" in srv.instagram_get_followers(amount=0)
    assert "at least 1" in srv.instagram_search_users("ai", count=0)
    assert "numeric ID" in srv.instagram_like_comment("abc")
    assert "cannot be empty" in srv.instagram_get_hashtag_info("###")
    logged_in_client.direct_send_seen.side_effect = IndexError("empty")
    assert "no messages" in srv.instagram_mark_thread_seen("t1")


def test_profile_edit_allows_clearing_fields(logged_in_client):
    logged_in_client.user_info.return_value = _make_user("999", "me", "Old Name")
    assert srv.instagram_edit_profile(full_name="", biography=None, external_url="") == (
        "Profile updated successfully."
    )
    logged_in_client.account_edit.assert_called_once_with(
        full_name="",
        biography="bio",
        external_url="",
    )
