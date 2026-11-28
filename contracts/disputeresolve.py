# { "Depends": "py-genlayer:kzybg95x1gn21dw72m7hyg0maaap04n4nx55j9yt6fkdqxtz6bz0" }

"""DisputeResolve - two-party dispute arbitration by GenLayer consensus.

Anyone registers a dispute between two parties: a claimant, a
respondent, the agreement text and/or URL, the claim text, the
evidence URL and/or text, the requested outcome, and the amount in
dispute in USD cents. Anyone can then trigger an arbitration. The
leader fetches the agreement and evidence pages and an LLM judges
the dispute, returning strict JSON: a verdict (claimant_wins,
respondent_wins, or split), an award percentage 0-100 (the share of
the disputed amount awarded to the claimant), and a short rationale.

Every validator independently re-fetches the same pages and re-runs
the same judgment; the arbitration is accepted ONLY when the
validator verdict matches AND the award percentage is within +/-10
points, so no single leader can set an outcome alone. Free-text
rationales may differ.

State machine:
    OPEN -> ARBITRATED   (consensus arbitration stored)
    OPEN -> CLOSED       (contract owner closes the dispute)
    ARBITRATED -> CLOSED (contract owner closes after arbitration)
    OPEN -> WITHDRAWN    (the submitter withdraws their own dispute)

No money moves in this contract at all: no GEN transfers, no
payments, no payable methods, no escrow. The verdict is advisory
and on-record only - the same contract serves any two-party dispute
because the parties, agreement, claim, evidence, requested outcome,
and amount are per-dispute inputs, not hard-coded prompts.
"""

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone

import genlayer as gl
from genlayer import *
from genlayer.storage import DynArray, TreeMap, allow

# ---------------------------------------------------------------------------
# Error classification (validators compare these prefixes, see _handle_leader_error)
# ---------------------------------------------------------------------------
ERROR_EXPECTED = "[EXPECTED]"  # Business logic (deterministic) - exact match required
ERROR_EXTERNAL = "[EXTERNAL]"  # External API 4xx (deterministic) - exact match required
ERROR_TRANSIENT = "[TRANSIENT]"  # Network/5xx (non-deterministic) - agree if both transient
ERROR_LLM = "[LLM_ERROR]"  # LLM misbehavior - always disagree, force rotation

MAX_PARTY_LEN = 200
MAX_URL_LEN = 500
MAX_TEXT_LEN = 8000
PAGE_CHARS = 12000
VERDICTS = ("claimant_wins", "respondent_wins", "split")


@allow
@dataclass
class Dispute:
    id: str
    submitter: Address
    claimant: str
    respondent: str
    agreement_url: str
    agreement_text: str
    claim_text: str
    evidence_url: str
    evidence_text: str
    requested_outcome: str
    amount_cents: u256
    status: str  # OPEN | ARBITRATED | CLOSED | WITHDRAWN
    verdict: str  # "" | claimant_wins | respondent_wins | split
    award_pct: u256
    rationale: str
    created_ts: u256
    arbitrated_ts: u256


