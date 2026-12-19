import hashlib
import hmac
import io
import json
import re
from time import monotonic
from uuid import uuid4

import httpx
from django.db import transaction
from google.auth.exceptions import GoogleAuthError
from google.auth.transport.requests import Request
from google.oauth2 import service_account

from .support import Rejected, config, digest, execute, insert, json_value, one, private_path, query, require, store_private


_API = "https://www.googleapis.com/drive/v3"
_FIELDS = ("id,name,mimeType,parents,driveId,version,size,md5Checksum,sha256Checksum,modifiedTime,createdTime,trashed,webViewLink,"
           "capabilities(canAddChildren,canEdit,canListChildren)")
_FOLDER = "application/vnd.google-apps.folder"
_ID = re.compile(r"[A-Za-z0-9_-]{1,128}")


class DriveError(RuntimeError):
    pass


def _managed_folder_ids():
    years = config("managed_marks_year_folders")
    locations = [config("managed_drive_folder"), *(years.values() if isinstance(years, dict) else ())]
    return {value for value in locations if isinstance(value, str) and _ID.fullmatch(value)}


class GoogleDrive:
    def __init__(self, *, budget_seconds=None):
        self.credentials = {}
        self.deadline = None if budget_seconds is None else monotonic() + budget_seconds
        self._deleted_ids = set()

    def is_deleted(self, file_id):
        return file_id in self._deleted_ids

    def _wait_seconds(self):
        remaining = 30 if self.deadline is None else self.deadline - monotonic()
        if remaining <= 0:
            raise DriveError("DRIVE_REQUEST_DEADLINE_EXCEEDED")
        return min(30, remaining)

    def _headers(self, managed):
        role = "managed" if managed else "faculty"
        if role not in self.credentials:
            path = config(f"{role}_drive_credentials")
            if not path:
                raise DriveError("DRIVE_IDENTITY_UNCONFIGURED")
            scope = "drive" if managed else "drive.readonly"
            credential = service_account.Credentials.from_service_account_file(
                path, scopes=[f"https://www.googleapis.com/auth/{scope}"],
            )
            if managed and config("faculty_drive_credentials"):
                faculty = service_account.Credentials.from_service_account_file(config("faculty_drive_credentials"))
                if credential.service_account_email == faculty.service_account_email:
                    raise DriveError("DRIVE_IDENTITIES_MUST_DIFFER")
            self.credentials[role] = credential
        credential = self.credentials[role]
        if not credential.valid:
            request = Request()
            if self.deadline is None:
                credential.refresh(request)
            else:
                def within_budget(**kwargs):
                    seconds = min(5, self._wait_seconds())
                    kwargs["timeout"] = (seconds, seconds)
                    return request(**kwargs)

                credential.refresh(within_budget)
        return {"Authorization": f"Bearer {credential.token}"}

    def _request(self, method, path, managed=False, **kwargs):
        if not managed and method not in {"GET", "HEAD"}:
            raise DriveError("FACULTY_DRIVE_READ_ONLY")
        headers = self._headers(managed)
        headers.update(kwargs.pop("headers", {}))
        seconds = self._wait_seconds()
        return httpx.request(method, path, headers=headers, timeout=httpx.Timeout(seconds, connect=min(5, seconds)), **kwargs)

    def children(self, folder, drive, page, *, page_size=100):
        if not _ID.fullmatch(folder):
            raise DriveError("DRIVE_FOLDER_INVALID")
        params = {"q": f"'{folder}' in parents and trashed = false", "fields": f"nextPageToken,files({_FIELDS})",
                  "pageSize": page_size, "supportsAllDrives": "true", "includeItemsFromAllDrives": "true"}
        if drive:
            params.update(corpora="drive", driveId=drive)
        if page:
            params["pageToken"] = page
        reply = self._request("GET", f"{_API}/files", params=params)
        if reply.status_code == 400 and page:
            raise DriveError("DRIVE_PAGE_TOKEN_INVALID")
        if reply.status_code == 429 or reply.status_code >= 500:
            raise DriveError("DRIVE_LIST_RETRY")
        result = reply.json() if reply.is_success else None
        if not isinstance(result, dict) or not isinstance(result.get("files"), list):
            raise DriveError("DRIVE_LIST_UNAVAILABLE")
        return result

    def metadata(self, file_id, managed=False):
        if not _ID.fullmatch(file_id):
            raise DriveError("DRIVE_FILE_ID_INVALID")
        response = self._request("GET", f"{_API}/files/{file_id}", managed,
                                 params={"fields": _FIELDS, "supportsAllDrives": "true"})
        if response.status_code in (404, 410):
            self._deleted_ids.add(file_id)
            return None
        if response.status_code == 403:
            self._deleted_ids.discard(file_id)
            return None
        if not response.is_success:
            raise DriveError("DRIVE_METADATA_UNAVAILABLE")
        try:
            data = response.json()
        except ValueError as error:
            raise DriveError("DRIVE_METADATA_UNAVAILABLE") from error
        if not isinstance(data, dict):
            raise DriveError("DRIVE_METADATA_UNAVAILABLE")
        self._deleted_ids.discard(file_id)
        return data

    def bytes(self, file_id, managed=False):
        if not _ID.fullmatch(file_id):
            raise DriveError("DRIVE_FILE_ID_INVALID")
        output = io.BytesIO()
        headers = self._headers(managed)
        seconds = self._wait_seconds()
        with httpx.stream("GET", f"{_API}/files/{file_id}", headers=headers,
                          params={"alt": "media", "supportsAllDrives": "true"},
                          timeout=httpx.Timeout(seconds, connect=min(5, seconds))) as response:
            if response.status_code == 429 or response.status_code >= 500:
                raise DriveError("DRIVE_DOWNLOAD_RETRY")
            if not response.is_success:
                raise DriveError("DRIVE_DOWNLOAD_UNAVAILABLE")
            for chunk in response.iter_bytes(65_536 if self.deadline is None else None):
                self._wait_seconds()
                if output.tell() + len(chunk) > config("pdf_limit"):
                    raise DriveError("DRIVE_DOWNLOAD_TOO_LARGE")
                output.write(chunk)
        self._wait_seconds()
        return output.getvalue()

    def _managed_folder(self, year=None):
        root = config("managed_drive_folder")
        if not _ID.fullmatch(root):
            raise DriveError("MANAGED_FOLDER_UNCONFIGURED")
        if year is None:
            return root
        folder = self._managed_year_folder_id(year)
        data = self.metadata(folder, managed=True)
        if (not data or data.get("trashed") or data.get("mimeType") != _FOLDER or data.get("parents") != [root]
                or data.get("name") != f"{year}-{year + 1}"):
            raise DriveError("MANAGED_YEAR_FOLDER_UNVERIFIED")
        return folder

    @staticmethod
    def _managed_year_folder_id(year):
        mapping = config("managed_marks_year_folders")
        folder = mapping.get(str(year), "") if isinstance(mapping, dict) else ""
        if not isinstance(folder, str) or not _ID.fullmatch(folder):
            raise DriveError("MANAGED_YEAR_FOLDER_UNCONFIGURED")
        return folder

    def _owned_parent(self, metadata):
        parent = metadata.get("parents")
        if parent == [self._managed_folder()]:
            return True
        mapping = config("managed_marks_year_folders")
        if isinstance(mapping, dict):
            for year, folder in mapping.items():
                if parent == [folder] and re.fullmatch(r"[0-9]{4}", year):
                    return parent == [self._managed_folder(int(year))]
        return False

    def _folder_metadata(self, folder, *, managed):
        data = self.metadata(folder, managed=managed)
        if not data or data.get("id") != folder or data.get("trashed") is not False or data.get("mimeType") != _FOLDER:
            raise DriveError("MANAGED_FOLDER_UNVERIFIED" if managed else "FACULTY_ROOT_UNAVAILABLE")
        return data

    def _managed_ancestry(self, folder, data):
        ancestors = set()
        drive_id = data.get("driveId")
        for _ in range(40):
            ancestors.add(folder)
            parents = data.get("parents", [])
            if parents == []:
                return ancestors
            if (not isinstance(parents, list) or len(parents) != 1 or not isinstance(parents[0], str)
                    or not _ID.fullmatch(parents[0]) or parents[0] in ancestors):
                break
            folder = parents[0]
            if folder == drive_id:
                return ancestors | {folder}
            data = self._folder_metadata(folder, managed=True)
            if data.get("driveId") != drive_id:
                break
        raise DriveError("DRIVE_FOLDER_ANCESTRY_UNVERIFIED")

    def _managed_boundary(self):
        root = self._managed_folder()
        metadata = self._folder_metadata(root, managed=True)
        ancestry = self._managed_ancestry(root, metadata)
        faculty_roots = query("SELECT id,provider_drive_id FROM faheem_mvp.faculty_roots")
        shared_drive = metadata.get("driveId")
        if any(source["id"] in ancestry or (shared_drive and source["provider_drive_id"] == shared_drive)
               for source in faculty_roots):
            raise DriveError("DRIVE_STORAGE_OVERLAP")
        return metadata, {source["id"] for source in faculty_roots}

    def _upload_folder(self, folder, boundary, *, year=None):
        root, faculty_root_ids = boundary
        data = root if folder == root["id"] else self._folder_metadata(folder, managed=True)
        if folder in faculty_root_ids or (year is not None and (data.get("parents") != [root["id"]]
                or data.get("driveId") != root.get("driveId") or data.get("name") != f"{year}-{year + 1}")):
            raise DriveError("MANAGED_DESTINATION_UNVERIFIED")
        capabilities = data.get("capabilities")
        if not isinstance(capabilities, dict) or capabilities.get("canAddChildren") is not True:
            raise DriveError("MANAGED_DESTINATION_NOT_WRITABLE")
        if not self._verified_permissions(root["id"]) or (folder != root["id"] and not self._verified_permissions(folder)):
            raise DriveError("MANAGED_DESTINATION_ACL_UNVERIFIED")

    def verified_copy(self, file_id, expected_digest, size, *, year=None):
        metadata = self.metadata(file_id, managed=True)
        if (not metadata or metadata.get("trashed", True) or metadata.get("mimeType") != "application/pdf"
                or str(metadata.get("size")) != str(size)
                or (metadata.get("parents") != [self._managed_folder(year)] if year is not None
                    else not self._owned_parent(metadata))):
            return False
        if not self._verified_permissions(file_id):
            return False
        actual = metadata.get("sha256Checksum") or digest(self.bytes(file_id, managed=True))
        return isinstance(actual, str) and hmac.compare_digest(expected_digest, actual)

    def list_managed_files(self, folder_id):
        """List non-trashed files inside an approved Managed Drive folder safely across up to 20 pages."""
        if not _ID.fullmatch(str(folder_id or "")):
            raise DriveError("MANAGED_FOLDER_UNCONFIGURED")
        params = {
            "q": f"'{folder_id}' in parents and trashed = false",
            "fields": "nextPageToken,files(id,name,mimeType,appProperties,parents,driveId)",
            "pageSize": 100,
            "supportsAllDrives": "true",
            "includeItemsFromAllDrives": "true",
        }
        collected = []
        seen = set()
        for _ in range(20):
            reply = self._request("GET", f"{_API}/files", True, params=dict(params))
            if not reply.is_success:
                raise DriveError("MANAGED_LOOKUP_UNAVAILABLE_OR_AMBIGUOUS")
            try:
                data = reply.json()
            except ValueError:
                raise DriveError("MANAGED_LOOKUP_UNAVAILABLE_OR_AMBIGUOUS") from None
            files = data.get("files") if isinstance(data, dict) else None
            if not isinstance(files, list):
                raise DriveError("MANAGED_LOOKUP_UNAVAILABLE_OR_AMBIGUOUS")
            for item in files:
                if isinstance(item, dict) and isinstance(item.get("id"), str):
                    collected.append(item)
            token = data.get("nextPageToken")
            if token is None:
                return {"files": collected}
            if not isinstance(token, str) or not token or token in seen:
                raise DriveError("MANAGED_LOOKUP_UNAVAILABLE_OR_AMBIGUOUS")
            seen.add(token)
            params["pageToken"] = token
        raise DriveError("MANAGED_LOOKUP_UNAVAILABLE_OR_AMBIGUOUS")

    def _verified_permissions(self, file_id):
        acl = config("managed_drive_acl")
        if not acl:
            return False
        params = {"fields": "nextPageToken,permissions(type,emailAddress,view)", "pageSize": 100,
                  "supportsAllDrives": "true", "includePermissionsForView": "published"}
        seen = set()
        found = False
        for _ in range(20):
            reply = self._request("GET", f"{_API}/files/{file_id}/permissions", True, params=dict(params))
            if not reply.is_success:
                return False
            try:
                data = reply.json()
            except ValueError:
                return False
            permissions = data.get("permissions") if isinstance(data, dict) else None
            if not isinstance(permissions, list) or any(
                not isinstance(permission, dict) or permission.get("type") != "user"
                or permission.get("view") == "published" or permission.get("emailAddress") not in acl
                for permission in permissions
            ):
                return False
            found |= bool(permissions)
            token = data.get("nextPageToken")
            if token is None:
                return found
            if not isinstance(token, str) or not token or token in seen:
                return False
            seen.add(token)
            params["pageToken"] = token
        return False

    def stage_copy(self, reference, pdf, *, year=None):
        if not _ID.fullmatch(reference):
            raise DriveError("MANAGED_FOLDER_UNCONFIGURED")
        boundary = self._managed_boundary()
        folder = boundary[0]["id"] if year is None else self._managed_year_folder_id(year)
        self._upload_folder(folder, boundary, year=year)
        existing = self._request("GET", f"{_API}/files", True, params={
            "q": f"'{folder}' in parents and trashed = false and appProperties has {{ key='snapshot' and value='{reference}' }}",
            "fields": "files(id),nextPageToken", "supportsAllDrives": "true", "includeItemsFromAllDrives": "true",
        })
        try:
            existing_data = existing.json() if existing.is_success else None
        except ValueError:
            existing_data = None
        if (not isinstance(existing_data, dict) or existing_data.get("nextPageToken")
                or not isinstance(existing_data.get("files"), list) or len(existing_data["files"]) > 1):
            raise DriveError("MANAGED_LOOKUP_UNAVAILABLE_OR_AMBIGUOUS")
        files = existing_data["files"]
        file_id = files[0].get("id") if files and isinstance(files[0], dict) else None
        expected_digest = digest(pdf)
        if isinstance(file_id, str):
            if self.verified_copy(file_id, expected_digest, len(pdf), year=year):
                return file_id
            if not self.delete_managed(file_id):
                raise DriveError("MANAGED_COPY_UNVERIFIED")
            file_id = None
        upload_boundary = "faheem_" + uuid4().hex
        metadata = json.dumps({"name": reference + ".pdf", "parents": [folder],
                               "appProperties": {"snapshot": reference}}).encode()
        body = (f"--{upload_boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n".encode()
                + metadata + f"\r\n--{upload_boundary}\r\nContent-Type: application/pdf\r\n\r\n".encode()
                + pdf + f"\r\n--{upload_boundary}--\r\n".encode())
        uploaded = self._request("POST", "https://www.googleapis.com/upload/drive/v3/files", True,
                                 headers={"Content-Type": f"multipart/related; boundary={upload_boundary}"},
                                 params={"uploadType": "multipart", "supportsAllDrives": "true", "fields": "id"},
                                 content=body)
        if uploaded.status_code == 429 or uploaded.status_code >= 500:
            raise DriveError("MANAGED_UPLOAD_RETRY")
        try:
            upload_data = uploaded.json() if uploaded.is_success else None
        except ValueError:
            upload_data = None
        file_id = upload_data.get("id") if isinstance(upload_data, dict) else None
        if not isinstance(file_id, str) or not self.verified_copy(file_id, expected_digest, len(pdf), year=year):
            raise DriveError("MANAGED_COPY_UNVERIFIED")
        return file_id

    def trash_managed(self, file_id):
        metadata = self.metadata(file_id, managed=True)
        if not metadata or not self._owned_parent(metadata):
            return False
        root, faculty_root_ids = self._managed_boundary()
        if (metadata.get("id") != file_id or file_id in faculty_root_ids or metadata["parents"][0] in faculty_root_ids
                or metadata.get("driveId") != root.get("driveId")):
            return False
        if metadata.get("trashed"):
            return True
        response = self._request("PATCH", f"{_API}/files/{file_id}", True, json={"trashed": True},
                                 params={"supportsAllDrives": "true", "fields": "trashed"})
        return response.is_success and response.json().get("trashed") is True

    def delete_managed(self, file_id):
        if not self.trash_managed(file_id):
            return False
        result = self._request("DELETE", f"{_API}/files/{file_id}", True, params={"supportsAllDrives": "true"})
        return result.status_code in (204, 404, 410)

    def managed_copy_absent(self, file_id):
        if not _ID.fullmatch(file_id):
            raise DriveError("DRIVE_FILE_ID_INVALID")
        response = self._request("GET", f"{_API}/files/{file_id}", True,
                                 params={"fields": "id", "supportsAllDrives": "true"})
        return response.status_code in (404, 410)


