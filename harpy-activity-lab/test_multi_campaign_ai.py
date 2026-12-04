"""Test campaign AI isolation through the actual Activity and fake Discord/provider."""

import json
from concurrent.futures import ThreadPoolExecutor
from http import HTTPStatus
from uuid import UUID

from campaign_registry import CampaignRegistry
from discord_test_host import CONFIG
from test_artwork_activity import offline_activity, request
from test_discord_multi_server import CHANNEL_A, CHANNEL_B, GUILD_B, ROLE_A, ROLE_B

OPTIONS = (
    "--bound-roster",
    "--managed-campaigns",
    "--empty-managed",
    "--multi-managed",
    "--ai-provider-stub",
)
SETUP = "/api/activity/ai-setup"
SETTINGS = "/api/activity/ai-settings"
MODELS = "/api/activity/ai-models"
PROVIDER = "/api/activity/ai-provider"


def sign_in(host, code, guild_id=None):
    nonce = request(host, "/api/discord/challenge", data={})["nonce"]
    return request(
        host, "/api/discord/session", data={"code": code, "nonce": nonce, "guild_id": guild_id}
    )["session"]


def test_one_activity_two_facilitators_and_one_durable_host_budget(tmp_path, monkeypatch):
    import mission_lab

    monkeypatch.setattr(mission_lab, "RUNTIME", tmp_path)
    for name in (
        "GIRLFRAME_DATABASE_URL",
        "GIRLFRAME_RULES_REGISTRY",
        "GIRLFRAME_ENGINE_SANDBOX",
        "GIRLFRAME_ACTIVITY_AI_FACILITATOR",
    ):
        monkeypatch.delenv(name, raising=False)
    key = "offline-test-token"
    monkeypatch.setenv("OPENAI_API_KEY", key)
    monkeypatch.setenv("GIRLFRAME_ACTIVITY_AI_ATTEMPTS", "7")
    monkeypatch.setenv("GIRLFRAME_ACTIVITY_AI_HOST_ATTEMPTS", "5")
    monkeypatch.setenv("GIRLFRAME_ACTIVITY_AI_OUTPUT_TOKENS", "640")
    monkeypatch.setenv("GIRLFRAME_ACTIVITY_HANDLER_MODEL", "offline-legacy-handler")
    monkeypatch.setenv("GIRLFRAME_ACTIVITY_PILOT_MODEL", "offline-legacy-pilot")
    monkeypatch.setenv("GIRLFRAME_ACTIVITY_DIRECTOR_MODEL", "offline-legacy-director")
    registry = CampaignRegistry(tmp_path / "activity-campaigns.sqlite3")
    roster = {}
    campaigns = {}
    for code, name, guild, role, channel in (
        ("handler", "North", CONFIG.guild_id, ROLE_A, CHANNEL_A),
        ("other", "South", str(GUILD_B), ROLE_B, CHANNEL_B),
    ):
        # Both Facilitators have the other campaign's ordinary member role from a DM launch.
        roster[guild] = {
            uid: {"roles": [role]} for uid in (CONFIG.handler_user_id, CONFIG.other_user_id)
        }
        principal = CONFIG.handler_user_id if code == "handler" else CONFIG.other_user_id
        campaigns[name] = registry.register(
            application_id=CONFIG.client_id,
            guild_id=guild,
            owner_id=principal,
            actor_id=principal,
            role_id=role,
            role_guild_id=guild,
            handler_id=principal,
            facilitator_id=principal,
            interaction_id=guild,
            name=name,
            channel_id=channel,
            channel_guild_id=guild,
            provision=mission_lab.provision_managed_campaign,
        )
    (tmp_path / "offline-multi-roster.json").write_text(json.dumps(roster), encoding="utf-8")
    north, south = (campaigns[name] for name in ("North", "South"))
    suffix_a, suffix_b = ("?campaign=" + binding.id for binding in (north, south))
    legacy_models = {role: f"offline-legacy-{role}" for role in ("handler", "pilot", "director")}
    models_a = {
        "handler": "offline-parallel-north",
        "pilot": "offline-north-pilot",
        "director": None,
    }
    models_b = {
        "handler": "offline-parallel-south",
        "pilot": "offline-denied",
        "director": "offline-b",
    }

    monkeypatch.delenv("GIRLFRAME_ACTIVITY_AI_CAMPAIGNS", raising=False)
    monkeypatch.setenv("GIRLFRAME_ACTIVITY_AI_CAMPAIGN", str(UUID(north.id)))
    with offline_activity(tmp_path, *OPTIONS) as host:
        a = sign_in(host, "handler")
        initial = request(host, SETUP + suffix_a, a)
        assert initial["policy"] == {"enabled": False, "revision": 0}
        assert initial["model_selection"]["models"] == legacy_models
        assert initial["model_selection"]["limits"] == {"output_tokens": 640, "attempts": 7}
        request(host, SETTINGS + suffix_a, a, {"revision": 0, "enabled": True})
        selection_a = {
            "revision": 1,
            "models": models_a,
            "limits": {"attempts": 2, "output_tokens": 384},
        }
        b = sign_in(host, "other")
        assert not request(host, SETUP + suffix_b, b)["configured"]

    # Match the exact legacy saved event shape, which predates campaign limits.
    from activity_ai_trial import MODEL_SELECTION

    legacy_store = mission_lab.open_managed_campaign(north, initialize=False).store
    saved_models = legacy_models | {"handler": "offline-saved-legacy-handler"}
    with legacy_store.transaction() as connection:
        legacy_store._audit(
            connection,
            int(CONFIG.handler_user_id),
            "prior-install-models",
            MODEL_SELECTION,
            {"revision": 1, "models": saved_models},
        )
    legacy_store.engine.dispose()

    # The same install reopens with another campaign eligible, but never implicitly enabled.
    monkeypatch.setenv("GIRLFRAME_ACTIVITY_AI_CAMPAIGNS", north.id + "," + south.id)
    with offline_activity(tmp_path, *OPTIONS) as host:
        a, b = (sign_in(host, code) for code in ("handler", "other"))
        assert len(request(host, "/api/campaigns", a)["campaigns"]) == 2
        assert len(request(host, "/api/campaigns", b)["campaigns"]) == 2
        a_view = request(host, SETUP + suffix_a, a)
        assert a_view["policy"] == {"enabled": True, "revision": 1}
        assert a_view["model_selection"] == {
            "revision": 1,
            "models": saved_models,
            "limits": {"attempts": 7, "output_tokens": 640},
        }
        request(host, MODELS + suffix_a, a, selection_a)
        b_view = request(host, SETUP + suffix_b, b)
        assert b_view["configured"] and b_view["policy"] == {"enabled": False, "revision": 0}
        assert not any(
            model and "legacy" in model for model in b_view["model_selection"]["models"].values()
        )
        assert b_view["provider"]["usage"]["attempts"] == 0
        # The authenticated, authorized campaign controls the destination. Client
        # payloads cannot redirect a valid request to a different campaign.
        for uid, forbidden in ((a, suffix_b), (b, suffix_a)):
            request(host, SETUP + forbidden, uid, status=HTTPStatus.FORBIDDEN)
            request(host, PROVIDER + forbidden, uid, status=HTTPStatus.FORBIDDEN)
            request(host, PROVIDER + forbidden, uid, {"role": "handler"}, HTTPStatus.FORBIDDEN)
            request(
                host,
                SETTINGS + forbidden,
                uid,
                {"revision": 0, "enabled": True},
                HTTPStatus.FORBIDDEN,
            )
            request(host, MODELS + forbidden, uid, selection_a, HTTPStatus.FORBIDDEN)
        request(
            host,
            PROVIDER + suffix_a,
            a,
            {"role": "handler", "campaign": south.id},
            HTTPStatus.BAD_REQUEST,
        )
        guild_session = sign_in(host, "handler", north.guild_id)
        request(host, SETUP + suffix_b, guild_session, status=HTTPStatus.FORBIDDEN)
        request(host, PROVIDER + suffix_b, b, {"role": "handler"}, HTTPStatus.CONFLICT)
        selection_b = {
            "revision": 0,
            "models": models_b,
            "limits": {
                "attempts": 4,
                "output_tokens": 512,
            },
        }
        request(host, MODELS + suffix_b, b, selection_b)
        request(host, SETTINGS + suffix_b, b, {"revision": 0, "enabled": True})
        with ThreadPoolExecutor(max_workers=2) as workers:

            def probe(uid, suffix):
                return request(host, PROVIDER + suffix, uid, {"role": "handler"}, key="same-probe")

            left, right = (
                workers.submit(probe, uid, suffix) for uid, suffix in ((a, suffix_a), (b, suffix_b))
            )
            left, right = left.result(), right.result()
        for probe_view, own, remote in ((left, models_a, models_b), (right, models_b, models_a)):
            assert probe_view["result"] == "ok" and probe_view["usage"]["attempts"] == 1
            assert probe_view["roles"]["handler"]["model"] == own["handler"]
            assert remote["handler"] not in str(probe_view) and key not in str(probe_view)
        assert probe(a, suffix_a) == left and probe(b, suffix_b) == right

        assert request(host, PROVIDER + suffix_a, a, {"role": "pilot"})["result"] == "ok"
        assert (
            request(host, PROVIDER + suffix_a, a, {"role": "handler"})["result"] == "attempt_limit"
        )
        failure = request(host, PROVIDER + suffix_b, b, {"role": "pilot"})
        assert failure["result"] == "model_access" and "PRIVATE_PROVIDER_ERROR" not in str(failure)
        assert failure["usage"] == {"attempts": 2, "attempt_limit": 4}
        request(host, SETTINGS + suffix_a, a, {"revision": 1, "enabled": False})
        request(host, PROVIDER + suffix_a, a, {"role": "pilot"}, HTTPStatus.CONFLICT)
        assert request(host, PROVIDER + suffix_b, b, {"role": "director"})["result"] == "ok"
        exhausted = request(host, PROVIDER + suffix_b, b, {"role": "director"})
        assert exhausted["result"] == "host_attempt_limit"
        assert exhausted["usage"] == {"attempts": 3, "attempt_limit": 4}

    with offline_activity(tmp_path, *OPTIONS) as host:
        a, b = (sign_in(host, code) for code in ("handler", "other"))
        assert request(host, SETUP + suffix_a, a)["policy"] == {"enabled": False, "revision": 2}
        assert request(host, SETUP + suffix_b, b)["policy"] == {"enabled": True, "revision": 1}
        assert (
            request(host, PROVIDER + suffix_b, b, {"role": "director"})["result"]
            == "host_attempt_limit"
        )
        assert request(host, PROVIDER + suffix_a, a)["usage"] == {"attempts": 2, "attempt_limit": 2}

    # Configuration rollback only removes eligibility, leaving both histories intact.
    monkeypatch.delenv("GIRLFRAME_ACTIVITY_AI_CAMPAIGNS")
    with offline_activity(tmp_path, *OPTIONS) as host:
        a, b = (sign_in(host, code) for code in ("handler", "other"))
        assert request(host, SETUP + suffix_a, a)["model_selection"] == selection_a | {
            "revision": 2
        }
        assert not request(host, SETUP + suffix_b, b)["configured"]
        request(host, PROVIDER + suffix_b, b, {"role": "director"}, HTTPStatus.NOT_FOUND)
    monkeypatch.setenv("GIRLFRAME_ACTIVITY_AI_CAMPAIGNS", south.id)
    with offline_activity(tmp_path, *OPTIONS) as host:
        b = sign_in(host, "other")
        restored = request(host, SETUP + suffix_b, b)
        assert restored["model_selection"] == selection_b | {"revision": 1}
        assert restored["policy"] == {"enabled": True, "revision": 1}
        assert restored["provider"]["usage"] == {"attempts": 3, "attempt_limit": 4}


