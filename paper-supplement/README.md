# Supplementary materials

Companion files for *Immersive teleoperation of construction machinery in shield tunneling through a visual – control dual digital shadow architecture* (10 December 2026 manuscript). Appendix A contains the formal definitions, register map, and verification inventory, including equations S1–S2 and tables S1–S7. [Appendix A PDF](Supplementary_Material_Appendix_A_AiC.pdf) · [Appendix A Word document](Supplementary_Material_Appendix_A_AiC.docx)

## Data and verification files

| Material | Manuscript reference | Contents |
| --- | --- | --- |
| [S1 field timing snapshots](verification/S1_apparent_timing.csv) | Table 6 and Fig. 12 | Apparent timing differences from 270 unloaded field-trial status snapshots. The values use uncalibrated clocks. |
| [S2 register map](verification/S2_register_map.csv) | Appendix Table S4 | Twelve rows covering 13 Modbus TCP holding registers and their zero-based offsets across the field interface and laboratory testbed. See Appendix Table S4 for the deployment scope and signal interpretation. |
| [S3 laboratory linkage logs](verification/S3_dual_end_linkage_trials.csv) | Table 6, Fig. 10, and Appendix Table S5 | 4,767 timestamped records from four controlled software-in-the-loop runs. They document request, register exchange, client receipt, and video telemetry at the software interface. |
| [S4 verification script](verification/S4_verify_dual_shadow_spec.py) | Table 5, Fig. 9, and Appendix Tables S2 and S7 | Standalone finite-state model, deterministic replay, and checks of the accompanying CSVs. |
| [S5 timing and test summaries](verification/S5_four_trials_frame_and_gate_summary.csv) | Tables 5–6, Fig. 10, and Appendix Tables S5 and S7 | Archived frame-timing quantiles, gate timing, and software test counts. The archive contains summaries for 5,758 synchronized first displays, including the diagnostic-synchronization run. |

## Run the checks

From this directory, run the following with Python 3.10 or later. The script uses the standard library and reads the UTF-8 CSVs beside it.

```sh
python verification/S4_verify_dual_shadow_spec.py
python verification/S4_verify_dual_shadow_spec.py --formal-only
```

The first command should report `formal_spec_result: PASS` and `empirical_audit_result: PASS`. The second runs only the finite-state and replay checks and reports `empirical_audit_result: SKIPPED`. These checks cover the specified finite model and the consistency of the archived records.

## Recompute the timing summaries

- **Field snapshots.** Use `reported_apparent_ms` in S1. For quantile probability `p`, sort the values and interpolate at the zero-based position `p * (n - 1)`. The median is 55.5 ms, the 95th percentile rounds to 149.8 ms, and the range is 10.0–223.0 ms. For the empirical cumulative distribution in Fig. 12, plot the fraction of snapshots at or below each timing value.
- **Laboratory client round-trip time.** In S3, select rows with `event_type_en` equal to `headset_command_receipt` and a nonempty `cmd_rtt_ms`. Runs 001–004 contribute 23, 22, 13, and 23 receipts. Calculate the median and use the nearest-rank 95th percentile at the one-based rank `ceil(0.95 * n)`. The pooled median and 95th percentile are 157.0 ms and 616.0 ms. The 81 receipts cover 80 admitted requests and one rejected request. Two additional admitted stop requests lacked a client receipt.
- **Headset frame timing.** S5 records host-computed quantiles for first-display latency and conditional peak frame-residence age. The second statistic uses consecutive displayed-frame pairs within segments, with a gap below 1 s. The raw per-frame physical-headset timestamps are unavailable in the public archive, so S4 checks the available summaries at their archived level. See Appendix A.7 for how the separate simulator pre-test was counted.

S3 supports analysis of the laboratory software and register-exchange path. The seven supervised unloaded field cycles are summarized in Appendix A.7. The historical mechanical rig results are reported in Table 6 of the manuscript.

## Data and code availability

The data supporting the findings of this study are available from the corresponding author upon reasonable request. The manuscript identifies `Pengyixing/tsjy-6.0` as the source code repository. [Application source code](https://github.com/Pengyixing/tsjy-6.0)