def check_placement(drive, root, metadata):
    return source_path(drive, root, metadata) is not None


def source_path(drive, root, metadata):
    path = []
    managed = _managed_folder_ids()
    if root in managed:
        return None
    for _ in range(40):
        parents = metadata.get("parents", [])
        provider_id = metadata.get("id")
        if (not isinstance(parents, list) or len(parents) != 1 or not isinstance(parents[0], str)
                or not _ID.fullmatch(parents[0]) or metadata.get("trashed", True)
                or (isinstance(provider_id, str) and provider_id in managed) or parents[0] in managed):
            return None
        path.append(metadata.get("name") or metadata.get("id", ""))
        if parents[0] == root:
            return list(reversed(path))
        metadata = drive.metadata(parents[0])
        if metadata is None:
            break
    return None


@transaction.atomic
def change_availability(file, state):
    one("SELECT id FROM faheem_mvp.publication_scopes WHERE id=%s FOR UPDATE", (file["scope_id"],))
    execute("UPDATE faheem_mvp.drive_files SET availability=%s WHERE id=%s", (state, file["id"]))
    if state in ("deleted", "withdrawn"):
        for material in query("""
            SELECT m.id FROM faheem_mvp.educational_materials m
            JOIN faheem_mvp.source_revisions r ON r.id=m.source_revision_id
            WHERE r.file_id=%s AND m.withdrawn_at IS NULL
        """, (file["id"],)):
            execute("UPDATE faheem_mvp.guide_requests SET state='unavailable',result=NULL,plan=NULL WHERE source_ids @> %s",
                    (json_value([str(material["id"])]),))


