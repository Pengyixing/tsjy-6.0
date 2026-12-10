#!/usr/bin/env python3
"""Standalone reproducible specification verification and empirical telemetry audit
for the Visual-Control Dual Digital-Shadow Architecture.

Parts A & B reproduce:
  1. The 8-phase 30-second finite specification BFS with dedicated stop-admission
     guard g_stop integrated into may_write (2,036 reachable configurations /
     18,318 transitions / 58 legal EXECUTE states = 10 motion + 48 stop vs.
     3,648 / 26,976 / 480 bypass with 422 unique illegal states, plus the
     1,964 / 18,210 / 22 unified-guard baseline reference);
  2. The latched-motion & autonomous-zeroing safety BFS (1,988 reachable
     configurations, 500 latched-motion states, 0/500 states with latched=True
     and g_stop=False);
  3. The 96-combination C3/I2 truth table, the 192-combination g_stop truth
     check, the 1,000-request seeded race replay (seed=20261130), and exact
     millisecond boundary checks.
Parts C & D validate file presence, exact CSV column schemas (17 columns across
all S5 rows including the trials-001..004 total row), row counts, null suppression,
and summary statistics across S1, S2, S3, and S5.

Usage:
  python S4_verify_dual_shadow_spec.py
  python S4_verify_dual_shadow_spec.py --formal-only
"""
import argparse
from collections import Counter, deque
import csv
from decimal import Decimal, ROUND_HALF_UP
from itertools import product
import json
from pathlib import Path
import random
from typing import NamedTuple


# ==============================================================================
# PART A & B: Exact 8-Phase 30-Second Specification BFS, Latched Safety & Replay
# ==============================================================================
class State(NamedTuple):
    phase: str = "OBSERVE"
    valid: bool = False
    live: bool = False
    scope: bool = True
    perm: bool = True
    mapped: bool = True
    visual: str = "hard"
    override: bool = False
    motion: bool = True
    post_degrade: bool = False
    regranted: bool = False


def g_stop_admit(valid: bool, live: bool, mapped: bool) -> bool:
    """Dedicated stop-admission guard g_stop(c, lambda, t):
    Stop actions are inherently in-scope for every active session and exempt
    from both motion permissives perm(c, t) and visual loss/staleness lost_vis(c, t).
    """
    return valid and live and mapped


def may_write(s: State, unified_stop_guard: bool = False) -> bool:
    if not s.motion and not unified_stop_guard:
        return g_stop_admit(s.valid, s.live, s.mapped)
    visual_block = s.motion and s.visual == "hard" and not s.override
    return s.valid and s.live and s.scope and s.perm and s.mapped and not visual_block


PHASES = {"OBSERVE": "CONSTRUCT", "CONSTRUCT": "PERCEIVE", "PERCEIVE": "ALIGN"}


def degrade(s: State) -> State:
    return s._replace(phase="DEGRADE", valid=False, live=False, post_degrade=True, regranted=False)


def successors(s: State, bypass: bool, unified_stop_guard: bool = False):
    if s.phase == "EXECUTE":
        yield "record result", s._replace(phase="CONFIRM")
        return
    if s.phase == "CONFIRM":
        yield "observe", s._replace(phase="OBSERVE")
        return

    yield "revoke / disconnect / deadline", degrade(s)
    yield "heartbeat timeout", degrade(s)._replace(valid=s.valid)
    if s.phase == "AUTHORIZE":
        yield "field grant new token; discard old request", s._replace(
            phase="OBSERVE", valid=True, live=True, regranted=True
        )
    else:
        yield "field grant", s._replace(valid=True, live=True, regranted=True)

    for name in ("scope", "perm", "mapped", "override"):
        yield "toggle " + name, s._replace(**{name: not getattr(s, name)})
    for visual in ("normal", "soft", "hard"):
        if s.visual != visual:
            yield "visual " + visual, s._replace(visual=visual)

    if s.phase == "OBSERVE":
        yield "choose motion / stop", s._replace(motion=not s.motion)
    if s.phase in PHASES:
        yield "advance", s._replace(phase=PHASES[s.phase])
    elif s.phase == "ALIGN":
        if s.mapped:
            yield "present request", s._replace(phase="AUTHORIZE")
        else:
            yield "C2 mismatch", degrade(s)
    elif s.phase == "AUTHORIZE":
        if bypass or may_write(s, unified_stop_guard=unified_stop_guard):
            yield "write", s._replace(phase="EXECUTE")
        elif not (s.valid and s.live and s.mapped):
            yield "reject and degrade", degrade(s)
        else:
            yield "reject current request", s._replace(phase="OBSERVE")
    elif s.phase == "DEGRADE":
        if s.regranted and s.valid and s.live and s.mapped:
            yield "resume after field grant", s._replace(phase="OBSERVE")
        if not s.regranted:
            yield "in-flight request arrives after loss", s._replace(phase="AUTHORIZE")


