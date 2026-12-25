"""Idempotent Google Drive API v3 operator client for folder provisioning and uploads."""

import hashlib
import json
import mimetypes
import os
import re
import time
from pathlib import Path, PurePosixPath
from uuid import uuid4

import httpx
from google.auth.transport.requests import Request
from google.oauth2 import service_account
from google.oauth2.credentials import Credentials as UserCredentials

from .curriculum import normalize_arabic_folder

DRIVE_API = "https://www.googleapis.com/drive/v3"
UPLOAD_API = "https://www.googleapis.com/upload/drive/v3/files"
FOLDER_MIME = "application/vnd.google-apps.folder"
_DRIVE_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")
_MULTIPART_LIMIT = 5 * 1024 * 1024
_DEFAULT_CHUNK_SIZE = 2 * 1024 * 1024
_IGNORED_NAMES = {".ds_store", "thumbs.db", "desktop.ini"}
_DRIVE_SCOPES = ["https://www.googleapis.com/auth/drive"]


class DriveOpsError(RuntimeError):
    """Domain error for Google Drive operator guardrails and API failures."""


def _escape_query(value):
    return str(value).replace("\\", "\\\\").replace("'", "\\'")


def _safe_filename(name):
    cleaned = str(name or "").strip()
    if not cleaned or cleaned in {".", ".."} or "/" in cleaned or "\\" in cleaned or "\x00" in cleaned:
        raise DriveOpsError("DRIVE_INVALID_FILENAME")
    return cleaned


def _detect_mime(path):
    if str(path).lower().endswith(".pdf"):
        return "application/pdf"
    guessed, _ = mimetypes.guess_type(str(path))
    return guessed or "application/octet-stream"


def _sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


