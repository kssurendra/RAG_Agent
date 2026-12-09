"""Data source connection: Google Drive (service account) or a local folder for testing."""
import io, os
from dotenv import load_dotenv
load_dotenv()

SOURCE = os.getenv("SOURCE", "drive").lower()
LOCAL_DIR = os.getenv("LOCAL_DIR", "./sample_policies")
SA_FILE = os.getenv("GOOGLE_SERVICE_ACCOUNT_FILE", "service_account.json")
FOLDER_ID = os.getenv("DRIVE_FOLDER_ID", "")

SCOPES = ["https://www.googleapis.com/auth/drive.readonly"]
PDF = "application/pdf"
DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
GDOC = "application/vnd.google-apps.document"
FOLDER = "application/vnd.google-apps.folder"


def _service():
    from google.oauth2 import service_account
    from googleapiclient.discovery import build
    creds = service_account.Credentials.from_service_account_file(SA_FILE, scopes=SCOPES)
    return build("drive", "v3", credentials=creds, cache_discovery=False)


def list_files():
    """Return [{id, name, mime, modified}] for PDF / DOCX / Google Docs (recursive)."""
    if SOURCE == "local":
        out = []
        for n in sorted(os.listdir(LOCAL_DIR)):
            p = os.path.join(LOCAL_DIR, n)
            if n.lower().endswith((".pdf", ".docx")):
                mime = PDF if n.lower().endswith(".pdf") else DOCX
                out.append({"id": n, "name": n, "mime": mime, "modified": str(os.path.getmtime(p))})
        return out
    svc, out, stack = _service(), [], [FOLDER_ID]
    while stack:
        fid, token = stack.pop(), None
        while True:
            r = svc.files().list(
                q=f"'{fid}' in parents and trashed=false",
                fields="nextPageToken,files(id,name,mimeType,modifiedTime)",
                pageSize=200, pageToken=token,
                supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
            for f in r.get("files", []):
                if f["mimeType"] == FOLDER:
                    stack.append(f["id"])
                elif f["mimeType"] in (PDF, DOCX, GDOC):
                    out.append({"id": f["id"], "name": f["name"], "mime": f["mimeType"],
                                "modified": f["modifiedTime"]})
            token = r.get("nextPageToken")
            if not token:
                break
    return out


def download(f):
    """Return (bytes, kind, filename). kind is 'pdf' or 'docx'. Google Docs are exported to DOCX."""
    if SOURCE == "local":
        with open(os.path.join(LOCAL_DIR, f["id"]), "rb") as fh:
            data = fh.read()
        return data, ("pdf" if f["mime"] == PDF else "docx"), f["name"]
    from googleapiclient.http import MediaIoBaseDownload
    svc = _service()
    if f["mime"] == GDOC:
        req = svc.files().export_media(fileId=f["id"], mimeType=DOCX)
        kind, name = "docx", f["name"] + ".docx"
    else:
        req = svc.files().get_media(fileId=f["id"], supportsAllDrives=True)
        kind, name = ("pdf" if f["mime"] == PDF else "docx"), f["name"]
    buf = io.BytesIO()
    dl, done = MediaIoBaseDownload(buf, req), False
    while not done:
        _, done = dl.next_chunk()
    return buf.getvalue(), kind, name
