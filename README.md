# Google Classroom MCP
![Claude listing a Java assignment, its due date and the questions in the PDF](demo.png)

A read-only [MCP](https://modelcontextprotocol.io) server that lets Claude read your Google Classroom:
courses, assignments, due dates and attached files. You host your own copy, and only your account can sign in.

Ask Claude things like:
- "What's due in my Java course?"
- "Read the PDF attached to Assignment 1 and list the questions."

## Tools
| Tool | What it does |
|---|---|
| `list_courses` | Lists your active courses |
| `list_coursework` | Lists a course's assignments and materials |
| `get_coursework` | Gets the full description, due date and attachments |
| `read_attachment` | Reads the text of PDF, DOCX, PPTX, Google Docs and Google Slides files |

Due dates are shown in IST. If the teacher's text gives a different date from the official one, you get a warning.

## How it works
```
Claude  --signs in to-->  this server (Vercel)  --signs in to-->  Google Classroom + Drive
                                  |
                       Upstash Redis (encrypted sign-ins)
```
- **Read-only:** it can't submit, edit or delete anything.
- **One user:** every account except `ALLOWED_EMAIL` is refused.
- **Google tokens stay on the server:** they are encrypted in Redis and never sent to Claude.
- What the tools return, such as assignment text, does go to Claude.

More on the choices: [docs/design.md](docs/design.md).

## Set up your own
It was built to run on the free plans of Vercel, Upstash and Google Cloud, without a payment card.
Some schools block outside apps from reading Classroom, and then this won't work with that account.

**1. Google Cloud**
1. Create a project, then enable the **Google Classroom API** and the **Google Drive API**.
2. In **Google Auth Platform**, set up the app as **External** and add your school account as a test user.
3. Create an OAuth client of type **Web application**. Keep its client ID and secret for step 3.

**2. Upstash**

Create a free Redis database and copy its connection URL, which starts with `rediss://`.

**3. Vercel**

[![Deploy with Vercel](https://vercel.com/button)](https://vercel.com/new/clone?repository-url=https%3A%2F%2Fgithub.com%2Fd1vsz%2Fclassroom-mcp&project-name=google-classroom-mcp&repository-name=google-classroom-mcp&env=GOOGLE_CLIENT_ID,GOOGLE_CLIENT_SECRET,ALLOWED_EMAIL,REDIS_URL&envDescription=Your%20own%20values%20from%20Google%20Cloud%20and%20Upstash&envLink=https%3A%2F%2Fgithub.com%2Fd1vsz%2Fclassroom-mcp%23set-up-your-own)

The button copies this repo to your own GitHub account and asks for your values:

| Name | Value |
|---|---|
| `GOOGLE_CLIENT_ID` | From the Google OAuth client |
| `GOOGLE_CLIENT_SECRET` | From the same client. Changing it later signs you out |
| `ALLOWED_EMAIL` | Your full school email address |
| `REDIS_URL` | The Upstash connection URL |

Redeploy after changing any of them. Never commit these values.

**4. Connect the two**

In the Google OAuth client, add this under **Authorized redirect URIs**, not JavaScript origins:
```
https://<your-project>.vercel.app/auth/callback
```

**5. Claude**

Add a custom connector with this URL. The `/mcp` at the end is required:
```
https://<your-project>.vercel.app/mcp
```
Connect, choose your school account and tick every permission box. Google warns that the app isn't
verified, which is expected for an app you made for yourself.

**6. Stay signed in**

In **Google Auth Platform > Audience**, publish the app. While it is in "Testing", sign-in expires after 7 days.

## Troubleshooting
| Problem | Check |
|---|---|
| "No MCP server was found" | The connector URL ends in `/mcp`, and `ALLOWED_EMAIL` is right |
| Claude keeps asking you to sign in | Search the Vercel logs for `Refused`, which shows the account you used |
| "Internal Server Error" at sign-in | `REDIS_URL` is the full `rediss://` address |
| "Google returned 403" | Reconnect and tick every permission box |

## Limits
- Scanned or handwritten files have no text to read, so you get a link instead.
- Spreadsheets and other file types aren't supported.

## Tests
Needs Python 3.13 and pip 25.1 or newer.
```
pip install -e . --group dev
python -m pytest
```

## License
[MIT](LICENSE)

Built by [Divyesh Pattanayak](https://github.com/d1vsz).