class DriveOperator:
    """Least-confusion Drive API v3 client supporting both Service Account and User OAuth JSON credentials."""

    def __init__(
        self,
        *,
        credentials_path=None,
        faculty_readonly_credentials_path=None,
        excluded_folder_ids=None,
        http_request=None,
        token_provider=None,
        sleep_fn=time.sleep,
        chunk_size=_DEFAULT_CHUNK_SIZE,
    ):
        self.credentials_path = credentials_path or os.environ.get("FAHEEM_DRIVE_OPERATOR_CREDENTIALS", "")
        self.faculty_readonly_credentials_path = (
            faculty_readonly_credentials_path
            or os.environ.get("FAHEEM_FACULTY_DRIVE_CREDENTIALS", "")
        )
        env_excluded = {
            item.strip()
            for item in [
                os.environ.get("FAHEEM_MANAGED_DRIVE_FOLDER", ""),
                *self._managed_year_values(),
            ]
            if item and item.strip()
        }
        self.excluded_folder_ids = set(excluded_folder_ids or ()) | env_excluded
        self._http_request = http_request or httpx.request
        self._token_provider = token_provider
        self._sleep = sleep_fn
        self._chunk_size = chunk_size
        self._credential = None
        self._children_cache = {}
        self._folder_meta_cache = {}
        self._dry_run_folders = {}

    @staticmethod
    def _managed_year_values():
        raw = os.environ.get("FAHEEM_MANAGED_MARKS_YEAR_FOLDERS", "")
        if not raw:
            return ()
        try:
            parsed = json.loads(raw)
        except ValueError:
            return ()
        return tuple(str(v) for v in parsed.values()) if isinstance(parsed, dict) else ()

    def _validate_operator_identity(self, operator_path, operator_email):
        readonly_path = str(self.faculty_readonly_credentials_path or "").strip()
        if not readonly_path:
            return
        if Path(operator_path).resolve() == Path(readonly_path).resolve():
            raise DriveOpsError("DRIVE_OPERATOR_REUSES_FACULTY_READONLY")
        if operator_email and Path(readonly_path).is_file():
            try:
                faculty_data = json.loads(Path(readonly_path).read_text(encoding="utf-8"))
            except (OSError, ValueError):
                faculty_data = {}
            if faculty_data.get("client_email") and faculty_data["client_email"] == operator_email:
                raise DriveOpsError("DRIVE_OPERATOR_REUSES_FACULTY_READONLY")

    def _auth_header(self):
        if self._token_provider is not None:
            return {"Authorization": f"Bearer {self._token_provider()}"}
        if self._credential is None:
            if not self.credentials_path or not Path(self.credentials_path).is_file():
                raise DriveOpsError("DRIVE_OPERATOR_CREDENTIALS_UNCONFIGURED")
            payload = json.loads(Path(self.credentials_path).read_text(encoding="utf-8"))
            cred_type = payload.get("type")
            if cred_type == "service_account":
                self._validate_operator_identity(self.credentials_path, payload.get("client_email"))
                self._credential = service_account.Credentials.from_service_account_info(
                    payload, scopes=_DRIVE_SCOPES
                )
            elif cred_type == "authorized_user":
                self._validate_operator_identity(self.credentials_path, None)
                self._credential = UserCredentials.from_authorized_user_info(payload, scopes=_DRIVE_SCOPES)
            else:
                raise DriveOpsError("DRIVE_OPERATOR_CREDENTIALS_UNSUPPORTED_TYPE")
        if not self._credential.valid:
            self._credential.refresh(Request())
        return {"Authorization": f"Bearer {self._credential.token}"}

    def _request(self, method, url, *, dry_run=False, headers=None, **kwargs):
        if dry_run and method not in {"GET", "HEAD"}:
            raise DriveOpsError("DRIVE_WRITE_BLOCKED_IN_DRY_RUN")
        req_headers = self._auth_header()
        if headers:
            req_headers.update(headers)
        delay = 0.5
        last_reply = None
        for attempt in range(4):
            reply = self._http_request(method, url, headers=req_headers, timeout=60.0, **kwargs)
            last_reply = reply
            if reply.status_code not in (429, 500, 502, 503, 504) or attempt == 3:
                return reply
            self._sleep(delay)
            delay *= 2
        return last_reply

    def _get_folder_metadata(self, folder_id):
        if not _DRIVE_ID.fullmatch(str(folder_id or "")):
            raise DriveOpsError("DRIVE_FOLDER_ID_INVALID")
        if folder_id in self.excluded_folder_ids:
            raise DriveOpsError("DRIVE_STORAGE_OVERLAP")
        if folder_id not in self._folder_meta_cache:
            reply = self._request(
                "GET",
                f"{DRIVE_API}/files/{folder_id}",
                params={"fields": "id,name,mimeType,parents,driveId,trashed,webViewLink", "supportsAllDrives": "true"},
            )
            if reply.status_code in (403, 404):
                raise DriveOpsError("DRIVE_FOLDER_NOT_FOUND")
            if not reply.is_success:
                raise DriveOpsError("DRIVE_API_UNAVAILABLE")
            data = reply.json()
            if data.get("trashed") or data.get("mimeType") != FOLDER_MIME:
                raise DriveOpsError("DRIVE_TARGET_NOT_FOLDER")
            self._check_ancestry_overlap(data)
            self._folder_meta_cache[folder_id] = data
        return self._folder_meta_cache[folder_id]

    def _check_ancestry_overlap(self, meta):
        if not self.excluded_folder_ids:
            return
        cur = meta
        seen = set()
        for _ in range(30):
            cid = cur.get("id")
            if cid in self.excluded_folder_ids:
                raise DriveOpsError("DRIVE_STORAGE_OVERLAP")
            if not cid or cid in seen:
                break
            seen.add(cid)
            parents = cur.get("parents") or []
            if len(parents) != 1 or parents[0] == cur.get("driveId"):
                break
            pid = parents[0]
            if pid in self.excluded_folder_ids:
                raise DriveOpsError("DRIVE_STORAGE_OVERLAP")
            reply = self._request(
                "GET",
                f"{DRIVE_API}/files/{pid}",
                params={"fields": "id,parents,driveId", "supportsAllDrives": "true"},
            )
            if not reply.is_success:
                break
            cur = reply.json()

    def list_children(self, folder_id):
        """List non-trashed children inside a Drive folder across all pages and cache within the session."""
        if folder_id in self._children_cache:
            return list(self._children_cache[folder_id])
        items = []
        page_token = None
        while True:
            params = {
                "q": f"'{_escape_query(folder_id)}' in parents and trashed = false",
                "fields": "nextPageToken,files(id,name,mimeType,parents,driveId,size,md5Checksum,sha256Checksum,webViewLink)",
                "pageSize": 200,
                "supportsAllDrives": "true",
                "includeItemsFromAllDrives": "true",
            }
            if page_token:
                params["pageToken"] = page_token
            reply = self._request("GET", f"{DRIVE_API}/files", params=params)
            if not reply.is_success:
                raise DriveOpsError("DRIVE_LIST_UNAVAILABLE")
            payload = reply.json()
            items.extend(payload.get("files") or [])
            page_token = payload.get("nextPageToken")
            if not page_token:
                break
        self._children_cache[folder_id] = items
        return list(items)

    def _find_child_folder(self, parent_id, name):
        target_norm = normalize_arabic_folder(name)
        exact = None
        normalized = None
        for item in self.list_children(parent_id):
            if item.get("mimeType") != FOLDER_MIME:
                continue
            item_name = item.get("name", "")
            if item_name == name:
                exact = item
                break
            if normalized is None and target_norm and normalize_arabic_folder(item_name) == target_norm:
                normalized = item
        return exact or normalized

    def ensure_folder(self, parent_id, name, *, dry_run=False, virtual_folders=None):
        """Find or create one child folder idempotently, avoiding normalized Arabic duplicates."""
        clean_name = _safe_filename(name)
        virtual_folders = self._dry_run_folders if virtual_folders is None else virtual_folders
        vkey = (parent_id, normalize_arabic_folder(clean_name))

        if parent_id.startswith("dry-run:") and dry_run:
            if vkey in virtual_folders:
                return {"id": virtual_folders[vkey], "name": clean_name, "created": False}
            fid = f"dry-run:{len(virtual_folders) + 1}"
            virtual_folders[vkey] = fid
            return {"id": fid, "name": clean_name, "created": True}

        existing = self._find_child_folder(parent_id, clean_name)
        if existing:
            return {"id": existing["id"], "name": existing["name"], "created": False}

        if dry_run:
            if vkey in virtual_folders:
                return {"id": virtual_folders[vkey], "name": clean_name, "created": False}
            fid = f"dry-run:{len(virtual_folders) + 1}"
            virtual_folders[vkey] = fid
            return {"id": fid, "name": clean_name, "created": True}

        reply = self._request(
            "POST",
            f"{DRIVE_API}/files",
            params={"supportsAllDrives": "true", "fields": "id,name,mimeType,parents,driveId,webViewLink"},
            json={"name": clean_name, "mimeType": FOLDER_MIME, "parents": [parent_id]},
        )
        if not reply.is_success:
            raise DriveOpsError("DRIVE_FOLDER_CREATE_FAILED")
        created = reply.json()
        self._children_cache.setdefault(parent_id, []).append(created)
        self._children_cache[created["id"]] = []
        return {"id": created["id"], "name": created["name"], "created": True}

    def ensure_folder_path(self, root_id, segments, *, create=True, dry_run=False, virtual_folders=None):
        """Walk or create a sequence of folder names starting from root_id."""
        self._get_folder_metadata(root_id)
        virtual_folders = self._dry_run_folders if virtual_folders is None else virtual_folders
        current_id = root_id
        created_count = 0
        existing_count = 0
        resolved_names = []
        for raw_segment in segments:
            segment = _safe_filename(raw_segment)
            if not create:
                if current_id.startswith("dry-run:"):
                    raise DriveOpsError("DRIVE_FOLDER_NOT_FOUND")
                found = self._find_child_folder(current_id, segment)
                if not found:
                    raise DriveOpsError("DRIVE_FOLDER_NOT_FOUND")
                current_id = found["id"]
                existing_count += 1
                resolved_names.append(found["name"])
            else:
                res = self.ensure_folder(current_id, segment, dry_run=dry_run, virtual_folders=virtual_folders)
                current_id = res["id"]
                if res["created"]:
                    created_count += 1
                else:
                    existing_count += 1
                resolved_names.append(res["name"])
        return {
            "folder_id": current_id,
            "resolved_path": "/".join(resolved_names),
            "created_count": created_count,
            "existing_count": existing_count,
        }

    def ensure_tree(self, root_id, paths, *, dry_run=False):
        """Idempotently provision an entire list of folder tuple paths under root_id."""
        root_meta = self._get_folder_metadata(root_id)
        virtual_folders = {}
        seen_folders = set()
        created = []
        existing = []
        leaf_ids = {}
        for path_tuple in paths:
            current_id = root_id
            accumulated = []
            for segment in path_tuple:
                clean = _safe_filename(segment)
                accumulated.append(clean)
                rel = "/".join(accumulated)
                res = self.ensure_folder(current_id, clean, dry_run=dry_run, virtual_folders=virtual_folders)
                current_id = res["id"]
                if rel not in seen_folders:
                    seen_folders.add(rel)
                    entry = {"path": rel, "folder_id": current_id, "name": res["name"]}
                    (created if res["created"] else existing).append(entry)
            leaf_ids["/".join(path_tuple)] = current_id
        return {
            "status": "dry_run" if dry_run else "completed",
            "root_id": root_meta["id"],
            "drive_id": root_meta.get("driveId"),
            "dry_run": dry_run,
            "total_paths": len(paths),
            "folders_created": len(created),
            "folders_existing": len(existing),
            "created": created,
            "leaf_ids": leaf_ids,
        }

    def _upload_content(self, metadata, content_bytes, mime_type, *, replace_file_id=None):
        fields = "id,name,parents,mimeType,size,md5Checksum,sha256Checksum,webViewLink"
        if len(content_bytes) <= _MULTIPART_LIMIT:
            boundary = "faheem_ops_" + uuid4().hex
            meta_part = json.dumps(metadata, ensure_ascii=False).encode("utf-8")
            body = (
                f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode("utf-8")
                + meta_part
                + f"\r\n--{boundary}\r\nContent-Type: {mime_type}\r\n\r\n".encode("utf-8")
                + content_bytes
                + f"\r\n--{boundary}--\r\n".encode("utf-8")
            )
            method = "PATCH" if replace_file_id else "POST"
            url = f"{UPLOAD_API}/{replace_file_id}" if replace_file_id else UPLOAD_API
            reply = self._request(
                method,
                url,
                headers={"Content-Type": f"multipart/related; boundary={boundary}"},
                params={"uploadType": "multipart", "supportsAllDrives": "true", "fields": fields},
                content=body,
            )
            if not reply.is_success:
                raise DriveOpsError("DRIVE_UPLOAD_FAILED")
            return reply.json()

        # Resumable upload for large files (> 5 MiB)
        method = "PATCH" if replace_file_id else "POST"
        url = f"{UPLOAD_API}/{replace_file_id}" if replace_file_id else UPLOAD_API
        init = self._request(
            method,
            url,
            headers={"X-Upload-Content-Type": mime_type, "X-Upload-Content-Length": str(len(content_bytes))},
            params={"uploadType": "resumable", "supportsAllDrives": "true", "fields": fields},
            json=metadata,
        )
        if not init.is_success:
            raise DriveOpsError("DRIVE_RESUMABLE_INIT_FAILED")
        session_uri = init.headers.get("Location")
        if not session_uri:
            raise DriveOpsError("DRIVE_RESUMABLE_SESSION_MISSING")
        total = len(content_bytes)
        offset = 0
        final_reply = None
        while offset < total:
            end = min(total, offset + self._chunk_size)
            chunk = content_bytes[offset:end]
            final_reply = self._request(
                "PUT",
                session_uri,
                headers={
                    "Content-Type": mime_type,
                    "Content-Range": f"bytes {offset}-{end - 1}/{total}",
                },
                content=chunk,
            )
            if final_reply.status_code not in (200, 201, 308):
                raise DriveOpsError("DRIVE_RESUMABLE_CHUNK_FAILED")
            offset = end
        return final_reply.json()

    def upload_file(
        self,
        local_path,
        *,
        folder_id=None,
        root_id=None,
        drive_path=None,
        remote_name=None,
        on_conflict="skip",
        create_folders=False,
        dry_run=False,
    ):
        """Upload one local file to an explicit Drive folder ID or relative path inside root_id."""
        if on_conflict not in {"skip", "replace", "new_revision"}:
            raise ValueError("on_conflict must be one of: skip, replace, new_revision")
        src = Path(local_path)
        if not src.is_file():
            raise DriveOpsError("DRIVE_LOCAL_FILE_MISSING")
        data = src.read_bytes()
        if not data:
            raise DriveOpsError("DRIVE_LOCAL_FILE_EMPTY")

        target_name = _safe_filename(remote_name or src.name)
        mime_type = _detect_mime(target_name)
        file_sha = _sha256_bytes(data)

        if folder_id:
            self._get_folder_metadata(folder_id)
            resolved_folder_id = folder_id
            resolved_path = ""
        elif root_id is not None:
            segments = [s.strip() for s in str(drive_path or "").split("/") if s.strip()]
            res = self.ensure_folder_path(
                root_id, segments, create=create_folders, dry_run=dry_run
            )
            resolved_folder_id = res["folder_id"]
            resolved_path = res["resolved_path"]
        else:
            raise DriveOpsError("DRIVE_TARGET_REQUIRED")

        existing = None
        if not resolved_folder_id.startswith("dry-run:"):
            for item in self.list_children(resolved_folder_id):
                if item.get("mimeType") != FOLDER_MIME and item.get("name") == target_name:
                    existing = item
                    break

        if existing and on_conflict == "skip":
            return {
                "status": "skipped",
                "reason": "exists",
                "file_id": existing["id"],
                "name": existing["name"],
                "parent_id": resolved_folder_id,
                "drive_path": resolved_path,
                "size": len(data),
                "sha256": file_sha,
                "mime_type": mime_type,
                "web_view_link": existing.get("webViewLink"),
            }

        action = "replace" if (existing and on_conflict == "replace") else "upload"
        if dry_run:
            return {
                "status": "dry_run",
                "planned_action": action,
                "name": target_name,
                "parent_id": resolved_folder_id,
                "drive_path": resolved_path,
                "existing_file_id": existing["id"] if existing else None,
                "size": len(data),
                "sha256": file_sha,
                "mime_type": mime_type,
            }

        if existing and on_conflict == "replace":
            uploaded = self._upload_content(
                {"name": target_name, "mimeType": mime_type},
                data,
                mime_type,
                replace_file_id=existing["id"],
            )
        else:
            uploaded = self._upload_content(
                {"name": target_name, "parents": [resolved_folder_id], "mimeType": mime_type},
                data,
                mime_type,
            )
            self._children_cache.setdefault(resolved_folder_id, []).append(uploaded)

        return {
            "status": "replaced" if action == "replace" else "uploaded",
            "file_id": uploaded["id"],
            "name": uploaded.get("name", target_name),
            "parent_id": resolved_folder_id,
            "drive_path": resolved_path,
            "size": len(data),
            "sha256": file_sha,
            "mime_type": mime_type,
            "web_view_link": uploaded.get("webViewLink"),
        }

    def upload_batch(
        self,
        *,
        root_id=None,
        source_dir=None,
        manifest_path=None,
        drive_prefix=(),
        on_conflict="skip",
        create_folders=True,
        dry_run=False,
        report_path=None,
    ):
        """Upload multiple files either from a directory tree or from a JSON manifest."""
        if bool(source_dir) == bool(manifest_path):
            raise ValueError("Provide exactly one of source_dir or manifest_path")

        entries = []
        prefix_parts = tuple(p.strip() for p in drive_prefix if str(p).strip())
        if source_dir:
            base = Path(source_dir)
            if not base.is_dir():
                raise DriveOpsError("DRIVE_SOURCE_DIR_MISSING")
            for path in sorted(base.rglob("*")):
                if not path.is_file():
                    continue
                if path.name.lower() in _IGNORED_NAMES or path.name.startswith(".") or path.suffix.lower() == ".tmp":
                    continue
                rel = PurePosixPath(path.relative_to(base).as_posix())
                parent_segments = prefix_parts + rel.parts[:-1]
                entries.append({
                    "local_path": str(path),
                    "drive_path": "/".join(parent_segments),
                    "remote_name": rel.name,
                    "on_conflict": on_conflict,
                })
        else:
            raw_entries = json.loads(Path(manifest_path).read_text(encoding="utf-8"))
            if not isinstance(raw_entries, list):
                raise ValueError("MANIFEST_MUST_BE_JSON_LIST")
            for item in raw_entries:
                entries.append(item)

        succeeded, skipped, failed = [], [], []
        for entry in entries:
            local_path = entry["local_path"]
            try:
                res = self.upload_file(
                    local_path,
                    folder_id=entry.get("folder_id"),
                    root_id=None if entry.get("folder_id") else root_id,
                    drive_path=entry.get("drive_path", ""),
                    remote_name=entry.get("remote_name"),
                    on_conflict=entry.get("on_conflict", on_conflict),
                    create_folders=create_folders,
                    dry_run=dry_run,
                )
                if res["status"] == "skipped":
                    skipped.append(res)
                else:
                    succeeded.append(res)
            except Exception as error:
                failed.append({"local_path": local_path, "error": str(error)})

        summary = {
            "status": "dry_run" if dry_run else ("completed_with_errors" if failed else "completed"),
            "dry_run": dry_run,
            "total": len(entries),
            "succeeded_count": len(succeeded),
            "skipped_count": len(skipped),
            "failed_count": len(failed),
            "succeeded": succeeded,
            "skipped": skipped,
            "failed": failed,
        }
        if report_path:
            Path(report_path).write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
        return summary