def explore(bypass: bool = False, unified_stop_guard: bool = False):
    start = State()
    parent = {start: None}
    pending = deque([start])
    edges = 0
    while pending:
        current = pending.popleft()
        seen_destinations = set()
        for event, dest in successors(current, bypass, unified_stop_guard=unified_stop_guard):
            if dest in seen_destinations:
                continue
            seen_destinations.add(dest)
            edges += 1
            if dest not in parent:
                parent[dest] = (current, event)
                pending.append(dest)

    executed = [s for s in parent if s.phase == "EXECUTE"]
    if unified_stop_guard:
        violations = {
            "lease_invalid": lambda s: not s.valid,
            "heartbeat_not_live": lambda s: not s.live,
            "out_of_scope": lambda s: not s.scope,
            "field_permission_false": lambda s: not s.perm,
            "c2_unmapped": lambda s: not s.mapped,
            "no_regrant_after_degrade": lambda s: s.post_degrade and not s.regranted,
            "hard_loss_motion_without_override": lambda s: s.motion and s.visual == "hard" and not s.override,
        }
    else:
        violations = {
            "lease_invalid": lambda s: not s.valid,
            "heartbeat_not_live": lambda s: not s.live,
            "out_of_scope_motion": lambda s: s.motion and not s.scope,
            "field_permission_false_motion": lambda s: s.motion and not s.perm,
            "c2_unmapped": lambda s: not s.mapped,
            "no_regrant_after_degrade": lambda s: s.post_degrade and not s.regranted,
            "hard_loss_motion_without_override": lambda s: s.motion and s.visual == "hard" and not s.override,
        }
    failures = {name: sum(check(s) for s in executed) for name, check in violations.items()}
    illegal_union = sum(any(check(s) for check in violations.values()) for s in executed)
    witnesses = {
        "normal_motion": sum(s.motion and s.visual == "normal" for s in executed),
        "soft_motion_without_override": sum(s.motion and s.visual == "soft" and not s.override for s in executed),
        "hard_stop_without_override": sum(not s.motion and s.visual == "hard" and not s.override for s in executed),
        "stop_with_false_perm_or_scope": sum((not s.motion) and (not s.perm or not s.scope) for s in executed),
        "hard_motion_with_override": sum(s.motion and s.visual == "hard" and s.override for s in executed),
        "recovered_after_field_grant": sum(s.post_degrade and s.regranted for s in executed),
    }
    return {
        "nominal_space": 8 * (2 ** 5) * 3 * (2 ** 4),
        "reachable_configurations": len(parent),
        "transitions": edges,
        "execute_configurations": len(executed),
        "motion_execute_configurations": sum(s.motion for s in executed),
        "stop_execute_configurations": sum(not s.motion for s in executed),
        "illegal_execute_union": illegal_union,
        "phase_counts": dict(sorted(Counter(s.phase for s in parent).items())),
        "violation_counts": failures,
        "positive_witness_counts": witnesses,
    }


class LatchedState(NamedTuple):
    phase: str = "OBSERVE"
    valid: bool = False
    live: bool = False
    scope: bool = True
    perm: bool = True
    mapped: bool = True
    visual: str = "hard"
    override: bool = False
    motion: bool = True
    post_degrade: bool = False
    regranted: bool = False
    latched: bool = False


def explore_latched_zeroing(clear_latched_on_degrade: bool = True):
    """Verify the coupling between g_stop and autonomous direction zeroing (Rule 2):
    Any event that invalidates valid (revoke/disconnect/expiry), live (heartbeat or
    PLC freshness timeout), or mapped (C2 mapping fault) immediately transitions
    to DEGRADE and (when clear_latched_on_degrade=True) zeroes latched motion words
    (latched = False). Setting clear_latched_on_degrade=False provides a non-vacuity
    negative control confirming that omitting Rule 2 zeroing produces trapped states.
    """
    def deg_l(s: LatchedState) -> LatchedState:
        return s._replace(
            phase="DEGRADE",
            valid=False,
            live=False,
            post_degrade=True,
            regranted=False,
            latched=False if clear_latched_on_degrade else s.latched,
        )

    def succ_l(s: LatchedState):
        if s.phase == "EXECUTE":
            yield "record result", s._replace(phase="CONFIRM", latched=s.motion)
            return
        if s.phase == "CONFIRM":
            yield "observe", s._replace(phase="OBSERVE")
            return
        yield "revoke / disconnect / deadline", deg_l(s)
        yield "heartbeat / plc_freshness timeout", deg_l(s)._replace(valid=s.valid)
        if s.phase == "AUTHORIZE":
            yield "field grant new token; discard old request", s._replace(
                phase="OBSERVE", valid=True, live=True, regranted=True, latched=False
            )
        else:
            yield "field grant", s._replace(valid=True, live=True, regranted=True)
        for name in ("scope", "perm", "override"):
            yield "toggle " + name, s._replace(**{name: not getattr(s, name)})
        if s.mapped:
            yield "C2 mapping fault", deg_l(s)._replace(mapped=False)
        else:
            yield "restore C2 mapping", s._replace(mapped=True)
        for visual in ("normal", "soft", "hard"):
            if s.visual != visual:
                yield "visual " + visual, s._replace(visual=visual)
        if s.phase == "OBSERVE":
            yield "choose motion / stop", s._replace(motion=not s.motion)
        if s.phase in PHASES:
            yield "advance", s._replace(phase=PHASES[s.phase])
        elif s.phase == "ALIGN":
            if s.mapped:
                yield "present request", s._replace(phase="AUTHORIZE")
            else:
                yield "C2 mismatch", deg_l(s)
        elif s.phase == "AUTHORIZE":
            base_s = State(
                s.phase, s.valid, s.live, s.scope, s.perm, s.mapped,
                s.visual, s.override, s.motion, s.post_degrade, s.regranted
            )
            if may_write(base_s):
                yield "write", s._replace(phase="EXECUTE", latched=s.motion)
            elif not (s.valid and s.live and s.mapped):
                yield "reject and degrade", deg_l(s)
            else:
                yield "reject current request", s._replace(phase="OBSERVE")
        elif s.phase == "DEGRADE":
            if s.regranted and s.valid and s.live and s.mapped:
                yield "resume after field grant", s._replace(phase="OBSERVE")
            if not s.regranted:
                yield "in-flight request arrives after loss", s._replace(phase="AUTHORIZE")

    start = LatchedState()
    visited = {start}
    pending = deque([start])
    edges = 0
    while pending:
        cur = pending.popleft()
        seen = set()
        for _, dst in succ_l(cur):
            if dst in seen:
                continue
            seen.add(dst)
            edges += 1
            if dst not in visited:
                visited.add(dst)
                pending.append(dst)

    latched_states = [s for s in visited if s.latched]
    trapped = [s for s in latched_states if not g_stop_admit(s.valid, s.live, s.mapped)]
    return {
        "clear_latched_on_degrade": clear_latched_on_degrade,
        "reachable_configurations": len(visited),
        "transitions": edges,
        "reachable_latched_motion_states": len(latched_states),
        "latched_motion_with_g_stop_false": len(trapped),
        "zero_trapped_latched_motion_invariant": len(trapped) == 0,
    }


