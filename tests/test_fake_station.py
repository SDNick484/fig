"""The server of the browser smoke test has radio on, and nothing may leave the machine."""

import subprocess
import sys
import threading
from dataclasses import replace
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from fig.providers import service
from scripts import fake_station

ROOT = Path(__file__).parents[1]


@pytest.fixture
def client(settings, monkeypatch):
    # Put back after the test: build_app replaces it.
    monkeypatch.setattr(service, "network_transport", service.network_transport)
    station = fake_station.Station(fake_station.make_sound())
    threading.Thread(target=station.serve_forever, daemon=True).start()
    app = fake_station.build_app(replace(settings, providers_enabled=True), station.port)
    with TestClient(app) as client:
        client.headers["X-Requested-With"] = "XMLHttpRequest"
        yield client
    station.shutdown()
    station.server_close()


def add(client, address):
    return client.post("/api/radio/stations", json={"address": address})


def test_the_made_up_station_can_be_added(client):
    answer = add(client, "http://radio.example.com/live")
    assert answer.status_code == 201
    assert answer.json() | {"id": 0} == {
        "id": 0,
        "name": "Example Jazz",
        "kind": "mp3",
        "bitrate": 128,
    }


@pytest.mark.parametrize(
    "address", ["http://other.example.com/", "http://1.1.1.1:8000/", "https://radio.example.com/"]
)
def test_no_other_station_is_reached(client, address):
    assert add(client, address).status_code == 502


def test_every_provider_is_off_and_refuses(client):
    providers = client.app.state.providers
    with pytest.raises(Exception, match="turned off"):
        providers.http("any").get("https://example.com/")
    with pytest.raises(Exception, match="nothing leaves"):
        service.network_transport().handle_request(httpx.Request("GET", "https://example.com/"))
    answer = client.get("/api/radio/search", params={"q": "jazz"})
    assert answer.status_code >= 500


def test_sockets_stay_on_the_loopback():
    # In a process of its own, as it cannot be taken back.
    code = """
import socket
from scripts.fake_station import keep_to_this_machine
keep_to_this_machine()
for attempt in (
    lambda: socket.socket().connect(("192.0.2.1", 80)),
    lambda: socket.socket().connect_ex(("192.0.2.1", 80)),
    lambda: socket.create_connection(("example.com", 80)),
    lambda: socket.getaddrinfo("example.com", 80),
):
    try:
        attempt()
    except (ConnectionRefusedError, socket.gaierror) as error:
        assert "this server" in str(error)
    else:
        raise AssertionError("it was not refused")
with socket.create_server(("127.0.0.1", 0)) as server:
    socket.create_connection(server.getsockname()).close()
"""
    subprocess.run([sys.executable, "-c", code], cwd=ROOT, check=True, timeout=60)
