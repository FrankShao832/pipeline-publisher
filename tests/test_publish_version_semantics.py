"""The published version is the version written on the file.

Measured 2026-11-28 (Houdini, Rehearsal01): the DCC hook version-upp'ed the
scene *and* the version came from the publish-tree scan, so the title bar read
``v006`` while the publish was ``v005`` — every single time. Three rules replace
that:

1. A source that carries a version **names** the publish. Script files are the
   artist's to number, and this is the only way "the number in the title bar is
   the number that was published" can be true.
2. A source with no number of its own is numbered by the store — a cache
   version is an artifact version, not a file version.
3. Publishes are immutable. The same version of the same stream is refused, not
   silently overwritten, and gaps (a v006 that was never published) are fine.
"""

from pathlib import Path

import pytest

from publisher.core.models.enums import PublishType
from publisher.core.services.publish_service import PublishRequest, PublishService


@pytest.fixture
def roots(tmp_path):
    project_root = tmp_path / 'projects'
    publish_root = tmp_path / 'publish'
    (project_root / 'Demo' / 'seq01' / 'shot001' / 'fx' / 'cache').mkdir(parents=True)
    publish_root.mkdir()
    return project_root, publish_root


def _context(project_root: Path, publish_root: Path) -> dict:
    return {
        'project': 'Demo',
        'sequence': 'seq01',
        'shot': 'shot001',
        'department': 'fx',
        'dcc': 'houdini',
        'project_root': str(project_root),
        'publish_root': str(publish_root),
    }


def _source(project_root: Path, sub: str, name: str, text: str = '# take 1\n') -> Path:
    folder = project_root / 'Demo' / 'seq01' / 'shot001' / 'fx' / sub
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / name
    path.write_text(text)
    return path


def _publish(source: Path, context: dict, publish_type=PublishType.SCRIPT):
    return PublishService().execute_publish(
        PublishRequest(
            source_path=str(source),
            publish_type=publish_type,
            context=context,
        )
    )


def test_published_version_is_the_version_on_the_file(roots):
    """v005 in the title bar → v005 in the publish tree, not v001."""
    project_root, publish_root = roots
    ctx = _context(project_root, publish_root)

    result = _publish(_source(project_root, 'script', 'shot001_fx_v005.hip'), ctx)

    assert result.success, result.message
    assert result.version == 'v005'
    assert Path(result.publish_path).exists()


def test_republishing_the_same_version_is_refused(roots):
    """Immutable publishes: the old record keeps its bytes."""
    project_root, publish_root = roots
    ctx = _context(project_root, publish_root)
    source = _source(project_root, 'script', 'shot001_fx_v005.hip')

    first = _publish(source, ctx)
    assert first.success, first.message

    source.write_text('# take 2 — should never reach the publish tree\n')
    second = _publish(source, ctx)

    assert second.success is False
    assert second.error == 'VERSION_EXISTS'
    assert 'already published' in second.message
    assert Path(first.publish_path).read_text() == '# take 1\n'


def test_version_numbers_may_have_gaps(roots):
    """v006 never published is fine — only monotonic, not contiguous."""
    project_root, publish_root = roots
    ctx = _context(project_root, publish_root)

    first = _publish(_source(project_root, 'script', 'shot001_fx_v005.hip'), ctx)
    second = _publish(_source(project_root, 'script', 'shot001_fx_v007.hip'), ctx)

    assert (first.success, first.version) == (True, 'v005')
    assert (second.success, second.version) == (True, 'v007')


def test_unversioned_source_is_numbered_by_the_store(roots):
    """A cache has no number of its own, so the publish store supplies it."""
    project_root, publish_root = roots
    ctx = _context(project_root, publish_root)
    cache = _source(project_root, 'cache', 'shot001_fx.usd', 'usd: cache\n')

    first = _publish(cache, ctx, PublishType.CACHE)
    second = _publish(cache, ctx, PublishType.CACHE)

    assert (first.success, first.version) == (True, 'v001')
    assert (second.success, second.version) == (True, 'v002')
