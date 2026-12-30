# Classroom MCP: design

Approved 2026-12-29.

## Why
Let Claude read one student's Google Classroom: courses, assignments, descriptions and attached files.

## Constraints
- Costs nothing. No payment card on any service.
- Read-only. It never submits, edits or deletes anything.
- One user. Only the address in `ALLOWED_EMAIL` may sign in.
- The college account allows the Classroom and Drive scopes for this OAuth client (tested 2026-12-29).

## Approaches considered
| Option | Result |
|---|---|
| Google Cloud Run | Rejected: needs a card for the free tier |
| Cloudflare Workers Free | Rejected: 10 ms CPU per request is too little for reading PDFs |
| Cloudflare Workers Paid | Rejected: monthly fee |
| **Vercel Hobby + Upstash Redis Free** | **Chosen**: free, no card, up to 300 s per request |

## Tools
| Tool | Returns |
|---|---|
| `list_courses` | Active courses |
| `list_coursework` | A course's assignments and materials, due dates in IST |
| `get_coursework` | Full description, attachments, official due date |
| `read_attachment` | Text of PDF, DOCX, PPTX, Google Docs and Slides |

When the description names a different date from the official due date, both are shown.

## Sign-in
Claude signs in to this server; this server signs in to Google. Google tokens are encrypted in
Redis and never reach Claude.

## Limits
- Scanned or handwritten PDFs have no text to extract, so a link is returned.
- The Google app must be published to "In production"; in "Testing", sign-in expires after 7 days.

## Code style
Python with FastMCP. Ponytail rules (full level): the smallest complete change.
