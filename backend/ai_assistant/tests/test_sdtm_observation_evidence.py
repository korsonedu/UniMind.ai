"""Unit tests for PRISM-SDTM hybrid_observation evidence retrieval & packet assembly."""
from datetime import datetime, timezone as dt_timezone

from ai_assistant.services.state.sdtm import fact_evidence
from ai_assistant.services.state.sdtm.observation_evidence import (
    HybridObservationRetriever,
    ObservationRecord,
    classify_observation_route,
)


def test_classify_observation_route_and_quoted_entities():
    comp = classify_observation_route('Compare "Cart Subtotal" vs "Order Total" fields')
    assert comp["route"] == "comparison"
    assert comp["needs_multi_source"] is True
    assert "Cart Subtotal" in comp["quoted_entities"]
    assert "Order Total" in comp["quoted_entities"]

    state = classify_observation_route("What is the latest updated exam date now?")
    assert state["route"] == "state_change"
    assert state["needs_neighbors"] is True

    proc = classify_observation_route("What steps are required to preview cascade delete?")
    assert proc["route"] == "procedure"
    assert proc["needs_neighbors"] is True

    lookup = classify_observation_route("What is the default duration field?")
    assert lookup["route"] == "field_lookup"


def test_procedure_preserves_adjacent_steps_and_excludes_retracted():
    records = [
        ObservationRecord("traj-1", 1, "delete_flow", "Open Delete Job", "Navigate to Delete Job form"),
        ObservationRecord("traj-1", 2, "delete_flow", "Configure Delete Job", "Check Run business rules and engines\nClick Preview Cascade"),
        ObservationRecord("traj-1", 3, "delete_flow", "Execute Delete Job", "Click Execute Now to confirm"),
        ObservationRecord("traj-2", 1, "secret_old", "Old Goal", "Retracted target value 999", status="retracted"),
    ]
    retriever = HybridObservationRetriever(records)
    # Retracted records must never enter index
    assert all(r.status == "known" for r in retriever.records)
    assert len(retriever.records) == 3

    res = retriever.retrieve_packets(
        "What steps are needed to run Preview Cascade in Delete Job?",
        max_packets=3,
        char_budget=1800,
    )
    assert res["retrieval_route"] == "procedure"
    assert len(res["packets"]) == 1
    pkt = res["packets"][0]
    # Anchor step 2 pulls adjacent steps 1 and 3 in chronological sequence
    assert pkt["state_indices"] == [1, 2, 3]
    assert "Preview Cascade" in pkt["text"]
    assert "Execute Now" in pkt["text"]
    assert "999" not in pkt["text"]


def test_state_change_orders_chronologically_and_gracefully_degrades_dense():
    t1 = datetime(2026, 11, 1, 10, 0, tzinfo=dt_timezone.utc)
    t2 = datetime(2026, 12, 1, 10, 0, tzinfo=dt_timezone.utc)
    records = [
        ObservationRecord("s2", 1, "exam_date", "Exam Date Update", "Updated exam date is December 20", occurred_at=t2),
        ObservationRecord("s1", 1, "exam_date", "Exam Date Initial", "Initial exam date was November 15", occurred_at=t1),
    ]
    calls = {"n": 0}

    def flaky_embed(texts):
        calls["n"] += 1
        if calls["n"] == 1:
            return [[1.0, 0.0], [0.9, 0.1]]
        raise TimeoutError("embedding endpoint timeout")

    retriever = HybridObservationRetriever(records, embed_fn=flaky_embed)
    res = retriever.retrieve_packets("What is the latest updated exam date?", max_packets=2, char_budget=1200)
    assert res["retrieval_route"] == "state_change"
    assert res["dense_used"] is False
    assert len(res["packets"]) == 2
    # Chronological oldest -> newest so latest state appears last clearly
    assert res["packets"][0]["occurred_at"] < res["packets"][1]["occurred_at"]
    assert "December 20" in res["packets"][1]["text"]


def test_comparison_reserves_multi_source_and_marks_omissions():
    long_body = "\n".join(f"Line {i}: irrelevant padding content for budget test" for i in range(40))
    long_body += "\nTarget row: Active row highlighting enabled"
    records = [
        ObservationRecord("page-a", 1, "ui_a", "Settings Page A", long_body),
        ObservationRecord("page-a", 2, "ui_a", "Settings Page A Secondary", "Secondary unrelated controls"),
        ObservationRecord("page-b", 1, "ui_b", "Settings Page B", "Compact rows toggle for table density"),
    ]
    retriever = HybridObservationRetriever(records)
    res = retriever.retrieve_packets(
        'Compare "Active row highlighting" and "Compact rows" settings',
        max_packets=2,
        char_budget=500,
    )
    assert res["retrieval_route"] == "comparison"
    sources = [p["source_id"] for p in res["packets"]]
    assert "page-a" in sources and "page-b" in sources
    page_a_pkt = next(p for p in res["packets"] if p["source_id"] == "page-a")
    assert page_a_pkt["omissions"] is True
    assert "[…]" in page_a_pkt["text"]


def test_observation_mode_feature_flag(settings):
    settings.UNIMIND_SDTM_OBSERVATION_EVIDENCE_MODE = "off"
    assert fact_evidence.observation_mode() == "off"
    settings.UNIMIND_SDTM_OBSERVATION_EVIDENCE_MODE = "shadow"
    assert fact_evidence.observation_mode() == "shadow"
    settings.UNIMIND_SDTM_OBSERVATION_EVIDENCE_MODE = "ACTIVE"
    assert fact_evidence.observation_mode() == "active"
    settings.UNIMIND_SDTM_OBSERVATION_EVIDENCE_MODE = "invalid_value"
    assert fact_evidence.observation_mode() == "off"
