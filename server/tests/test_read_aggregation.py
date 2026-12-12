"""Read endpoints should do bounded work per collection, preserving evidence order."""

from sqlalchemy import event, select

from app import models as m
from app.domain import SUPERSEDED_DRAFT_STATUS
from app.presenters import frontend_compat_dataset
from test_remaining_scope_20260731 import isolated


def test_bootstrap_lists_avoid_materializing_full_audit_records(isolated):
    _, app, _, _ = isolated
    with app.state.database.session() as session:
        loaded = set()

        @event.listens_for(session, "loaded_as_persistent")
        def track_model(_session, instance):
            loaded.add(type(instance))

        dataset = frontend_compat_dataset(session)
        assert dataset["intents"] and dataset["history"] and dataset["evidence"]
        assert loaded.isdisjoint({m.RawIntentObservation, m.FormalIntentStatus, m.EvidenceFragment})


def test_accumulated_meetings_do_not_trigger_per_record_queries(isolated):
    client, app, _, _ = isolated
    db = app.state.database

    def read(url):
        statements = []

        def record(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(db.engine, "before_cursor_execute", record)
        try:
            response = client.get(url)
            assert response.status_code == 200, response.text
            return response.json(), len(statements)
        finally:
            event.remove(db.engine, "before_cursor_execute", record)

    bootstrap = "/api/bootstrap"
    history = "/api/formal-intent-statuses?current_only=false"
    before, bootstrap_queries = read(bootstrap)
    _, history_queries = read(history)
    with db.session() as session:
        template = session.scalar(select(m.FormalIntentStatus))
        dimensions = dict(customer_id=template.customer_id, technology_id=template.technology_id,
                          generic_platform_id=template.generic_platform_id, function_id=template.function_id,
                          customer_project_id=template.customer_project_id)
        for index in range(16):
            package = m.MeetingPackage(
                id=f"batch-{index}", project_id="project-mnt", customer_id=template.customer_id,
                title="平台沟通", meeting_date=template.effective_at, status="已确认",
            )
            session.add(package)
            session.flush()
            observations = []
            for suffix in ("first", "hidden", "last"):
                key = f"{index}-{suffix}"
                evidence = m.EvidenceFragment(
                    id=f"e-{key}", package_id=package.id, evidence_type="人工纪要",
                    locator="第 1 行", excerpt=key,
                )
                session.add(evidence)
                session.flush()
                observations.append(m.RawIntentObservation(
                    id=f"o-{key}", **dimensions, package_id=package.id, evidence_id=evidence.id,
                    raw_quote=key, suggested_attitude=4,
                    status=SUPERSEDED_DRAFT_STATUS if suffix == "hidden" else "已确认",
                ))
            session.add_all(observations)
            session.add(m.FormalIntentStatus(
                id=f"f-{index}", **dimensions, status_key=template.status_key,
                source_observation_ids=[obs.id for obs in reversed(observations)] + ["missing"],
                attitude_level=4, effective_at=template.effective_at, is_current=False,
                version_no=100 + index, confirmed_by="test",
            ))
        session.commit()

    after, queries = read(bootstrap)
    assert len(after["intents"]) == len(before["intents"]) + 32
    assert queries <= bootstrap_queries + 2
    statuses, queries = read(history)
    item = next(row for row in statuses["items"] if row["id"] == "f-15")
    assert [fragment["id"] for fragment in item["evidence"]] == ["e-15-last", "e-15-first"]
    assert queries <= history_queries + 2