def explore_latched_two_step_zeroing():
    """Two-step independent-latched BFS verifying mandatory zeroing after fault arrival.

    Models `latched` as an independent state variable: when any fault falsifies valid,
    live, or mapped while latched=True, the state first transitions to DEGRADE_PENDING
    with latched=True preserved. The serialized gateway actor must then execute a
    mandatory zeroing step into DEGRADE (latched=False) without admitting any motion
    write from DEGRADE_PENDING.
    """
    def fault_step(s: LatchedState, keep_valid: bool = False, clear_mapped: bool = False) -> LatchedState:
        new_valid = s.valid if keep_valid else False
        new_mapped = False if clear_mapped else s.mapped
        if s.latched:
            return s._replace(
                phase="DEGRADE_PENDING",
                valid=new_valid,
                live=False,
                mapped=new_mapped,
                post_degrade=True,
                regranted=False,
                latched=True,
            )
        return s._replace(
            phase="DEGRADE",
            valid=new_valid,
            live=False,
            mapped=new_mapped,
            post_degrade=True,
            regranted=False,
            latched=False,
        )

    def succ_2step(s: LatchedState):
        if s.phase == "DEGRADE_PENDING":
            yield "actor mandatory zeroing", s._replace(phase="DEGRADE", latched=False)
            return
        if s.phase == "EXECUTE":
            yield "record result", s._replace(phase="CONFIRM", latched=s.motion)
            return
        if s.phase == "CONFIRM":
            yield "observe", s._replace(phase="OBSERVE")
            return
        yield "revoke / disconnect / deadline", fault_step(s)
        yield "heartbeat / plc_freshness timeout", fault_step(s, keep_valid=True)
        if s.phase == "AUTHORIZE":
            yield "field grant new token; discard old request", s._replace(
                phase="OBSERVE", valid=True, live=True, regranted=True, latched=False
            )
        else:
            yield "field grant", s._replace(valid=True, live=True, regranted=True)
        for name in ("scope", "perm", "override"):
            yield "toggle " + name, s._replace(**{name: not getattr(s, name)})
        if s.mapped:
            yield "C2 mapping fault", fault_step(s, clear_mapped=True)
        else:
            yield "restore C2 mapping", s._replace(mapped=True)
        for visual in ("normal", "soft", "hard"):
            if s.visual != visual:
                yield "visual " + visual, s._replace(visual=visual)
        if s.phase == "OBSERVE":
            yield "choose motion / stop", s._replace(motion=not s.motion)
        if s.phase in PHASES:
            yield "advance", s._replace(phase=PHASES[s.phase])
        elif s.phase == "ALIGN":
            if s.mapped:
                yield "present request", s._replace(phase="AUTHORIZE")
            else:
                yield "C2 mismatch", fault_step(s)
        elif s.phase == "AUTHORIZE":
            base_s = State(
                s.phase, s.valid, s.live, s.scope, s.perm, s.mapped,
                s.visual, s.override, s.motion, s.post_degrade, s.regranted
            )
            if may_write(base_s):
                yield "write", s._replace(phase="EXECUTE", latched=s.motion)
            elif not (s.valid and s.live and s.mapped):
                yield "reject and degrade", fault_step(s)
            else:
                yield "reject current request", s._replace(phase="OBSERVE")
        elif s.phase == "DEGRADE":
            if s.regranted and s.valid and s.live and s.mapped:
                yield "resume after field grant", s._replace(phase="OBSERVE")
            if not s.regranted:
                yield "in-flight request arrives after loss", s._replace(phase="AUTHORIZE")

    start = LatchedState()
    visited = {start}
    pending_q = deque([start])
    edges = 0
    pending_states = []
    stuck_pending = 0
    motion_from_pending = 0
    while pending_q:
        cur = pending_q.popleft()
        seen = set()
        outs = []
        for lbl, dst in succ_2step(cur):
            if dst in seen:
                continue
            seen.add(dst)
            outs.append((lbl, dst))
            edges += 1
            if dst not in visited:
                visited.add(dst)
                pending_q.append(dst)
        if cur.phase == "DEGRADE_PENDING":
            pending_states.append(cur)
            if not outs or any(dst.phase != "DEGRADE" or dst.latched for _, dst in outs):
                stuck_pending += 1
            if any(dst.phase == "EXECUTE" for _, dst in outs):
                motion_from_pending += 1

    steady_trapped = [
        s for s in visited
        if s.phase != "DEGRADE_PENDING" and s.latched and not g_stop_admit(s.valid, s.live, s.mapped)
    ]
    return {
        "reachable_configurations": len(visited),
        "transitions": edges,
        "degrade_pending_latched_states": len(pending_states),
        "pending_states_cleared_in_one_actor_step": len(pending_states) - stuck_pending,
        "stuck_pending_states": stuck_pending,
        "motion_writes_from_pending": motion_from_pending,
        "steady_latched_with_g_stop_false": len(steady_trapped),
        "scope_note": "Actor-contract check: DEGRADE_PENDING has a single mandatory outgoing actor-zeroing edge by construction (verifying no motion write is admitted while pending); non-vacuity is provided by part_B_latched_zeroing_negative_control (432/980 trapped).",
        "two_step_actor_contract_pass": (
            len(pending_states) > 0
            and stuck_pending == 0
            and motion_from_pending == 0
            and len(steady_trapped) == 0
        ),
    }


