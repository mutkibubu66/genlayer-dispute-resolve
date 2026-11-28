"""Direct-mode tests for DisputeResolve.

Fast, in-memory (~30ms). Leader function only - validator logic is NOT
exercised here (see tests/integration for full consensus). All web/LLM
calls are mocked.
"""

import json

CLAIMANT = "Ayesha Rahman"
RESPONDENT = "Bilal Ahmed"
AGREEMENT_URL = "https://example.com/agreements/freelance-42"
AGREEMENT_TEXT = "Freelance agreement: Ayesha builds a website for Bilal for $500, delivery within 30 days, payment on delivery."
CLAIM_TEXT = "Ayesha delivered the website on time, but Bilal paid only $200 of the agreed $500."
EVIDENCE_URL = "https://example.com/evidence/delivery-proof"
EVIDENCE_TEXT = "Delivery email dated day 29 confirming the website was handed over and accepted."
OUTCOME = "Full payment of the remaining $300."
AMOUNT_CENTS = 50000


def _hex(addr) -> str:
    """Raw 20-byte test address -> 0x-prefixed hex (contract returns checksummed)."""
    return "0x" + bytes(addr).hex()


def _register(contract, direct_vm, requester, claimant=CLAIMANT, respondent=RESPONDENT,
              agreement_url=AGREEMENT_URL, agreement_text=AGREEMENT_TEXT,
              claim_text=CLAIM_TEXT, evidence_url=EVIDENCE_URL,
              evidence_text=EVIDENCE_TEXT, outcome=OUTCOME,
              amount_cents=AMOUNT_CENTS):
    direct_vm.sender = requester
    return contract.register_dispute(
        claimant, respondent, agreement_url, agreement_text, claim_text,
        evidence_url, evidence_text, outcome, amount_cents)


def _mock_arbitration(direct_vm, verdict, award_pct,
                      agreement_page="Agreement page: freelance work, $500, delivery within 30 days, payment on delivery.",
                      evidence_page="Evidence page: delivery email day 29, website handed over and accepted."):
    # NOTE (genlayer-test 0.30): mock_llm auto-parses a JSON-string mock into
    # a dict, but the v0.4 SDK's exec_prompt(response_format="json") expects
    # the LLM to return JSON *text*, so the payload must be double-encoded:
    # the mock layer parses once (back to JSON text) and the SDK parses again.
    direct_vm.mock_web(
        r".*example\.com/agreements/freelance-42.*",
        {"status": 200, "body": agreement_page},
    )
    direct_vm.mock_web(
        r".*example\.com/evidence/delivery-proof.*",
        {"status": 200, "body": evidence_page},
    )
    payload = {
        "verdict": verdict,
        "award_pct": award_pct,
        "rationale": "Arbitration matches the agreement, claim and evidence.",
    }
    direct_vm.mock_llm(
        r".*arbitrating a dispute.*",
        json.dumps(json.dumps(payload)),
    )


