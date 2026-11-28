"""Integration tests for DisputeResolve against GLSim (localnet).

Full consensus: leader + validators run the arbitration with mocked
web/LLM responses (via transaction_context), so no real LLM API key is
needed.

Requires a running simulator: glsim --port 4000 --validators 5
Run: gltest tests/integration/ -v -s --network localnet
"""

import json
import urllib.request

from gltest import create_accounts, get_contract_factory
from gltest.assertions import tx_execution_failed, tx_execution_succeeded

CLAIMANT = "Ayesha Rahman"
RESPONDENT = "Bilal Ahmed"
AGREEMENT_URL = "https://example.com/agreements/freelance-42"
AGREEMENT_TEXT = "Freelance agreement: Ayesha builds a website for Bilal for $500, delivery within 30 days, payment on delivery."
CLAIM_TEXT = "Ayesha delivered the website on time, but Bilal paid only $200 of the agreed $500."
EVIDENCE_URL = "https://example.com/evidence/delivery-proof"
EVIDENCE_TEXT = "Delivery email dated day 29 confirming the website was handed over and accepted."
OUTCOME = "Full payment of the remaining $300."
AMOUNT_CENTS = 50000
GLSIM_URL = "http://127.0.0.1:4000/api"


def _rpc(method, params):
    body = json.dumps(
        {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    ).encode()
    req = urllib.request.Request(
        GLSIM_URL, data=body, headers={"Content-Type": "application/json"}
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        payload = json.loads(resp.read())
    if "error" in payload:
        raise RuntimeError(f"GLSim RPC {method} failed: {payload['error']}")
    return payload["result"]


def _arbitrate_context(verdict, award_pct):
    """Mocks for arbitrate: agreement + evidence pages and the LLM verdict."""
    payload = {
        "verdict": verdict,
        "award_pct": award_pct,
        "rationale": "Arbitration matches the agreement, claim and evidence.",
    }
    return {
        "validators": [
            {
                "plugin_config": {
                    "mock_web_response": {
                        "nondet_web_request": {
                            AGREEMENT_URL: {
                                "status": 200,
                                "body": "Agreement page: freelance work, $500, delivery within 30 days, payment on delivery.",
                            },
                            EVIDENCE_URL: {
                                "status": 200,
                                "body": "Evidence page: delivery email day 29, website handed over and accepted.",
                            },
                        }
                    },
                    "mock_response": {
                        "response": {
                            # NOTE (genlayer-test 0.30): the mock layer
                            # auto-parses a JSON-string mock into a dict,
                            # but exec_prompt(response_format="json")
                            # expects the LLM to return JSON *text*, so the
                            # payload is double-encoded here (see direct
                            # tests for the same workaround).
                            ".*arbitrating a dispute.*": json.dumps(
                                json.dumps(payload)
                            )
                        }
                    },
                }
            }
        ],
    }


def _deploy():
    factory = get_contract_factory("DisputeResolve")
    contract = factory.deploy(args=[])
    alice, bob = create_accounts(2)
    return contract, alice, bob


def _register(contract, reporter):
    receipt = contract.connect(reporter).register_dispute(
        args=[CLAIMANT, RESPONDENT, AGREEMENT_URL, AGREEMENT_TEXT, CLAIM_TEXT,
              EVIDENCE_URL, EVIDENCE_TEXT, OUTCOME, AMOUNT_CENTS]
    ).transact()
    assert tx_execution_succeeded(receipt)
    return "dispute_0"


def test_full_flow_register_arbitrate_claimant_wins():
    contract, alice, bob = _deploy()
    dispute_id = _register(contract, alice)

    dispute = contract.get_dispute(args=[dispute_id]).call()
    assert dispute["status"] == "OPEN"
    assert dispute["agreement_url"] == AGREEMENT_URL
    assert dispute["claimant"] == CLAIMANT
    assert dispute["respondent"] == RESPONDENT
    assert dispute["amount_cents"] == AMOUNT_CENTS
    assert contract.get_dispute_count(args=[]).call() == 1

    # Arbitrate with mocked agreement/evidence pages + LLM verdict (full consensus)
    receipt = contract.arbitrate(args=[dispute_id]).transact(
        transaction_context=_arbitrate_context("claimant_wins", 100)
    )
    assert tx_execution_succeeded(receipt)
    dispute = contract.get_dispute(args=[dispute_id]).call()
    assert dispute["status"] == "ARBITRATED"
    assert dispute["verdict"] == "claimant_wins"
    assert dispute["award_pct"] == 100
    assert dispute["rationale"] == "Arbitration matches the agreement, claim and evidence."
    assert dispute["arbitrated_ts"] > 0


def test_full_flow_arbitrate_split():
    contract, alice, bob = _deploy()
    dispute_id = _register(contract, alice)

    receipt = contract.arbitrate(args=[dispute_id]).transact(
        transaction_context=_arbitrate_context("split", 50)
    )
    assert tx_execution_succeeded(receipt)
    dispute = contract.get_dispute(args=[dispute_id]).call()
    assert dispute["status"] == "ARBITRATED"
    assert dispute["verdict"] == "split"
    assert dispute["award_pct"] == 50


def test_full_flow_arbitrate_respondent_wins():
    contract, alice, bob = _deploy()
    dispute_id = _register(contract, alice)

    receipt = contract.arbitrate(args=[dispute_id]).transact(
        transaction_context=_arbitrate_context("respondent_wins", 0)
    )
    assert tx_execution_succeeded(receipt)
    dispute = contract.get_dispute(args=[dispute_id]).call()
    assert dispute["status"] == "ARBITRATED"
    assert dispute["verdict"] == "respondent_wins"
    assert dispute["award_pct"] == 0


def test_close_dispute_owner_only_and_arbitrate_closed_fails():
    contract, alice, bob = _deploy()
    dispute_id = _register(contract, alice)

    # Submitter (alice) is not the contract owner - close must fail
    receipt = contract.connect(alice).close_dispute(args=[dispute_id]).transact()
    assert tx_execution_failed(receipt)
    assert contract.get_dispute(args=[dispute_id]).call()["status"] == "OPEN"

    # Owner (default account) closes the dispute
    receipt = contract.close_dispute(args=[dispute_id]).transact()
    assert tx_execution_succeeded(receipt)
    assert contract.get_dispute(args=[dispute_id]).call()["status"] == "CLOSED"

    # A closed dispute cannot be arbitrated
    receipt = contract.arbitrate(args=[dispute_id]).transact(
        transaction_context=_arbitrate_context("claimant_wins", 100)
    )
    assert tx_execution_failed(receipt)


def test_withdraw_dispute_submitter_only():
    contract, alice, bob = _deploy()
    dispute_id = _register(contract, alice)

    # Someone else (bob) cannot withdraw alice's dispute
    receipt = contract.connect(bob).withdraw_dispute(args=[dispute_id]).transact()
    assert tx_execution_failed(receipt)
    assert contract.get_dispute(args=[dispute_id]).call()["status"] == "OPEN"

    # The submitter withdraws their own open dispute
    receipt = contract.connect(alice).withdraw_dispute(args=[dispute_id]).transact()
    assert tx_execution_succeeded(receipt)
    assert contract.get_dispute(args=[dispute_id]).call()["status"] == "WITHDRAWN"

    # A withdrawn dispute cannot be arbitrated
    receipt = contract.arbitrate(args=[dispute_id]).transact(
        transaction_context=_arbitrate_context("claimant_wins", 100)
    )
    assert tx_execution_failed(receipt)


def test_arbitrate_open_only():
    contract, alice, bob = _deploy()

    # Arbitrating a dispute that was never registered fails
    receipt = contract.arbitrate(args=["dispute_99"]).transact(
        transaction_context=_arbitrate_context("claimant_wins", 100)
    )
    assert tx_execution_failed(receipt)
