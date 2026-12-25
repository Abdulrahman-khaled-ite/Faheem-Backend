"""CLI entrypoint for idempotent Google Drive folder construction and file uploads."""

import argparse
import json
import sys
from pathlib import Path

from .client import DriveOperator, DriveOpsError
from .curriculum import MARKS_CYCLES, build_folder_paths, load_curriculum

SUBFOLDER_CATEGORY_MAP = {
    "محاضرات": "lecture",
    "سلايدات": "slides",
    "دورات": "exercise",
    "سلالم": "exercise",
    "زنقة": "reference",
    "ملحق": "reference",
}


def build_roots_template(
    leaf_ids,
    *,
    start_year=2025,
    evidence_ref="drive:roots:2026-12-25",
    rights_ref="faculty:teaching-approved",
    provider_drive_id=None,
    course_ids=None,
):
    """Build a manifest skeleton compatible with `python manage.py mvp register-roots --dry-run`."""
    course_ids = course_ids or {}
    roots = []
    for path_str, folder_id in sorted(leaf_ids.items()):
        parts = [p for p in path_str.split("/") if p]
        if len(parts) < 2:
            continue
        leaf = parts[-1]
        category = SUBFOLDER_CATEGORY_MAP.get(leaf)
        if not category:
            continue
        course_name = parts[-2]
        entry = {
            "root_id": folder_id,
            "course_id": course_ids.get(course_name, 0),
            "category": category,
            "rights_ref": rights_ref,
        }
        if provider_drive_id:
            entry["provider_drive_id"] = provider_drive_id
        roots.append(entry)
    manifest = {
        "evidence_ref": evidence_ref,
        "start_year": start_year,
        "rights_ref": rights_ref,
        "roots": roots,
    }
    if provider_drive_id:
        manifest["provider_drive_id"] = provider_drive_id
    return manifest


def build_parser():
    parser = argparse.ArgumentParser(
        prog="python -m services.drive_ops",
        description="Idempotent Google Drive folder tree builder and uploader for Faheem.",
    )
    parser.add_argument("--credentials", default=None, help="Path to operator Drive credentials JSON.")
    parser.add_argument("--faculty-readonly", default=None, help="Path to runtime read-only Faculty key (guardrail).")
    sub = parser.add_subparsers(dest="command", required=True)

    folders = sub.add_parser("ensure-folders", help="Create or verify canonical Drive folder trees idempotently.")
    folders.add_argument("--root-id", required=True, help="Target parent Google Drive folder ID.")
    folders.add_argument("--plan", choices=["study", "marks", "full", "custom"], default="study")
    folders.add_argument("--curriculum-file", type=Path, default=None)
    folders.add_argument("--custom-paths-file", type=Path, default=None)
    folders.add_argument("--years", nargs="*", default=None, help="Filter faculty years, e.g. 'سنة اولى'.")
    folders.add_argument("--academic-years", nargs="*", default=["2025", "2026"])
    folders.add_argument("--cycles", nargs="*", default=list(MARKS_CYCLES))
    folders.add_argument("--include-root-containers", action="store_true")
    folders.add_argument("--emit-roots-file", type=Path, default=None)
    folders.add_argument("--start-year", type=int, default=2025)
    folders.add_argument("--dry-run", action="store_true")

    single = sub.add_parser("upload-file", help="Upload a single file to Drive.")
    single.add_argument("--file", required=True, type=Path)
    single.add_argument("--folder-id", default=None)
    single.add_argument("--root-id", default=None)
    single.add_argument("--drive-path", default="")
    single.add_argument("--name", default=None)
    single.add_argument("--on-conflict", choices=["skip", "replace", "new_revision"], default="skip")
    single.add_argument("--create-folders", action="store_true")
    single.add_argument("--dry-run", action="store_true")

    batch = sub.add_parser("upload-batch", help="Upload multiple files from a folder tree or JSON manifest.")
    batch.add_argument("--root-id", default=None)
    source = batch.add_mutually_exclusive_group(required=True)
    source.add_argument("--source-dir", type=Path)
    source.add_argument("--manifest", type=Path)
    batch.add_argument("--drive-prefix", nargs="*", default=[])
    batch.add_argument("--on-conflict", choices=["skip", "replace", "new_revision"], default="skip")
    batch.add_argument("--no-create-folders", action="store_true")
    batch.add_argument("--report-file", type=Path, default=None)
    batch.add_argument("--dry-run", action="store_true")

    return parser


def main(argv=None, *, operator=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    op = operator or DriveOperator(
        credentials_path=args.credentials,
        faculty_readonly_credentials_path=args.faculty_readonly,
    )
    try:
        if args.command == "ensure-folders":
            curriculum = load_curriculum(args.curriculum_file) if args.curriculum_file else None
            custom_paths = (
                json.loads(args.custom_paths_file.read_text(encoding="utf-8"))
                if args.custom_paths_file
                else None
            )
            paths = build_folder_paths(
                args.plan,
                curriculum=curriculum,
                years=args.years,
                academic_years=args.academic_years,
                cycles=tuple(args.cycles),
                custom_paths=custom_paths,
                include_root_containers=args.include_root_containers,
            )
            result = op.ensure_tree(args.root_id, paths, dry_run=args.dry_run)
            if args.emit_roots_file:
                template = build_roots_template(
                    result["leaf_ids"],
                    start_year=args.start_year,
                    provider_drive_id=result.get("drive_id"),
                )
                args.emit_roots_file.write_text(json.dumps(template, ensure_ascii=False, indent=2), encoding="utf-8")
                result["roots_template_file"] = str(args.emit_roots_file)
        elif args.command == "upload-file":
            result = op.upload_file(
                args.file,
                folder_id=args.folder_id,
                root_id=args.root_id,
                drive_path=args.drive_path,
                remote_name=args.name,
                on_conflict=args.on_conflict,
                create_folders=args.create_folders,
                dry_run=args.dry_run,
            )
        else:
            result = op.upload_batch(
                root_id=args.root_id,
                source_dir=args.source_dir,
                manifest_path=args.manifest,
                drive_prefix=args.drive_prefix,
                on_conflict=args.on_conflict,
                create_folders=not args.no_create_folders,
                dry_run=args.dry_run,
                report_path=args.report_file,
            )
    except (DriveOpsError, ValueError, OSError) as error:
        print(json.dumps({"error": str(error)}, ensure_ascii=False), file=sys.stderr)
        return 2
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 1 if result.get("failed_count", 0) > 0 else 0
