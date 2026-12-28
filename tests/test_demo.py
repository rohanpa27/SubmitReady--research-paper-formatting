"""The demo's in-process bridge, run under ordinary Python."""
import zipfile
from urllib.parse import urlencode

from demo import bridge
from scripts import build_demo


def csrf():
    return bridge.cookies["sr_csrf"]


def post(url, **fields):
    return bridge.handle("POST", url, urlencode({"csrf": csrf(), **fields}).encode(), "application/x-www-form-urlencoded")


def multipart(data: bytes):
    parts = [f'--B\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
             for k, v in (("csrf", csrf()), ("journal", "plos-one"))]
    parts.append(b'--B\r\nContent-Disposition: form-data; name="manuscript"; filename="p.docx"\r\n\r\n' + data + b"\r\n--B--\r\n")
    return b"".join(parts), "multipart/form-data; boundary=B"


def test_whole_journey_without_a_server():
    bridge.cookies.clear()
    bridge.start()
    assert bridge.handle("GET", "/")[0] == 200
    body, content_type = multipart(bridge.sample_paper())
    status, headers, _ = bridge.handle("POST", "/check", memoryview(body), content_type)  # what the browser passes
    assert status == 303
    job = headers["location"]
    assert b"Readiness report" in bridge.handle("GET", job)[2]
    bridge.demo_account("pro")
    assert b"Create formatted copy" in bridge.handle("GET", job)[2]
    assert post(f"{job}/format", extras="1")[0] == 303
    status, headers, body = bridge.handle("GET", f"{job}/download")
    assert status == 200 and body.startswith(b"PK") and "attachment" in headers["content-disposition"]
    assert bridge.handle("GET", "/admin")[0] == 404
    bridge.demo_account("admin")
    assert bridge.handle("GET", "/admin")[0] == 200


def test_bundle_leaves_out_private_files():
    names = zipfile.ZipFile(build_demo.build() / "app.zip").namelist()
    assert "app/main.py" in names and "bridge.py" in names
    assert not any(n.startswith(("docs/", "tests/")) or n.endswith((".env", ".db")) for n in names)
