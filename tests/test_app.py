import os
from dataclasses import replace
from pathlib import Path

import pytest
from fastapi import APIRouter, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from fig import __version__
from fig.api import registry as api_registry
from fig.app import create_app, create_app_from_env
from fig.config import Settings
from fig.errors import ApiError
from fig.jobs import registry as job_registry
from fig.providers import registry as provider_registry


@pytest.fixture
def web(tmp_path: Path) -> Path:
    build = tmp_path / "dist"
    (build / "assets").mkdir(parents=True)
    (build / "index.html").write_text("<!doctype html><title>shell</title>")
    (build / "assets" / "app.js").write_text("console.log(1)")
    (tmp_path / "secret.txt").write_text("outside the build")
    return build


def test_health(client: TestClient) -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json() == {"version": __version__, "database": "ok", "library": "ok"}


def test_health_with_a_missing_library(settings: Settings) -> None:
    client = TestClient(create_app(replace(settings, music_dir=settings.data_dir / "nowhere")))
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["library"] == "unavailable"


def test_health_with_an_unreadable_library(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def refuse(path: object) -> None:
        raise PermissionError(13, "Permission denied")

    monkeypatch.setattr(os, "scandir", refuse)
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["library"] == "unavailable"


@pytest.mark.parametrize("damage", ["garbage", "removed"])
def test_health_when_the_database_fails(
    client: TestClient, settings: Settings, damage: str
) -> None:
    for file in settings.data_dir.glob("fig.db*"):
        file.unlink()
    if damage == "garbage":
        (settings.data_dir / "fig.db").write_bytes(b"not a database" * 100)
    response = client.get("/api/health")
    assert response.status_code == 503
    assert response.json()["database"] == "error"


def test_empty_registries(settings: Settings, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_registry, "ROUTERS", [])
    monkeypatch.setattr(job_registry, "HANDLERS", {})
    monkeypatch.setattr(provider_registry, "PROVIDERS", [])
    assert job_registry.load_handlers() == {}
    assert provider_registry.load_providers() == []
    response = TestClient(create_app(settings)).get("/api/health")
    assert response.status_code == 404


def test_every_registered_entry_loads(app: FastAPI) -> None:
    routers = api_registry.load_routers()
    assert all(isinstance(router, APIRouter) for router in routers)
    paths = [
        route.path for router in routers for route in router.routes if isinstance(route, APIRoute)
    ]
    assert "/api/health" in paths
    assert all(path.startswith("/api/") for path in paths)
    job_registry.load_handlers()
    provider_registry.load_providers()


def test_registry_entry_of_the_wrong_type(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(api_registry, "ROUTERS", ["fig:__version__"])
    with pytest.raises(TypeError):
        api_registry.load_routers()
    monkeypatch.setattr(job_registry, "HANDLERS", {"scan": "fig:__version__"})
    with pytest.raises(TypeError):
        job_registry.load_handlers()


@pytest.mark.parametrize(
    "path", ["/api", "/api/", "/api/nothing", "/api/health/nothing", "/api/%2e%2e/index.html"]
)
def test_unknown_api_paths_are_json_404s(settings: Settings, web: Path, path: str) -> None:
    client = TestClient(create_app(replace(settings, web_dir=web)))
    response = client.get(path)
    assert response.status_code == 404
    assert response.json()["error"]["code"] == "not_found"


@pytest.mark.parametrize("path", ["/", "/some/page", "/index.html"])
def test_serves_the_frontend(settings: Settings, web: Path, path: str) -> None:
    client = TestClient(create_app(replace(settings, web_dir=web)))
    response = client.get(path)
    assert response.status_code == 200
    assert "shell" in response.text
    assert response.headers["cache-control"] == "no-cache"


def test_the_theme_script_is_revalidated(settings: Settings, web: Path) -> None:
    (web / "theme.js").write_text("//")
    client = TestClient(create_app(replace(settings, web_dir=web)))
    response = client.get("/theme.js")
    assert response.text == "//"
    assert response.headers["cache-control"] == "no-cache"
    assert response.headers["content-type"].startswith("text/javascript")


def test_serves_built_files(settings: Settings, web: Path) -> None:
    client = TestClient(create_app(replace(settings, web_dir=web)))
    assert client.get("/assets/app.js").text == "console.log(1)"
    assert client.head("/assets/app.js").status_code == 200


@pytest.mark.parametrize(
    "path", ["/%2e%2e/secret.txt", "/assets/%2e%2e/%2e%2e/secret.txt", "/a%00b", "/" + "a" * 500]
)
def test_never_leaves_the_build(settings: Settings, web: Path, path: str) -> None:
    client = TestClient(create_app(replace(settings, web_dir=web)))
    assert "outside" not in client.get(path).text


def test_without_a_build(client: TestClient, settings: Settings, tmp_path: Path) -> None:
    assert client.get("/").status_code == 404
    empty = TestClient(create_app(replace(settings, web_dir=tmp_path / "no-build")))
    assert empty.get("/").status_code == 404


def test_only_reads_are_served_the_frontend(settings: Settings, web: Path) -> None:
    headers = {"X-Requested-With": "XMLHttpRequest"}
    client = TestClient(create_app(replace(settings, web_dir=web)), headers=headers)
    assert client.post("/some/page").status_code == 404
    assert client.post("/api/health").status_code == 405
    assert client.post("/api/health").json()["error"]["code"] == "method_not_allowed"


def test_error_shape(app: FastAPI) -> None:
    router = APIRouter()

    @router.get("/api/test/refused")
    def refused() -> None:
        raise ApiError(409, "stale", "Changed elsewhere")

    @router.get("/api/test/number")
    def number(value: int) -> None: ...

    @router.get("/api/test/broken")
    def broken() -> None:
        raise RuntimeError("private detail")

    app.include_router(router)
    client = TestClient(app, raise_server_exceptions=False)

    response = client.get("/api/test/refused")
    assert response.status_code == 409
    assert response.json() == {"error": {"code": "stale", "message": "Changed elsewhere"}}

    response = client.get("/api/test/number?value=x")
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "bad_request"
    assert "value" in response.json()["error"]["message"]

    response = client.get("/api/test/broken")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal"
    assert "private" not in response.text


def test_no_api_docs_pages(client: TestClient) -> None:
    for path in ["/docs", "/redoc", "/openapi.json"]:
        assert client.get(path).status_code == 404


def test_settings_defaults() -> None:
    settings = Settings.from_env({})
    assert settings.music_dir == Path("/music")
    assert settings.data_dir == Path("/data")
    assert settings.allowed_hosts == ["localhost", "127.0.0.1"]
    assert settings.scan_interval_minutes == 30
    assert settings.transcode_cache_mb == 1024
    assert settings.providers_enabled is True
    assert settings.wiki_language == "en"
    assert settings.access_team_domain is None
    assert settings.access_audience is None
    assert settings.web_dir is not None
    assert settings.web_dir.parts[-2:] == ("web", "dist")


def test_settings_from_environment() -> None:
    settings = Settings.from_env(
        {
            "FIG_MUSIC_DIR": "/srv/music",
            "FIG_DATA_DIR": "/srv/data",
            "FIG_ALLOWED_HOSTS": "fig.example.com, 192.0.2.5 ,",
            "FIG_SCAN_INTERVAL_MINUTES": "5",
            "FIG_TRANSCODE_CACHE_MB": "64",
            "FIG_PROVIDERS_ENABLED": "False",
            "FIG_WIKI_LANGUAGE": "de",
            "FIG_ACCESS_TEAM_DOMAIN": "team.example.com",
            "FIG_ACCESS_AUDIENCE": "audience",
            "FIG_WEB_DIR": "/srv/web",
        }
    )
    assert settings == Settings(
        music_dir=Path("/srv/music"),
        data_dir=Path("/srv/data"),
        allowed_hosts=["fig.example.com", "192.0.2.5"],
        scan_interval_minutes=5,
        transcode_cache_mb=64,
        providers_enabled=False,
        wiki_language="de",
        access_team_domain="team.example.com",
        access_audience="audience",
        web_dir=Path("/srv/web"),
    )


def test_empty_variables_mean_unset() -> None:
    assert Settings.from_env({"FIG_ACCESS_AUDIENCE": "", "FIG_MUSIC_DIR": ""}) == (
        Settings.from_env({})
    )


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("FIG_SCAN_INTERVAL_MINUTES", "often"),
        ("FIG_SCAN_INTERVAL_MINUTES", "0"),
        ("FIG_TRANSCODE_CACHE_MB", "-1"),
        ("FIG_PROVIDERS_ENABLED", "maybe"),
    ],
)
def test_bad_settings_name_the_variable(name: str, value: str) -> None:
    with pytest.raises(ValueError, match=name):
        Settings.from_env({name: value})


def test_app_from_environment(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("FIG_DATA_DIR", str(tmp_path / "data"))
    app = create_app_from_env()
    assert app.state.settings.data_dir == tmp_path / "data"
    assert (tmp_path / "data" / "fig.db").exists()
