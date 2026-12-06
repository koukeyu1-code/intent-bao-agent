from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app import models as m
from app.schemas import IntentConfirmRequest
from app.services import confirm_observation
from app.taxonomy_service import (
    TaxonomyServiceError, capture_path_snapshot, confirm_observation_platform, intent_path,
)
from test_taxonomy_api import _login, _new_app, USER_PASSWORD


OBSERVATION = "obs-b-product"
URL = f"/api/intent-observations/{OBSERVATION}"


@pytest.fixture
def review(tmp_path):
    app = _new_app(tmp_path, seed=True)
    with TestClient(app) as client:
        _login(client, "planner", USER_PASSWORD)
        database = app.state.database
        with database.session() as session:
            observation = session.get(m.RawIntentObservation, OBSERVATION)
            leaf = session.scalars(select(m.PlatformVariant).where(
                m.PlatformVariant.generic_platform_id == observation.generic_platform_id,
            )).one()
        yield database, client, leaf


def _selection(leaf):
    return {
        "technology_id": leaf.technology_id,
        "level2_value_id": leaf.level2_value_id,
        "level3_value_id": leaf.level3_value_id,
    }


def _business_state(database):
    with database.session() as session:
        observation = session.get(m.RawIntentObservation, OBSERVATION)
        package = session.get(m.MeetingPackage, observation.package_id)
        return (
            observation.version, observation.status, observation.generic_platform_id,
            observation.highlight_spec, observation.ai_snapshot, package.version, package.status,
            list(session.execute(select(m.ObservationPlatformDraft.id, m.ObservationPlatformDraft.status,
                                        m.ObservationPlatformDraft.level2_value_id, m.ObservationPlatformDraft.level3_value_id))),
            list(session.execute(select(m.FormalIntentStatus.id, m.FormalIntentStatus.is_current))),
            list(session.execute(select(m.AdoptionStageState.id, m.AdoptionStageState.is_current))),
            [session.scalar(select(func.count()).select_from(table)) for table in (
                m.PlatformMenuValue, m.IntentPlatformPathSnapshot, m.ConfirmationRecord, m.StatusVersion,
            )],
        )


@pytest.mark.parametrize("entry", ["platform-draft", "review-draft"])
def test_disabled_pair_rejected_by_id_or_normalized_text_without_writes(review, entry):
    database, client, leaf = review
    with database.session() as session:
        session.get(m.PlatformVariant, leaf.id).active = False
        level2 = session.get(m.PlatformMenuValue, leaf.level2_value_id)
        level3 = session.get(m.PlatformMenuValue, leaf.level3_value_id)
        assert (level2.status, level3.status) == ("active", "active")
        session.commit()

    before = _business_state(database)
    if entry == "platform-draft":
        response = client.post(f"{URL}/{entry}", json={"version": before[0], **_selection(leaf)})
    else:
        response = client.put(f"{URL}/{entry}", json={
            "version": before[0], "highlight_spec": "不应保存",
            "platform": {"technology_id": leaf.technology_id,
                         "level2_new_value": level2.value.swapcase(),
                         "level3_new_value": " " + level3.value.swapcase()},
        })
    assert response.status_code == 422 and "PLATFORM_UNAVAILABLE" in response.text
    assert _business_state(database) == before


@pytest.mark.parametrize("has_draft", [False, True])
def test_formal_confirmation_rechecks_live_leaf_and_rolls_back(review, has_draft):
    database, client, leaf = review
    if has_draft:
        version = client.get(URL).json()["version"]
        saved = client.post(f"{URL}/platform-draft", json={"version": version, **_selection(leaf)})
        assert saved.status_code == 200, saved.text
    with database.session() as session:
        session.get(m.PlatformVariant, leaf.id).active = False
        session.commit()
    before = _business_state(database)
    response = client.post(f"{URL}/confirm", json={
        "version": before[0], "attitude_level": 4, "adoption_stage": "产品项目规划",
        "is_supporter": False, "is_resistance": False, "conditions": [], "bottlenecks": [],
        "note": "已停用路径",
    })
    assert response.status_code == 422 and "PLATFORM_UNAVAILABLE" in response.text
    assert _business_state(database) == before
    if not has_draft:
        # A service caller that catches the domain error may keep its session
        # open. It must not be able to commit a formal without its snapshot.
        with database.session() as session:
            observation = session.get(m.RawIntentObservation, OBSERVATION)
            with pytest.raises(TaxonomyServiceError, match="已停用"):
                payload = IntentConfirmRequest(version=before[0], attitude_level=4)
                confirm_observation(session, observation, payload)
            session.commit()
        assert _business_state(database) == before