class DisputeResolve(gl.contract.Contract):
    owner: Address
    dispute_count: u256
    disputes: TreeMap[str, Dispute]
    dispute_ids: DynArray[str]

    def __init__(self):
        self.owner = gl.message.sender_address
        self.dispute_count = u256(0)

    # ------------------------------------------------------------------
    # Helpers (deterministic)
    # ------------------------------------------------------------------
    def _now(self) -> u256:
        return u256(int(datetime.now(timezone.utc).timestamp()))

    def _get_dispute(self, dispute_id: str) -> Dispute:
        if dispute_id not in self.disputes:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Dispute not found: {dispute_id}"
            )
        return self.disputes[dispute_id]

    def _dispute_to_dict(self, d: Dispute) -> dict:
        return {
            "id": d.id,
            "submitter": d.submitter.as_hex,
            "claimant": d.claimant,
            "respondent": d.respondent,
            "agreement_url": d.agreement_url,
            "agreement_text": d.agreement_text,
            "claim_text": d.claim_text,
            "evidence_url": d.evidence_url,
            "evidence_text": d.evidence_text,
            "requested_outcome": d.requested_outcome,
            "amount_cents": int(d.amount_cents),
            "status": d.status,
            "verdict": d.verdict,
            "award_pct": int(d.award_pct),
            "rationale": d.rationale,
            "created_ts": int(d.created_ts),
            "arbitrated_ts": int(d.arbitrated_ts),
        }

    def _fetch_page(self, url: str) -> str:
        """Fetch one URL, classifying failures for consensus."""
        res = gl.nondet.web.get(url)
        if res.status == 200:
            pass
        elif 400 <= res.status < 500:
            raise gl.vm.UserError(f"{ERROR_EXTERNAL} URL returned {res.status}: {url}")
        else:
            raise gl.vm.UserError(f"{ERROR_TRANSIENT} URL returned {res.status}: {url}")
        try:
            return res.body.decode("utf-8", errors="ignore")[:PAGE_CHARS]
        except Exception:
            raise gl.vm.UserError(f"{ERROR_TRANSIENT} Page undecodable: {url}")

    def _parse_arbitration(self, raw) -> dict:
        """Defensively parse the LLM arbitration JSON (dict or raw string)."""
        if isinstance(raw, dict):
            data = raw
        elif isinstance(raw, str):
            text = raw
            first = text.find("{")
            last = text.rfind("}")
            if first < 0 or last < 0:
                raise gl.vm.UserError(f"{ERROR_LLM} LLM returned no JSON object")
            text = text[first : last + 1]
            text = re.sub(r",(?!\s*?[\{\[\"\'\w])", "", text)
            try:
                data = json.loads(text)
            except Exception:
                raise gl.vm.UserError(f"{ERROR_LLM} LLM JSON unparsable")
        else:
            raise gl.vm.UserError(f"{ERROR_LLM} LLM returned non-dict: {type(raw)}")

        if not isinstance(data, dict):
            raise gl.vm.UserError(f"{ERROR_LLM} LLM JSON is not an object")

        verdict = data.get("verdict")
        if verdict is None:
            for alt in ("outcome", "decision", "result"):
                if alt in data:
                    verdict = data[alt]
                    break
        if verdict is None:
            raise gl.vm.UserError(
                f"{ERROR_LLM} Missing 'verdict'. Keys: {list(data.keys())}"
            )
        if not isinstance(verdict, str):
            verdict = str(verdict)
        verdict = verdict.strip()
        if verdict not in VERDICTS:
            raise gl.vm.UserError(
                f"{ERROR_LLM} Invalid verdict: {verdict}"
            )

        award = data.get("award_pct")
        if award is None:
            for alt in ("award_percentage", "award", "percentage"):
                if alt in data:
                    award = data[alt]
                    break
        if award is None:
            raise gl.vm.UserError(
                f"{ERROR_LLM} Missing 'award_pct'. Keys: {list(data.keys())}"
            )
        try:
            award_pct = int(round(float(str(award).strip())))
        except (ValueError, TypeError):
            raise gl.vm.UserError(
                f"{ERROR_LLM} Non-numeric 'award_pct': {award}"
            )
        if award_pct < 0 or award_pct > 100:
            raise gl.vm.UserError(
                f"{ERROR_LLM} 'award_pct' out of range 0-100: {award_pct}"
            )

        rationale = data.get("rationale")
        if rationale is None:
            for alt in ("reason", "explanation", "summary"):
                if alt in data:
                    rationale = data[alt]
                    break
        if rationale is None:
            rationale = ""
        if not isinstance(rationale, str):
            rationale = str(rationale)
        return {
            "verdict": verdict,
            "award_pct": award_pct,
            "rationale": rationale[:500],
        }

    def _error_text(self, res) -> str:
        """Extract the message text from a VM Result (v0.4 SDK: UserError carries .data, VMError carries .message)."""
        if isinstance(res, gl.vm.UserError):
            data = res.data
            return data if isinstance(data, str) else str(data)
        msg = getattr(res, "message", None)
        return msg if isinstance(msg, str) else str(res)

    def _handle_leader_error(self, leaders_res, leader_fn) -> bool:
        """Canonical error comparison for validators (see write-contract skill)."""
        leader_msg = self._error_text(leaders_res)
        try:
            leader_fn()
            return False  # Leader errored, validator succeeded - disagree
        except gl.vm.UserError as e:
            validator_msg = self._error_text(e)
            if validator_msg.startswith(ERROR_EXPECTED) or validator_msg.startswith(
                ERROR_EXTERNAL
            ):
                return validator_msg == leader_msg
            if validator_msg.startswith(ERROR_TRANSIENT) and leader_msg.startswith(
                ERROR_TRANSIENT
            ):
                return True
            return False
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Register a dispute (anyone may register)
    # ------------------------------------------------------------------
    @gl.public.write
    def register_dispute(
        self,
        claimant: str,
        respondent: str,
        agreement_url: str,
        agreement_text: str,
        claim_text: str,
        evidence_url: str,
        evidence_text: str,
        requested_outcome: str,
        amount_cents: u256,
    ) -> str:
        claimant = claimant.strip()
        if len(claimant) == 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Claimant is empty")
        if len(claimant) > MAX_PARTY_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Claimant too long")

        respondent = respondent.strip()
        if len(respondent) == 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Respondent is empty")
        if len(respondent) > MAX_PARTY_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Respondent too long")
        if claimant == respondent:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Claimant and respondent must differ"
            )

        agreement_url = agreement_url.strip()
        if len(agreement_url) > MAX_URL_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Agreement URL too long")
        if len(agreement_url) > 0 and not (
            agreement_url.startswith("http://") or agreement_url.startswith("https://")
        ):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Agreement URL must be http(s)")

        agreement_text = agreement_text.strip()
        if len(agreement_text) > MAX_TEXT_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Agreement text too long")
        if len(agreement_url) == 0 and len(agreement_text) == 0:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Provide an agreement URL and/or agreement text"
            )

        claim_text = claim_text.strip()
        if len(claim_text) == 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Claim text is empty")
        if len(claim_text) > MAX_TEXT_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Claim text too long")

        evidence_url = evidence_url.strip()
        if len(evidence_url) > MAX_URL_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Evidence URL too long")
        if len(evidence_url) > 0 and not (
            evidence_url.startswith("http://") or evidence_url.startswith("https://")
        ):
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Evidence URL must be http(s)")

        evidence_text = evidence_text.strip()
        if len(evidence_text) > MAX_TEXT_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Evidence text too long")
        if len(evidence_url) == 0 and len(evidence_text) == 0:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Provide an evidence URL and/or evidence text"
            )

        requested_outcome = requested_outcome.strip()
        if len(requested_outcome) == 0:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Requested outcome is empty")
        if len(requested_outcome) > MAX_TEXT_LEN:
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Requested outcome too long")

        dispute_id = f"dispute_{int(self.dispute_count)}"
        dispute = Dispute(
            id=dispute_id,
            submitter=gl.message.sender_address,
            claimant=claimant,
            respondent=respondent,
            agreement_url=agreement_url,
            agreement_text=agreement_text,
            claim_text=claim_text,
            evidence_url=evidence_url,
            evidence_text=evidence_text,
            requested_outcome=requested_outcome,
            amount_cents=u256(amount_cents),
            status="OPEN",
            verdict="",
            award_pct=u256(0),
            rationale="",
            created_ts=self._now(),
            arbitrated_ts=u256(0),
        )
        self.disputes[dispute_id] = dispute
        self.dispute_ids.append(dispute_id)
        self.dispute_count = self.dispute_count + u256(1)
        return dispute_id

    # ------------------------------------------------------------------
    # Arbitrate a dispute by consensus
    # ------------------------------------------------------------------
    @gl.public.write
    def arbitrate(self, dispute_id: str) -> dict:
        dispute = self._get_dispute(dispute_id)
        if dispute.status != "OPEN":
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Dispute is not open: {dispute.status}"
            )

        claimant = dispute.claimant
        respondent = dispute.respondent
        agreement_url = dispute.agreement_url
        agreement_text = dispute.agreement_text
        claim_text = dispute.claim_text
        evidence_url = dispute.evidence_url
        evidence_text = dispute.evidence_text
        requested_outcome = dispute.requested_outcome
        amount_cents = dispute.amount_cents

        def leader_fn() -> dict:
            agreement_parts = []
            if len(agreement_url) > 0:
                agreement_parts.append(self._fetch_page(agreement_url))
            if len(agreement_text) > 0:
                agreement_parts.append(agreement_text)
            agreement_material = "\n\n".join(agreement_parts)

            evidence_parts = []
            if len(evidence_url) > 0:
                evidence_parts.append(self._fetch_page(evidence_url))
            if len(evidence_text) > 0:
                evidence_parts.append(evidence_text)
            evidence_material = "\n\n".join(evidence_parts)

            prompt = f"""You are arbitrating a dispute between two parties. Judge ONLY from the agreement, the claim, and the evidence below; do not assume facts that are not in them.
Claimant: {claimant}
Respondent: {respondent}
Amount in dispute (USD cents): {int(amount_cents)}
Requested outcome: {requested_outcome}
Agreement:
{agreement_material}
Claim:
{claim_text}
Evidence:
{evidence_material}

Decide the verdict: claimant_wins (the claim is upheld in full), respondent_wins (the claim is rejected), or split (both sides partly right). Also give award_pct: the percentage 0-100 of the disputed amount awarded to the claimant (100 for claimant_wins, 0 for respondent_wins, between 1 and 99 for split). Respond with JSON only, nothing else:
{{"verdict": "<claimant_wins|respondent_wins|split>", "award_pct": <0-100>, "rationale": "<one sentence explaining the verdict>"}}"""
            raw = gl.nondet.exec_prompt(prompt, response_format="json")
            return self._parse_arbitration(raw)

        def validator_fn(leaders_res: gl.vm.Result) -> bool:
            if not isinstance(leaders_res, gl.vm.Return):
                return self._handle_leader_error(leaders_res, leader_fn)
            try:
                mine = leader_fn()
            except gl.vm.UserError:
                return False
            except Exception:
                return False
            leader_data = leaders_res.calldata
            if not isinstance(leader_data, dict):
                return False
            # Agreement rule: the verdict must match exactly AND the
            # award percentage must agree within +/-10 points. The
            # rationale may differ.
            if leader_data.get("verdict") != mine.get("verdict"):
                return False
            leader_award = leader_data.get("award_pct")
            mine_award = mine.get("award_pct")
            if leader_award is None or mine_award is None:
                return False
            if abs(int(leader_award) - int(mine_award)) > 10:
                return False
            return True

        result = gl.vm.run_nondet(leader_fn, validator_fn)

        dispute.verdict = result["verdict"]
        dispute.award_pct = u256(result["award_pct"])
        dispute.rationale = result.get("rationale", "")
        dispute.status = "ARBITRATED"
        dispute.arbitrated_ts = self._now()
        self.disputes[dispute_id] = dispute
        return {
            "verdict": dispute.verdict,
            "award_pct": int(dispute.award_pct),
            "rationale": dispute.rationale,
        }

    # ------------------------------------------------------------------
    # Contract owner closes a dispute (OPEN or ARBITRATED)
    # ------------------------------------------------------------------
    @gl.public.write
    def close_dispute(self, dispute_id: str) -> None:
        dispute = self._get_dispute(dispute_id)
        if gl.message.sender_address != self.owner:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Only the owner can close a dispute"
            )
        if dispute.status == "CLOSED":
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Dispute is already closed")
        if dispute.status == "WITHDRAWN":
            raise gl.vm.UserError(f"{ERROR_EXPECTED} Dispute was withdrawn")

        dispute.status = "CLOSED"
        self.disputes[dispute_id] = dispute

    # ------------------------------------------------------------------
    # The submitter withdraws their own open dispute
    # ------------------------------------------------------------------
    @gl.public.write
    def withdraw_dispute(self, dispute_id: str) -> None:
        dispute = self._get_dispute(dispute_id)
        if gl.message.sender_address != dispute.submitter:
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Only the submitter can withdraw a dispute"
            )
        if dispute.status != "OPEN":
            raise gl.vm.UserError(
                f"{ERROR_EXPECTED} Only an open dispute can be withdrawn: {dispute.status}"
            )

        dispute.status = "WITHDRAWN"
        self.disputes[dispute_id] = dispute

    # ------------------------------------------------------------------
    # Views
    # ------------------------------------------------------------------
    @gl.public.view
    def get_dispute(self, dispute_id: str) -> dict:
        return self._dispute_to_dict(self._get_dispute(dispute_id))

    @gl.public.view
    def list_disputes(self) -> dict:
        return {
            "disputes": [
                self._dispute_to_dict(self.disputes[did]) for did in self.dispute_ids
            ]
        }

    @gl.public.view
    def get_dispute_count(self) -> u256:
        return self.dispute_count
