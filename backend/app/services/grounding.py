import re
import unicodedata

VAGUE_OWNERS = {
    "",
    "none",
    "n/a",
    "na",
    "null",
    "unknown",
    "unassigned",
    "not assigned",
    "owner: not assigned",
    "tbd",
    "someone",
    "somebody",
    "anyone",
    "anybody",
    "everyone",
    "everybody",
    "team",
    "we",
    "us",
    "unspecified",
    "unclear",
    "not specified",
}

VAGUE_DEADLINES = {
    "",
    "none",
    "n/a",
    "na",
    "null",
    "unknown",
    "not set",
    "deadline: not set",
    "tbd",
    "soon",
    "later",
    "eventually",
    "sometime",
    "asap",
    "shortly",
    "in a bit",
    "when possible",
    "next time",
    "unspecified",
    "unclear",
    "not specified",
    "tarvata",
    "tharvata",
    "chuddam",
    "tarvata chuddam",
    "epudaina",
    "konchem tarvata",
}

VALID_CONFIDENCE = {"explicit", "contextual", "none"}


def normalize_text(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", text).lower()
    normalized = re.sub(r"[^\w\s]", " ", normalized)
    return re.sub(r"\s+", " ", normalized).strip()


def resolve_owner(raw_owner: str | None) -> tuple[str | None, bool]:
    """Return (normalized_owner_or_none, needs_owner_input)."""
    if raw_owner is None:
        return None, True
    cleaned = raw_owner.strip()
    if cleaned.lower() in VAGUE_OWNERS:
        return None, True
    return cleaned, False


def resolve_deadline(
    raw_deadline: str | None,
    raw_confidence: str | None = None,
) -> tuple[str | None, bool, str]:
    """Return (normalized_deadline_or_none, needs_deadline_input, confidence)."""
    if raw_deadline is None:
        return None, True, "none"
    cleaned = raw_deadline.strip()
    if cleaned.lower() in VAGUE_DEADLINES:
        return None, True, "none"
    conf = (raw_confidence or "explicit").strip().lower()
    if conf not in VALID_CONFIDENCE or conf == "none":
        conf = "contextual"
    return cleaned, False, conf


def verify_evidence_grounding(
    source_segment_ids: list[str],
    evidence_quote: str | None,
    segment_map: dict[str, str],
) -> tuple[bool, float, list[str]]:
    """Verify segment IDs and quote alignment without raising.

    Returns (grounding_verified, grounding_score, valid_segment_ids).
    """
    try:
        valid_ids = [sid for sid in source_segment_ids if sid in segment_map]
        if not valid_ids or not evidence_quote:
            return False, 0.0, valid_ids

        quote_norm = normalize_text(evidence_quote)
        if not quote_norm:
            return False, 0.0, valid_ids

        combined_text = " ".join(segment_map[sid] for sid in valid_ids)
        combined_norm = normalize_text(combined_text)
        if not combined_norm:
            return False, 0.0, valid_ids

        if quote_norm in combined_norm:
            return True, 1.0, valid_ids

        quote_tokens = set(quote_norm.split())
        segment_tokens = set(combined_norm.split())
        if not quote_tokens:
            return False, 0.0, valid_ids
        if len(quote_tokens) == 1:
            present = next(iter(quote_tokens)) in segment_tokens
            return present, 1.0 if present else 0.0, valid_ids

        overlap = len(quote_tokens & segment_tokens) / len(quote_tokens)
        return overlap >= 0.75, round(overlap, 3), valid_ids
    except Exception:
        return False, 0.0, []


def verify_extended_intelligence(intel, segments):
    """Validate segment citations across extended 12-category intelligence items.

    Any item with fabricated or missing source_segment_ids has invalid IDs stripped
    and its confidence downgraded to 'low'.
    """
    segment_map = {
        (s.segment_id or "").strip(): s.text
        for s in segments
        if (s.segment_id or "").strip()
    }

    def _check_cited_list(items):
        verified = []
        for item in items:
            raw_ids = [sid for sid in (item.source_segment_ids or []) if sid]
            valid_ids = [sid for sid in raw_ids if sid in segment_map]
            conf = item.confidence
            if raw_ids and not valid_ids:
                conf = "low"
            elif valid_ids and item.evidence_quote:
                ok, _score, _ids = verify_evidence_grounding(valid_ids, item.evidence_quote, segment_map)
                conf = "high" if ok else ("medium" if conf == "high" else conf)
            elif not valid_ids:
                conf = "low"
            verified.append(
                item.model_copy(update={"source_segment_ids": valid_ids, "confidence": conf})
            )
        return verified

    verified_participants = []
    for pc in intel.participant_contributions:
        valid_ids = [sid for sid in (pc.source_segment_ids or []) if sid in segment_map]
        verified_participants.append(pc.model_copy(update={"source_segment_ids": valid_ids}))

    return intel.model_copy(
        update={
            "key_discussion_points": _check_cited_list(intel.key_discussion_points),
            "unanswered_questions": _check_cited_list(intel.unanswered_questions),
            "pending_discussions": _check_cited_list(intel.pending_discussions),
            "risks_and_blockers": _check_cited_list(intel.risks_and_blockers),
            "follow_up_recommendations": _check_cited_list(intel.follow_up_recommendations),
            "participant_contributions": verified_participants,
        }
    )