def test_snapshot_replay_history_and_new_selection_after_disabling_platform(review):
    database, client, leaf = review
    version = client.get(URL).json()["version"]
    assert client.post(f"{URL}/platform-draft", json={"version": version, **_selection(leaf)}).status_code == 200
    with database.session() as session:
        confirmed = confirm_observation_platform(session, observation_id=OBSERVATION, actor="planner")
        session.commit()
        args = dict(target_type="raw_intent_observation", target_id=OBSERVATION,
                    technology_id=leaf.technology_id, generic_platform_id=leaf.generic_platform_id, actor="planner")
        history = intent_path(session, target_type=args["target_type"], target_id=OBSERVATION)
        # A second session simulates an administrator acting after the original confirmation.
        with database.session() as admin:
            admin.get(m.GenericPlatform, leaf.generic_platform_id).active = False
            admin.commit()
        assert capture_path_snapshot(session, **args, version_no=history["versionNo"]).id == history["snapshotId"]
        assert confirm_observation_platform(session, observation_id=OBSERVATION, actor="planner") == confirmed
        with pytest.raises(TaxonomyServiceError, match="已停用"):
            capture_path_snapshot(session, **args)
        session.commit()
        assert intent_path(session, target_type=args["target_type"], target_id=OBSERVATION) == history
    catalogue = client.get("/api/platform-taxonomy").json()
    assert all(leaf.id != item["id"] for tech in catalogue["technologies"] for item in tech["leaves"])


def test_legacy_platform_can_still_snapshot_but_known_unmapped_leaf_cannot(review):
    database, _, leaf = review
    with database.session() as session:
        legacy = m.GenericPlatform(code="pre-taxonomy", name="旧版未映射平台")
        session.add(legacy)
        session.flush()
        args = dict(target_type="raw_intent_observation", target_id=OBSERVATION,
                    technology_id=leaf.technology_id, actor="planner")
        snapshot = capture_path_snapshot(session, **args, generic_platform_id=legacy.id)
        assert snapshot.mapping_status == "legacy_pending" and snapshot.path["displayName"] == legacy.name
        session.get(m.PlatformVariant, leaf.id).mapping_status = "unmapped"
        with pytest.raises(TaxonomyServiceError, match="尚未发布"):
            capture_path_snapshot(session, **args, generic_platform_id=leaf.generic_platform_id)
        session.commit()
        history = intent_path(session, target_type=args["target_type"], target_id=OBSERVATION)
        assert history["snapshotId"] == snapshot.id


def test_new_value_paired_with_disabled_menu_value_leaves_no_pending_row(review):
    database, client, leaf = review
    with database.session() as session:
        value = session.get(m.PlatformMenuValue, leaf.level3_value_id)
        value.status = "inactive"
        session.commit()
    before = _business_state(database)
    response = client.post(f"{URL}/platform-draft", json={
        "version": before[0], "technology_id": leaf.technology_id,
        "level2_new_value": "从未保存的新值", "level3_new_value": value.value.swapcase(),
    })
    assert response.status_code == 422 and "MENU_VALUE_UNAVAILABLE" in response.text
    assert _business_state(database) == before


def test_pending_value_replay_does_not_publish_missing_existing_pair(review):
    database, client, leaf = review
    with database.session() as session:
        # Leave both menu values available, remove just this published combination.
        session.delete(session.get(m.PlatformVariant, leaf.id))
        session.commit()
    version = client.get(URL).json()["version"]
    selection = _selection(leaf)
    response = client.post(f"{URL}/platform-draft", json={"version": version, **selection})
    assert response.status_code == 422 and "PLATFORM_UNAVAILABLE" in response.text
    selection.pop("level2_value_id")
    selection["level2_new_value"] = "39QHD"
    new = client.post(f"{URL}/platform-draft", json={"version": version, **selection})
    assert new.status_code == 200, new.text
    body = new.json()
    before_rejected_id = _business_state(database)
    pending_by_id = client.post(f"{URL}/platform-draft", json={
        **_selection(leaf), "version": body["observation"]["version"],
        "level2_value_id": body["platform_draft"]["level2"]["id"],
    })
    assert pending_by_id.status_code == 422 and "MENU_VALUE_UNAVAILABLE" in pending_by_id.text
    assert _business_state(database) == before_rejected_id
    retry = client.post(f"{URL}/platform-draft", json={
        **selection, "version": body["observation"]["version"], "level2_new_value": "３９ｑｈｄ",
    })
    assert retry.status_code == 200, retry.text
    assert retry.json()["platform_draft"]["level2"]["id"] == body["platform_draft"]["level2"]["id"]
    with database.session() as session:
        confirmed = confirm_observation_platform(session, observation_id=OBSERVATION, actor="planner")
        assert confirmed["path"]["level2"]["value"] == "39QHD"
        session.commit()
        assert session.scalar(select(m.PlatformVariant).where(
            m.PlatformVariant.technology_id == leaf.technology_id,
            m.PlatformVariant.level2_value_id == leaf.level2_value_id,
            m.PlatformVariant.level3_value_id == leaf.level3_value_id,
        )) is None


def test_competing_requests_with_same_review_version_only_save_one_draft(review):
    database, client, leaf = review
    before = _business_state(database)
    start = Barrier(2)
    def submit():
        start.wait(timeout=5)
        return client.post(f"{URL}/platform-draft", json={"version": before[0], **_selection(leaf)}).status_code
    with ThreadPoolExecutor(max_workers=2) as workers:
        first, second = workers.submit(submit), workers.submit(submit)
        assert sorted([first.result(), second.result()]) == [200, 409]
    assert _business_state(database)[0] == before[0] + 1
