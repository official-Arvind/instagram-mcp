"""
Manual live smoke test for posting a photo with an active Instagram session.

Usage:
    export INSTAGRAM_SESSION_ID="your_sessionid_cookie"
    python live_test.py [path/to/image.png]
"""

import os
import sys

CAPTION = """🤖 AI just took the wheel 🚀

This post was created using the Instagram Control MCP Server — built with Python, instagrapi & fastmcp.

#AI #MCP #ModelContextProtocol #AIAutomation #Python #Instagrapi"""


def main() -> None:
    session_id = os.environ.get("INSTAGRAM_SESSION_ID", "").strip()
    if not session_id:
        print(
            "Error: INSTAGRAM_SESSION_ID environment variable is not set.\n"
            "Export your sessionid cookie before running this manual smoke test:\n"
            "  export INSTAGRAM_SESSION_ID='<your-sessionid>'",
            file=sys.stderr,
        )
        sys.exit(1)

    image_path = (
        sys.argv[1]
        if len(sys.argv) > 1
        else os.path.join(os.path.dirname(os.path.abspath(__file__)), "test_post.png")
    )
    if not os.path.exists(image_path):
        print(f"Error: Image not found at {image_path}", file=sys.stderr)
        sys.exit(1)

    from instagram_mcp_server.instagram_client import InstagramClientWrapper

    wrapper = InstagramClientWrapper()
    result = wrapper.login_with_sessionid(username="", session_id=session_id)
    if result.get("status") != "success":
        print(f"Login failed: {result.get('message')}", file=sys.stderr)
        sys.exit(1)

    user = wrapper.cl.user_info(wrapper.cl.user_id)
    print(f"Logged in as: @{user.username} ({user.full_name})", file=sys.stderr)
    print(
        f"Followers: {user.follower_count} | Following: {user.following_count} | "
        f"Posts: {user.media_count}",
        file=sys.stderr,
    )

    print(f"Uploading photo from: {image_path}", file=sys.stderr)
    media = wrapper.cl.photo_upload(image_path, CAPTION)
    post_url = f"https://www.instagram.com/p/{media.code}/"
    print(f"SUCCESS! Posted media ID: {media.pk}", file=sys.stderr)
    print(f"POSTED: {post_url}")


if __name__ == "__main__":
    main()
