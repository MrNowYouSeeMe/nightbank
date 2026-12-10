# Night Watch assumptions

The organizer PDFs govern the HTTP API and evaluation. The repository README records the selected behavior for gaps in the handout.

| Area | Local policy | QA status |
|---|---|---|
| Conflicting matched outcomes | `DECLINE > HOLD > APPROVE`. Reasons are deduplicated in evaluation order. A matching stop prevents later rule evaluation. | ASSUMPTION-DEPENDENT for decision and reasons. Stop and priority are specified. |
| Gap arbitration | Monotonic timer, skipped range ends before the lowest pending sequence. A newly exposed gap starts a new timer. | ASSUMPTION-DEPENDENT for multiple or exact-boundary gaps. Official single-gap behavior was tested separately. |
| Payload identity | Parsed JSON object with canonical key ordering and strict value types. Ignored properties still participate in raw payload identity. Repeated JSON keys are rejected. | ASSUMPTION-DEPENDENT for ignored-field-only changes, duplicate object keys and mixed validation/conflict precedence. |
| Extra properties and scopes | The registry only reads fields published for the event type. An extra LOGIN amount, MFS device identifier or card geo does not enter facts. | ASSUMPTION-DEPENDENT for the overlap between the schema and the feature tables. The local policy has a regression test. |
| Invalid business invariants | Wrong owner, self transfer and changed established customer profiles reject under local strict validation. | ASSUMPTION-DEPENDENT where the statement only guarantees the invariant for organizer inputs. |
| Deadline and disconnect | A sequence without a committed start cannot establish an opening ledger. An expired uncommitted debit cannot spend. A committed response can be replayed even if its original connection closed. | PASS in local tests for checked cases. Client receipt and server commit are separate observations. |
| Verdict conflicts | An already settled hold has no further ledger change. A `FRAUD` verdict about a processed transfer can mark the payee. | ASSUMPTION-DEPENDENT for contradictory verdicts. |
| Scoring | Test-only formula uses explicit synthetic fraud labels. Fraud-free or nonpositive-reference cases are reported without a ratio. | ASSUMPTION-DEPENDENT for unpublished denominator edge cases and own-night grading. |
| Durability | One process and one worker own each in-memory session map. | Restart recovery NOT RUN because state persistence is absent. |
