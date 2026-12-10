# Night Watch QA defect log

The original suite passed before changes. The new targeted suite reproduced QA-01 through QA-05. Live provider samples exposed QA-06. An injected AST reproduced QA-07.

| ID | Minimal reproduction and observed failure | Root cause and fix | Regression |
|---|---|---|---|
| QA-01 | `both amount ≥ 10 and either memo = "X" or both rail = RTGS and amount ≥ 50` failed deterministic compilation. | Splitting every `and` cut a nested branch. The explicit binary group parser now finds complete child conditions. | `test_explicit_nested_groups_do_not_flatten_at_inner_connectors` |
| QA-02 | `any one of these` using commas, with a quoted comma in one literal, failed deterministic compilation. | The spoken-list parser accepted semicolons only. It now supports commas outside protected quotes and parentheses. | `test_spoken_group_with_commas_is_compiled_locally` |
| QA-03 | Reading a failed-login count over an unsupported 17-minute window returned `422` without a provider. The official result is a missing fact. | Only literal aliases were checked. Published feature wording now identifies a recognizable but unsupported duration and maps it to the unknown sentinel. | `test_unsupported_window_is_missing_without_provider` |
| QA-04 | A valid year-0001 timestamp with a 120-minute feature produced HTTP 500. This was a defensive boundary case. | Subtracting the lookback from the minimum representable date overflowed. Window filtering now compares elapsed time and keeps the inclusive boundary. | `test_defensive_very_early_window_does_not_overflow`, `test_window_includes_exact_boundary` |
| QA-05 | An already expired start returned stale but allocated a session. | Session allocation ran before the ingress deadline check. The service blocks expired starts and clears abandoned opening state on a later attempt. | `test_transport_expired_start_cannot_create_a_usable_session` |
| QA-06 | A live compiler request substituted a published fact for an undefined history window. An allowed but wrong `fact` passed the JSON schema. | The provider schema and semantic validators now restrict explicit windows and cross-check an independently recognized leaf. The local missing-window path supplies the deterministic result for the reproduced wording. | `test_provider_window_schema_preserves_exact_choices_and_unknown`, `test_provider_cannot_silently_substitute_window_or_numeric_boundary` |
| QA-07 | A provider AST using `gt` for `at least 75` previously passed because 75 was present in the prose. | Independently explicit numeric boundaries now validate both operator and threshold on single-predicate rules. | `test_provider_cannot_silently_substitute_window_or_numeric_boundary` |

Provider budget now uses request time remaining and retains commit margin. Earlier paid-key tests showed a cold first call timing out and a subsequent call succeeding. This change reduces avoidable early timeouts. Response latency can still exceed provider budget under external load.

The reducers and boundary policies in [Assumptions](ASSUMPTIONS.md) are excluded from organizer-confirmed bug counts.