def missing_availability(drive, provider_id):
    return "deleted" if hasattr(drive, "is_deleted") and drive.is_deleted(provider_id) is True else "unavailable"


def _record_disposition(root, provider_id, reason):
    execute("""
        INSERT INTO faheem_mvp.drive_file_dispositions (root_id,provider_id,reason)
        SELECT id,%s,%s FROM faheem_mvp.faculty_roots WHERE id=%s AND active
        ON CONFLICT (root_id,provider_id) DO UPDATE SET reason=excluded.reason,observed_at=now()
    """, (provider_id, reason, root["id"]))


def _observe(drive, root, run, folder, item, path):
    existing = one("SELECT * FROM faheem_mvp.drive_files WHERE provider_id=%s", (item["id"],))
    if existing and existing["root_id"] != root["id"]:
        # Only the assigned root can update this source's availability.
        return
    prior = one("""
        SELECT * FROM faheem_mvp.source_metadata_observations WHERE file_id=%s ORDER BY provider_version DESC LIMIT 1
    """, (existing["id"],)) if existing else None
    try:
        version = int(item.get("version", 0))
    except (TypeError, ValueError):
        raise DriveError("DRIVE_METADATA_INCOMPLETE") from None
    if version < 1 or not item.get("createdTime") or not item.get("modifiedTime"):
        raise DriveError("DRIVE_METADATA_INCOMPLETE")
    if prior and version < prior["provider_version"]:
        return
    try:
        size = int(item.get("size", 0))
    except (TypeError, ValueError):
        raise DriveError("DRIVE_METADATA_INCOMPLETE") from None
    body = None
    reused_revision = None
    retry = False
    invalid = not 0 < size <= config("pdf_limit")
    if not invalid and existing and isinstance(item.get("sha256Checksum"), str):
        matched = one("""
            SELECT id,byte_size,snapshot_ref,snapshot_deleted_at FROM faheem_mvp.source_revisions
            WHERE file_id=%s AND digest=%s
        """, (existing["id"], item["sha256Checksum"]))
        if (matched and matched["byte_size"] == size and not matched["snapshot_deleted_at"]
                and private_path("snapshots", matched["snapshot_ref"] + ".pdf").is_file()):
            reused_revision = matched["id"]
    if not invalid and not reused_revision and not (prior and prior["revision_id"] and prior["provider_version"] == version):
        try:
            downloaded = drive.bytes(item["id"])
            if (len(downloaded) == size
                    and (not item.get("sha256Checksum") or hmac.compare_digest(item["sha256Checksum"], digest(downloaded)))
                    and (not item.get("md5Checksum") or hmac.compare_digest(
                        item["md5Checksum"], hashlib.md5(downloaded, usedforsecurity=False).hexdigest()))):
                invalid = not downloaded.startswith(b"%PDF-")
                if not invalid:
                    body = downloaded
            else:
                retry = True
        except DriveError as error:
            retry = str(error) == "DRIVE_DOWNLOAD_RETRY"
        except httpx.HTTPError:
            retry = True
    with transaction.atomic():
        one("SELECT id FROM faheem_mvp.publication_scopes WHERE id=%s FOR UPDATE", (root["scope_id"],))
        if not one("SELECT 1 FROM faheem_mvp.faculty_roots WHERE id=%s AND active FOR SHARE", (root["id"],)):
            return
        insert("drive_files", {"root_id": root["id"], "provider_id": item["id"], "scope_id": root["scope_id"],
            "parent_id": folder, "name": item["name"], "availability": "unavailable", "last_scan_id": run}, ignore=True)
        file = one("SELECT * FROM faheem_mvp.drive_files WHERE provider_id=%s FOR UPDATE", (item["id"],))
        if file["root_id"] != root["id"]:
            return
        latest = one("SELECT * FROM faheem_mvp.source_metadata_observations WHERE file_id=%s ORDER BY provider_version DESC LIMIT 1",
                     (file["id"],))
        if latest and version < latest["provider_version"]:
            return
        revision = reused_revision or (latest["revision_id"] if latest and latest["provider_version"] == version else None)
        if body and not revision:
            checksum = digest(body)
            old = one("SELECT id FROM faheem_mvp.source_revisions WHERE file_id=%s AND digest=%s", (file["id"], checksum))
            if old:
                revision = old["id"]
            else:
                reference = str(uuid4())
                store_private(private_path("snapshots", reference + ".pdf"), body)
                revision = insert("source_revisions", {
                    "file_id": file["id"], "digest": checksum, "byte_size": size, "snapshot_ref": reference,
                }, returning="id")
        if not latest or latest["provider_version"] != version or (not latest["revision_id"] and revision):
            order = None
            if revision:
                previous_content = one("""
                    SELECT revision_id,discovery_order FROM faheem_mvp.source_metadata_observations
                    WHERE file_id=%s AND revision_id IS NOT NULL ORDER BY provider_version DESC LIMIT 1
                """, (file["id"],))
                order = (previous_content["discovery_order"] if previous_content and previous_content["revision_id"] == revision
                         else one("SELECT nextval('faheem_mvp.drive_content_discovery_order') AS value")["value"])
            execute("""
                INSERT INTO faheem_mvp.source_metadata_observations (file_id,provider_version,revision_id,modified_at,created_at,discovery_order)
                VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (file_id,provider_version) DO UPDATE SET
                revision_id=excluded.revision_id,modified_at=excluded.modified_at,
                created_at=excluded.created_at,discovery_order=excluded.discovery_order
            """, (file["id"], version, revision, item["modifiedTime"], item["createdTime"], order))
        view = item.get("webViewLink")
        execute("""
            UPDATE faheem_mvp.drive_files SET parent_id=%s,name=%s,last_scan_id=%s,availability=%s,
                provider_path=%s,provider_view_url=%s WHERE id=%s
        """, (folder, item["name"], run, "available" if revision else "unavailable", json_value(path),
              view if isinstance(view, str) and view.startswith("https://drive.google.com/") else None, file["id"]))
        if invalid and not revision:
            _record_disposition(root, item["id"], "INVALID_PDF")
        elif revision:
            execute("DELETE FROM faheem_mvp.drive_file_dispositions WHERE root_id=%s AND provider_id=%s",
                    (root["id"], item["id"]))
    if retry:
        raise DriveError("DRIVE_DOWNLOAD_RETRY")