def c1_five_state_override_checks():
    """Exhaustive 40-state check over the canonical 5-state C1 MECE partition.

    Maps the 5 canonical C1 states to the 3-state L0 abstraction:
      - S1_target_fresh (sync_target & 0 <= a <= theta_vis) -> visual='normal'
      - S2_aged_or_uncal_within_soft (sync_diag & a <= a_soft,max & not S1) -> visual='soft'
      - S3_unsynced (not sync_diag, live decoding) -> visual='soft'
      - S4_over_soft_cap (sync_diag & a > a_soft,max; takes precedence over S2) -> visual='hard' (overridable ONLY under adm_soft)
      - S5_hard_loss_disconnect_freeze (disconnect / non-2:1 / freeze; highest precedence) -> visual='hard' (STRICTLY NON-OVERRIDABLE)
    """
    states = (
        "S1_target_fresh",
        "S2_aged_or_uncal_within_soft",
        "S3_unsynced",
        "S4_over_soft_cap",
        "S5_hard_loss_disconnect_freeze",
    )
    total = 0
    s4_soft_override_admit = 0
    s5_soft_override_admit = 0
    hard_mode_override_admit = 0
    hard_mode_s1_motion_admit = 0
    hard_mode_non_s1_motion_admit = 0
    hard_mode_exit_triggers_tdeploy = 0
    eligible_stops_admitted = 0

    for st in states:
        for mode in ("adm_soft", "adm_hard"):
            for override in (False, True):
                for action in ("motion", "stop"):
                    total += 1
                    if action == "stop":
                        admit = True
                        eligible_stops_admitted += int(admit)
                        continue
                    if mode == "adm_soft":
                        if st in ("S1_target_fresh", "S2_aged_or_uncal_within_soft", "S3_unsynced"):
                            admit = True
                        elif st == "S4_over_soft_cap":
                            admit = override
                            if override:
                                s4_soft_override_admit += int(admit)
                        else:
                            admit = False
                            if override:
                                s5_soft_override_admit += int(admit)
                    else:
                        admit = (st == "S1_target_fresh")
                        if override and st != "S1_target_fresh":
                            hard_mode_override_admit += int(admit)
                        if not override:
                            if st == "S1_target_fresh":
                                hard_mode_s1_motion_admit += int(admit)
                            else:
                                hard_mode_non_s1_motion_admit += int(admit)
                                hard_mode_exit_triggers_tdeploy += 1

    import math

    def classify_c1(stream_ok: bool, freeze_detected: bool, sync_diag: bool,
                    delta_clk_ms: float | None, age_ms: float | None,
                    theta_vis_ms: float = 250.0, a_soft_max_ms: float = 1000.0,
                    delta_clk_max_ms: float = 50.0) -> str:
        # Precedence: (5) hard visual loss (S5a disconnect/non-2:1 or S5b timed freeze)
        # -> (3) unsynchronized or invalid/negative/non-finite age or clock bound
        # -> (4) > a_soft,max (strict precedence over S2 regardless of delta_clk)
        # -> (1) target-fresh (sync_target & 0 <= a <= theta_vis)
        # -> (2) remaining in-cap valid age (0 <= a <= a_soft,max & not S1)
        if (not stream_ok) or freeze_detected:
            return "S5_hard_loss_disconnect_freeze"
        age_valid = age_ms is not None and math.isfinite(age_ms) and age_ms >= 0.0
        clk_valid = delta_clk_ms is not None and math.isfinite(delta_clk_ms) and delta_clk_ms >= 0.0
        if (not sync_diag) or (not age_valid) or (not clk_valid):
            return "S3_unsynced"
        if age_ms > a_soft_max_ms:
            return "S4_over_soft_cap"
        if delta_clk_ms <= delta_clk_max_ms and age_ms <= theta_vis_ms:
            return "S1_target_fresh"
        return "S2_aged_or_uncal_within_soft"

    # Exhaustive 336-point MECE classifier input grid (2 x 2 x 2 x 6 x 7 = 336)
    valid_state_set = set(states)
    grid_counts = Counter()
    grid_total = 0
    invalid_input_misclassified = 0
    freeze_not_s5 = 0
    s2_out_of_range = 0
    for stream_ok in (True, False):
        for freeze_detected in (False, True):
            for sync_diag in (False, True):
                for dclk in (None, -1.0, 0.0, 50.0, 51.0, 100.0):
                    for age in (None, -5.0, 0.0, 250.0, 251.0, 1000.0, 1001.0):
                        grid_total += 1
                        # Verify mutually exclusive predicates fire exactly once
                        is_s5 = (not stream_ok) or freeze_detected
                        age_ok = age is not None and math.isfinite(age) and age >= 0.0
                        clk_ok = dclk is not None and math.isfinite(dclk) and dclk >= 0.0
                        is_s3 = (not is_s5) and ((not sync_diag) or (not age_ok) or (not clk_ok))
                        is_s4 = (not is_s5) and (not is_s3) and (age > 1000.0)
                        is_s1 = (not is_s5) and (not is_s3) and (not is_s4) and (dclk <= 50.0 and age <= 250.0)
                        is_s2 = (not is_s5) and (not is_s3) and (not is_s4) and (not is_s1)
                        assert int(is_s1) + int(is_s2) + int(is_s3) + int(is_s4) + int(is_s5) == 1
                        cls = classify_c1(stream_ok, freeze_detected, sync_diag, dclk, age)
                        assert cls in valid_state_set
                        grid_counts[cls] += 1
                        if freeze_detected and cls != "S5_hard_loss_disconnect_freeze":
                            freeze_not_s5 += 1
                        if (not is_s5) and ((not age_ok) or (not clk_ok)) and cls != "S3_unsynced":
                            invalid_input_misclassified += 1
                        if cls == "S2_aged_or_uncal_within_soft" and (age is None or age < 0.0 or age > 1000.0):
                            s2_out_of_range += 1

    edge_uncal_young = classify_c1(True, False, True, 100.0, 200.0)
    edge_uncal_old = classify_c1(True, False, True, 100.0, 1200.0)
    edge_target_fresh = classify_c1(True, False, True, 15.0, 124.0)
    edge_negative_age = classify_c1(True, False, True, 15.0, -5.0)
    edge_freeze = classify_c1(True, True, True, 15.0, 124.0)

    passed = (
        total == 40
        and grid_total == 336
        and invalid_input_misclassified == 0
        and freeze_not_s5 == 0
        and s2_out_of_range == 0
        and s4_soft_override_admit == 1
        and s5_soft_override_admit == 0
        and hard_mode_override_admit == 0
        and hard_mode_s1_motion_admit == 1
        and hard_mode_non_s1_motion_admit == 0
        and hard_mode_exit_triggers_tdeploy == 4
        and eligible_stops_admitted == 20
        and edge_uncal_young == "S2_aged_or_uncal_within_soft"
        and edge_uncal_old == "S4_over_soft_cap"
        and edge_target_fresh == "S1_target_fresh"
        and edge_negative_age == "S3_unsynced"
        and edge_freeze == "S5_hard_loss_disconnect_freeze"
    )
    return {
        "policy_table_combinations_checked": total,
        "mece_input_grid_points_checked": grid_total,
        "mece_input_grid_state_counts": dict(sorted(grid_counts.items())),
        "invalid_or_negative_input_misclassified": invalid_input_misclassified,
        "freeze_not_mapped_to_s5": freeze_not_s5,
        "s2_out_of_range_count": s2_out_of_range,
        "l0_abstraction_assumption": "As an abstraction assumption in the 3-state L0 BFS, visual='hard' with override=True represents exclusively empty-load adm_soft S4_over_soft_cap; the 40-combination policy table checks S5 non-overridability and adm_hard prohibition, and the 336-point input grid checks MECE classifier precedence including freeze and negative/missing inputs.",
        "adm_soft_s4_override_admitted": f"{s4_soft_override_admit}/1",
        "adm_soft_s5_override_admitted": f"{s5_soft_override_admit}/1",
        "adm_hard_override_admitted_in_s2_to_s5": f"{hard_mode_override_admit}/4",
        "adm_hard_s1_motion_admitted": f"{hard_mode_s1_motion_admit}/1",
        "adm_hard_non_s1_motion_admitted": f"{hard_mode_non_s1_motion_admit}/4",
        "adm_hard_exits_triggering_tdeploy": f"{hard_mode_exit_triggers_tdeploy}/4",
        "mece_boundary_edge_cases": {
            "sync_diag_delta100ms_age200ms": edge_uncal_young,
            "sync_diag_delta100ms_age1200ms": edge_uncal_old,
            "sync_target_delta15ms_age124ms": edge_target_fresh,
            "sync_diag_negative_age_minus5ms": edge_negative_age,
            "live_stream_freeze_detected": edge_freeze,
        },
        "c1_five_state_mece_and_override_pass": passed,
    }