def test_register_dispute(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy("contracts/disputeresolve.py")

    dispute_id = _register(contract, direct_vm, direct_alice)
    assert dispute_id == "dispute_0"
    assert contract.get_dispute_count() == 1

    d = contract.get_dispute(dispute_id)
    assert d["submitter"].lower() == _hex(direct_alice).lower()
    assert d["claimant"] == CLAIMANT
    assert d["respondent"] == RESPONDENT
    assert d["agreement_url"] == AGREEMENT_URL
    assert d["agreement_text"] == AGREEMENT_TEXT
    assert d["claim_text"] == CLAIM_TEXT
    assert d["evidence_url"] == EVIDENCE_URL
    assert d["evidence_text"] == EVIDENCE_TEXT
    assert d["requested_outcome"] == OUTCOME
    assert d["amount_cents"] == AMOUNT_CENTS
    assert d["status"] == "OPEN"
    assert d["verdict"] == ""
    assert d["award_pct"] == 0
    assert d["arbitrated_ts"] == 0

    listed = contract.list_disputes()
    assert len(listed["disputes"]) == 1
    assert listed["disputes"][0]["id"] == "dispute_0"

    # A second submitter (bob) can register too - anyone may register
    dispute_id2 = _register(contract, direct_vm, direct_bob)
    assert dispute_id2 == "dispute_1"
    assert contract.get_dispute_count() == 2
    assert contract.get_dispute("dispute_1")["submitter"].lower() == _hex(direct_bob).lower()


def test_register_dispute_text_only(direct_vm, direct_deploy, direct_alice):
    """A dispute with texts only (no URLs) registers fine."""
    contract = direct_deploy("contracts/disputeresolve.py")
    dispute_id = _register(contract, direct_vm, direct_alice,
                           agreement_url="", evidence_url="")
    d = contract.get_dispute(dispute_id)
    assert d["agreement_url"] == ""
    assert d["evidence_url"] == ""
    assert d["status"] == "OPEN"


def test_register_dispute_validation(direct_vm, direct_deploy, direct_alice):
    contract = direct_deploy("contracts/disputeresolve.py")
    direct_vm.sender = direct_alice

    with direct_vm.expect_revert("[EXPECTED] Claimant is empty"):
        contract.register_dispute("   ", RESPONDENT, AGREEMENT_URL, AGREEMENT_TEXT, CLAIM_TEXT, EVIDENCE_URL, EVIDENCE_TEXT, OUTCOME, AMOUNT_CENTS)
    with direct_vm.expect_revert("[EXPECTED] Claimant too long"):
        contract.register_dispute("x" * 201, RESPONDENT, AGREEMENT_URL, AGREEMENT_TEXT, CLAIM_TEXT, EVIDENCE_URL, EVIDENCE_TEXT, OUTCOME, AMOUNT_CENTS)
    with direct_vm.expect_revert("[EXPECTED] Respondent is empty"):
        contract.register_dispute(CLAIMANT, "  ", AGREEMENT_URL, AGREEMENT_TEXT, CLAIM_TEXT, EVIDENCE_URL, EVIDENCE_TEXT, OUTCOME, AMOUNT_CENTS)
    with direct_vm.expect_revert("[EXPECTED] Claimant and respondent must differ"):
        contract.register_dispute(CLAIMANT, CLAIMANT, AGREEMENT_URL, AGREEMENT_TEXT, CLAIM_TEXT, EVIDENCE_URL, EVIDENCE_TEXT, OUTCOME, AMOUNT_CENTS)
    with direct_vm.expect_revert("[EXPECTED] Provide an agreement URL and/or agreement text"):
        contract.register_dispute(CLAIMANT, RESPONDENT, "", "", CLAIM_TEXT, EVIDENCE_URL, EVIDENCE_TEXT, OUTCOME, AMOUNT_CENTS)
    with direct_vm.expect_revert("[EXPECTED] Agreement URL must be http(s)"):
        contract.register_dispute(CLAIMANT, RESPONDENT, "ftp://example.com/agreement", "", CLAIM_TEXT, EVIDENCE_URL, EVIDENCE_TEXT, OUTCOME, AMOUNT_CENTS)
    with direct_vm.expect_revert("[EXPECTED] Claim text is empty"):
        contract.register_dispute(CLAIMANT, RESPONDENT, AGREEMENT_URL, AGREEMENT_TEXT, "  ", EVIDENCE_URL, EVIDENCE_TEXT, OUTCOME, AMOUNT_CENTS)
    with direct_vm.expect_revert("[EXPECTED] Provide an evidence URL and/or evidence text"):
        contract.register_dispute(CLAIMANT, RESPONDENT, AGREEMENT_URL, AGREEMENT_TEXT, CLAIM_TEXT, "", "", OUTCOME, AMOUNT_CENTS)
    with direct_vm.expect_revert("[EXPECTED] Evidence URL must be http(s)"):
        contract.register_dispute(CLAIMANT, RESPONDENT, AGREEMENT_URL, AGREEMENT_TEXT, CLAIM_TEXT, "ftp://example.com/evidence", "", OUTCOME, AMOUNT_CENTS)
    with direct_vm.expect_revert("[EXPECTED] Requested outcome is empty"):
        contract.register_dispute(CLAIMANT, RESPONDENT, AGREEMENT_URL, AGREEMENT_TEXT, CLAIM_TEXT, EVIDENCE_URL, EVIDENCE_TEXT, "  ", AMOUNT_CENTS)
    with direct_vm.expect_revert("[EXPECTED] Dispute not found: dispute_99"):
        contract.get_dispute("dispute_99")


def test_arbitrate_claimant_wins(direct_vm, direct_deploy, direct_alice):
    contract = direct_deploy("contracts/disputeresolve.py")
    dispute_id = _register(contract, direct_vm, direct_alice)

    # Cannot arbitrate a dispute that does not exist
    with direct_vm.expect_revert("[EXPECTED] Dispute not found: dispute_99"):
        contract.arbitrate("dispute_99")

    _mock_arbitration(direct_vm, "claimant_wins", 100)
    result = contract.arbitrate(dispute_id)
    assert result["verdict"] == "claimant_wins"
    assert result["award_pct"] == 100
    d = contract.get_dispute(dispute_id)
    assert d["status"] == "ARBITRATED"
    assert d["verdict"] == "claimant_wins"
    assert d["award_pct"] == 100
    assert d["arbitrated_ts"] > 0

    # Arbitrating twice reverts
    with direct_vm.expect_revert("[EXPECTED] Dispute is not open"):
        contract.arbitrate(dispute_id)


def test_arbitrate_all_verdicts(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy("contracts/disputeresolve.py")
    d0 = _register(contract, direct_vm, direct_alice)
    d1 = _register(contract, direct_vm, direct_bob)
    direct_vm.sender = direct_alice
    d2 = contract.register_dispute(
        CLAIMANT, RESPONDENT, AGREEMENT_URL, AGREEMENT_TEXT, CLAIM_TEXT,
        EVIDENCE_URL, EVIDENCE_TEXT, OUTCOME, AMOUNT_CENTS
    )

    # respondent_wins: award 0
    _mock_arbitration(direct_vm, "respondent_wins", 0)
    result = contract.arbitrate(d0)
    assert result["verdict"] == "respondent_wins"
    assert result["award_pct"] == 0
    assert contract.get_dispute(d0)["status"] == "ARBITRATED"

    # split: award 50
    direct_vm.clear_mocks()
    _mock_arbitration(direct_vm, "split", 50)
    result = contract.arbitrate(d1)
    assert result["verdict"] == "split"
    assert result["award_pct"] == 50

    # split: award 35 (a partial split)
    direct_vm.clear_mocks()
    _mock_arbitration(direct_vm, "split", 35)
    result = contract.arbitrate(d2)
    assert result["verdict"] == "split"
    assert result["award_pct"] == 35
    assert contract.get_dispute(d2)["verdict"] == "split"


def test_arbitrate_award_boundaries(direct_vm, direct_deploy, direct_alice):
    """Award percentage boundaries: 0, 1, 99, 100 all store fine."""
    contract = direct_deploy("contracts/disputeresolve.py")
    ids = [_register(contract, direct_vm, direct_alice) for _ in range(4)]
    for dispute_id, verdict, award in [
        (ids[0], "respondent_wins", 0),
        (ids[1], "split", 1),
        (ids[2], "split", 99),
        (ids[3], "claimant_wins", 100),
    ]:
        direct_vm.clear_mocks()
        _mock_arbitration(direct_vm, verdict, award)
        result = contract.arbitrate(dispute_id)
        assert result["verdict"] == verdict, (verdict, result)
        assert result["award_pct"] == award, (award, result)


def test_arbitrate_llm_validation(direct_vm, direct_deploy, direct_alice):
    """Invalid verdict, out-of-range award and missing fields are LLM errors."""
    contract = direct_deploy("contracts/disputeresolve.py")
    dispute_id = _register(contract, direct_vm, direct_alice)

    # Invalid verdict
    _mock_arbitration(direct_vm, "draw", 50)
    with direct_vm.expect_revert("[LLM_ERROR] Invalid verdict: draw"):
        contract.arbitrate(dispute_id)

    # Award above 100
    direct_vm.clear_mocks()
    _mock_arbitration(direct_vm, "claimant_wins", 120)
    with direct_vm.expect_revert("[LLM_ERROR] 'award_pct' out of range 0-100"):
        contract.arbitrate(dispute_id)

    # Award below 0
    direct_vm.clear_mocks()
    _mock_arbitration(direct_vm, "split", -10)
    with direct_vm.expect_revert("[LLM_ERROR] 'award_pct' out of range 0-100"):
        contract.arbitrate(dispute_id)

    # Missing verdict
    direct_vm.clear_mocks()
    direct_vm.mock_web(r".*example\.com/agreements/freelance-42.*", {"status": 200, "body": "Agreement page."})
    direct_vm.mock_web(r".*example\.com/evidence/delivery-proof.*", {"status": 200, "body": "Evidence page."})
    direct_vm.mock_llm(
        r".*arbitrating a dispute.*",
        json.dumps(json.dumps({"award_pct": 50, "rationale": "No verdict given."})),
    )
    with direct_vm.expect_revert("[LLM_ERROR] Missing 'verdict'"):
        contract.arbitrate(dispute_id)

    # Missing award_pct
    direct_vm.clear_mocks()
    direct_vm.mock_web(r".*example\.com/agreements/freelance-42.*", {"status": 200, "body": "Agreement page."})
    direct_vm.mock_web(r".*example\.com/evidence/delivery-proof.*", {"status": 200, "body": "Evidence page."})
    direct_vm.mock_llm(
        r".*arbitrating a dispute.*",
        json.dumps(json.dumps({"verdict": "split", "rationale": "No award given."})),
    )
    with direct_vm.expect_revert("[LLM_ERROR] Missing 'award_pct'"):
        contract.arbitrate(dispute_id)


def test_close_dispute(direct_vm, direct_deploy, direct_alice, direct_bob, direct_owner):
    contract = direct_deploy("contracts/disputeresolve.py")
    dispute_id = _register(contract, direct_vm, direct_alice)

    # The submitter (alice) is NOT the contract owner here (deployer is the
    # default test account), so closing as alice must revert
    direct_vm.sender = direct_alice
    with direct_vm.expect_revert("[EXPECTED] Only the owner can close a dispute"):
        contract.close_dispute(dispute_id)

    # Owner closes an OPEN dispute
    direct_vm.sender = direct_owner
    contract.close_dispute(dispute_id)
    assert contract.get_dispute(dispute_id)["status"] == "CLOSED"

    # Cannot close twice
    with direct_vm.expect_revert("[EXPECTED] Dispute is already closed"):
        contract.close_dispute(dispute_id)

    # A closed dispute cannot be arbitrated
    with direct_vm.expect_revert("[EXPECTED] Dispute is not open"):
        contract.arbitrate(dispute_id)


def test_close_after_arbitration(direct_vm, direct_deploy, direct_alice, direct_owner):
    contract = direct_deploy("contracts/disputeresolve.py")
    dispute_id = _register(contract, direct_vm, direct_alice)
    _mock_arbitration(direct_vm, "split", 50)
    result = contract.arbitrate(dispute_id)
    assert result["verdict"] == "split"

    # Owner closes after arbitration; the verdict and award are kept
    direct_vm.sender = direct_owner
    contract.close_dispute(dispute_id)
    d = contract.get_dispute(dispute_id)
    assert d["status"] == "CLOSED"
    assert d["verdict"] == "split"
    assert d["award_pct"] == 50


def test_withdraw_dispute(direct_vm, direct_deploy, direct_alice, direct_bob):
    contract = direct_deploy("contracts/disputeresolve.py")
    dispute_id = _register(contract, direct_vm, direct_alice)

    # Someone else (bob) cannot withdraw alice's dispute
    direct_vm.sender = direct_bob
    with direct_vm.expect_revert("[EXPECTED] Only the submitter can withdraw a dispute"):
        contract.withdraw_dispute(dispute_id)

    # The submitter withdraws their own open dispute
    direct_vm.sender = direct_alice
    contract.withdraw_dispute(dispute_id)
    assert contract.get_dispute(dispute_id)["status"] == "WITHDRAWN"

    # A withdrawn dispute cannot be arbitrated or withdrawn again
    with direct_vm.expect_revert("[EXPECTED] Dispute is not open"):
        contract.arbitrate(dispute_id)
    with direct_vm.expect_revert("[EXPECTED] Only an open dispute can be withdrawn"):
        contract.withdraw_dispute(dispute_id)

    # An arbitrated dispute cannot be withdrawn
    dispute_id2 = _register(contract, direct_vm, direct_alice)
    _mock_arbitration(direct_vm, "claimant_wins", 100)
    contract.arbitrate(dispute_id2)
    with direct_vm.expect_revert("[EXPECTED] Only an open dispute can be withdrawn"):
        contract.withdraw_dispute(dispute_id2)
