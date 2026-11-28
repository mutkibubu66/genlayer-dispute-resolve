# DisputeResolve — Two-Party Dispute Arbitration by GenLayer Consensus

A standalone GenLayer Intelligent Contract that arbitrates disputes
between two parties: anyone registers a dispute (claimant,
respondent, agreement URL and/or text, claim text, evidence URL
and/or text, requested outcome, amount in dispute in USD cents),
and anyone can trigger an arbitration. The leader fetches the
agreement and evidence pages and an LLM judges the dispute,
returning strict JSON: a verdict (`claimant_wins`,
`respondent_wins`, or `split`), an award percentage 0–100 (the
share of the disputed amount awarded to the claimant), plus a short
rationale.

**Deployed on StudioNet (fee-charging Studio v0.123 / Consensus v0.6):**
DEPLOYED + VERIFIED 2026-11-28 ~09:15 Dhaka — contract
0xA68e796D2E1Af08C29ff608e3A54EDe50f59f8c2, tx
0x9b642cc323a089c79b0bb1453e70c3456356c523e740f1cec775d7636f492b13,
consensus ACCEPTED (4/5 validators AGREE, 1 idle), receipt FINALIZED.
Schema verified (7 methods), `get_dispute_count` = 0. Deploy went
through the local forward proxy (127.0.0.1:18080) — see Deploy section.

## How it works

1. **Anyone registers a dispute** (`register_dispute`): claimant,
   respondent, agreement URL and/or text, claim text, evidence URL
   and/or text, requested outcome, amount in USD cents. At least one
   agreement source and at least one evidence source are required;
   URLs must be http(s); claimant and respondent must differ.
2. **Anyone triggers an arbitration** (`arbitrate`). The leader
   fetches the agreement and evidence pages (when URLs are given)
   and an LLM judges the dispute, returning the verdict, the award
   percentage, and a rationale.
3. **Validators independently re-fetch the same pages and re-run
   the same judgment.** The custom comparative validator accepts
   the arbitration only when the verdict matches exactly AND the
   award percentage is within +/-10 points — no single leader can
   set an outcome alone. The rationale may differ.
4. **The contract owner can close a dispute** (`close_dispute`),
   from OPEN or ARBITRATED state. **The submitter can withdraw
   their own open dispute** (`withdraw_dispute`).

No money moves in this contract at all: no GEN transfers, no
payments, no payable methods, no escrow. The verdict is advisory
and on-record only — the same contract serves any two-party dispute
because the parties, agreement, claim, evidence, requested outcome,
and amount are per-dispute inputs, not hard-coded prompts.

## State machine

```
OPEN ──arbitrate (consensus verdict + award %)──▶ ARBITRATED
  │                                                 │
  ├──────────────close_dispute─────────────────────┘──▶ CLOSED
  │
  └──────────────withdraw_dispute (submitter)─────────▶ WITHDRAWN
```

(close_dispute is owner-only and works from OPEN or ARBITRATED;
withdraw_dispute is submitter-only and works from OPEN only.)

## Why this is a reusable primitive, not a thin LLM wrapper

- The dispute, the arbitration, and the state transition are all
  on-chain and gated by independent validator re-verification of
  the same agreement and evidence pages — the LLM never decides
  alone.
- Equivalence is comparative on the decision fields (verdict exact
  match AND award percentage within +/-10); the rationale may
  differ.
- The contract validates each LLM answer (verdict must be one of
  the three allowed values, award percentage an integer 0–100, both
  present, with key aliases) — invalid LLM output is an LLM error,
  not a stored arbitration.
- Error classification follows the GenLayer convention
  (`[EXPECTED]` / `[EXTERNAL]` / `[TRANSIENT]` / `[LLM_ERROR]`) so
  validators compare failure paths correctly.
- The contract is generic: one deployment serves any two-party
  dispute.

## Contract methods

| Method | Type | Description |
|---|---|---|
| `register_dispute(claimant, respondent, agreement_url, agreement_text, claim_text, evidence_url, evidence_text, requested_outcome, amount_cents)` | write | Register a dispute (anyone), returns `dispute_N` |
| `arbitrate(dispute_id)` | write | Consensus arbitration, returns verdict + award_pct + rationale |
| `close_dispute(dispute_id)` | write | Owner closes a dispute |
| `withdraw_dispute(dispute_id)` | write | Submitter withdraws their own open dispute |
| `get_dispute(dispute_id)` | view | Full dispute record |
| `list_disputes()` | view | All disputes |
| `get_dispute_count()` | view | Number of disputes |

## Tests

```bash
# Direct mode (fast, in-memory; leader only, mocked web/LLM)
.venv/bin/python -m pytest tests/direct/ -v

# Integration (GLSim, full leader + validator consensus)
.venv/bin/glsim --port 4000 --validators 5
.venv/bin/gltest tests/integration/ -v -s --network localnet
```

(The project venv is shared with the peer-review project
`~/workspace/genlayer/peer-review/.venv` — same toolchain
genlayer-py 0.19.0 / genlayer-test 0.30.0; see `requirements.txt`.)

