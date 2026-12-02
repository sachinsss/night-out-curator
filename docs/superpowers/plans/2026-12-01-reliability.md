# Reliability and performance implementation plan

Goal: Fix the approved audit findings while preserving the UI appearance and evaluation baseline.
Architecture: Retain Python HTTP/NDJSON and vanilla JS. Share bounded workers and a cancellation/deadline context. Use native model async invocation when supported; retain a bounded SDK fallback. Verification must never promote unsupported live price/hours to verified facts.
Constraints: No paid provider calls in tests. Preserve existing user changes and baseline workflows. Do not delete user-created files. Work in the supplied workspace so changes remain directly reviewable.

- [x] Regression tests: unsupported evidence, repeated stops, transit fallback, shortlist recovery, cancellation/deadlines, cache eviction and HTTP independence.
- [x] Runtime: bounded workers, cooperative cancellation, deadline-aware network reads, serialized progress and cleanup, failed-call telemetry.
- [x] Verification: move runtime rules out of eval with compatibility imports; reject unsupported exact live prices/hours; bound combination search.
- [x] HTTP/UI: separate browse capacity, stream heartbeat/disconnect cancellation, browser timeouts/cancel, provider controls, lazy rendering/maps, filter debounce.
- [x] Cleanup: reuse fixture index, bounded weather cache, enforce diet-screen cap, consolidate duplicate theme rules, update setup/docs with safe config example.
- [x] Verify full unittest suite, JS syntax, browser flows if available; review diff.

Ruling: The user's approval of all audit fixes authorizes this implementation; no additional design approval needed. Already-submitted remote requests cannot be revoked universally; local concurrency is bounded and cancellation stops downstream work.

Validation: 332 unittest tests passed; JavaScript syntax and git diff whitespace checks passed. Playwright (Browser plugin unavailable) passed at 1440x1000 and 390x844: Geoapify provider fallback, fixture/mock stream, lazy JSON/activity, catalog filter, no horizontal overflow, cancel restores controls. External icon delivery has a local text fallback. No paid API calls.

Independent review identified slow response-body reads; fixed with checked chunks and refreshed remaining socket timeout. Added regression tests for slow reads and cancelled queued work. Evidence, weather, model and stage workers now share process-wide bounded pools, including across cancelled runs. Existing deleted .env.example and untracked package-lock.json were preserved; README uses the new safe .env.template.
