"""
Publish service for Pipeline Publisher.

Core business logic for publishing operations.
Supports dual mode: simple (file-only) and full (with database).

Publish flow:
1. validate_context()  — Verify required fields are complete
2. validate_source()   — Confirm source file exists
3. determine_version() — Auto-increment version number
4. build_target_path() — Construct target publish path
5. check_duplicate()   — Check if already published (optional)
6. copy_file()         — Copy source to publish directory
7. record()            — Log result (database in full mode)
8. return PublishResult
"""

import logging
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional, Dict, Any

from publisher.core.file_system.path_builder import PathBuilder
from publisher.core.file_system.department_path import (
    is_dcc_token,
    publish_stem_for_source,
    split_stem,
)
from publisher.core.file_system.file_manager import FileManager
from publisher.core.models.enums import PublishType
from publisher.core.logging_config import get_logger


@dataclass
class PublishRequest:
    """Request data for a publish operation."""
    source_path: str
    publish_type: PublishType
    context: Dict[str, str]  # project, sequence, shot, department, publish_root, project_root
    note: str = ""
    save_before_publish: bool = False  # If True, save source as new version before publishing


@dataclass
class PublishResult:
    """Result of a publish operation."""
    success: bool
    message: str
    publish_path: Optional[str] = None
    version: Optional[str] = None
    error: Optional[str] = None


# Required context fields for validation
REQUIRED_CONTEXT_FIELDS = [
    'project', 'sequence', 'shot', 'department', 'publish_root'
]