- Direct: 10 tests — registration + validation, text-only
  registration, arbitrate claimant_wins, all three verdicts,
  award boundaries (0/1/99/100), LLM validation, close
  (owner-only), close after arbitration, withdraw
  (submitter-only, OPEN only).
- Integration: 6 tests — full register → arbitrate claimant_wins
  flow, arbitrate split flow, arbitrate respondent_wins flow,
  close owner-only + arbitrate of a closed dispute fails, withdraw
  submitter-only + arbitrate of a withdrawn dispute fails,
  arbitrate of an unregistered dispute fails.

## Toolchain note — StudioNet is Consensus v0.6 / Studio v0.123

StudioNet is on the v0.6 line (fee-charging). Fee-less deploys are
rejected with `FeeValueMustBeNonZero`, and the old runner hash
(`py-genlayer:1jb45aa8...`) is gone from GenVM v0.6.0. This project
uses:

- Runner: `py-genlayer:kzybg95x1gn21dw72m7hyg0maaap04n4nx55j9yt6fkdqxtz6bz0`
- genlayer-py 0.19.0 / genlayer-test 0.30.0, CLI 0.40.0.
- v0.4 SDK API changes applied to the contract: `import genlayer as gl`
  plus `from genlayer.storage import DynArray, TreeMap, allow`;
  `@allow` replaces `@allow_storage`; `gl.contract.Contract` replaces
  `gl.Contract`; `gl.vm.run_nondet` replaces `run_nondet_unsafe`;
  `gl.vm.UserError` carries `.data`, not `.message`.
- `genvm-lint` 0.11.0 (latest on PyPI) cannot validate the new runner
  (its SDK loader looks for a `.tar` runner that no longer exists):
  AST lint passes 3/3, SDK validation errors with E101. The direct +
  integration tests running on the real GenVM v0.6.0 runner are the
  effective validation until a newer linter ships. Note: on this VM the
  user-site `genvm-lint` lost its module path after a VM restart; run
  it as `PYTHONPATH=$HOME/.local/lib/python3.12/site-packages python3
  ~/.local/bin/genvm-lint check contracts/disputeresolve.py`.
  The contract file is pure ASCII, verified with `file` before testing.
- Test-harness workarounds for this toolchain pair (documented in the
  test files): direct + GLSim LLM mocks must double-encode the JSON
  payload (the mock layer auto-parses JSON once, the SDK parses again);
  the integration conftest patches `make_calldata_object` to the legacy
  `{"method": ...}` shape because the GLSim bundled with genlayer-test
  0.30.0 rejects the `{"": ...}` shape with "No method in calldata".

## Deploy (StudioNet, Consensus v0.6 — fee-charging, 0 GEN still works)

Studio v0.123 charges protocol fees, but a 0-GEN account can still
deploy: Studio credits the fee shortfall before debiting it, and unused
budget is refunded at finalization. Every deploy must carry a fee
distribution. The deploy below uses the distribution from StudioNet's
own `sim_getFeeConfig` defaults, with `executionBudgetPerRound` raised
to 10x the floor: the floor budget (78,852,000,000,000) fails the deploy
(leader execution runs out of budget — the deploy consumes
78,999,000,000,000), while 788,520,000,000,000 succeeds (verified on
the TranslationCheck deploy 2026-11-25, the PeerReview deploy
2026-11-26 and the ResumeScreen deploy 2026-11-27).

```bash
genlayer network set studionet
printf '%s\n' "$(cat ~/workspace/genlayer/.builder-account-password)" | genlayer deploy \
  --contract contracts/disputeresolve.py \
  --fees '{"distribution":{"leaderTimeunitsAllocation":"100","validatorTimeunitsAllocation":"200","appealRounds":"0","executionBudgetPerRound":"788520000000000","executionConsumed":"0","totalMessageFees":"0","rotations":["0"],"maxPriceGenPerTimeUnit":"2","storageFeeMaxGasPrice":"300000000","receiptFeeMaxGasPrice":"300000000"}}'
```

> Note: pipe the password with a trailing newline (`printf '%s\n'`)
> — piping the file with `cat` alone (no newline) makes the CLI reject
> the password as invalid. The deploy was done with the CLI 0.40.0
> command shown here.

> Deploy note: the VM egress proxy is too slow (10–16s/request) for
> the CLI's 5s proxy-tunnel timeout, so direct deploys fail with
> `Connection to establish proxy tunnel timed out after 5000ms`
> reading the Studio chain id from https://studio.genlayer.com/api.
> Deploy through the local forward proxy
> (~/workspace/shot/forward.mjs, port 18080): start it with
> `node ~/workspace/shot/forward.mjs` and set HTTPS_PROXY /
> HTTP_PROXY / ALL_PROXY to http://127.0.0.1:18080 first.

`fee-profile.json` was generated by `gltest --fee-profile` against local
GLSim, but local GLSim has fees disabled so it measures all zeros; its
`deploy` entry was then set to the values that succeeded on StudioNet
(see above). Method entries remain the local (zero) measurements.

## License

MIT — see [LICENSE](LICENSE).
