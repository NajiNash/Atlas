import pytest

from atlas_api.rag_context import validate_overview_anchors
from scripts.evaluate_overview import check_depth
from scripts.evaluate_rag import PAGES

REFERENCES = [{"label": f"S{index}", "text": PAGES[index - 1]} for index in (1, 2, 3)]
ANSWER = """1. Evidence: "An ETag identifies a version of a representation." [S1].
Meaning: a client can ask
whether its saved copy still matches by sending If-None-Match, rather than always
requesting another complete body [S1]. Practical implication: a matching validator
can let the client reuse that copy after a 304 response, avoiding an unnecessary download [S1].

2. Evidence: "Safe HTTP methods do not request a change to server state." [S2].
Meaning: safety describes
requested semantics, while idempotence describes the intended effect of repeating
a request; logging can still occur [S2]. Practical implication: a reader
could distinguish those properties when evaluating repeated requests, rather than assuming
every idempotent method is safe [S2].

3. Evidence: "Content negotiation chooses among representations of a resource." [S3].
Meaning: the
server may use media-type and language preferences to select a representation, and
Vary tells caches which request fields influenced the selection [S3]. Practical
implication: those fields could help a cache account for the preferences associated
with a selected representation [S3]."""


def test_depth_gate_accepts_three_explained_and_cited_insights():
    check_depth(ANSWER, REFERENCES)
    validate_overview_anchors(ANSWER, {item["label"]: item["text"] for item in REFERENCES})


@pytest.mark.parametrize("answer", [
    "ETags identify versions [S1]. Safe methods concern requested changes [S2]. "
    "Accept expresses preferences [S3].",
    "1. ETags identify versions [S1].\n\n2. Safe methods concern requested changes [S2].\n\n"
    "3. Accept expresses preferences [S3].",
    ANSWER.replace("Practical implication:", "Additional fact:"),
    ANSWER.replace("can let the client reuse", "must let the client reuse"),
    ANSWER.replace("[S1]", "[S999]"),
    ANSWER.replace("could distinguish those properties",
                   "could use GET without worrying about accidentally modifying records"),
    ANSWER.replace("do not request a change to server state", "do not change server state"),
    ANSWER.replace("safety describes\nrequested semantics", "Safety means absence of side effects"),
])
def test_depth_gate_rejects_shallow_uncited_or_unfaithful_answers(answer):
    with pytest.raises(AssertionError):
        check_depth(answer, REFERENCES)


@pytest.mark.parametrize("qualifier", ["usually", "generally"])
def test_depth_gate_preserves_typical_case_qualifiers_in_the_explanation(qualifier):
    qualified = ANSWER.replace("An ETag identifies", f"An ETag {qualifier} identifies")
    with pytest.raises(AssertionError, match="limiting qualifier"):
        check_depth(qualified, REFERENCES)
    for equivalent in ("usually", "generally"):
        check_depth(
            qualified.replace("Meaning: a client", f"Meaning: {equivalent} a client"), REFERENCES
        )


def test_depth_gate_rejects_a_meaning_that_only_copies_the_quotation():
    repeated = ANSWER.replace(
        "Meaning: a client can ask\nwhether its saved copy still matches by sending If-None-Match, "
        "rather than always\nrequesting another complete body [S1].",
        "Meaning: An ETag identifies a version of a representation. [S1].",
    )
    assert repeated != ANSWER
    with pytest.raises(AssertionError, match="merely repeats"):
        check_depth(repeated, REFERENCES)


def test_depth_gate_does_not_upgrade_an_rfc_recommendation_to_a_requirement():
    source = ANSWER.replace("An ETag identifies a version of a representation.",
                            "Clients SHOULD preserve the request qualifier in this operation.")
    bad = source.replace(
        "Meaning: a client", "Meaning: clients must perform an operation; a client"
    )
    with pytest.raises(AssertionError, match="recommendation"):
        check_depth(bad, REFERENCES)
    check_depth(source.replace("Meaning: a client", "Meaning: a client SHOULD"), REFERENCES)


def test_depth_gate_does_not_accept_a_prefixed_copy_as_an_explanation():
    repeated = ANSWER.replace(
        "Meaning: a client can ask\nwhether its saved copy still matches by sending If-None-Match, "
        "rather than always\nrequesting another complete body [S1].",
        "Meaning: This means An ETag identifies a version of a representation. [S1].",
    )
    with pytest.raises(AssertionError, match="merely repeats"):
        check_depth(repeated, REFERENCES)