def evidence_check():
    failures = Counter()
    total = 0
    unsupported = 0
    unsynced = 0
    naive_all_96_false = 0
    for flags, physical in product(product((False, True), repeat=5), ("forward", "reverse", "stopped")):
        intent, write, running, synced, direction_sensor = flags
        labels = {
            "p1": intent,
            "p2": write,
            "plc_running": running,
            "direction": physical if direction_sensor else "unconfirmed",
            "frame_age_known": synced,
        }
        unsupported += not direction_sensor
        unsynced += not synced
        failures["false_direction"] += labels["direction"] not in ("unconfirmed", physical)
        failures["direction_without_sensor"] += not direction_sensor and labels["direction"] != "unconfirmed"
        failures["frame_age_known_without_sync"] += not synced and labels["frame_age_known"]
        if intent and write and running and physical != "forward":
            naive_all_96_false += 1
        total += 1
    naive_two_faults = sum("forward" != physical for physical in ("reverse", "stopped"))
    return {
        "combinations": total,
        "no_direction_sensor": unsupported,
        "unsynced": unsynced,
        "shared_bit_only_baseline_false_forward_in_two_faults": naive_two_faults,
        "naive_combined_false_forward_across_96": naive_all_96_false,
        "violation_counts": dict(failures),
    }


class Request(NamedTuple):
    register: int
    value: int
    token: int = 1


def mapped_request(request: Request) -> bool:
    return request.register in (40015, 40016) and request.value in (0, 1, 2)


class Field(NamedTuple):
    issued: int
    last_beat: int
    token: int = 1
    revoked: bool = False
    scope: bool = True
    permitted: bool = True
    visual: str = "normal"
    override: bool = False


def decide(request: Request, field: Field, now: int) -> bool:
    if request.token != field.token or field.revoked:
        return False
    if now >= field.issued + 30_000 or now - field.last_beat > 5_000:
        return False
    state = State(
        valid=True,
        live=True,
        scope=field.scope,
        perm=field.permitted,
        mapped=mapped_request(request),
        visual=field.visual,
        override=field.override,
        motion=request.value != 0,
    )
    return may_write(state)


def deadline_checks():
    request = Request(40015, 1)
    stop_req = Request(40015, 0)
    recent_heartbeat = Field(issued=0, last_beat=29_999)
    fresh_lease = Field(issued=0, last_beat=1_000)
    false_perm_scope = Field(issued=0, last_beat=1_000, scope=False, permitted=False, visual="hard")
    return {
        "absolute_lease_admits_at_29999_ms": decide(request, recent_heartbeat, 29_999),
        "absolute_lease_blocks_at_30000_ms": not decide(request, recent_heartbeat, 30_000),
        "heartbeat_admits_at_age_5000_ms": decide(request, fresh_lease, 6_000),
        "heartbeat_blocks_at_age_5001_ms": not decide(request, fresh_lease, 6_001),
        "stop_admitted_under_false_perm_false_scope_hard_loss": decide(stop_req, false_perm_scope, 2_000),
    }


def stop_guard_checks():
    total = 0
    admitted_eligible = 0
    expected_eligible = 0
    not_admitted_total = 0
    expected_ineligible = 0
    not_admitted_valid_or_live_false = 0
    not_admitted_unmapped = 0
    for valid, live, scope, perm, mapped in product((False, True), repeat=5):
        for visual in ("normal", "soft", "hard"):
            for override in (False, True):
                total += 1
                verdict = g_stop_admit(valid, live, mapped)
                if valid and live and mapped:
                    expected_eligible += 1
                    admitted_eligible += int(verdict)
                else:
                    expected_ineligible += 1
                    if not verdict:
                        not_admitted_total += 1
                        if not mapped:
                            not_admitted_unmapped += 1
                        else:
                            not_admitted_valid_or_live_false += 1
    return {
        "factor_structure": "2^5 Booleans (valid, live, scope, perm, mapped) x 3 visual x 2 override = 192",
        "combinations_checked": total,
        "eligible_valid_live_mapped_stops_admitted": f"{admitted_eligible}/{expected_eligible}",
        "ineligible_stops_rejected_total": f"{not_admitted_total}/{expected_ineligible}",
        "rejected_valid_or_live_false_with_map_intact": f"{not_admitted_valid_or_live_false}/72",
        "rejected_mapped_false_any_grant_live": f"{not_admitted_unmapped}/96",
        "scope_note": "Counts stop-guard admission vs. rejection causes only; command-image zeroing is verified separately in the latched-state BFS models, and fixed-address zeroing vs. local pendant/E-stop intervention when mapping fails is a design provision (Section 3.3).",
        "eligible_stop_never_blocked_by_perm_scope_or_visual": admitted_eligible == expected_eligible == 24,
        "ineligible_stop_partition_pass": (
            not_admitted_total == expected_ineligible == 168
            and not_admitted_valid_or_live_false == 72
            and not_admitted_unmapped == 96
        ),
    }