def test_queued_batch_context_receipts_and_opt_out_stay_with_the_campaign(tmp_path, monkeypatch):
    from contextlib import ExitStack, contextmanager
    from threading import Barrier

    import activity_ai_trial
    import pytest
    from test_activity_shadow_readiness import consent, publish_opening, records, review, submission
    from test_ledger import ADMIN, OTHER, PLAYER, ledger
    from test_m5_activity_batch import SECRET, WAIT, RelayRehearsal
    from test_session_zero import FACILITATOR

    from girlframe.ai.model_transport import ModelUnavailable
    from girlframe.services.onboarding import WorkflowError

    sentinel = {
        "offline-north": "White-capped North cell",
        "offline-south": "Amber-striped South cell",
    }
    ready = Barrier(2, timeout=10)
    dispatched = []

    def reply(request, _timeout):
        body = json.loads(request.data)
        model = body["model"]
        packet = json.loads(body["input"][1]["content"])["packet"]
        owned, foreign = (
            sentinel[model],
            next(text for key, text in sentinel.items() if key != model),
        )
        assert packet["scene"] == scenes[model]
        assert owned in str(packet) and foreign not in str(packet) and SECRET not in str(packet)
        if not any(previous == model for previous, _ in dispatched):
            ready.wait()
        dispatched.append((model, packet))
        return json.dumps(
            {
                "status": "completed",
                "output": [
                    {
                        "type": "message",
                        "role": "assistant",
                        "content": [
                            {"type": "output_text", "text": json.dumps({"decision": WAIT})}
                        ],
                    }
                ],
            }
        ).encode()

    class OfflineResponses(activity_ai_trial.ReviewedResponses):
        def __init__(self, **options):
            super().__init__(post=reply, **options)

    monkeypatch.setattr(activity_ai_trial, "ReviewedResponses", OfflineResponses)
    stores = {}
    bindings = []
    scenes = {}
    with ExitStack() as stack:
        for model in sentinel:
            root = tmp_path / model
            root.mkdir()
            store = stack.enter_context(contextmanager(ledger.__wrapped__)(root, monkeypatch))
            rehearsal = RelayRehearsal(store, "Advocate")
            rehearsal.calls = []
            rehearsal.output = WAIT
            zero, approved = rehearsal.setup(facilitator=ADMIN.user_id)
            rehearsal.dispatch(zero, approved)
            publish_opening(rehearsal.app, rehearsal.scene, FACILITATOR)
            nickname = rehearsal.store.campaign_id
            bindings.append(nickname)
            stores[model] = rehearsal
            scenes[model] = rehearsal.scene
        path = tmp_path / "ai-usage.sqlite3"
        env = {
            "OPENAI_API_KEY": "only-a-fixture",
            "GIRLFRAME_ACTIVITY_AI_CAMPAIGNS": ",".join(bindings),
            "GIRLFRAME_ACTIVITY_AI_HOST_ATTEMPTS": "5",
        }

        def attach(host, model, *, first=False):
            fixture = stores[model]
            provider = host.for_campaign(fixture.store.campaign_id)
            app = provider.adapter(fixture.game, opening_channel=fixture.scene_channel)
            if first:
                provider.save_models(
                    app,
                    ADMIN,
                    "feature-local-model",
                    {
                        "revision": 0,
                        "models": {"handler": model, "pilot": None, "director": None},
                    },
                )
                app = provider.adapter(fixture.game, opening_channel=fixture.scene_channel)
                app.write(
                    ADMIN,
                    "feature-opt-in",
                    fixture.scene,
                    "activity-policy-save",
                    {
                        "revision": 0,
                        "enabled": True,
                    },
                )
                revision = app.read(ADMIN, fixture.scene, "status")["policy_revision"]
                app.write(
                    ADMIN, "feature-notice", fixture.scene, "configure", {"revision": revision}
                )
                for actor in (ADMIN, OTHER, PLAYER):
                    consent(app, fixture.scene, actor, revision=revision + 1)
            return provider, app

        host = activity_ai_trial.ActivityAIHost.from_environment(path, env)
        providers, apps, sources = {}, {}, {}
        for model, marker in sentinel.items():
            provider, app = attach(host, model, first=True)
            providers[model], apps[model] = provider, app
            fixture = stores[model]
            scene = fixture.scene
            submission(app, scene, OTHER, "private-line", SECRET, channel="private")
            _, line = submission(
                app, scene, PLAYER, "same-line-key", f"{marker}. Anwen, what's the cleared route?"
            )
            sources[model] = line["source_id"]
            fixture.clock.now += 120
        north, south = sentinel
        with pytest.raises(ValueError, match="different campaign"):
            providers[north].adapter(
                stores[south].game, opening_channel=stores[south].scene_channel
            )
        with pytest.raises(WorkflowError, match="SCENE_UNAVAILABLE"):
            review(apps[north], scenes[south])

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = {
                model: pool.submit(review, app, scenes[model]) for model, app in apps.items()
            }
            receipts = {model: result.result() for model, result in results.items()}
        assert sorted(model for model, _ in dispatched) == sorted(sentinel)
        for model, other in ((north, south), (south, north)):
            assert receipts[model]["model_outcome"]["status"] == "wait"
            (record,) = records(apps[model], scenes[model])
            assert sources[model] in str(record) and sources[other] not in str(record)
            assert receipts[model]["run"] in str(record)
            assert receipts[other]["run"] not in str(record)
            assert providers[model].status()["usage"]["attempts"] == 1
            assert review(apps[model], scenes[model]) is None

        # Two new batches were queued. Reopen the stores with North switched off.
        old_client = providers[north]._clients[north, 700]
        for model, marker in sentinel.items():
            submission(
                apps[model],
                scenes[model],
                PLAYER,
                "queued-line",
                f"{marker}. Anwen, what's the cleared route now?",
            )
            stores[model].clock.now += 125
        apps[north].write(
            ADMIN,
            "feature-opt-out",
            scenes[north],
            "activity-policy-save",
            {
                "revision": 1,
                "enabled": False,
            },
        )
        with pytest.raises(ModelUnavailable, match="off for this campaign"):
            old_client.generate("simulated stale dispatch", {}, activity_ai_trial.ConnectionCheck)
        for fixture in stores.values():
            fixture.store.engine.dispose()
        restarted = activity_ai_trial.ActivityAIHost.from_environment(path, env)
        provider_a, app_a = attach(restarted, north)
        provider_b, app_b = attach(restarted, south)
        with pytest.raises(WorkflowError, match="AI assistance is off for this campaign"):
            review(app_a, scenes[north])
        assert receipts[south]["run"] in str(records(app_b, scenes[south]))
        assert receipts[north]["run"] not in str(records(app_b, scenes[south]))
        assert review(app_b, scenes[south])["model_outcome"]["status"] == "wait"
        assert provider_a.status()["usage"]["attempts"] == 1
        assert provider_b.status()["usage"]["attempts"] == 2
        assert [model for model, _ in dispatched].count(north) == 1