def reconsider_missing(drive, root, file, *, run=None, publish_teaching=None, metadata=None):
    metadata = drive.metadata(file["provider_id"]) if metadata is None else metadata
    if not metadata:
        return change_availability(file, missing_availability(drive, file["provider_id"]))
    if metadata.get("trashed"):
        return change_availability(file, "deleted")
    if not _inside_drive(root, metadata):
        return change_availability(file, "withdrawn")
    path = source_path(drive, root["id"], metadata)
    if path is not None:
        if metadata.get("mimeType") != "application/pdf":
            _record_disposition(root, file["provider_id"], "UNSUPPORTED_MIME_TYPE")
            return change_availability(file, "withdrawn")
        run_id = run["id"] if isinstance(run, dict) else (run or file.get("last_scan_id"))
        return _observe_pdf(drive, root, {"id": run_id}, metadata, path, publish_teaching)
    # An inaccessible parent is ambiguous. A readable route outside the root or a gone parent confirms removal.
    candidate = metadata
    for _ in range(40):
        parents = candidate.get("parents")
        if not parents or candidate.get("trashed") or not _inside_drive(root, candidate):
            return change_availability(file, "withdrawn")
        if len(parents) != 1 or parents[0] == root["id"]:
            break
        parent_id = parents[0]
        candidate = drive.metadata(parent_id)
        if not candidate:
            if missing_availability(drive, parent_id) == "deleted":
                return change_availability(file, "withdrawn")
            break
    return change_availability(file, "unavailable")


