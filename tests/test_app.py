import io
import os
import subprocess
import sys
import zipfile

os.environ.update(
    GOOGLE_CLIENT_ID="id",
    GOOGLE_CLIENT_SECRET="not-a-real-secret",
    ALLOWED_EMAIL="Student@example.edu",
    VERCEL_PROJECT_PRODUCTION_URL="mcp.example.com",
    REDIS_URL="redis://localhost:6379",
)

import httpx2
import pytest
from fastmcp.server.auth.auth import AccessToken
from fastmcp.server.auth.providers.google import GoogleProvider

import app

# Shape taken from a real Classroom response
WORK = {
    "id": "1",
    "title": "Assignment 1",
    "description": "Submit by 17.12.2026",
    "dueDate": {"year": 2027, "month": 1, "day": 6},
    "dueTime": {"hours": 18, "minutes": 29},
    "materials": [
        {"driveFile": {"driveFile": {"id": "f1", "title": "a.pdf"}, "shareMode": "VIEW"}},
        {"link": {"url": "https://example.com"}},
    ],
}


def fake_google(monkeypatch, replies):
    calls = []

    async def google(url, **params):
        calls.append((url, params))
        reply = replies[len(calls) - 1]
        return httpx2.Response(200, **({"content": reply} if isinstance(reply, bytes) else {"json": reply}))

    monkeypatch.setattr(app, "google", google)
    return calls


@pytest.mark.parametrize(
    "email, ok", [("student@example.edu", True), ("other@example.edu", False), (None, False)]
)
async def test_only_allowed_email(monkeypatch, email, ok):
    async def load(self, token):
        return AccessToken(token="t", client_id="c", scopes=[], claims={"email": email})

    monkeypatch.setattr(GoogleProvider, "load_access_token", load)
    access = await app.auth.load_access_token("t")
    assert bool(access) is ok
    # a scope Google names differently must not block the sign-in
    assert not ok or access.scopes == app.auth.required_scopes


def test_due_date_is_ist_and_conflict_is_flagged():
    s = app.summary(WORK)
    assert s["due"] == "Wed 06 Jan 2027, 23:59 IST"
    assert "17.12.2026" in s["due_warning"]
    assert app.due_warning(WORK | {"description": "Submit by 6/1/2027"}) is None
    # 20:00 UTC is already the next day in IST
    assert app.due_ist(WORK | {"dueTime": {"hours": 20}}).day == 7
    assert app.summary({"id": "2"})["due"] is None


async def test_paging(monkeypatch):
    calls = fake_google(
        monkeypatch, [{"courses": [{"id": "1"}], "nextPageToken": "n"}, {"courses": [{"id": "2"}]}]
    )
    assert [c["id"] for c in await app.list_courses()] == ["1", "2"]
    assert calls[1][1]["pageToken"] == "n"


async def test_get_coursework(monkeypatch):
    fake_google(monkeypatch, [WORK])
    work = await app.get_coursework("c", "1")
    assert work["attachments"] == [
        {"file_id": "f1", "title": "a.pdf", "link": None},
        {"url": "https://example.com"},
    ]


async def test_pptx_slides_in_order_and_chunked(monkeypatch):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        for n, text in ((10, "ten"), (2, "two")):
            z.writestr(f"ppt/slides/slide{n}.xml", f'<s xmlns:a="x"><a:p><a:t>{text}</a:t></a:p></s>')
    meta = {"name": "x.pptx", "mimeType": app.OFFICE + "presentationml.presentation"}
    monkeypatch.setattr(app, "CHUNK", 4)
    fake_google(monkeypatch, [meta, buf.getvalue()] * 2)
    first = await app.read_attachment("f")
    second = await app.read_attachment("f", first["next_offset"])
    assert first["text"] + second["text"] == "two\n\nten"[:8]


async def test_unreadable_file_gives_link(monkeypatch):
    meta = {"name": "x.pdf", "mimeType": "application/pdf", "webViewLink": "L"}
    fake_google(monkeypatch, [meta, b"junk"])
    result = await app.read_attachment("f")
    assert result["link"] == "L" and "Could not read" in result["note"]


def test_blank_allowed_email_stops_the_server():
    env = {**os.environ, "ALLOWED_EMAIL": " "}
    run = subprocess.run([sys.executable, "-c", "import app"], env=env, capture_output=True, text=True)
    assert run.returncode != 0 and "ALLOWED_EMAIL must be" in run.stderr
