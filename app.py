"""Read-only MCP server for one student's Google Classroom."""

import io
import logging
import os
import re
import zipfile
from datetime import datetime, timedelta, timezone
from typing import Annotated
from xml.etree import ElementTree

import httpx2
from fastmcp import FastMCP
from fastmcp.exceptions import ToolError
from fastmcp.server.auth.providers.google import GoogleProvider
from fastmcp.server.dependencies import get_access_token
from fastmcp.utilities.logging import get_logger
from key_value.aio.stores.redis import RedisStore
from key_value.aio.wrappers.encryption import FernetEncryptionWrapper
from pydantic import Field
from pypdf import PdfReader

CLASSROOM = "https://classroom.googleapis.com/v1"
DRIVE = "https://www.googleapis.com/drive/v3/files"
SCOPE = "https://www.googleapis.com/auth/"
IST = timezone(timedelta(hours=5, minutes=30))
CHUNK = 50_000  # characters; Claude rejects tool results over ~150,000


logger = get_logger(__name__)
# FastMCP only says why it refused a Google token at debug level.
logging.getLogger(GoogleProvider.__module__).setLevel(logging.DEBUG)


class OneUserGoogle(GoogleProvider):
    """Google sign-in that only accepts ALLOWED_EMAIL."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        # Google may grant a scope under another name, and FastMCP compares names exactly.
        # Google enforces scopes on every API call, so a missing one shows up as a tool error.
        self._token_validator.required_scopes = []

    async def load_access_token(self, token):
        access = await super().load_access_token(token)
        if not access:
            return None
        email = access.claims.get("email")
        if not email or email.lower() != ALLOWED_EMAIL:
            logger.warning("Refused: signed in as %s, which is not ALLOWED_EMAIL", email)
            return None
        missing = set(self.required_scopes) - set(access.scopes)
        if missing:
            logger.warning("Scopes not granted by name: %s; granted: %s", missing, access.scopes)
        return access.model_copy(update={"scopes": self.required_scopes})


SECRET = os.environ["GOOGLE_CLIENT_SECRET"]
ALLOWED_EMAIL = os.environ["ALLOWED_EMAIL"].strip().lower()
if "@" not in ALLOWED_EMAIL:
    raise RuntimeError("ALLOWED_EMAIL must be the full email address of the account to let in")

auth = OneUserGoogle(
    client_id=os.environ["GOOGLE_CLIENT_ID"],
    client_secret=SECRET,
    base_url="https://" + os.environ["VERCEL_PROJECT_PRODUCTION_URL"],
    required_scopes=[
        "openid",
        SCOPE + "userinfo.email",
        SCOPE + "classroom.courses.readonly",
        # Google's own name for coursework.me.readonly
        SCOPE + "classroom.student-submissions.me.readonly",
        SCOPE + "classroom.courseworkmaterials.readonly",
        SCOPE + "drive.readonly",
    ],
    allowed_client_redirect_uris=[
        "https://claude.ai/api/mcp/auth_callback",
        "http://localhost:*/callback",  # Claude Code
        "http://127.0.0.1:*/callback",
    ],
    client_storage=FernetEncryptionWrapper(
        RedisStore(url=os.environ["REDIS_URL"]),
        source_material=SECRET,
        salt="classroom-mcp",
    ),
)

mcp = FastMCP("Google Classroom", auth=auth)
READ_ONLY = {"readOnlyHint": True}
Id = Annotated[str, Field(pattern=r"^[\w-]+$")]


async def google(url: str, **params) -> httpx2.Response:
    async with httpx2.AsyncClient(timeout=60, follow_redirects=True) as client:
        response = await client.get(
            url,
            params=params,
            headers={"Authorization": f"Bearer {get_access_token().token}"},
        )
    if response.is_error:
        raise ToolError(f"Google returned {response.status_code}: {response.text[:300]}")
    return response


async def fetch_all(path: str, key: str, **params) -> list[dict]:
    items = []
    while True:
        page = (await google(f"{CLASSROOM}/{path}", **params)).json()
        items += page.get(key, [])
        if not page.get("nextPageToken"):
            return items
        params["pageToken"] = page["nextPageToken"]


def due_ist(work: dict) -> datetime | None:
    if "dueDate" not in work:
        return None
    d, t = work["dueDate"], work.get("dueTime", {})
    utc = datetime(
        d["year"], d["month"], d["day"], t.get("hours", 0), t.get("minutes", 0), tzinfo=timezone.utc
    )
    return utc.astimezone(IST)


def due_warning(work: dict) -> str | None:
    """Flag a numeric day-first date in the text that isn't the official due date."""
    due = due_ist(work)
    text = f"{work.get('title', '')} {work.get('description', '')}"
    dates = re.findall(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", text)
    if not due or not dates or (due.day, due.month, due.year) in [tuple(map(int, d)) for d in dates]:
        return None
    found = ", ".join(".".join(d) for d in dates)
    return f"The text mentions {found}, but the official due date is {due:%d.%m.%Y}. Check with the teacher."


def summary(work: dict) -> dict:
    due = due_ist(work)
    return {
        "id": work["id"],
        "title": work.get("title"),
        "due": due and f"{due:%a %d %b %Y, %H:%M} IST",
        "due_warning": due_warning(work),
        "posted": work.get("creationTime"),
        "link": work.get("alternateLink"),
    }


def attachment(material: dict) -> dict:
    if "driveFile" in material:
        file = material["driveFile"]["driveFile"]
        return {"file_id": file["id"], "title": file.get("title"), "link": file.get("alternateLink")}
    # links, YouTube videos and forms
    return next(iter(material.values()))


@mcp.tool(annotations=READ_ONLY)
async def list_courses() -> list[dict]:
    """List the student's active Google Classroom courses."""
    courses = await fetch_all("courses", "courses", courseStates="ACTIVE")
    return [{k: c.get(k) for k in ("id", "name", "section", "alternateLink")} for c in courses]


@mcp.tool(annotations=READ_ONLY)
async def list_coursework(course_id: Id) -> dict:
    """List a course's assignments (with due dates in IST) and its posted materials."""
    work = await fetch_all(f"courses/{course_id}/courseWork", "courseWork")
    materials = await fetch_all(f"courses/{course_id}/courseWorkMaterials", "courseWorkMaterial")
    return {"assignments": [summary(w) for w in work], "materials": [summary(m) for m in materials]}


@mcp.tool(annotations=READ_ONLY)
async def get_coursework(course_id: Id, coursework_id: Id, is_material: bool = False) -> dict:
    """Get the full description and attachments. Set is_material for items listed under materials."""
    kind = "courseWorkMaterials" if is_material else "courseWork"
    work = (await google(f"{CLASSROOM}/courses/{course_id}/{kind}/{coursework_id}")).json()
    return summary(work) | {
        "description": work.get("description"),
        "max_points": work.get("maxPoints"),
        "attachments": [attachment(m) for m in work.get("materials", [])],
    }


def office_text(data: bytes, parts: str) -> str:
    """Text of the DOCX/PPTX parts matching a regex, one line per paragraph."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = [n for n in z.namelist() if re.fullmatch(parts, n)]
        names.sort(key=lambda n: [int(x) for x in re.findall(r"\d+", n)])
        return "\n\n".join(
            "\n".join(
                "".join(t.text or "" for t in p.iter() if t.tag.endswith("}t"))
                for p in ElementTree.fromstring(z.read(n)).iter()
                if p.tag.endswith("}p")
            )
            for n in names
        )


OFFICE = "application/vnd.openxmlformats-officedocument."
READERS = {
    "application/pdf": lambda data: "\n\n".join(
        p.extract_text() for p in PdfReader(io.BytesIO(data)).pages
    ),
    OFFICE + "wordprocessingml.document": lambda data: office_text(data, r"word/document\.xml"),
    OFFICE + "presentationml.presentation": lambda data: office_text(data, r"ppt/slides/slide\d+\.xml"),
}
GOOGLE_NATIVE = {
    "application/vnd.google-apps.document",
    "application/vnd.google-apps.presentation",
}


@mcp.tool(annotations=READ_ONLY)
async def read_attachment(file_id: Id, offset: Annotated[int, Field(ge=0)] = 0) -> dict:
    """Read the text of a PDF, DOCX, PPTX, Google Doc or Google Slides attachment.

    Long files come in parts: call again with offset set to next_offset.
    """
    url = f"{DRIVE}/{file_id}"
    meta = (
        await google(url, fields="name,mimeType,webViewLink", supportsAllDrives="true")
    ).json()
    result = {"name": meta["name"], "link": meta.get("webViewLink")}
    mime = meta["mimeType"]
    if mime in GOOGLE_NATIVE:
        text = (await google(f"{url}/export", mimeType="text/plain")).content.decode("utf-8-sig")
    elif mime in READERS:
        data = (await google(url, alt="media", supportsAllDrives="true")).content
        try:
            text = READERS[mime](data)
        except Exception as e:
            return result | {"note": f"Could not read this file ({e}). Open the link instead."}
    else:
        return result | {"note": f"Can't read {mime} files. Open the link instead."}
    if not text.strip():
        return result | {"note": "No text found, probably a scan or images. Open the link instead."}
    end = offset + CHUNK
    return result | {
        "text": text[offset:end],
        "next_offset": end if end < len(text) else None,
    }


# Stateless: Vercel may send each request to a different instance.
app = mcp.http_app(stateless_http=True, json_response=True)
