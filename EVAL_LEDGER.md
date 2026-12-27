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
| 2026-12-26 12:30 | `examples_v6_0_run1` | 6.0.0 | 3/6 | 0.563 | 347.5s | 215,246 | 1,291,476 | 20.89M (13.9%) | 6/6 | 6/6 | upload_hang_d6:1, window6_amnesia_d5:1, d1_q4_shift_in:1 | L:2, M:1 |
| 2026-12-26 13:07 | `examples_v6_1_run1` | 6.0.0 | 4/6 | 0.667 | 422.0s | 286,552 | 1,719,313 | 27.32M (18.2%) | 6/6 | 6/6 | zero_byte_write:4, near_timeout:4, truncation_retry:3, missing_output:2 | T:4, L:4, V:2 |
| 2026-12-26 13:33 | `examples_v6_2_run1` | 6.0.0 | 4/6 | 0.667 | 375.8s | 198,986 | 1,193,917 | 18.99M (12.7%) | 6/6 | 6/6 | missing_output:2, near_timeout:2 (6/6 exact answers staged) | L:2, V:2 |
| 2026-12-26 13:57 | `examples_v6_3_run1` | 6.0.0 | **6/6** | **1.000** | 411.8s | 236,323 | 1,417,938 | 22.98M (15.3%) | 6/6 | 6/6 | near_timeout:2, dark_gap:1 | L:1, G:1 |
| 2026-12-26 15:13 | `examples_v6_5_run1` (k=1/3) | 6.0.0 | **6/6** | **1.000** | 377.2s | 280,255 | 1,681,529 | 27.84M (18.6%) | 6/6 | 6/6 | near_timeout:3, high_token_burn:1, livelock:1 | L:2, G:1 |
| 2026-12-26 15:30 | `examples_v6_5_run2` (k=2/3) | 6.0.0 | **6/6** | **1.000** | 373.1s | 231,822 | 1,390,931 | 22.43M (14.9%) | 6/6 | 6/6 | dark_gap:2, truncation_retry:1, near_timeout:1 | T:1, O:1 |
| 2026-12-26 15:52 | `examples_v6_5_run3` (k=3/3) | 6.0.0 | **5/6** | **0.878** | 429.8s | 268,910 | 1,613,461 | 25.59M (17.1%) | 6/6 | 6/6 | near_timeout:4, dark_gap:2, gate_false_approve:1 (G=1.000) | L:4, V:1, M:1 |
| 2026-12-26 16:20 | `gui_pilot_v6` (4 GUI public) | 6.0.0 | n/a | n/a | 512.0s | 312,826 | 1,251,302 | 31.34M (20.9%) | 4/4 | 4/4 | 3/4 post-audit pass; exposed gui_driver ok-key & GUI_HTTP curl loop | L:3, G:1, V:1 |
| 2026-12-26 16:46 | `gui_pilot_v6_r2` (4 GUI public) | 6.0.0 | n/a | n/a | 580.7s | 388,751 | 1,555,003 | 38.97M (26.0%) | 4/4 | 4/4 | 0 curl loops; d1=3 commits, d2=2 commits; exposed late-trial APIConnectionError | L:4, E:2, V:1 |
| 2026-12-26 17:52 | `public_pilot_v6` (8 Hard public) | 6.0.0 | n/a | n/a | 542.5s | 287,292 | 2,298,335 | 30.77M (20.5%) | 8/8 | 8/8 | 0 crashes; exposed unbounded vision_batch 86-call RPM storm | L:6, V:5, G:1, E:1 |
| 2026-12-26 18:25 | `public_pilot_v6_r2` (5 Hard public) | 6.0.0 | n/a | n/a | 575.2s | 359,371 | 1,796,856 | 36.67M (24.4%) | 5/5 | 5/5 | 0 crashes; d4.hoa-don-viet-tay passed; added cumulative batch OCR cap | L:4, V:4, G:1 |
| 2026-12-26 18:46 | `examples_v6_1` (6 examples, `-n 2`) | 6.6.0-pre | 3/6 | 0.544 | 461.5s | 211,092 | 1,266,554 | 20.33M (13.6%) | 6/6 | 6/6 | near_timeout:4, livelock:1, dark_gap:1, gate_false_approve:1, truncation_retry:1 (exposed pacer double-sleep & v-swift split-brain) | L:4, T:1, V:1, M:1 |
| 2026-12-26 19:22 | `examples_v6_1_r2` (6 examples, `-n 2`) | 6.6.0 | **6/6** | **1.000** | 424.6s | 203,597 | 1,221,583 | 19.93M (13.3%) | 6/6 | 6/6 | near_timeout:3, dark_gap:1 (avg LLM 228.1s, -25% vs v6.5; severe 4–6 RPM gateway throttling) | L:2, G:1 |
| 2026-12-26 19:54 | `stratified_pilot_v6_1` (14 public, `-n 1`) | 6.6.0 | n/a | n/a | 564.5s | 321,639 | 4,502,951 | 31.83M (21.2%) | 14/14 | 14/14 | 0 exceptions; 10/14 post-audit pass (vs 5/14 b0001), avg LLM 267.2s (vs 349.4s b0001), real db_diff n>0 surged (28/10/6/2/3); avg 429 sleep 268.8s | L:12, V:4, M:2 |
| 2026-12-27 09:33 | `examples_v6_1_run1` | 6.1.0 | 6/6 | 1.000 | 472.0s | 231,023 | 1,386,138 | 22.15M (14.8%) | 6/6 | 6/6 | near_timeout:4 | L:4 |
| 2026-12-27 10:44 | `examples_v6_1_run2` | 6.1.0 | 4/6 | 0.729 | 440.0s | 187,211 | 1,123,268 | 18.08M (12.1%) | 6/6 | 6/6 | near_timeout:4, gate_false_approve:1 | L:3, V:1, M:1, G:1 |
| 2026-12-27 11:42 | `examples_v6_1_run3` | 6.1.0 | 2/5 | 0.400 | 183.3s | 56,704 | 340,225 | 15.69M (10.5%) | 5/6 | 5/5 | near_timeout:1 | E:3, L:1, O:1 |