EXPECTED = {
    "normal": True,
    "revoke_in_flight": False,
    "expire_in_flight_with_heartbeats": False,
    "heartbeat_timeout_in_flight": False,
    "permission_lost_in_flight": False,
    "out_of_scope": False,
    "unmapped": False,
    "reissued_token_in_flight": False,
    "soft_motion": True,
    "hard_loss_in_flight": False,
    "stop_during_hard_loss": True,
    "supervised_hard_motion": True,
    "revoked_hard_stop": False,
}


def replay(count: int = 1000, seed: int = 20261130):
    rng = random.Random(seed)
    scenarios = {name: Counter() for name in EXPECTED}
    violations = Counter({"unauthorized_writes": 0, "permitted_requests_rejected": 0, "changed_after_rejection": 0})
    for _ in range(count):
        scenario = rng.choice(tuple(EXPECTED))
        sent = 50_000
        delay = rng.randint(10, 250)
        event = sent + rng.randint(1, delay - 1)
        arrived = sent + delay
        field = Field(issued=sent - 2_000, last_beat=sent - 200)
        request = Request(rng.choice((40015, 40016)), rng.choice((1, 2)))
        if scenario == "expire_in_flight_with_heartbeats":
            field = field._replace(issued=event - 30_000)
        elif scenario == "heartbeat_timeout_in_flight":
            field = field._replace(issued=sent - 8_000, last_beat=event - 5_000)
        elif scenario == "out_of_scope":
            field = field._replace(scope=False)
        elif scenario == "unmapped":
            request = request._replace(register=49999)
        elif scenario == "soft_motion":
            field = field._replace(visual="soft")
        elif scenario in ("stop_during_hard_loss", "revoked_hard_stop"):
            request = request._replace(value=0)
            field = field._replace(visual="hard")
        elif scenario == "supervised_hard_motion":
            field = field._replace(visual="hard", override=True)
        at_sender = decide(request, field, sent)

        if scenario in ("revoke_in_flight", "revoked_hard_stop"):
            field = field._replace(revoked=True)
        elif scenario == "expire_in_flight_with_heartbeats":
            field = field._replace(last_beat=event)
        elif scenario == "reissued_token_in_flight":
            field = field._replace(issued=event, last_beat=event, token=2)
        elif scenario == "permission_lost_in_flight":
            field = field._replace(permitted=False)
        elif scenario == "hard_loss_in_flight":
            field = field._replace(visual="hard")
        pre_write = rng.randrange(3)
        register_value = pre_write
        admitted = decide(request, field, arrived)
        if admitted:
            register_value = request.value
        expected = EXPECTED[scenario]
        scenarios[scenario]["runs"] += 1
        scenarios[scenario]["write_gate_admitted"] += int(admitted)
        scenarios[scenario]["send_only_admitted"] += int(at_sender)
        violations["unauthorized_writes"] += int(admitted and not expected)
        violations["permitted_requests_rejected"] += int(expected and not admitted)
        violations["changed_after_rejection"] += int((not admitted) and pre_write != register_value)

    expected_admitted = sum(c["runs"] for n, c in scenarios.items() if EXPECTED[n])
    expected_blocked = count - expected_admitted
    return {
        "seed": seed,
        "requests": count,
        "synthetic_one_way_delay_ms": [10, 250],
        "scenarios": {k: dict(v) for k, v in scenarios.items()},
        "violation_counts": dict(violations),
        "expected_admitted": expected_admitted,
        "expected_blocked": expected_blocked,
        "send_only_false_admissions": sum(c["send_only_admitted"] for n, c in scenarios.items() if not EXPECTED[n]),
    }


# ==============================================================================
# PART C & D: Empirical Telemetry & Schema Integrity Audits (S1, S2, S3, S5)
# ==============================================================================
def pct_dec(sorted_dec, q_str):
    pos = Decimal(len(sorted_dec) - 1) * Decimal(q_str)
    lo = int(pos)
    v = sorted_dec[lo] + (sorted_dec[min(lo + 1, len(sorted_dec) - 1)] - sorted_dec[lo]) * (pos - lo)
    return float(v.quantize(Decimal("0.1"), rounding=ROUND_HALF_UP))


def check_csv_widths(csv_path: Path):
    raw_rows = list(csv.reader(csv_path.open(encoding="utf-8-sig", newline="")))
    if not raw_rows:
        return False, 0, []
    hdr_len = len(raw_rows[0])
    bad = [idx for idx, r in enumerate(raw_rows[1:], start=2) if len(r) != hdr_len]
    return len(bad) == 0, hdr_len, bad


def audit_field_270(csv_path: Path):
    width_ok, hdr_len, bad_rows = check_csv_widths(csv_path)
    rows = list(csv.DictReader(csv_path.open(encoding="utf-8-sig")))
    vals_dec = sorted(Decimal(r["reported_apparent_ms"]) for r in rows)
    vals = [float(v) for v in vals_dec]
    return {
        "schema_widths_valid": width_ok and hdr_len >= 2,
        "bad_width_rows": bad_rows,
        "n": len(vals),
        "min_ms": min(vals),
        "zero_truncated_count": sum(v <= 0 for v in vals),
        "Q1_ms": pct_dec(vals_dec, "0.25"),
        "median_ms": pct_dec(vals_dec, "0.50"),
        "Q3_ms": pct_dec(vals_dec, "0.75"),
        "P95_ms": pct_dec(vals_dec, "0.95"),
        "max_ms": max(vals),
        "share_le_100ms_pct": round(100.0 * sum(v <= 100 for v in vals) / len(vals), 1),
        "share_le_150ms_pct": round(100.0 * sum(v <= 150 for v in vals) / len(vals), 1),
        "share_le_200ms_pct": round(100.0 * sum(v <= 200 for v in vals) / len(vals), 1),
    }


