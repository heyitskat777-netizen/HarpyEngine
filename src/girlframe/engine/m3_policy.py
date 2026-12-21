"""Trusted campaign rulings and explicitly scoped M3 release approvals."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

RULESET: Literal["girlframe-m3-core-1"] = "girlframe-m3-core-1"


class Rulings(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    provenance: Literal["owner_approved_campaign_ruling"]
    ace_bonus: Literal["current_ace"]
    standard_unpriced_cost: Literal[1]
    extra_repairs: Literal["handler_quote"]
    repair_shortage_timing: Literal["next_dispatch_from_off_duty"]
    supply_observation: Literal["both_off_duty_routes"]
    scientific_observation_selection: Literal["handler_represents_demand"]
    scientific_observation_overlap: Literal["one_roll_distinct_causes"]
    reprogramming_fallback: Literal["owner_selects_ordinary_slot"]
    reprogramming_reset_marks: Literal["baseline_preserve_protected_locks"]
    identity_duplicate_labels: Literal["distinct_ids"]
    frame_reward_eligibility: Literal["roll_event_except_doctor_start"]
    frame_reward_observation: Literal["both_routes"]
    queen_reward_dog: Literal["self_only"]
    frame_prisoner_reward_repeat: Literal["new_delivery_per_character"]
    observation_choice_overlap: Literal["distinct_shared_list"]
    observation_reprogram_owner: Literal["affected_player"]
    observation_populace_controller: Literal["handler"]
    director_overlap: Literal["one_presence_episode"]
    director_exit_resources: Literal["retain_without_recovery"]
    director_controller: Literal["separate_from_handler"]
    director_adjudicator: Literal["explicit_cast_director"]
    actor_tag_disputes: Literal["scene_unanimous_discussion"]
    comforts_qualification: Literal["ordinary_go_off_duty_only"]
    comforts_stacking: Literal["one_opportunity_per_paid_purchase"]
    comforts_decline: Literal["consume_without_refund"]
    beneath_private_choices: Literal["affected_owner"] | None = None
    privilege_restoration: Literal["inflictor_condition_owner_restores"] | None = None
    physical_frame_voice: Literal["controller_or_handler"] | None = None
    handler_creation: (
        Literal[
            "owned_shared_choices_preserve_existing",
            "pilot_bonds_at_activation",
            "starting_bonds_at_activation",
        ]
        | None
    ) = None
    punishment_details: Literal["inflictor_selects"]
    regulation_breach_review: Literal["informed_handler"]
    failure_dog_overlap: Literal["one_punishment_both_causes"]
    sedation_small_set: Literal["mark_all_remaining"]
    princess_ace_check: Literal["after_promotion"] | None = None
    compulsory_frame_package: Literal["handler_defined"]
    replacement_frame_repeat: Literal["different_playbook"]
    compulsory_frame_charge: Literal["free"]
    doctor_credit_recipients: Literal["current_pilots"]
    sedation_duration: Literal["current_off_duty_period"]
    sedation_identity_replacement: Literal["retain_slot_lock"]
    strain_repeat_timing: Literal["next_period_start"]
    strain_cascade_count: Literal["prior_occurrences_same_track"]
    doctor_start_order: Literal["credit_before_budget"]
    world_grid_steps: Literal["eight_neighbors"]
    gorgon_class_change: Literal["preserve_body"]
    gorgon_reappearance: Literal["preserve_old_assets_new_core_plan"]
    gorgon_destroyed_core_guard: Literal["satisfies_asset_condition"]
    benevolent_defense: Literal["defensive_contest_only"]
    refusal_bonus_overlap: Literal["stack_on_next_refusal"]


class Approval(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    ruleset: Literal["girlframe-m3-core-1"] = RULESET
    registry_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    scope: Literal["rules_subset", "core_complete"]
    subsystems: frozenset[
        Literal["missions", "discipline", "economy", "plays", "strain", "world", "playbooks"]
    ]
    activity_specialist_rules: frozenset[
        Literal[
            "girl.mockingbird.bad-at-being-a-person",
            "frame.changeling.blank-slate",
            "frame.changeling.psych-strings",
            "frame.changeling.body-of-clay",
            "frame.red-queen.queens-court",
            "frame.red-queen.memory-extraction",
            "frame.red-queen.am-transfer",
            "handler.handler.introduce-the-support",
            "handler.handler.mess-with-their-status-tags-or-assets",
            "handler.handler.handler-off-duty",
            "handler.handler.punish-them",
            "play.basic.disobey_orders",
            "play.basic.receive_orders",
            "play.basic.check_sensors",
            "play.basic.void_observation",
            # Exact Activity candidates only. No family switch or implied approval.
            "harpy.harpy.harpy",
            "harpy.harpy.come-to-me-now-once-again",
            "harpy.harpy.sparrows-led-you-over-the-black-earth",
            "harpy.harpy.echoes-of-old-command",
            "harpy.harpy.only-she-matters",
            "harpy.harpy.a-song-of-love-lost",
            "harpy.harpy.eagle-cracks-the-shell",
            "harpy.harpy.manic-pixie-dream-monster",
            "harpy.harpy.visions-of-infinity",
            "harpy.harpy.nothing-can-ever-be-as-important-as-us",
            "harpy.harpy.a-human-mask",
            "gorgon.gorgon.attack",
            "gorgon.gorgon.collateral-damage",
            "gorgon.gorgon.warp",
            "gorgon.gorgon.class-iii-erratic",
            "gorgon-type.incubus.incubus-type",
            "gorgon-type.doppleganger.doppleganger-type",
            "gorgon-type.jackdaw.jackdaw-type",
            "gorgon-type.jackdaw.hallucinations",
            "gorgon-type.mother.mother-type",
            "gorgon-type.sentinel.sentinel-type",
            "gorgon-type.sentinel.withdraw-into-your-shell",
            "gorgon-type.leviathan.leviathan-type",
            "gorgon-type.leviathan.succumb-to-obsession",
            "gorgon-type.growth.growth-type",
            "gorgon-type.growth.grow-unreal",
            "gorgon-type.parasite.parasite-type",
        ]
    ] = Field(default=frozenset(), exclude_if=lambda value: not value)
    native_risk_plays: frozenset[
        Literal[
            "keep_your_head",
            "check_sensors",
            "engage",
            "disobey_orders",
            "flirt",
            "put_someone_beneath_you",
            "living_battery",
        ]
    ] = Field(default=frozenset(), exclude_if=lambda value: not value)
    reviewer: str = Field(min_length=1, max_length=120)
    reference: str = Field(min_length=1, max_length=240)
