# Phase 2 card presentation · Checkpoint D approved

The Phase 2 local card uses the existing dark card styling, hero, nine-stage workflow order, check rows, execution identity group and bottom Details surface. The [released presentation guide](../status-card-style-guide.md) governs color, typography and stage symbols. The following synthetic wireframes preserve the material presentation changes approved by the owner at Checkpoint D. Values are illustrative.

## Healthy parent with active helper

```text
FlightCheck™ / Status
┌──────────────────────────────────────────┐
│ SELECTED WORKFLOW · TASK STATUS          │
│ #184  One-action SSH card recovery   >   │
│ Parent flight · 19b3…                    │
│ Waiting for desktop baseline.            │
│ RECORDED VERDICT  Pending                │
└──────────────────────────────────────────┘
┌──────────────────────────────────────────┐
│ Workflow Stages                         │
│ [ Plan ]         · Authoritative Gates   │
│ · UI Approval    · Evidence Review        │
│ · Implement      · Final Verdict          │
│ · Cheap Tests    · PR & Merge             │
│ · Code Review                              │
└──────────────────────────────────────────┘
┌──────────────────────────────────────────┐
│ Related flight                            │
│ Publication repair · 42f7…             > │
│ [ Authoritative Gates ]                  │
│ As of 14:32:05 · helper flight            │
└──────────────────────────────────────────┘
│ Candidate  Pending                        │
│ Worktree   demo-parent                    │
│ Branch     demo/parent                    │
│ Checkout   /synthetic/parent              │
└─ Last progress … · Details ──────────────┘
```

The scoped issue is pinned independently of Work Links, including at Plan, when paused and after candidate changes. For a helper with no separate issue, the same verified owning issue is pinned and the distinct helper title and identity are displayed. A helper's text and link are attributed to the helper. The parent stage, checks and verdict remain its own. For an untracked flight, the recorded task title/scope is used without inventing issue context. The related-flight link targets that exact local flight route when authorized and available.

## Candidate rollover or invalid projection

```text
┌──────────────────────────────────────────┐
│ #184  One-action SSH card recovery   >   │
│ Updating · candidate changed             │
│ RECORDED VERDICT  Pending                │
└──────────────────────────────────────────┘
│ Workflow Stages                          │
│ Last recorded stage: Final Verdict       │
│ Awaiting current observations            │
│ ▸ Previous candidate (historical)         │
│   APPROVE · 2 checks passed · 14:31:02    │
└─ Updating · Last coherent 14:31:02 ───────┘
```

Current stages and results, once available, use the existing visual semantics. During uncertainty an old result is removed from the current verdict and checks; historical results display explicitly as historical in a disclosure. A rejected projection leaves readable identity, prior facts, revision and time with the reason for the warning. The current candidate's pending state is distinct from a previous candidate's recorded result. A current result can appear again only when a valid snapshot matches a freshly verified source and its producer lease is still valid.

## Paused producer or unavailable transport

```text
┌──────────────────────────────────────────┐
│ #184  One-action SSH card recovery   >   │
│ Paused · producer observation expired    │
│ Last recorded stage: Authoritative Gates  │
│ RECORDED VERDICT  Pending                │
│ ▸ Last-known observations (historical)    │
└──────────────────────────────────────────┘
└─ Paused · Last coherent 14:32:05 · Details┘
```

If browser data transport fails, the same card remains visible with an explicit Disconnected warning and dated last-known information; current approval and checks are suppressed until a validated current observation. Automatic recovery updates the same route and last-known display. Publication, endpoint service, open request, render and foreground observation are independent facts. The existing bottom Details surface reports concise status and receipt information. No extra Settings UI, palette, external destinations or changes to the released card are proposed.

The proposal is for the new local Phase 2 renderer only. Existing shipped cards, active flights and installations keep their current surfaces. Checkpoint D authorized the local visible implementation. The [actual fixture screenshots](screenshots.md) and [Phase 2 record](phase2-record.md) document the implemented presentation and observations. Remote/installed recovery remains Phase 5.
