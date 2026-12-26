# Evaluation Ledger

Tracks benchmark runs, ATIF-v1.8 schema health, token parity, failure attribution layers, and **100-task topology-weighted token burn** against the **150M shared team quota**.

- **Projection formula:** `38*CLI + 27*BIZ_1 + 12*BIZ_2 + 12*GUI_HTTP + 11*GUI_X11` (missing buckets imputed from the job's overall mean).
- **9-layer attribution:** `M` Model · `E` Env · `T` Tool · `C` Context · `L` Lifecycle · `O` Observability · `V` Verification/Gate · `G` Governance/Budget · `B` Benchmark.

| Date (UTC) | Job | Ver | Pass | Mean Rew | Avg Sec | Avg Tok | Total Tok | Proj 100 (M / %150M) | ATIF | Parity | Top Flags | Primary Layers |
|---|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---|---|
| 2026-12-25 15:36 | `examples_v4_fix3_run1` | 4.3.0 | 5/6 | 0.854 | 284.4s | 369,589 | 2,217,536 | 37.71M (25.1%) | 6/6 | 6/6 | livelock:2, high_token_burn:2, gate_false_approve:1, gate_retry_exhausted:1 | T:2, V:1, M:1, L:1 |
| 2026-12-25 16:28 | `examples_v4_fix3_run2` | 4.3.0 | 5/6 | 0.845 | 379.7s | 423,599 | 2,541,595 | 42.59M (28.4%) | 6/6 | 6/6 | livelock:3, high_token_burn:3, near_timeout:2, dark_gap:1 | L:3, O:1, T:1 |
| 2026-12-25 17:32 | `examples_v4_fix4_run1` | 4.4.0 | 4/6 | 0.729 | 297.3s | 299,866 | 1,799,195 | 29.34M (19.6%) | 6/6 | 6/6 | livelock:3, gate_false_approve:2, high_token_burn:2, missing_output:1 | V:3, L:3, M:1, G:1 |
| 2026-12-25 23:17 | `examples_v5_run1` | 5.0.0 | 2/6 | 0.333 | 301.5s | 157,673 | 946,040 | 15.36M (10.2%) | 6/6 | 6/6 | near_timeout:1, dark_gap:1, missing_output:1, truncation_retry:1 | G:3, L:1, V:1, T:1 |
| 2026-12-25 23:43 | `examples_v5_run2` | 5.0.0 | 2/6 | 0.477 | 445.2s | 273,464 | 1,640,782 | 27.14M (18.1%) | 6/6 | 6/6 | near_timeout:4, livelock:3, gate_false_approve:2, missing_output:2 | V:4, L:4, M:2 |
| 2026-12-26 00:13 | `examples_v5_run3` | 5.0.0 | 4/6 | 0.699 | 413.4s | 271,575 | 1,629,449 | 25.94M (17.3%) | 6/6 | 6/6 | near_timeout:3, truncation_retry:1, high_token_burn:1 | L:3 |
| 2026-12-26 01:07 | `examples_v5_1_run1` | 5.1.0 | 3/6 | 0.521 | 443.8s | 306,409 | 1,838,456 | 30.11M (20.1%) | 6/6 | 6/6 | near_timeout:3, livelock:2, gate_false_approve:2, high_token_burn:2 | V:2, M:2, L:2, T:1 |
| 2026-12-26 01:57 | `examples_v5_2_run1` | 5.2.0 | 3/6 | 0.550 | 377.1s | 272,965 | 1,637,792 | 26.43M (17.6%) | 6/6 | 6/6 | high_token_burn:3, near_timeout:2, livelock:1, zero_byte_write:1 | M:1, T:1, O:1, V:1 |
| 2026-12-26 02:30 | `examples_v5_2_1_run1` | 5.2.1 | 2/6 | 0.342 | 429.4s | 295,742 | 1,774,451 | 28.53M (19.0%) | 6/6 | 6/6 | near_timeout:4, high_token_burn:3, livelock:2, gate_false_approve:2 | L:4, V:2, M:2 |
| 2026-12-26 04:19 | `examples_v5_3_run1` | 5.3.0 | 2/6 | 0.333 | 528.0s | 271,144 | 1,626,862 | 26.61M (17.7%) | 6/6 | 6/6 | near_timeout:4, livelock:2, missing_output:2, gate_false_approve:2 | V:5, L:4, T:1, M:1 |
| 2026-12-26 04:59 | `examples_v5_3_run2` | 5.3.1 | 1/6 | 0.308 | 485.3s | 302,060 | 1,812,359 | 29.77M (19.9%) | 6/6 | 6/6 | near_timeout:5, gate_false_approve:3, livelock:2, gate_retry_exhausted:1 | L:5, V:3, M:3, T:1 |
| 2026-12-26 05:51 | `examples_v5_3_run3` | 5.4.0 | 4/6 | 0.771 | 346.7s | 255,862 | 1,535,174 | 24.79M (16.5%) | 6/6 | 6/6 | gate_false_approve:2, high_token_burn:2, near_timeout:2, livelock:1 | V:2, M:2, L:2, T:1 |