def test_atomic_last_host_attempt_rollover_and_ledger_failure(tmp_path, monkeypatch):
    from threading import Barrier

    import pytest
    from activity_ai_budget import ActivityAIBudget

    from girlframe.ai.model_transport import ModelBudgetExhausted, ModelUnavailable

    day = "2026-03-15"
    monkeypatch.setattr(ActivityAIBudget, "_day", staticmethod(lambda: day))
    path = tmp_path / "usage.sqlite3"
    budget = ActivityAIBudget(path, 1)
    ready = Barrier(2, timeout=5)

    def race(campaign):
        ready.wait()
        try:
            budget.reserve(campaign, 2)
        except ModelBudgetExhausted as error:
            assert error.scope == "host"
            return 0
        return 1

    with ThreadPoolExecutor(max_workers=2) as workers:
        assert sum(workers.map(race, ("north", "south"))) == 1
    reopened = ActivityAIBudget(path, 1)
    assert reopened.used("north") + reopened.used("south") == 1
    day = "2026-03-16"
    assert reopened.used("north") == reopened.used("south") == 0
    reopened.reserve("south", 1)
    with pytest.raises(ModelBudgetExhausted) as exhausted:
        reopened.reserve("south", 1)
    assert exhausted.value.scope == "campaign"
    path.unlink()  # loss after initialization must not look like an unspent budget
    assert reopened.used("south") is None
    with pytest.raises(ModelUnavailable, match="usage ledger is unavailable"):
        reopened.reserve("north", 1)