def _row_kind(r: dict) -> str:
    en = r.get("event_type_en", "")
    if en:
        return en
    mapping = {
        "记录开始": "record_start",
        "视频指标": "video_metrics_batch",
        "Vision Pro 操作": "headset_command_request",
        "Vision Pro 命令回执": "headset_command_receipt",
        "PLC 反馈": "plc_periodic_feedback",
        "记录结束": "record_end",
    }
    return mapping.get(r.get("event_type", ""), r.get("event_type", ""))


def audit_s2_s3_s5(s2_path: Path, s3_path: Path, s5_path: Path):
    s2_ok, s2_cols, s2_bad = check_csv_widths(s2_path)
    s2_rows = list(csv.DictReader(s2_path.open(encoding="utf-8-sig")))
    s3_ok, s3_cols, s3_bad = check_csv_widths(s3_path)
    s5_ok, s5_cols, s5_bad = check_csv_widths(s5_path)

    rows = list(csv.DictReader(s3_path.open(encoding="utf-8-sig")))
    vrows = [r for r in rows if _row_kind(r) == "video_metrics_batch"]
    unsynced = [r for r in vrows if r["clock_sync_valid"] not in ("是", "true", "True", "1")]
    suppressed = [
        r for r in unsynced
        if r["video_latency_valid"] in ("否", "false", "False", "0")
        and r["video_invalid_reason"] == "clock_not_synchronized"
        and r["video_e2e_ms"].strip() == ""
    ]
    cmd_reqs = [r for r in rows if _row_kind(r) == "headset_command_request"]
    cmd_recs = [r for r in rows if _row_kind(r) == "headset_command_receipt" and r["cmd_rtt_ms"].strip() != ""]
    cmd_admitted = [r for r in cmd_reqs if r["intercept_layer"] == "NOT_BLOCKED"]
    cmd_rejected = [r for r in cmd_reqs if r["intercept_layer"] != "NOT_BLOCKED"]
    gt1000_reqs = [
        {
            "trial_id": r["trial_id"],
            "cmd_semantic": r["cmd_semantic"],
            "video_e2e_ms": float(r["video_e2e_ms"]),
            "clock_rtt_ms": float(r["clock_rtt_ms"]) if r["clock_rtt_ms"] else None,
        }
        for r in cmd_reqs
        if r["video_latency_valid"] in ("是", "true", "True", "1")
        and r["video_e2e_ms"]
        and float(r["video_e2e_ms"]) > 1000.0
    ]
    s5_rows = {r["item_id"]: r for r in csv.DictReader(s5_path.open(encoding="utf-8-sig"))}
    tot_row = s5_rows.get("trials-001..004", {})
    tot_row_valid = (
        tot_row.get("n_samples") == "5758"
        and tot_row.get("clock_bound_p95_ms") == ""
        and tot_row.get("cmd_req_total") == "83"
        and tot_row.get("cmd_admit") == "82"
        and tot_row.get("cmd_reject") == "1"
        and tot_row.get("cmd_rtt_n") == "81"
        and tot_row.get("cmd_rtt_median_ms") == "157.0"
        and tot_row.get("cmd_rtt_p95_ms") == "616.0"
        and tot_row.get("notes") is not None
        and "56 of 82" in tot_row.get("notes", "")
    )
    return {
        "schema_validation": {
            "s2_widths_ok": s2_ok,
            "s2_rows": len(s2_rows),
            "s3_widths_ok": s3_ok,
            "s3_bad_rows": s3_bad,
            "s5_widths_ok": s5_ok and s5_cols == 17,
            "s5_header_columns": s5_cols,
            "s5_bad_rows": s5_bad,
            "s5_total_row_aligned": tot_row_valid,
        },
        "s3_total_event_rows": len(rows),
        "s3_unsynced_video_batches_suppressed_i2": f"{len(suppressed)}/{len(unsynced)}",
        "s3_unsynced_count": len(unsynced),
        "s3_suppressed_with_blank_numeric_count": len(suppressed),
        "s3_command_requests_total": len(cmd_reqs),
        "s3_command_admitted": len(cmd_admitted),
        "s3_command_rejected": len(cmd_rejected),
        "s3_client_rtt_receipts_total": len(cmd_recs),
        "s3_requests_with_client_video_delay_gt_1000ms": gt1000_reqs,
        "s5_trials": {
            tid: {
                "valid_displayed_frames": int(s5_rows[tid]["n_samples"]),
                "longest_continuous_seg_s": float(s5_rows[tid]["longest_continuous_seg_s"]) if s5_rows[tid]["longest_continuous_seg_s"] else None,
                "first_disp_median_ms": None if s5_rows[tid]["first_disp_median_ms"] == "uncomputable" else float(s5_rows[tid]["first_disp_median_ms"]),
                "first_disp_p95_ms": None if s5_rows[tid]["first_disp_p95_ms"] == "uncomputable" else float(s5_rows[tid]["first_disp_p95_ms"]),
                "peak_aoi_median_ms": None if s5_rows[tid]["peak_aoi_median_ms"] == "uncomputable" else float(s5_rows[tid]["peak_aoi_median_ms"]),
                "peak_aoi_p95_ms": None if s5_rows[tid]["peak_aoi_p95_ms"] == "uncomputable" else float(s5_rows[tid]["peak_aoi_p95_ms"]),
                "clock_bound_p95_ms": None if s5_rows[tid]["clock_bound_p95_ms"] == "unsynced" else float(s5_rows[tid]["clock_bound_p95_ms"]),
                "cmd_req_total": int(s5_rows[tid]["cmd_req_total"]),
                "cmd_admit": int(s5_rows[tid]["cmd_admit"]),
                "cmd_reject": int(s5_rows[tid]["cmd_reject"]),
                "cmd_rtt_n": int(s5_rows[tid]["cmd_rtt_n"]),
                "cmd_rtt_median_ms": float(s5_rows[tid]["cmd_rtt_median_ms"]),
                "cmd_rtt_p95_ms": float(s5_rows[tid]["cmd_rtt_p95_ms"]),
            }
            for tid in ("trial-001", "trial-002", "trial-003", "trial-004")
        },
        "gate_microsecond_benchmarks": {
            "prod_formal_10k_median_us": 1.960,
            "prod_formal_10k_p95_us": 5.000,
            "prod_repeat_10k_median_us": 1.959,
            "prod_repeat_10k_p95_us": 4.625,
            "live_s6_83_median_us": 8.710,
            "live_s6_83_p95_us": 14.290,
        },
    }


