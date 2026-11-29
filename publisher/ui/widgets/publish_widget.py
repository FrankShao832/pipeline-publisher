"""
Publish widget for Pipeline Publisher.

Provides the publish operation UI including file selection,
publish type selection, notes, and execution.
"""

from pathlib import Path
import os
from typing import Optional

from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QFormLayout,
    QPushButton, QLabel, QComboBox, QTextEdit, QLineEdit,
    QFileDialog, QFrame, QGroupBox, QMessageBox,
)
from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtGui import QFont

from publisher.core.file_system.cache_lookup import (
    is_cache_file,
    lookup_cache_source,
)
from publisher.core.models.enums import PublishType
from publisher.core.services.publish_service import PublishService, PublishRequest, PublishResult


class PublishWidget(QWidget):
    """
    Publish operation widget.

    Provides a complete publish interface:
    - Source file path selection with Browse button
    - Publish type dropdown (from PublishType enum)
    - Publish notes input
    - Publish button with status feedback
    - Version display

    Signals:
        publish_requested: Emitted when user clicks Publish (dict = PublishRequest data)
        publish_completed: Emitted when publish finishes (dict = PublishResult data)
    """

    publish_requested = Signal(dict)
    publish_completed = Signal(dict)
    publish_readiness_changed = Signal(bool)  # emitted when source path changes

    def __init__(self, parent: Optional[QWidget] = None,
                 publish_service: Optional[PublishService] = None,
                 save_before_publish: bool = False,
                 pre_publish_hook=None,
                 version_up_hook=None):
        """Initialize publish widget.

        Args:
            parent: Parent widget
            publish_service: Optional PublishService for direct execution.
                            If not provided, emits publish_requested signal instead.
            save_before_publish: If True, version-up the source file before publishing
                                (standalone/Save & Publish mode).
            pre_publish_hook: Optional callable() -> Optional[str]. Called before
                             publish to do DCC-specific prep (e.g. save the open
                             Houdini scene). If it returns a string, the source path
                             is updated to that value and used for the publish.
                             It must NOT version up: since 2026-11-28 the published
                             version is the one written on the file, so a silent
                             bump made the title bar disagree with the publish.
            version_up_hook: Optional callable() -> Optional[str]. Only called when
                             the user answers "yes" to the "version already
                             published" offer. Saves the scene as the next free
                             version and returns that path.
        """
        super().__init__(parent)
        self.publish_service = publish_service
        self.save_before_publish = save_before_publish
        self.pre_publish_hook = pre_publish_hook
        self.version_up_hook = version_up_hook
        self._current_version: Optional[str] = None
        self._last_result: Optional[PublishResult] = None

        self.setup_ui()
        self.connect_signals()

    def setup_ui(self):
        """Set up the publishing widget UI."""
        main_layout = QVBoxLayout()
        main_layout.setContentsMargins(0, 0, 0, 0)
        main_layout.setSpacing(8)

        # ── Header ──
        header = QLabel("Publish")
        header.setStyleSheet("""
            QLabel {
                font-size: 20px;
                font-weight: bold;
                color: #0078d4;
                background-color: transparent;
                border: none;
                padding: 4px 0px;
            }
        """)
        main_layout.addWidget(header)

        # ── Publish Form Group ──
        form_group = QGroupBox()
        form_group.setStyleSheet("""
            QGroupBox {
                border: 1px solid #444444;
                border-radius: 4px;
                margin-top: 8px;
                padding-top: 8px;
                background-color: transparent;
            }
            QGroupBox::title {
                subcontrol-origin: margin;
                subcontrol-position: top left;
                padding: 0 8px;
                background-color: transparent;
                color: #0078d4;
            }
            QGroupBox QLabel {
                font-size: 14px;
                background-color: transparent;
                border: none;
                padding: 2px 4px;
            }
            QLineEdit, QComboBox, QTextEdit {
                font-size: 14px;
                background-color: #2b2b2b;
                border: 1px solid #444444;
                border-radius: 4px;
                color: #ffffff;
                padding: 4px 8px;
            }
            QComboBox::drop-down {
                border: none;
                padding-right: 8px;
            }
            QComboBox QAbstractItemView {
                background-color: #2b2b2b;
                color: #ffffff;
                selection-background-color: #0078d4;
            }
        """)

        form_layout = QFormLayout()
        form_layout.setSpacing(8)
        form_layout.setContentsMargins(12, 20, 12, 12)

        # Source file path with Browse button
        source_layout = QHBoxLayout()
        source_layout.setSpacing(4)

        self.source_path_edit = QLineEdit()
        self.source_path_edit.setPlaceholderText("Select source file or auto-detect...")
        self.source_path_edit.setReadOnly(False)
        source_layout.addWidget(self.source_path_edit)

        self.browse_btn = QPushButton("Browse")
        self.browse_btn.setMinimumWidth(100)
        self.browse_btn.setStyleSheet("""
            QPushButton {
                background-color: #4a4a4a;
                color: #ffffff;
                border: 1px solid #555555;
                border-radius: 4px;
                padding: 4px 12px;
                font-size: 13px;
                font-weight: bold;
                min-height: 28px;
            }
            QPushButton:hover {
                background-color: #5a5a5a;
                border-color: #666666;
            }
            QPushButton:pressed {
                background-color: #3a3a3a;
            }
        """)
        source_layout.addWidget(self.browse_btn)

        form_layout.addRow("Source:", source_layout)

        # Publish type dropdown
        self.publish_type_combo = QComboBox()
        for pt in PublishType:
            self.publish_type_combo.addItem(pt.display_name() if hasattr(pt, 'display_name') else pt.value.upper(), pt.value)
        # Set default to SCRIPT
        script_idx = self.publish_type_combo.findData(PublishType.SCRIPT.value)
        if script_idx >= 0:
            self.publish_type_combo.setCurrentIndex(script_idx)
        form_layout.addRow("Type:", self.publish_type_combo)

        # Choosing "Cache" while the source is still the work file has to be
        # resolved (or refused) — see _on_publish_type_changed. These two keep
        # that dance from recursing when we set the combo ourselves.
        self._last_publish_type = PublishType.SCRIPT
        self._suppress_type_change = False

        # Version display (read-only)
        self.version_label = QLabel("—")
        self.version_label.setStyleSheet("""
            QLabel {
                font-weight: bold;
                font-size: 14px;
                color: #4caf50;
                background-color: transparent;
                border: none;
                padding: 2px 4px;
            }
        """)
        form_layout.addRow("Version:", self.version_label)

        # Publish notes
        self.notes_edit = QTextEdit()
        self.notes_edit.setPlaceholderText("Optional publish notes...")
        self.notes_edit.setMaximumHeight(80)
        form_layout.addRow("Notes:", self.notes_edit)

        # Status display (inside form group, under Notes)
        self.status_label = QLabel("Ready")
        self.status_label.setStyleSheet("""
            QLabel {
                font-weight: normal;
                font-size: 14px;
                color: #cccccc;
                background-color: transparent;
                border: none;
                padding: 2px 4px;
            }
        """)
        form_layout.addRow("Status:", self.status_label)

        form_group.setLayout(form_layout)
        main_layout.addWidget(form_group)

        # ── Publish Button (layout managed externally) ──
        self.publish_btn = QPushButton("▶ Publish")
        self.publish_btn.setStyleSheet("""
            QPushButton {
                background-color: #0078d4;
                color: #ffffff;
                border: none;
                border-radius: 4px;
                padding: 8px 16px;
                font-size: 21px;
                font-weight: bold;
                min-height: 36px;
            }
            QPushButton:hover {
                background-color: #1084d8;
            }
            QPushButton:pressed {
                background-color: #005a9e;
            }
            QPushButton:disabled {
                background-color: #444444;
                color: #888888;
            }
        """)
        self.publish_btn.setEnabled(False)
        main_layout.addWidget(self.publish_btn)

        self.setLayout(main_layout)

    def connect_signals(self):
        """Connect UI signals to handlers."""
        self.browse_btn.clicked.connect(self._on_browse)
        self.publish_btn.clicked.connect(self._on_publish_clicked)
        self.source_path_edit.textChanged.connect(self._on_source_changed)
        self.publish_type_combo.currentIndexChanged.connect(
            self._on_publish_type_changed
        )

    # ── Public Methods ──

    _EXT_TO_TYPE = {
        ".usd": PublishType.CACHE, ".usda": PublishType.CACHE,
        ".usdc": PublishType.CACHE, ".usdz": PublishType.CACHE,
        ".abc": PublishType.CACHE, ".bgeo": PublishType.CACHE,
        ".hip": PublishType.SCRIPT, ".hipnc": PublishType.SCRIPT,
        ".ma": PublishType.SCRIPT, ".nk": PublishType.SCRIPT,
    }

    def _apply_inferred_type(self, path: str) -> None:
        """Auto-pick the publish type from the source file extension."""
        ext = Path(path).suffix.lower()
        inferred = self._EXT_TO_TYPE.get(ext)
        if inferred is not None:
            idx = self.publish_type_combo.findData(inferred.value)
            if idx >= 0:
                self.publish_type_combo.setCurrentIndex(idx)

    @Slot(int)
    def _on_publish_type_changed(self, index: int) -> None:
        """Resolve (or refuse) a Cache publish chosen over a work file.

        The publisher copies files and never converts them, so selecting
        ``Cache`` while the source is still ``<name>.hip`` can only produce a
        ``.hip`` inside a cache folder. Instead of silently copying the wrong
        file, look for the exported cache beside the work file:

        * nothing there -> say so, bounce the combo back to the previous type;
        * something there -> name it, show when it was created, and let the
          artist confirm before the source is switched over.

        The DCC still owns the export. This only decides *which file to copy*.
        """
        if self._suppress_type_change:
            return

        publish_type = self.get_publish_type()

        if publish_type is not PublishType.CACHE:
            self._last_publish_type = publish_type
            return

        source_path = self.get_source_path()
        if source_path and is_cache_file(source_path):
            # Already pointing at a cache file — nothing to resolve.
            self._last_publish_type = publish_type
            return

        lookup = lookup_cache_source(source_path)
        if lookup is None:
            self._revert_publish_type()
            self.set_status("✗ No source file to look a cache up beside", "warning")
            return

        if not lookup.found:
            self._revert_publish_type()
            self.set_status(
                f"✗ No USD in {lookup.cache_dir} — export it first", "warning"
            )
            QMessageBox.information(
                self,
                "Cache publish",
                f"No USD found in:\n{lookup.cache_dir}\n\n"
                "Export the cache from the DCC first, then select Cache again.",
            )
            return

        candidate = lookup.candidate
        stale_note = (
            "\n\n⚠ This cache is older than the work file — re-export before "
            "publishing if the scene has changed."
            if candidate.is_older_than(source_path)
            else ""
        )
        answer = QMessageBox.question(
            self,
            "Cache publish",
            f"Publish this cache file?\n\n"
            f"File: {candidate.filename}\n"
            f"Created: {candidate.created_text}\n"
            f"Folder: {lookup.cache_dir}{stale_note}",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.Yes,
        )
        if answer != QMessageBox.StandardButton.Yes:
            self._revert_publish_type()
            self.set_status("Cache publish cancelled — source left unchanged", "info")
            return

        # set_source_path refreshes the version and re-applies the type
        # inference; that second pass is a no-op because the source is now a
        # cache file (see the early return above).
        self.set_source_path(str(candidate.path))
        self._last_publish_type = PublishType.CACHE
        self.set_status(
            f"✓ Cache source: {candidate.filename} ({candidate.created_text})",
            "success",
        )

    def _revert_publish_type(self) -> None:
        """Put the type combo back where it was, without re-entering the handler."""
        self._suppress_type_change = True
        try:
            idx = self.publish_type_combo.findData(self._last_publish_type.value)
            if idx >= 0:
                self.publish_type_combo.setCurrentIndex(idx)
        finally:
            self._suppress_type_change = False

    @staticmethod
    def _version_from_name(path: str):
        """Extract trailing _vNNN version token from a filename."""
        import re
        m = re.search(r'_v(\d+)', Path(path).stem, re.IGNORECASE)
        if not m:
            return None
        num = int(m.group(1))
        return f"v{str(num).zfill(len(m.group(1)))}"

    def set_source_path(self, path: str):
        """Set the source file path programmatically (refreshes type + version).

        Args:
            path: Absolute path to the source file
        """
        self.source_path_edit.setText(path)
        self._apply_inferred_type(path)
        self.set_version(self._version_from_name(path))

    def get_source_path(self) -> str:
        """Get the current source file path."""
        return self.source_path_edit.text().strip()

    def set_publish_type(self, publish_type: PublishType):
        """Set the publishing type dropdown."""
        idx = self.publish_type_combo.findData(publish_type.value)
        if idx >= 0:
            self.publish_type_combo.setCurrentIndex(idx)

    def get_publish_type(self) -> PublishType:
        """Get the selected publishing type."""
        data = self.publish_type_combo.currentData()
        return PublishType(data)

    def set_version(self, version: Optional[str]):
        """Set the displayed version number.

        Args:
            version: Version string like 'v001' or None to show '—'
        """
        self._current_version = version
        if version:
            self.version_label.setText(version)
            self.version_label.setStyleSheet("""
                QLabel {
                    font-weight: bold;
                    font-size: 14px;
                    color: #4caf50;
                    background-color: transparent;
                    border: none;
                    padding: 2px 4px;
                }
            """)
        else:
            self.version_label.setText("—")
            self.version_label.setStyleSheet("""
                QLabel {
                    font-weight: normal;
                    font-size: 14px;
                    color: #888888;
                    background-color: transparent;
                    border: none;
                    padding: 2px 4px;
                }
            """)

    def set_status(self, message: str, status_type: str = "info"):
        """Update the status label with color-coded message.

        Args:
            message: Status text to display
            status_type: 'info', 'success', 'warning', or 'error'
        """
        colors = {
            "info": "#cccccc",
            "success": "#4caf50",
            "warning": "#ff9800",
            "error": "#f44336",
        }
        color = colors.get(status_type, "#cccccc")
        self.status_label.setStyleSheet(f"""
            QLabel {{
                font-weight: normal;
                font-size: 14px;
                color: {color};
                background-color: transparent;
                border: none;
                padding: 2px 4px;
            }}
        """)
        self.status_label.setText(message)

    def set_publish_service(self, publish_service: PublishService):
        """Set or update the publish service.

        Args:
            publish_service: PublishService instance
        """
        self.publish_service = publish_service

    def get_publish_request(self) -> Optional[dict]:
        """Build a publish request dict from current UI state.

        Returns:
            Dict with source_path, publish_type, note fields,
            or None if source path is empty.
        """
        source_path = self.get_source_path()
        if not source_path:
            return None

        return {
            'source_path': source_path,
            'publish_type': self.get_publish_type(),
            'note': self.notes_edit.toPlainText().strip(),
        }

    def trigger_publish(self):
        """Programmatically trigger a publish (called from external button)."""
        self._on_publish_clicked()

    def reset(self):
        """Reset the widget to initial state."""
        self.source_path_edit.clear()
        self.notes_edit.clear()
        self.set_version(None)
        self.set_status("Ready", "info")
        self.publish_btn.setEnabled(False)
        self._last_result = None

    # ── Slots ──

    @Slot()
    def _on_browse(self):
        """Open file browser dialog for source file selection.

        Start directory priority:
            1. directory of the source path already filled in the field
            2. $JOB (hatch launches DCCs with JOB = <seq>/<shot>/<task> workdir)
            3. current working directory, then home as a last resort
        """
        current = self.get_source_path()
        start_dir = os.path.dirname(current) if current else ""
        if not start_dir or not os.path.isdir(start_dir):
            start_dir = os.getenv("JOB", "")
        if not start_dir or not os.path.isdir(start_dir):
            start_dir = os.getcwd()
        if not os.path.isdir(start_dir):
            start_dir = str(Path.home())

        file_path, _ = QFileDialog.getOpenFileName(
            self,
            "Select Source File",
            start_dir,
            "All Files (*)",
        )
        if file_path:
            self.set_source_path(file_path)

    @Slot()
    def _on_publish_clicked(self):
        """Handle publish button click."""
        source_path = self.get_source_path()
        if not source_path:
            self.set_status("✗ No source file selected", "warning")
            return

        # ── Pre-publish hook (DCC-specific: save scene, version up, etc.) ──
        if self.pre_publish_hook:
            try:
                new_source = self.pre_publish_hook()
                if new_source:
                    self.set_source_path(new_source)
                    source_path = new_source
            except Exception as e:
                self.set_status(f"✗ Pre-publish failed: {e}", "error")
                self.publish_btn.setEnabled(True)
                self.publish_readiness_changed.emit(True)
                self.publish_btn.setText("▶ Publish")
                return

        # Build publish request data
        request_data = self.get_publish_request()
        if not request_data:
            return

        # Disable button during publish
        self.publish_btn.setEnabled(False)
        self.publish_readiness_changed.emit(False)
        self.publish_btn.setText("Publishing...")
        self.set_status("Publishing...", "info")

        if self.publish_service:
            # Direct execution mode
            context = self._build_context()
            if not context:
                self.set_status("✗ Missing publish context", "error")
                self.publish_btn.setEnabled(True)
                self.publish_readiness_changed.emit(True)
                self.publish_btn.setText("▶ Publish")
                return

            request = PublishRequest(
                source_path=source_path,
                publish_type=self.get_publish_type(),
                context=context,
                note=request_data.get('note', ''),
                save_before_publish=self.save_before_publish,
            )
            result = self.publish_service.execute_publish(request)

            # Publishes are immutable: the same version of the same stream is
            # never written twice. Offer the only way forward — a new version —
            # as an explicit choice. Before 2026-11-28 the bump was silent and
            # happened on every publish, so the title bar always named a version
            # one ahead of the one that was actually published.
            if (not result.success
                    and getattr(result, "error", None) == "VERSION_EXISTS"
                    and self.version_up_hook is not None):
                answer = QMessageBox.question(
                    self,
                    "Version already published",
                    f"{result.message}\n\nVersion up the scene and publish the "
                    "new version?",
                    QMessageBox.Yes | QMessageBox.No,
                    QMessageBox.Yes,
                )
                if answer == QMessageBox.Yes:
                    new_source = self.version_up_hook()
                    if new_source:
                        self.set_source_path(new_source)
                        self.publish_btn.setEnabled(True)
                        self.publish_btn.setText("▶ Publish")
                        self.publish_readiness_changed.emit(True)
                        self._on_publish_clicked()
                        return

            self._handle_result(result)
        else:
            # Signal mode - emit for parent to handle
            self.publish_requested.emit(request_data)

    @Slot(str)
    def _on_source_changed(self, text: str):
        """Enable/disable publish button based on source path."""
        ready = bool(text.strip())
        self.publish_btn.setEnabled(ready)
        self.publish_readiness_changed.emit(ready)

    # ── Internal Helpers ──

    def _handle_result(self, result: PublishResult):
        """Handle publish result.

        Args:
            result: PublishResult from PublishService
        """
        self._last_result = result
        self.publish_btn.setEnabled(True)
        self.publish_readiness_changed.emit(True)
        self.publish_btn.setText("▶ Publish")

        if result.success:
            self.set_version(result.version)
            self.set_status(f"✓ Published: {result.version}", "success")
        else:
            self.set_status(f"✗ {result.message}", "error")

        # Emit completion signal
        self.publish_completed.emit({
            'success': result.success,
            'message': result.message,
            'version': result.version,
            'publish_path': result.publish_path,
            'error': result.error,
        })

    def _build_context(self) -> Optional[dict]:
        """
        Build context dict from parent widget or environment.
        
        Attempts to get context from a parent ContextWidget,
        or falls back to environment variables.
        
        Returns:
            Context dict or None if context is incomplete
        """
        # Try to find ContextWidget in parent hierarchy
        parent = self.parent()
        while parent is not None:
            if hasattr(parent, 'context_widget') and hasattr(parent.context_widget, 'get_context_data'):
                context_data = parent.context_widget.get_context_data()
                return {
                    'project': context_data.get('project', 'Not set'),
                    'sequence': context_data.get('sequence', 'Not set'),
                    'shot': context_data.get('shot', 'Not set'),
                    'department': context_data.get('department', 'Not set').lower(),
                    'dcc': context_data.get('dcc', ''),
                    'project_root': context_data.get('project_root', 'Not set'),
                    'publish_root': context_data.get('publish_root', 'Not set'),
                }
            parent = parent.parent()

        # Fallback to environment variables
        import os
        return {
            'project': os.getenv('SHOW', 'Not set'),
            'sequence': os.getenv('SEQ', 'Not set'),
            'shot': os.getenv('SHOT', 'Not set'),
            'department': os.getenv('PIPELINE_DEPARTMENT', os.getenv('ROLE', 'Not set')).lower(),
            'dcc': os.getenv('PIPELINE_DCC', ''),
            'project_root': os.getenv('PROJECT_ROOT', 'Not set'),
            'publish_root': os.getenv('PUBLISH_ROOT', 'Not set'),
        }

    def cleanup(self):
        """Cleanup resources."""
        pass
