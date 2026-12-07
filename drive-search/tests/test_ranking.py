from datetime import datetime, timezone

from mhab_drive_search.drive import DriveFile, DriveRepository, _search_expressions
from mhab_drive_search.ranking import (
    chunk_text,
    estimate_tokens,
    normalized_version_name,
    rank_chunks,
    search_terms,
)


def test_search_terms_remove_question_filler_and_duplicates():
    assert search_terms("What is the current current emergency response procedure?") == [
        "emergency",
        "response",
        "procedure",
    ]


def test_search_terms_prioritize_person_over_contact_request_words():
    assert search_terms("give me Aayush's phone number") == ["aayush"]


def test_search_terms_keep_contact_words_when_they_are_the_only_signal():
    assert search_terms("phone number") == ["phone", "number"]


def test_person_field_query_uses_precision_first_then_subject_fallback():
    assert _search_expressions("give me Aayush's phone number") == [
        (
            "(fullText contains 'aayush') and (fullText contains 'phone' or fullText contains 'number')",
            2,
        ),
        ("fullText contains 'aayush'", 1),
    ]


def test_version_names_are_grouped():
    assert normalized_version_name("Emergency Plan v3 FINAL.pdf") == "emergency plan"
    assert normalized_version_name("Emergency Plan v2.pdf") == "emergency plan"


def test_latest_apparent_version_is_selected():
    older = DriveFile(
        id="old",
        name="Emergency Plan v2.pdf",
        mime_type="application/pdf",
        modified_time=datetime(2025, 1, 1, tzinfo=timezone.utc),
        parents=["root"],
        web_view_link="https://drive.google.com/old",
    )
    newer = DriveFile(
        id="new",
        name="Emergency Plan v3 FINAL.pdf",
        mime_type="application/pdf",
        modified_time=datetime(2026, 1, 1, tzinfo=timezone.utc),
        parents=["root"],
        web_view_link="https://drive.google.com/new",
    )
    selected, notices = DriveRepository.select_latest_versions([older, newer])
    assert [item.id for item in selected] == ["new"]
    assert "Newest of 2 apparent versions" in selected[0].freshness_note
    assert notices


def test_chunk_ranking_and_budget_estimate():
    text = ("General introduction. " * 200) + "\n\nEmergency evacuation uses the north exit."
    chunks = chunk_text(text, target_tokens=100, overlap_tokens=10)
    ranked = rank_chunks("Where is the emergency evacuation exit?", chunks)
    assert len(chunks) > 1
    assert "north exit" in ranked[0][1]
    assert estimate_tokens(ranked[0][1]) <= 110
