# SPDX-License-Identifier: AGPL-3.0-only
# GXWorks Agent by Arienax. See LICENSE and ADDITIONAL-TERMS.md (AGPLv3 Section 7).

"""Keep presentation tests independent of the user's saved application locale."""

from tools.offline_inputs import private_path, private_root

import sys

# Research modules are optional offline test inputs, never product imports.
sys.path.extend(str(path) for path in (private_root(), private_path('research')) if path.is_dir())

import pytest

pytest_plugins = ['tests.check_approval']

from shared.i18n import set_language


@pytest.fixture
def synthetic_gx3_access(monkeypatch):
    """Hand-built test archives have no GX Works3 lock metadata or native runtime."""
    monkeypatch.setattr("gx3.protection.locked_pous", lambda raw: False)


@pytest.hookimpl(tryfirst=True)
def pytest_collection_modifyitems(items):
    root = private_root()
    missing = not any((root / folder).is_dir() for folder in (
        "research", "benchmarks", "resources/knowledge", "tests/fixtures",
    ))
    for item in items:
        if {"private_manual_evidence", "private_manual_registry_state", "legacy_generation_context"}.intersection(
                getattr(item, "fixturenames", ())):
            item.add_marker(pytest.mark.private_materials)
        if missing and item.get_closest_marker("private_materials"):
            item.add_marker(pytest.mark.skip(reason="private materials unavailable (GXWORKS_AGENT_PRIVATE_ROOT)"))


@pytest.fixture(scope='session')
def legacy_generation_context():
    from tests.private_materials import require_private_path
    require_private_path("research/baselines/generation_context.py")
    from research.baselines import generation_context
    return generation_context


@pytest.fixture(scope='session')
def private_manual_registry_state(tmp_path_factory):
    """Frozen pre-migration definitions, only for explicit private-source tests."""
    import zipfile
    from pathlib import Path
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    archive = private_path('research/' + 'evidence/rag-source-definitions-20261016.zip')
    if not archive.is_file():
        pytest.skip('private pre-migration definition archive is unavailable')
    path = tmp_path_factory.mktemp('private-definition-source') / 'instruction_definitions.json.gz'
    with zipfile.ZipFile(archive) as z:
        path.write_bytes(z.read('instruction_definitions.json.gz'))
    import copy
    isolated = copy.copy(registry)
    # Loading a historical corpus must neither close the live store nor reuse
    # contracts lazily materialized from its newer definition graph.
    for name, value in vars(registry).items():
        if isinstance(value, (dict, list, set)):
            setattr(isolated, name, copy.copy(value))
    isolated._definition_owner_store = None
    try:
        isolated.load_instruction_definitions(path)
    except ValueError as error:
        if 'serialization' not in str(error).lower():
            raise
        pytest.skip('private pre-migration definitions predate the pooled transport')
    return dict(vars(isolated))



@pytest.fixture
def private_manual_evidence(monkeypatch, private_manual_registry_state):
    """Exercise the retained evidence parser, never the product's default corpus.

    Tests opting in assert original wording/pages and historical extraction.
    Authored runtime tests use the unmodified production path instead.
    """
    import copy
    from knowledge import core, dense, index_access
    from plc.instructions import DEFAULT_INSTRUCTION_REGISTRY as registry
    from shared.paths import resource_path
    from pathlib import Path
    path = Path(private_path('resources/knowledge/fx3u_knowledge.sqlite'))
    if not path.is_file():
        pytest.skip('private original evidence corpus is unavailable')
    core._close_thread_connection()
    monkeypatch.setattr(core, '_index_path', lambda: path)
    monkeypatch.setattr(index_access, 'index_path', lambda: path)
    monkeypatch.setattr(dense, '_MODEL_RESOURCE', str(private_path('resources/knowledge/fx3u_dense_lsa.npz')))
    for name, value in private_manual_registry_state.items():
        monkeypatch.setattr(registry, name, copy.copy(value) if isinstance(value, (dict, list, set)) else value, raising=False)
    yield
    core._close_thread_connection()


@pytest.fixture(autouse=True)
def isolate_application_language():
    # A workbench test may load the user's real saved locale. Do not let that
    # leak into subsequent tests whose default-language expectations are Chinese.
    # Individual i18n tests remain free to select English or Japanese.
    set_language("zh-CN")
    yield
    set_language("zh-CN")


@pytest.fixture(autouse=True)
def reset_model_metadata_cache():
    import sys
    module = sys.modules.get("application.model_detection")
    if module is not None:
        module._cache.clear()
    yield
    module = sys.modules.get("application.model_detection")
    if module is not None:
        module._cache.clear()


@pytest.fixture
def gx_ready(monkeypatch):
    """Provide a deterministic ready GX desktop only to tests that are not testing preflight."""
    import application.execution as execution

    monkeypatch.setattr(
        execution,
        "read_gx_environment",
        lambda: {
            "status": "ready",
            "passed": True,
            "desktop_execution_required": True,
            "gx_works2_running": True,
            "project_open": True,
            "message": "GX Works2 已运行。",
        },
    )


@pytest.fixture(autouse=True)
def isolate_gxw_delivery_installation(monkeypatch):
    """Offline tests never launch vendor software installed on the developer machine."""
    import application.gxw_delivery as delivery
    monkeypatch.setattr(delivery, "installation", lambda: None)


@pytest.fixture
def source_only_ladder(monkeypatch):
    """Exercise saved source IR, before optional GXW delivery rewrites it as ordered instructions."""
    from application import gxw_delivery

    def no_template(output, language, cpu, **options):
        assert language == 'ladder'
        raise gxw_delivery.DeliveryUnavailable('source-only ladder')

    monkeypatch.setattr(gxw_delivery, 'create_blank', no_template)
