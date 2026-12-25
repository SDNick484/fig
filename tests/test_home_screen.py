"""The home screen app: the manifest, the icons, and how they are served."""

import json
import re
import shutil
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from fig.app import create_app
from fig.config import Settings

WEB = Path(__file__).parents[1] / "web"
PUBLIC = WEB / "public"
ICONS = {
    "icon-192.png": 192,
    "icon-512.png": 512,
    "icon-maskable-512.png": 512,
    "apple-touch-icon.png": 180,
}
SERVED = {
    "manifest.webmanifest": "application/manifest+json",
    "icon.svg": "image/svg+xml",
    **dict.fromkeys(ICONS, "image/png"),
}


@pytest.fixture
def home(settings: Settings, tmp_path: Path) -> TestClient:
    """The app with a build that has the real public files."""
    build = tmp_path / "build"
    shutil.copytree(PUBLIC, build)
    (build / "index.html").write_text("shell")
    (build / "assets").mkdir()
    (build / "assets" / "cover-1a2b.svg").write_text("<svg/>")
    return TestClient(create_app(replace(settings, web_dir=build)))


@pytest.mark.parametrize(("name", "media_type"), SERVED.items())
def test_serves_the_manifest_and_the_icons(home: TestClient, name: str, media_type: str) -> None:
    response = home.get(f"/{name}")
    assert response.status_code == 200
    assert response.headers["content-type"].split(";")[0] == media_type
    # Their names stay the same from one build to the next.
    assert response.headers["cache-control"] == "no-cache"
    assert response.content == (PUBLIC / name).read_bytes()


def test_a_hashed_asset_may_be_kept(home: TestClient) -> None:
    assert "cache-control" not in home.get("/assets/cover-1a2b.svg").headers


@pytest.mark.parametrize(
    "path",
    [
        "/favicon.ico",
        "/apple-touch-icon-precomposed.png",
        "/icon-1024.png",
        "/assets/gone.svg",
        "/other.webmanifest",
    ],
)
def test_a_missing_icon_is_not_the_page(home: TestClient, path: str) -> None:
    response = home.get(path)
    assert response.status_code == 404
    assert "shell" not in response.text


def manifest() -> dict:
    return json.loads((PUBLIC / "manifest.webmanifest").read_text())


def test_the_manifest() -> None:
    data = manifest()
    assert data["name"] == data["short_name"] == "fig"
    # Relative to the manifest, so that they hold wherever the app is mounted.
    assert data["start_url"] == data["scope"] == "./"
    assert data["display"] == "standalone"
    colors = (WEB / "src" / "theme.css").read_text()
    assert data["theme_color"] in colors
    assert data["background_color"] in colors
    assert {(icon["src"], icon["sizes"], icon["purpose"]) for icon in data["icons"]} == {
        ("icon-192.png", "192x192", "any"),
        ("icon-512.png", "512x512", "any"),
        ("icon-maskable-512.png", "512x512", "maskable"),
    }
    assert all(icon["type"] == "image/png" for icon in data["icons"])


@pytest.mark.parametrize(("name", "size"), ICONS.items())
def test_icon_sizes(name: str, size: int) -> None:
    with Image.open(PUBLIC / name) as image:
        assert image.format == "PNG"
        assert image.size == (size, size)


def test_the_apple_icon_has_no_transparency() -> None:
    # iOS paints transparent pixels black.
    with Image.open(PUBLIC / "apple-touch-icon.png") as image:
        assert image.mode == "RGB"
        assert "transparency" not in image.info


def test_the_maskable_icon_keeps_its_art_in_the_safe_zone() -> None:
    # A launcher may cut away everything outside a circle with 40% of the width as radius.
    with Image.open(PUBLIC / "icon-maskable-512.png") as opened:
        image = opened.convert("RGBA")
    ground = image.getpixel((0, 0))
    assert ground[3] == 255
    outside = {
        image.getpixel((x, y))
        for y in range(512)
        for x in range(512)
        if (x + 0.5 - 256) ** 2 + (y + 0.5 - 256) ** 2 > 205**2
    }
    assert outside == {ground}


def test_the_page_names_files_that_exist() -> None:
    page = (WEB / "index.html").read_text()
    links = dict(re.findall(r'<link rel="([^"]+)" href="/([^"]+)"', page))
    assert links == {
        "manifest": "manifest.webmanifest",
        "icon": "icon.svg",
        "apple-touch-icon": "apple-touch-icon.png",
    }
    assert all((PUBLIC / name).is_file() for name in links.values())
    # Behind Cloudflare Access, a manifest asked for without cookies gets the login page.
    assert re.search(r'<link rel="manifest"[^>]* crossorigin="use-credentials"', page)