class PublishService:
    """
    Core publish service with dual-mode support.

    Simple mode (enable_database=False):
    - File copy + console logging only
    - No external dependencies

    Full mode (enable_database=True):
    - File copy + console logging
    - PostgreSQL persistence (requires publish_repository)
    """

    def __init__(
        self,
        file_manager: Optional[FileManager] = None,
        path_builder: Optional[PathBuilder] = None,
        enable_database: bool = False,
        publish_repository=None,  # Optional database repository (legacy)
        record_publish=None,      # callable(context, file_path, version, user, note)
    ):
        self.file_manager = file_manager or FileManager()
        self.path_builder = path_builder or PathBuilder()
        self.enable_database = enable_database
        self.publish_repository = publish_repository
        self.record_publish = record_publish
        self.logger = get_logger('services.publish')

    def execute_publish(self, request: PublishRequest) -> PublishResult:
        """
        Execute a publish operation with full validation and error handling.

        Args:
            request: PublishRequest with source path, type, and context

        Returns:
            PublishResult with success/failure status and details
        """
        try:
            # Step 1: Validate context
            context = request.context
            missing = self._validate_context(context)
            if missing:
                return PublishResult(
                    success=False,
                    message=f"Missing required context fields: {', '.join(missing)}",
                    error="validation_error",
                )

            # Step 2: Validate source file
            source = Path(request.source_path)
            if not self.file_manager.file_exists(source):
                return PublishResult(
                    success=False,
                    message=f"Source file not found: {source}",
                    error="file_not_found",
                )

            # Step 3: Determine version
            project = context['project']
            sequence = context['sequence']
            shot = context['shot']
            department = context['department']
            publish_root = context['publish_root']
            publish_type = request.publish_type.value

            # The publish tree mirrors the work tree it came from:
            # <dept> when the department holds a single app, <dept>/<dcc> when
            # the work dir is nested. The department slot is never filled with
            # a dcc name — that was the old leak.
            dept_slot, dcc_slot = department, None
            if is_dcc_token(department):
                self.logger.warning(
                    f"Department slot holds a DCC name ({department!r}); "
                    "publishing under it recreates the old dcc-segment tree. "
                    "Set PIPELINE_DEPARTMENT to the owning department instead."
                )
            project_root = context.get('project_root') or os.getenv('PROJECT_ROOT', '')
            if project_root:
                stem = publish_stem_for_source(
                    source, project_root, project, sequence, shot, department,
                )
                dept_slot, dcc_slot = split_stem(stem)

            # The type directory (e.g., .../fx/houdini/script/) holds the
            # version subdirs, so the counter is scoped by
            # (department[, dcc], publish type) and cannot collide across
            # departments.
            version_parent = self.path_builder.build_publish_type_dir(
                publish_root=publish_root,
                project=project,
                sequence=sequence,
                shot=shot,
                department=dept_slot,
                publish_type=publish_type,
                dcc=dcc_slot,
            )

            # Step 4a: Save & version-up — standalone dev mode only.
            #
            # Standalone has no DCC to save its own file, so the service copies
            # it to the next version before publishing. Inside a DCC the hook
            # has already saved the work file and the artist owns the number.
            if request.save_before_publish:
                new_name = self.path_builder.version_up_filename(source.name)
                versioned_source = source.parent / new_name
                self.file_manager.copy_file(source, versioned_source, overwrite=True)
                self.logger.info(f"Saved as new version: {versioned_source}")
                source = versioned_source

            # Step 4b: Derive the publish version.
            #
            # A source that carries a version *names* the publish: script files
            # are versioned by the artist (v004 → v005), and that is the only
            # way "the number in the title bar is the number that was published"
            # can be true. Files with no number of their own (caches:
            # re_test_001_fx.usd) are numbered by the store, because a cache
            # version is an artifact version, not a file version.
            #
            # 2026-11-28, measured: the DCC hooks version-upp'ed the work file
            # *and* the version came from next_version() here, so the window
            # said v006 while the publish was v005 — every single time.
            source_version = self.path_builder.extract_version(str(source))
            if source_version:
                version = source_version
                if (version_parent / version).is_dir():
                    # Publishes are immutable: writing the same version of the
                    # same stream twice would replace a record that shots may
                    # already reference. The UI offers a version-up instead.
                    label = getattr(publish_type, "value", publish_type)
                    return PublishResult(
                        success=False,
                        message=(
                            f"{label} {version} is already published — "
                            f"version up the file to publish again"
                        ),
                        version=version,
                        error="VERSION_EXISTS",
                    )
            else:
                version = self.path_builder.next_version(version_parent)

            # Step 4c: Build target path with publish-versioned filename
            pub_filename = self.path_builder.publish_filename(source.name, version)
            target = self.path_builder.build_publish_path(
                publish_root=publish_root,
                project=project,
                sequence=sequence,
                shot=shot,
                department=dept_slot,
                publish_type=publish_type,
                version=version,
                filename=pub_filename,
                dcc=dcc_slot,
            )

            # Step 5: Check duplicate (simple mode: skip if already exists?)
            if target.exists() and not self.enable_database:
                # In simple mode, allow overwrite silently
                pass

            # Step 6: Copy file
            self.file_manager.copy_file(source, target, overwrite=True)

            # Step 7: Log result
            self.logger.info(
                f"Published {source.name} → {target} "
                f"[{publish_type}] {version} "
                f"(db={'on' if self.enable_database else 'off'})"
            )

            # Step 8: Record to Asset Manager database
            if self.record_publish:
                try:
                    self.record_publish(
                        context=context,
                        file_path=str(target),
                        version=version,
                        note=request.note,
                    )
                    self.logger.info(f"Asset version created for {target}")
                except Exception as e:
                    self.logger.error(f"Failed to record asset version: {e}")
            elif self.enable_database and self.publish_repository:
                # Legacy path via old PublishRepository
                try:
                    self.publish_repository.save_publish({
                        'source_path': str(source),
                        'publish_path': str(target),
                        'version': version,
                        'publish_type': publish_type,
                        'context': context,
                        'note': request.note,
                    })
                    self.logger.info(f"Database record saved for {target}")
                except Exception as e:
                    self.logger.error(f"Failed to save database record: {e}")

            return PublishResult(
                success=True,
                message=f"Published successfully: {source.name} → {version}",
                publish_path=str(target),
                version=version,
            )

        except FileNotFoundError as e:
            return PublishResult(
                success=False,
                message=str(e),
                error="file_not_found",
            )
        except Exception as e:
            self.logger.error(f"Publish failed: {e}", exc_info=True)
            return PublishResult(
                success=False,
                message=f"Publish failed: {str(e)}",
                error="unexpected_error",
            )

    def _validate_context(self, context: Dict[str, str]) -> list:
        """
        Validate that all required context fields are present and non-empty.

        Returns:
            List of missing field names (empty list if all valid)
        """
        missing = []
        for field in REQUIRED_CONTEXT_FIELDS:
            value = context.get(field, '')
            if not value or value == 'Not set':
                missing.append(field)
        return missing
