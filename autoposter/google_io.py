"""Reads and writes the control sheet and downloads clips from Drive.

Uses a Google service account. Share the control sheet and the clips folder
with the service account's email address (Editor on the sheet, Viewer on the folder).

Sign-in: with no key file (the normal case when an organisation blocks service
account keys), GitHub signs in as the service account through Workload Identity
Federation and google.auth.default() picks that up. A JSON key in
GOOGLE_SERVICE_ACCOUNT_JSON is still accepted where keys are allowed.
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone

import google.auth
from google.oauth2 import service_account
from google.auth.transport.requests import AuthorizedSession

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive.readonly",
]
SHEETS = "https://sheets.googleapis.com/v4/spreadsheets"
DRIVE = "https://www.googleapis.com/drive/v3/files"


def session() -> AuthorizedSession:
    key = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON", "").strip()
    if key:
        creds = service_account.Credentials.from_service_account_info(json.loads(key), scopes=SCOPES)
    else:
        creds, _ = google.auth.default(scopes=SCOPES)
    return AuthorizedSession(creds)


class Sheet:
    def __init__(self, s: AuthorizedSession, sheet_id: str):
        self.s, self.id = s, sheet_id

    def rows(self, tab: str) -> list[list[str]]:
        r = self.s.get(f"{SHEETS}/{self.id}/values/{tab}!A2:Z")
        if r.status_code == 400 and tab in ("Stats", "Scoreboard"):
            return []  # tab not made yet
        r.raise_for_status()
        return r.json().get("values", [])

    def append(self, tab: str, rows: list[list]) -> None:
        if not rows:
            return
        r = self.s.post(f"{SHEETS}/{self.id}/values/{tab}!A1:append",
                        params={"valueInputOption": "RAW", "insertDataOption": "INSERT_ROWS"},
                        json={"values": rows})
        r.raise_for_status()

    def ensure_tab(self, tab: str) -> None:
        r = self.s.get(f"{SHEETS}/{self.id}", params={"fields": "sheets.properties.title"})
        r.raise_for_status()
        if tab in {x["properties"]["title"] for x in r.json().get("sheets", [])}:
            return
        r = self.s.post(f"{SHEETS}/{self.id}:batchUpdate",
                        json={"requests": [{"addSheet": {"properties": {"title": tab}}}]})
        r.raise_for_status()

    def write_table(self, tab: str, rows: list[list]) -> None:
        """Replaces everything on a tab with these rows."""
        self.ensure_tab(tab)
        r = self.s.post(f"{SHEETS}/{self.id}/values/{tab}!A1:Z:clear")
        r.raise_for_status()
        r = self.s.put(f"{SHEETS}/{self.id}/values/{tab}!A1",
                       params={"valueInputOption": "RAW"}, json={"values": rows})
        r.raise_for_status()

    def set_cell(self, tab: str, a1: str, value: str) -> None:
        r = self.s.put(f"{SHEETS}/{self.id}/values/{tab}!{a1}",
                       params={"valueInputOption": "RAW"}, json={"values": [[value]]})
        r.raise_for_status()


def list_videos(s: AuthorizedSession, folder_id: str) -> list[dict]:
    files, token = [], None
    while True:
        r = s.get(DRIVE, params={
            "q": f"'{folder_id}' in parents and trashed = false",
            "fields": "nextPageToken, files(id, name, mimeType, createdTime)",
            "pageSize": 200, "pageToken": token,
            "supportsAllDrives": True, "includeItemsFromAllDrives": True})
        r.raise_for_status()
        j = r.json()
        files += j.get("files", [])
        token = j.get("nextPageToken")
        if not token:
            return files


def download(s: AuthorizedSession, file_id: str, dest: str) -> str:
    with s.get(f"{DRIVE}/{file_id}", params={"alt": "media", "supportsAllDrives": True},
               stream=True) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(1 << 20):
                f.write(chunk)
    return dest


def parse_time(v: str) -> datetime | None:
    v = (v or "").strip()
    if not v:
        return None
    for fmt in ("%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d", "%m/%d/%Y"):
        try:
            d = datetime.strptime(v, fmt)
            return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
        except ValueError:
            continue
    return None
