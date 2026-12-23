# First local Next flight

For the proposed Phase 4 default, use the [ordinary client guide](client.md) and [Next adopter example](../../examples/next-project/README.md). The lower-level prototype walkthrough below remains a source controller demonstration.

This tutorial uses an isolated synthetic repository. It demonstrates the experimental Phase 1 controller. It needs Python 3.9+, Git with absolute path-format support, and a POSIX filesystem. Run from the FlightCheck-Next source root. The full Standard UI and material-risk walkthrough with measured CLI timings is also available as `python3 -B tools/next_controller_demo.py`.

## 1. Prepare a disposable fixture

```sh
next_source="$PWD/src"
next_area=$(mktemp -d "${TMPDIR:-/tmp}/flightcheck-next-guide.XXXXXXXX")
chmod 700 "$next_area"
mkdir "$next_area/work"
git -C "$next_area/work" init -q -b demo-topic --template=
git -C "$next_area/work" config user.name "Synthetic owner"
git -C "$next_area/work" config user.email guide@example.invalid
git -C "$next_area/work" config core.hooksPath /dev/null
git -C "$next_area/work" remote add origin https://example.invalid/guide.git
printf 'synthetic\n' > "$next_area/work/product.txt"
git -C "$next_area/work" add product.txt
git -C "$next_area/work" commit -qm "Fixture baseline"
cat > "$next_area/contract.json" <<'JSON'
{
  "title": "Essential synthetic walkthrough",
  "scope": "Check the disposable fixture",
  "acceptance": ["The product file has the expected content"],
  "owner_reference": "Synthetic fixture authorization",
  "checkout_branch": "demo-topic",
  "policy": "essential",
  "material_risk": false,
  "risk_reason": "A bounded local fixture",
  "ui": {"applicable": false, "reason": "CLI-only fixture"},
  "checks": [
    {"id": "cheap", "stage": "CHEAP_TESTS", "command": ["python3", "-c", "from pathlib import Path; assert Path('product.txt').is_file()"]},
    {"id": "contents", "stage": "AUTHORITATIVE_GATES", "command": ["python3", "-c", "from pathlib import Path; assert Path('product.txt').read_text() == 'synthetic\\n'"]}
  ]
}
JSON
fc() {
  PYTHONPATH="$next_source" python3 -B -m flightcheck_cli.next_controller \
    --checkout "$next_area/work" --state-dir "$next_area/registry" "$@"
}
fc start --contract "$next_area/contract.json"
```

The default when `policy` is omitted is Standard. The tutorial explicitly chooses Essential so the synthetic no-review result can demonstrate `CHECKS_PASSED`.

## 2. Walk the workflow

Read `stage`, `next_action`, `reason`, and `revision` from the JSON response. For an accepted mutation, use the most recent revision plus a fresh request ID. Keep the ID and original inputs until the reply has been received. These small shell helpers implement that pattern. They also allow replay of the previous action if its acknowledgment is lost.

```sh
act() {
  next_revision=$(fc status | python3 -c 'import json,sys; print(json.load(sys.stdin)["revision"])') || return
  next_request=$(python3 -c 'import uuid; print(uuid.uuid4())') || return
  next_command=$1
  shift
  fc "$next_command" --expected-revision "$next_revision" --request-id "$next_request" "$@"
}
# Premature advancement is rejected.
act next || true
act progress --kind plan --reference "Fixture Plan complete"
act next
act progress --kind implemented --reference "Fixture candidate ready"
act next
act check --id cheap
act next
act check --id contents
act next
act next
fc status
```

The final stage is `PR_MERGE`, with `qualification` and `result` equal to `CHECKS_PASSED` and the final judgment absent. The controller refuses any additional `next`. An exact retry of the last `act next` is `fc next --expected-revision "$next_revision" --request-id "$next_request"`. This returns the existing state with `replayed: true`.

For Standard or High Assurance, submit the actual independent decision using `act review --role CODE --verdict APPROVE --reference "native review reference"` when `next_action` identifies the CODE review. When High Assurance EVIDENCE review is enabled, the final role is EVIDENCE and its receipt is recorded at `EVIDENCE_REVIEW`. Only a separately obtained independent judgment can be submitted for real work. Use `progress --kind accept-observations --reference "owner decision"` for a current `APPROVE_WITH_OBSERVATIONS`. `REVISE` needs `progress --kind repair` and renewed qualification.

For applicable UI work, declare a surface with `ui: {"applicable": true, "surface": "surface-v1"}`. After Plan, the controller requests `progress --kind prototype --surface surface-v1 --reference "working prototype and loading check reference"`, followed by `progress --kind ui-approve --surface surface-v1 --reference "owner decision"` (or `ui-waive` with an explicit waiver). Changed proposed behavior uses `progress --kind surface-change --surface surface-v2 --reference "changed behavior"` before full implementation. The [controller reference](controller.md) explains the approval rules.

## 3. Interrupt and resume

```sh
printf 'edited fixture\n' > "$next_area/work/product.txt"
fc status
fc resume
```

The original flight ID is preserved. Because the checkout is dirty, the former current checks move into history, the result becomes null and the stage returns to `IMPLEMENT`. To continue after an interrupted check, run `fc resume` with the same checkout and Registry. It reconciles the attempt when its controller execution lease is no longer held. If a native child may have survived, establish that it stopped before attempting a new check. Use a new request ID and the returned revision for a new attempt. Replaying the old request cannot launch a duplicate check. If a state update was interrupted, the atomic record is either the previous or the committed revision. The same request can be replayed with its original inputs when its outcome is uncertain.

If a checkout or flight identity is incorrect, the CLI returns an error. Return to the verified original checkout and Registry. Do not adopt a divergent checkout or edit the record to force advancement. If original ownership cannot be verified, stop for authorized reconciliation.

The example's synthetic repository and Registry are confined to `$next_area`. Retain it for resume practice or remove that exact disposable directory when finished. Do not use a live project's existing Registry or private records for this example.

## 4. Recover the card and inspect landing

The [Phase 5 guide](recovery.md) describes the two machine roles, fixed recovery route, separate viewing context, retained historical card and signed landing preparation. The source fixtures in [test_next_recovery.py](../../tests/test_next_recovery.py) exercise simulated transport and lifecycle recovery. The unsigned first-flight fixture above stops at PR & Merge; use the signed client example for candidate-bound lifecycle preparation.