@transaction.atomic
def active_scan(root_id):
    if not one("SELECT 1 FROM faheem_mvp.faculty_roots WHERE id=%s AND active FOR SHARE", (root_id,)):
        return None
    insert("drive_scan_runs", {"id": uuid4(), "root_id": root_id,
           "pending_folders": json_value([root_id]), "state": "running"}, ignore=True)
    return one("SELECT * FROM faheem_mvp.drive_scan_runs WHERE root_id=%s AND state='running'", (root_id,))


def _insert_or_match_root(payload, *, allow_existing=False):
    from django.utils.timezone import now

    from .identity import EVIDENCE, audit

    require(isinstance(payload, dict), 422, "INVALID_INPUT")
    root, year, evidence = (payload.get(key) for key in ("root_id", "start_year", "evidence_ref"))
    provider_drive = payload.get("provider_drive_id")
    require(isinstance(root, str) and _ID.fullmatch(root) and type(year) is int and 1900 <= year <= 2200
            and isinstance(evidence, str) and EVIDENCE.fullmatch(evidence)
            and (provider_drive is None or isinstance(provider_drive, str) and _ID.fullmatch(provider_drive)), 422)
    require(root not in _managed_folder_ids(), 409, "DRIVE_STORAGE_OVERLAP")
    calendar = one("SELECT id FROM faheem_mvp.academic_years WHERE start_year=%s", (year,))
    require(calendar, 422, "ACADEMIC_YEAR_UNAPPROVED")
    scope, profile = payload.get("scope_id"), payload.get("parser_profile_id")
    require((scope is None) == (profile is None), 422)
    teaching = None
    if scope is not None:
        require(type(scope) is int and scope > 0 and isinstance(profile, str) and 1 <= len(profile) <= 64, 422)
        require(one("""
            SELECT 1 FROM faheem_mvp.parser_profile_scopes p JOIN faheem_mvp.publication_scopes s ON s.id=p.scope_id
            WHERE p.scope_id=%s AND p.profile_id=%s AND s.academic_year_id=%s
        """, (scope, profile, calendar["id"])), 422, "PARSER_PROFILE_UNAPPROVED")
        kind = "marks"
    else:
        course, category, rights = (payload.get(key) for key in ("course_id", "category", "rights_ref"))
        require(type(course) is int and isinstance(category, str) and category in {"lecture", "slides", "exercise", "reference"}
                and isinstance(rights, str) and EVIDENCE.fullmatch(rights), 422)
        require(one("SELECT 1 FROM faheem_mvp.course_offerings WHERE academic_year_id=%s AND course_id=%s",
                    (calendar["id"], course)), 422, "COURSE_OFFERING_UNAPPROVED")
        teaching = {"root_id": root, "course_id": course, "category": category, "rights_ref": rights}
        kind = "teaching"
    inserted = insert("faculty_roots", {"id": root, "academic_year_id": calendar["id"], "scope_id": scope,
        "parser_profile_id": profile, "provider_drive_id": provider_drive, "evidence_ref": evidence,
        "approved_at": now(), "active": False}, ignore=True, returning="id")
    if not inserted:
        require(allow_existing, 409, "FACULTY_ROOT_ALREADY_REGISTERED")
        existing = one("""
            SELECT academic_year_id,scope_id,parser_profile_id,provider_drive_id
            FROM faheem_mvp.faculty_roots WHERE id=%s
        """, (root,))
        require(existing and (
            existing["academic_year_id"], existing["scope_id"], existing["parser_profile_id"], existing["provider_drive_id"]
        ) == (calendar["id"], scope, profile, provider_drive), 409, "FACULTY_ROOT_ALREADY_REGISTERED")
        if teaching:
            existing_teaching = one("SELECT course_id,category,rights_ref FROM faheem_mvp.teaching_roots WHERE root_id=%s", (root,))
            require(existing_teaching and (
                existing_teaching["course_id"], existing_teaching["category"], existing_teaching["rights_ref"]
            ) == (teaching["course_id"], teaching["category"], teaching["rights_ref"]), 409, "FACULTY_ROOT_ALREADY_REGISTERED")
        return "existing", kind
    if teaching:
        insert("teaching_roots", teaching)
    audit("faculty_root_registered", None, root, evidence)
    return "new", kind