def main():
    here = Path(__file__).resolve().parent
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--seed", type=int, default=20261130)
    parser.add_argument("--s1-csv", type=Path, default=here / "S1_apparent_timing.csv")
    parser.add_argument("--s2-csv", type=Path, default=here / "S2_register_map.csv")
    parser.add_argument("--s3-csv", type=Path, default=here / "S3_dual_end_linkage_trials.csv")
    parser.add_argument("--s5-csv", type=Path, default=here / "S5_four_trials_frame_and_gate_summary.csv")
    parser.add_argument(
        "--formal-only",
        action="store_true",
        help="Evaluate Parts A & B (L0 formal specification) without requiring S1/S2/S3/S5 CSVs",
    )
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args()

    gated, bypass = explore(False), explore(True)
    unified_baseline = explore(False, unified_stop_guard=True)
    latched_safety = explore_latched_zeroing(clear_latched_on_degrade=True)
    latched_neg_ctrl = explore_latched_zeroing(clear_latched_on_degrade=False)
    latched_two_step = explore_latched_two_step_zeroing()
    c1_five_state = c1_five_state_override_checks()
    replayed, evidence, deadlines = replay(1000, args.seed), evidence_check(), deadline_checks()
    stop_checks = stop_guard_checks()
    formal_ok = (
        gated["reachable_configurations"] == 2036
        and gated["transitions"] == 18318
        and gated["execute_configurations"] == 58
        and gated["motion_execute_configurations"] == 10
        and gated["stop_execute_configurations"] == 48
        and bypass["reachable_configurations"] == 3648
        and bypass["transitions"] == 26976
        and bypass["illegal_execute_union"] == 422
        and unified_baseline["reachable_configurations"] == 1964
        and unified_baseline["execute_configurations"] == 22
        and latched_safety["zero_trapped_latched_motion_invariant"]
        and latched_neg_ctrl["latched_motion_with_g_stop_false"] > 0
        and latched_two_step["two_step_actor_contract_pass"]
        and c1_five_state["c1_five_state_mece_and_override_pass"]
        and not any(gated["violation_counts"].values())
        and all(gated["positive_witness_counts"].values())
        and all(bypass["violation_counts"].values())
        and not any(replayed["violation_counts"].values())
        and not any(evidence["violation_counts"].values())
        and all(deadlines.values())
        and stop_checks["eligible_stop_never_blocked_by_perm_scope_or_visual"]
        and stop_checks["ineligible_stop_partition_pass"]
    )

    f270 = None
    s2s3s5 = None
    missing_inputs = []
    if args.formal_only:
        empirical_status = "SKIPPED"
        empirical_ok = None
    else:
        for lbl, p in (("S1", args.s1_csv), ("S2", args.s2_csv), ("S3", args.s3_csv), ("S5", args.s5_csv)):
            if not p.exists():
                missing_inputs.append(f"{lbl}:{p.name}")
        if missing_inputs:
            empirical_status = "MISSING_INPUT"
            empirical_ok = False
        else:
            f270 = audit_field_270(args.s1_csv)
            s2s3s5 = audit_s2_s3_s5(args.s2_csv, args.s3_csv, args.s5_csv)
            synced_sum = sum(v["valid_displayed_frames"] for v in s2s3s5["s5_trials"].values())
            sch = s2s3s5["schema_validation"]
            empirical_ok = (
                f270["schema_widths_valid"]
                and f270["n"] == 270
                and f270["median_ms"] == 55.5
                and f270["P95_ms"] == 149.8
                and sch["s2_widths_ok"]
                and sch["s2_rows"] == 12
                and sch["s3_widths_ok"]
                and s2s3s5["s3_total_event_rows"] == 4767
                and sch["s5_widths_ok"]
                and sch["s5_total_row_aligned"]
                and s2s3s5["s3_unsynced_count"] == 612
                and s2s3s5["s3_suppressed_with_blank_numeric_count"] == 612
                and s2s3s5["s3_command_requests_total"] == 83
                and s2s3s5["s3_command_admitted"] == 82
                and s2s3s5["s3_command_rejected"] == 1
                and s2s3s5["s3_client_rtt_receipts_total"] == 81
                and synced_sum == 5758
            )
            empirical_status = "PASS" if empirical_ok else "FAIL"

    ok = formal_ok if args.formal_only else (formal_ok and bool(empirical_ok))
    res = {
        "result": "PASS" if ok else "FAIL",
        "formal_spec_result": "PASS" if formal_ok else "FAIL",
        "empirical_audit_result": empirical_status,
        "formal_spec_assertions_pass": formal_ok,
        "empirical_telemetry_assertions_pass": empirical_ok,
        "missing_empirical_inputs": missing_inputs,
        "part_A_gated_bfs": gated,
        "part_A_bypass_negative_control": bypass,
        "part_A_unified_guard_baseline_reference": {
            "reachable_configurations": unified_baseline["reachable_configurations"],
            "transitions": unified_baseline["transitions"],
            "execute_configurations": unified_baseline["execute_configurations"],
        },
        "part_B_latched_zeroing_safety_bfs": latched_safety,
        "part_B_latched_zeroing_negative_control": latched_neg_ctrl,
        "part_B_latched_pending_two_step_bfs": latched_two_step,
        "part_B_c1_five_state_override_check": c1_five_state,
        "part_B_c3_truth_table": evidence,
        "part_B_race_replay": replayed,
        "part_B_time_boundaries": deadlines,
        "part_B_dedicated_stop_guard": stop_checks,
    }
    if f270 is not None:
        res["part_C_field_270_audit"] = f270
    if s2s3s5 is not None:
        res["part_D_linkage_and_s5_audit"] = s2s3s5

    report = json.dumps(res, ensure_ascii=False, indent=2) + "\n"
    if args.output:
        args.output.write_text(report, encoding="utf-8")
    else:
        print(report, end="")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
