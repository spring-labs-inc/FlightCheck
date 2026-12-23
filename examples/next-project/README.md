# Proposed Next adopter example

The [client guide](../../docs/next/client.md) is the proposed default user experience. The [Codex instructions](AGENTS.md), [Claude Code instructions](CLAUDE.md), [shared skill](../../workflow/next/skills/flightcheck-next/SKILL.md) and independent role definitions are source examples. Nothing here installs or activates the released product.

Begin with a complete [qualification contract](../../docs/next/qualification.md). Add the following authority object before an owner signs it (replace placeholders with the actual provisioned identifiers and PEM public keys).

```json
{
  "authority": {
    "engineer": {"client": "codex", "session": "captured-engineering-session"},
    "owner": {"id": "owner", "public_key": "<owner PEM public key>"},
    "reviewers": {"CODE": {"id": "independent-code", "public_key": "<CODE PEM public key>"}}
  }
}
```

This is the Standard arrangement. Essential without CODE uses an empty reviewer object. High Assurance with EVIDENCE adds a distinct EVIDENCE identity and enables both detailed collection and evidence review. Each role's keys are separately provisioned and held outside the checkout. The [first-use walkthrough](../../docs/next/authority-and-experience.md#executable-first-use-experience) shows one-time key setup, actual owner approval and independent reviewer invocation in this source prototype. From the trusted owner context, sign the exact proposed complete contract once.

```sh
flightcheck-next-client authorize --contract proposed.json --key /private/owner.pem --output signed-contract.json
```

The engineering session starts from the signed contract using the [ordinary workflow](../../docs/next/client.md#ordinary-engineering). The native adapter handles stage movement and prepares independent decision briefs, keeping the same flight identity over candidate changes. After a reviewer or owner signs, the session resumes. A local native wait can recover interrupted check execution. An unavailable session is [replaced by the owner](../../docs/next/authority-and-experience.md#replacement-session-recovery) using the same flight; delivery requires later authorization and implementation.

To observe the source example without provisioning actual clients or keys, run the disposable [Phase 4 fixture](../../tests/test_next_client.py) from the Next repository.

```sh
PYTHONPATH=src:tests python3 -B -m unittest test_next_client.ClientTests.test_both_client_adapters_normal_ui_approval_and_waiver -q
```