def test_disconnected_facilitator_can_only_turn_off_ai(tmp_path, monkeypatch):
    import sqlite3
    from contextlib import closing

    import mission_lab
    from activity_ai_trial import MODEL_SELECTION
    from discord_test_host import IDENTITIES

    from girlframe.engine.session_zero import SessionZero
    from girlframe.services.campaign_difficulty import BOUND_FACILITATOR
    from girlframe.services.session_zero import EVENT

    monkeypatch.setattr(mission_lab, "RUNTIME", tmp_path)
    for name in (
        "OPENAI_API_KEY",
        "GIRLFRAME_ACTIVITY_AI_CAMPAIGNS",
        "GIRLFRAME_ACTIVITY_AI_CAMPAIGN",
    ):
        monkeypatch.delenv(name, raising=False)

    registry = CampaignRegistry(tmp_path / "activity-campaigns.sqlite3")
    policy_kind = "director.reviewed_activity_policy"
    organizer_id = CONFIG.invited_user_id
    campaigns = []
    for name, guild, role, channel, facilitator in (
        ("North", CONFIG.guild_id, ROLE_A, CHANNEL_A, CONFIG.handler_user_id),
        ("South", str(GUILD_B), ROLE_B, CHANNEL_B, CONFIG.other_user_id),
    ):
        binding = registry.register(
            application_id=CONFIG.client_id,
            guild_id=guild,
            owner_id=organizer_id,
            actor_id=organizer_id,
            role_id=role,
            role_guild_id=guild,
            handler_id=CONFIG.client_id,
            facilitator_id=facilitator,
            interaction_id=guild,
            name=name,
            channel_id=channel,
            channel_guild_id=guild,
            provision=mission_lab.provision_managed_campaign,
        )
        campaigns.append(binding)
        store = mission_lab.open_managed_campaign(binding, initialize=False).store
        approver = int(facilitator)
        plan = SessionZero(
            revision=1,
            members=(approver,),
            facilitator=approver,
            plan_proposal="synthetic-plan",
            plan_approvals=(approver,),
        )
        assert plan.plan_approved
        with store.transaction() as connection:
            store._audit(connection, approver, "fixture-plan", EVENT, plan.model_dump(mode="json"))
            store._audit(
                connection,
                approver,
                "fixture-approved-ai",
                policy_kind,
                {"enabled": True, "revision": 1},
            )
            store._audit(
                connection,
                approver,
                "fixture-models",
                MODEL_SELECTION,
                {"revision": 1, "models": {"handler": "fixture", "pilot": None, "director": None}},
            )
        store.engine.dispose()
    north, south = campaigns
    suffix_a, suffix_b = ("?campaign=" + binding.id for binding in campaigns)
    roster = {
        guild: {
            CONFIG.handler_user_id: {"roles": [role]},
            CONFIG.other_user_id: {"roles": [role]},
            organizer_id: {"roles": [role]},
            IDENTITIES["role-pilot"]: {"roles": [] if guild == CONFIG.guild_id else [role]},
        }
        for guild, role in ((CONFIG.guild_id, ROLE_A), (str(GUILD_B), ROLE_B))
    }
    (tmp_path / "offline-multi-roster.json").write_text(json.dumps(roster), encoding="utf-8")
    (tmp_path / "activity-owner-setup-preview.json").write_text(
        json.dumps({"campaign_id": north.id, "owner_id": organizer_id}), encoding="utf-8"
    )

    def history(binding):
        folder = tmp_path / "playtest-campaigns" / f"activity-{UUID(binding.id).hex}"
        uri = (folder / "missions.sqlite3").as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            return db.execute(
                "SELECT kind, payload_json FROM events WHERE kind IN (?, ?, ?, ?) ORDER BY seq",
                (EVENT, BOUND_FACILITATOR, MODEL_SELECTION, policy_kind),
            ).fetchall()

    before_a, before_b = history(north), history(south)
    options = tuple(value for value in OPTIONS if value != "--ai-provider-stub")
    with offline_activity(tmp_path, *options) as host:
        a, b, organizer, wrong_role = (
            sign_in(host, code) for code in ("handler", "other", "invited", "role-pilot")
        )
        initial = request(host, SETUP + suffix_a, a)
        assert not initial["configured"] and initial["provider"] is None
        payload = {"enabled": False, "revision": 1}
        key = "disable-with-provider-disconnected"
        disabled = request(host, SETTINGS + suffix_a, a, payload, key=key)
        assert initial["policy"] == {"enabled": True, "revision": 1}
        assert disabled["policy"] == {"enabled": False, "revision": 2}
        assert not disabled["configured"] and disabled["provider"] is None
        assert disabled["model_selection"] is None
        assert request(host, SETTINGS + suffix_a, a, payload, key=key) == disabled
        unchanged = request(
            host,
            SETTINGS + suffix_a,
            a,
            payload | {"revision": 2},
            HTTPStatus.CONFLICT,
        )
        assert "ACTIVITY_POLICY_UNCHANGED" in unchanged["error"]
        enable = payload | {"revision": 2, "enabled": True}
        request(host, SETTINGS + suffix_a, a, enable, HTTPStatus.NOT_FOUND)
        request(host, PROVIDER + suffix_a, a, {"role": "handler"}, HTTPStatus.NOT_FOUND)
        request(
            host,
            MODELS + suffix_a,
            a,
            {"revision": 1, "models": {"handler": "fixture", "director": None, "pilot": None}},
            HTTPStatus.NOT_FOUND,
        )
        request(
            host,
            "/api/director/00000000-0000-4000-8000-000000000001/activity-policy-save" + suffix_a,
            a,
            payload,
            HTTPStatus.NOT_FOUND,
        )

        preview = request(host, SETUP + suffix_a, organizer)
        assert preview["setup_preview"] and "policy" not in preview
        for viewer in (organizer, b, wrong_role):
            request(host, SETTINGS + suffix_a, viewer, payload, HTTPStatus.FORBIDDEN, key=key)
        request(host, SETTINGS + suffix_a, data=payload, status=HTTPStatus.UNAUTHORIZED)
        request(host, SETTINGS + suffix_b, a, payload, HTTPStatus.FORBIDDEN)
        stale = request(
            host,
            SETTINGS + suffix_b,
            b,
            payload | {"revision": 0},
            HTTPStatus.CONFLICT,
        )
        assert "STALE_ACTIVITY_POLICY" in stale["error"]
        assert request(host, SETUP + suffix_b, b)["policy"] == {"enabled": True, "revision": 1}

    after_a = history(north)
    assert after_a[:-1] == before_a
    assert after_a[-1][0] == policy_kind
    assert json.loads(after_a[-1][1]) == {"enabled": False, "revision": 2}
    assert history(south) == before_b
    assert not (tmp_path / "activity-ai-usage.sqlite3").exists()
