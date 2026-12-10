# Immersive teleoperation for shield segment erection

This research prototype pairs a macOS edge gateway with an Apple Vision Pro client for observing and remotely operating a shield segment erector. The gateway streams a panoramic view and exchanges commands and status with the machine's PLC through a Modbus TCP interface. The headset displays the panorama, command status, and available PLC feedback.

## Paper and supplementary materials

*Immersive teleoperation of construction machinery in shield tunneling through a visual – control dual digital shadow architecture*

**[Read Appendix A (PDF)](paper-supplement/Supplementary_Material_Appendix_A_AiC.pdf)** · [Editable Word copy](paper-supplement/Supplementary_Material_Appendix_A_AiC.docx) · [Data and verification guide](paper-supplement/README.md)

Appendix A contains the formal definitions, state-machine specifications, register map, seven-cycle field log summary, and verification inventory (equations S1–S2 and tables S1–S7).

| File | Contents |
| --- | --- |
| [S1 · Field timing snapshots](paper-supplement/verification/S1_apparent_timing.csv) | Apparent timing differences from 270 unloaded field-trial snapshots. |
| [S2 · Register map](paper-supplement/verification/S2_register_map.csv) | Holding-register definitions and offsets for the field interface and laboratory testbed. |
| [S3 · Laboratory linkage logs](paper-supplement/verification/S3_dual_end_linkage_trials.csv) | Command, register-exchange, receipt, and video-telemetry records from four software-in-the-loop runs. |
| [S4 · Verification script](paper-supplement/verification/S4_verify_dual_shadow_spec.py) | Standalone Python checks for the finite-state model and archived CSVs. |
| [S5 · Timing and test summaries](paper-supplement/verification/S5_four_trials_frame_and_gate_summary.csv) | Archived headset timing quantiles, gate timing, and software test counts. |

[Field demonstration](#field-demonstration) · [System architecture](#system-architecture) · [Source code and development](#source-code-and-development) · [Telemetry and exports](#telemetry-and-exports)

## Field demonstration

Demonstration of the segment erector teleoperation prototype at the shield tunneling site.

https://github.com/user-attachments/assets/6dde7ab8-ef6a-4a67-8119-a53b1e35f1e1

## System architecture

<img src="docs/images/dual-digital-shadow-architecture.png" alt="Paper Figure 1 showing the verification and field platforms, dual digital shadows at the edge gateway, and the Apple Vision Pro terminal" width="920" />

- **macOS edge gateway.** Captures camera frames, streams H.264 video over WebSocket, advertises services through Bonjour, and hosts the Modbus TCP server polled by the PLC. The gateway records command events and PLC status and exports trial telemetry as CSV.
- **Apple Vision Pro client.** Connects to the gateway through discovery or a manually entered address, displays panoramic and standard media, sends operation requests, and reports video reception, decoding, and display timing.

The visual and control paths carry different observations. Operator requests, gateway command writes, and PLC status returns are logged separately. The field observations use the panoramic view and fixed scene references to assess visible movement.

## Source code and development

Open the appropriate project in Xcode on macOS. The gateway and visionOS client use Swift and SwiftUI.

| Component | Xcode project | Tests |
| --- | --- | --- |
| [macOS gateway source](tsjy/tsjy) | [tsjy.xcodeproj](tsjy/tsjy.xcodeproj) | [Unit tests](tsjy/tsjyTests) · [UI tests](tsjy/tsjyUITests) |
| [Vision Pro client source](tsjy-V/tsjy-V) | [tsjy-V.xcodeproj](tsjy-V/tsjy-V.xcodeproj) | [Unit tests](tsjy-V/tsjy-VTests) |

The supplementary verification script runs with Python 3.10 or later and uses the standard library. The guide lists the commands and explains how to recompute selected results. [Run the verification](paper-supplement/README.md#run-the-checks)

## Telemetry and exports

The gateway's trial CSV export includes session and trial metadata, timestamps for command and response events, admission decisions, PLC status, video frame counters, and timing estimates. Diagnostic frame telemetry records capture, encode, transport, decode, and display events where available. The detailed field reference also covers stream settings, configured content sources, and gateway snapshots. [Telemetry field reference (Chinese)](docs/%E7%B3%BB%E7%BB%9F%E5%8F%AF%E8%AE%B0%E5%BD%95%E6%95%B0%E6%8D%AE%E8%AF%B4%E6%98%8E.md)

The data supporting the study are available from the corresponding author upon reasonable request. The supplementary archive contains the public snapshots, laboratory logs, and host-computed headset timing summaries described in Appendix A.