@transaction.atomic
def register_root(payload, *, dry_run=False):
    status, kind = _insert_or_match_root(payload, allow_existing=False)
    if dry_run:
        transaction.set_rollback(True)
    return {"dry_run": dry_run, "status": status, "kind": kind}


@transaction.atomic
def register_roots(payload, *, dry_run=False):
    """Validate and register an approved batch manifest of Faculty marks and teaching Drive roots."""
    require(isinstance(payload, dict) and isinstance(payload.get("roots"), list), 422, "INVALID_INPUT")
    roots = payload["roots"]
    require(1 <= len(roots) <= 200, 422, "INVALID_INPUT")
    defaults = {key: payload[key] for key in ("evidence_ref", "provider_drive_id", "start_year", "rights_ref") if key in payload}
    seen = set()
    summary = {"dry_run": dry_run, "total": len(roots), "new_roots": 0, "existing_roots": 0,
               "marks_roots": 0, "teaching_roots": 0}
    for entry in roots:
        require(isinstance(entry, dict), 422, "INVALID_INPUT")
        item = {**defaults, **entry}
        root_id = item.get("root_id")
        require(isinstance(root_id, str) and root_id not in seen, 422, "INVALID_INPUT")
        seen.add(root_id)
        status, kind = _insert_or_match_root(item, allow_existing=True)
        summary[f"{status}_roots"] += 1
        summary[f"{kind}_roots"] += 1
    if dry_run:
        transaction.set_rollback(True)
    return summary


def _inside_drive(root, item):
    return not root["provider_drive_id"] or item.get("driveId") == root["provider_drive_id"]


def _check_faculty_root_ancestry(drive, data, forbidden_ids):
    seen = set()
    current = data
    for _ in range(40):
        node_id = current.get("id")
        if node_id in forbidden_ids:
            raise DriveError("DRIVE_STORAGE_OVERLAP")
        parents = current.get("parents", [])
        if not isinstance(parents, list):
            raise DriveError("FACULTY_ROOT_UNAVAILABLE")
        if not parents:
            return
        if len(parents) != 1 or not isinstance(parents[0], str) or not _ID.fullmatch(parents[0]):
            raise DriveError("FACULTY_ROOT_UNAVAILABLE")
        parent_id = parents[0]
        if parent_id in forbidden_ids:
            raise DriveError("DRIVE_STORAGE_OVERLAP")
        if parent_id in seen or parent_id == current.get("driveId"):
            return
        seen.add(parent_id)
        parent = drive.metadata(parent_id, managed=False)
        if parent is None:
            return
        current = parent


def verify_drive_configuration(drive=None):
    require(config("faculty_drive_credentials") and config("managed_drive_credentials"), 503, "DRIVE_IDENTITY_UNCONFIGURED")
    roots = query("""
        SELECT r.id,r.provider_drive_id,r.scope_id,y.start_year FROM faheem_mvp.faculty_roots r
        JOIN faheem_mvp.academic_years y ON y.id=r.academic_year_id ORDER BY r.id
    """)
    require(roots, 409, "FACULTY_ROOTS_UNCONFIGURED")
    drive = drive or GoogleDrive()
    try:
        boundary = drive._managed_boundary()
        managed = boundary[0]
        forbidden = _managed_folder_ids() | {managed["id"]}
        managed_cred = drive.credentials.get("managed")
        if managed_cred is not None and getattr(managed_cred, "service_account_email", None):
            if managed_cred.service_account_email not in (config("managed_drive_acl") or ()):
                raise DriveError("MANAGED_DESTINATION_ACL_UNVERIFIED")
        for root in roots:
            data = drive._folder_metadata(root["id"], managed=False)
            if not _inside_drive(root, data):
                raise DriveError("FACULTY_ROOT_UNAVAILABLE")
            capabilities = data.get("capabilities")
            if not isinstance(capabilities, dict) or capabilities.get("canListChildren") is not True:
                raise DriveError("FACULTY_ROOT_UNAVAILABLE")
            if capabilities.get("canAddChildren") is True or capabilities.get("canEdit") is True:
                raise DriveError("FACULTY_PROVIDER_ACCESS_NOT_READ_ONLY")
            if data.get("driveId") and data["driveId"] == managed.get("driveId"):
                raise DriveError("DRIVE_STORAGE_OVERLAP")
            _check_faculty_root_ancestry(drive, data, forbidden)
            drive.children(root["id"], root["provider_drive_id"], None, page_size=1)
        drive._upload_folder(managed["id"], boundary)
        years = sorted({root["start_year"] for root in roots if root["scope_id"] is not None})
        for year in years:
            drive._upload_folder(drive._managed_year_folder_id(year), boundary, year=year)
    except DriveError as error:
        raise Rejected(409, str(error)) from None
    except (GoogleAuthError, OSError, ValueError, httpx.HTTPError):
        raise Rejected(503, "DRIVE_PREFLIGHT_PROVIDER_UNAVAILABLE") from None
    return {"status": "verified", "faculty_roots_checked": len(roots), "managed_year_folders_checked": len(years)}


def _observe_pdf(drive, root, run, item, path, publish_teaching):
    _observe(drive, root, run["id"], item["parents"][0], item, path)
    if root["scope_id"] is None and publish_teaching:
        publish_teaching(drive, root, item["id"], item["version"])


def _inventory(drive, root, run, publish_teaching, page_limit):
    folders, token = run["pending_folders"], run["page_token"]
    managed = _managed_folder_ids()
    for _ in range(page_limit):
        if not folders:
            break
        folder = folders[0]
        path = []
        if folder != root["id"]:
            metadata = drive.metadata(folder) or {}
            path = source_path(drive, root["id"], metadata) if _inside_drive(root, metadata) else None
            if path is None:
                folders.pop(0)
                token = None
                execute("UPDATE faheem_mvp.drive_scan_runs SET pending_folders=%s,page_token=NULL WHERE id=%s",
                        (json_value(folders), run["id"]))
                continue
        try:
            page = drive.children(folder, root["provider_drive_id"], token)
        except DriveError as error:
            if str(error) != "DRIVE_PAGE_TOKEN_INVALID":
                raise
            execute("UPDATE faheem_mvp.drive_scan_runs SET page_token=NULL WHERE id=%s", (run["id"],))
            return
        for item in page["files"]:
            if item.get("parents") != [folder] or item.get("trashed", True) or not _inside_drive(root, item):
                continue
            if not isinstance(item.get("id"), str) or not _ID.fullmatch(item["id"]):
                raise DriveError("DRIVE_METADATA_INCOMPLETE")
            if item["id"] in managed:
                _record_disposition(root, item["id"], "MANAGED_STORAGE_EXCLUDED")
                continue
            if item.get("mimeType") == _FOLDER:
                if item["id"] != folder and item["id"] != root["id"]:
                    folders.append(item["id"])
            elif item.get("mimeType") == "application/pdf":
                _observe_pdf(drive, root, run, item, [*path, item["name"]], publish_teaching)
            else:
                _record_disposition(root, item["id"], "UNSUPPORTED_MIME_TYPE")
        token = page.get("nextPageToken")
        if token is None:
            folders.pop(0)
        folders = list(dict.fromkeys(folders))
        execute("UPDATE faheem_mvp.drive_scan_runs SET pending_folders=%s,page_token=%s WHERE id=%s AND state='running'",
                (json_value(folders), token, run["id"]))
    return not folders


def scan_root(drive, root, publish_teaching, run=None, *, page_limit=20, reconcile_limit=100):
    managed = _managed_folder_ids()
    if root["id"] in managed:
        raise DriveError("DRIVE_STORAGE_OVERLAP")
    metadata = drive.metadata(root["id"])
    if (not metadata or metadata.get("trashed", True) or metadata.get("mimeType") != _FOLDER
            or not _inside_drive(root, metadata)):
        raise DriveError("FACULTY_ROOT_UNAVAILABLE")
    parents = metadata.get("parents", [])
    if not isinstance(parents, list):
        raise DriveError("FACULTY_ROOT_UNAVAILABLE")
    if any(isinstance(parent, str) and parent in managed for parent in parents):
        raise DriveError("DRIVE_STORAGE_OVERLAP")
    run = run or active_scan(root["id"])
    if not run or not _inventory(drive, root, run, publish_teaching, page_limit):
        return
    missing = query("""
        SELECT * FROM faheem_mvp.drive_files WHERE root_id=%s AND last_scan_id IS DISTINCT FROM %s
        AND id>%s AND availability IN ('available', 'unavailable') ORDER BY id LIMIT %s
    """, (root["id"], run["id"], run["reconcile_after_id"], reconcile_limit + 1))
    for file in missing[:reconcile_limit]:
        reconsider_missing(drive, root, file, run=run, publish_teaching=publish_teaching)
        execute("UPDATE faheem_mvp.drive_scan_runs SET reconcile_after_id=%s WHERE id=%s AND state='running'",
                (file["id"], run["id"]))
    if len(missing) <= reconcile_limit:
        execute("UPDATE faheem_mvp.drive_scan_runs SET state='completed',completed_at=now() WHERE id=%s AND state='running'",
                (run["id"],))

