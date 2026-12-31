"""Campaign membership follows the single role selected by its guild owner."""

import json
import subprocess
import sys
from contextlib import contextmanager
from dataclasses import replace
from http import HTTPStatus
from pathlib import Path
from threading import Timer

import discord_session
import pytest
from activity_paths import RUNTIME
from discord_session import DiscordConfig, DiscordSessions, SignInError
from discord_test_host import CONFIG, MANAGED_ROLES, TESTER_ROLE
from test_artwork_activity import request

TESTER = "666666666666666666"


def test_role_is_the_only_access_gate_for_named_and_unlisted_accounts():
    account = TESTER
    roles = [MANAGED_ROLES[0]]

    def provider(path, *, token=None, form=None):
        if form is not None:
            return {
                "access_token": "synthetic-role-user",
                "expires_in": 300,
                "scope": "identify guilds.members.read",
            }
        if path == "/users/@me":
            return {"id": account}
        return {"user": {"id": account}, "roles": roles}

    sessions = DiscordSessions(replace(CONFIG, tester_role_ids=frozenset({TESTER_ROLE})), provider)
    sessions.campaign_roles_only = True
    sessions.managed_roles = lambda: frozenset(MANAGED_ROLES)
    result = sessions.exchange("synthetic", sessions.challenge(), CONFIG.guild_id)
    header = "Bearer " + result["session"]
    identity = sessions.resolve(header)
    assert identity.discord_id == TESTER and identity.role == "campaign_member"
    assert not sessions.can_use_default(identity)
    roles = []
    for candidate in (CONFIG.invited_user_id, CONFIG.handler_user_id):
        account = candidate
        with pytest.raises(SignInError, match="role assigned to a campaign"):
            sessions.exchange("synthetic", sessions.challenge(), CONFIG.guild_id)
    roles = [TESTER_ROLE]
    with pytest.raises(SignInError, match="role assigned to a campaign"):
        sessions.exchange("synthetic", sessions.challenge(), CONFIG.guild_id)


def test_expiry_during_membership_check_does_not_issue_a_session(monkeypatch):
    now = 1000

    def provider(path, *, token=None, form=None):
        nonlocal now
        if form is not None:
            return {
                "access_token": "synthetic",
                "expires_in": 5,
                "scope": "identify guilds.members.read",
            }
        if path == "/users/@me":
            return {"id": CONFIG.invited_user_id}
        now += 5
        return {"roles": [MANAGED_ROLES[0]]}

    monkeypatch.setattr(discord_session, "monotonic", lambda: now)
    sessions = DiscordSessions(CONFIG, provider)
    sessions.campaign_roles_only = True
    sessions.managed_roles = lambda: frozenset(MANAGED_ROLES)
    with pytest.raises(SignInError) as rejected:
        sessions.exchange("synthetic", sessions.challenge(), CONFIG.guild_id)
    assert rejected.value.status == HTTPStatus.UNAUTHORIZED
    assert not sessions.sessions


def test_signed_in_session_uses_one_discord_role_lookup_and_expires_after_an_hour(monkeypatch):
    now = 1000
    calls = []

    def provider(path, *, token=None, form=None):
        calls.append(path)
        if form is not None:
            return {
                "access_token": "synthetic",
                "expires_in": 7200,
                "scope": "identify guilds.members.read",
            }
        if path == "/users/@me":
            return {"id": TESTER}
        return {"roles": [MANAGED_ROLES[0]]}

    monkeypatch.setattr(discord_session, "monotonic", lambda: now)
    sessions = DiscordSessions(CONFIG, provider)
    sessions.campaign_roles_only = True
    sessions.managed_roles = lambda: frozenset(MANAGED_ROLES)
    result = sessions.exchange("synthetic", sessions.challenge(), CONFIG.guild_id)
    header = "Bearer " + result["session"]
    for check_at in (1000, 1021, 4599):
        now = check_at
        assert sessions.resolve(header).role_ids == frozenset({MANAGED_ROLES[0]})
    now = 4600
    with pytest.raises(SignInError) as expired:
        sessions.resolve(header)
    assert expired.value.status == HTTPStatus.UNAUTHORIZED
    assert calls == ["/oauth2/token", "/users/@me", f"/users/@me/guilds/{CONFIG.guild_id}/member"]


def test_campaign_connection_requires_no_saved_persona_roster():
    config = DiscordConfig.load(
        {
            "GIRLFRAME_ACTIVITY_DISCORD_CLIENT_ID": CONFIG.client_id,
            "GIRLFRAME_ACTIVITY_DISCORD_CLIENT_SECRET": "synthetic-only",
            "GIRLFRAME_ACTIVITY_DISCORD_GUILD_ID": CONFIG.guild_id,
            "GIRLFRAME_ACTIVITY_DISCORD_INVITED_USER_ID": "obsolete-persona-config",
            "GIRLFRAME_ACTIVITY_DISCORD_TESTER_ROLE_IDS": "obsolete-tester-config",
        },
        campaign_roles_only=True,
        allow_dm=True,
    )
    assert config.invited_user_id is None
    assert config.other_user_id is None
    assert config.handler_user_id is None


def keep_legacy_setup(tmp_path, monkeypatch, campaign):
    """Simulate a saved setup revision from before single-scene introductions."""
    import mission_lab
    from campaign_registry import CampaignRegistry

    from girlframe.services.session_zero import EVENT, SessionZeroService

    runtime = tmp_path / "role-runtime"
    catalog = CampaignRegistry(
        runtime / "playtest-campaigns" / "discord-offline-single-role" / "managed-fixture.sqlite3"
    )
    binding = next(
        row for row in catalog.bindings(CONFIG.client_id, CONFIG.guild_id) if row.id == campaign
    )
    with monkeypatch.context() as patch:
        patch.setattr(mission_lab, "RUNTIME", runtime)
        service = mission_lab.open_managed_campaign(binding, initialize=False)
    try:
        with service.store.transaction() as c:
            state = SessionZeroService(service.store)._latest(c)
            pre_upgrade = state.model_dump(mode="json", exclude={"single_intro_scene"})
            service.store._audit(
                c, int(CONFIG.handler_user_id), "synthetic-pre-upgrade", EVENT, pre_upgrade
            )
    finally:
        service.store.engine.dispose()


@contextmanager
def role_activity(
    tmp_path,
    tester=TESTER,
    *,
    bot_handler=False,
    decisions=False,
    inbox=False,
    local=False,
    rolls=None,
    session_zero_setup=False,
    introduction_ai=False,
    bond_ai=False,
    scene_ai=False,
    scene_dms=False,
    ordinary_handler=None,
    maintenance_posts=False,
):
    candidate = Path(__file__).resolve().parent
    runtime = tmp_path / "role-runtime"
    sdk = runtime / "discord-sdk"
    sdk.mkdir(parents=True, exist_ok=True)
    (sdk / "embedded-app.js").write_bytes(
        (RUNTIME / "discord-sdk" / "embedded-app.js").read_bytes()
    )
    script = """
import json, os, sys
from dataclasses import replace
from pathlib import Path
candidate, runtime = map(Path, sys.argv[1:3])
tester = sys.argv[3]
(bot_mode, decisions, inbox, local, rolls, session_zero_setup,
 introduction_ai, bond_ai, scene_ai, scene_dms, ordinary_handler, maintenance_posts) = sys.argv[4:]
sys.argv = [str(candidate / 'mission_lab.py')]
sys.path.insert(0, str(candidate))
import mission_lab as mission
mission.RUNTIME = runtime
from discord_test_host import FixedTacticalDice
if local:
    dice = FixedTacticalDice(*map(tuple, json.loads(rolls))) if rolls else None
    mission.serve(mission.open_campaign('local-invites'), 0, True, scene_dice=dice)
    raise SystemExit
if rolls:
    enable_plays = mission.PlayerSetup.enable_scene_plays
    def fixed_plays(self, dice=None, **options):
        enable_plays(self, FixedTacticalDice(*map(tuple, json.loads(rolls))), **options)
    mission.PlayerSetup.enable_scene_plays = fixed_plays
from discord_test_host import CONFIG, IDENTITIES, managed_campaign_fixture, managed_discord_request
from discord_session import DiscordSessions
IDENTITIES['role-pilot'] = tester
campaign_root = runtime / 'playtest-campaigns' / 'discord-offline-single-role'
catalog = mission.CampaignRegistry(campaign_root / 'managed-fixture.sqlite3')
if bot_mode != 'bot-handler' or not catalog.bindings(CONFIG.client_id, CONFIG.guild_id):
    catalog = managed_campaign_fixture('discord-offline-single-role')
binding = catalog.bindings(CONFIG.client_id, CONFIG.guild_id)[0]
service = mission.open_managed_campaign(binding, initialize=False)
if bot_mode == 'bot-handler' and binding.handler_id != CONFIG.client_id:
    from bot_handler_assignment import assign_bot_handler
    binding = catalog.bindings(CONFIG.client_id, CONFIG.guild_id)[0]
    assign_bot_handler(service,catalog,binding,bot_id=binding.application_id,expected_handler=binding.handler_id,actor_id=binding.handler_id,key='synthetic-bot-handler')
if session_zero_setup:
    (runtime / "activity-owner-setup-preview.json").write_text(
        json.dumps({"campaign_id": binding.id, "owner_id": CONFIG.handler_user_id}),
        encoding="utf-8",
    )
config = replace(
    CONFIG, invited_user_id=None, other_user_id=None, handler_user_id=None, allow_dm=True
)
provider = managed_discord_request
if decisions == 'decisions':
    import discord_session as auth
    auth.monotonic = lambda: json.loads((runtime / 'relay.json').read_bytes())['now']

    def provider(path, *, token=None, form=None):
        result = managed_discord_request(path, token=token, form=form)
        if token == 'role-pilot' and path.endswith('/member'):
            state = json.loads((runtime / 'relay.json').read_bytes())
            if state.get('revoked'):
                result['roles'] = []
            if state.get('pending'):
                result['pending'] = True
        return result

    from girlframe.services.m2_state import load_state
    from girlframe.services.read_only_bot import GuildViewer
    from mission_desk import MissionDesk
    binding = catalog.bindings(CONFIG.client_id, CONFIG.guild_id)[0]
    assert service.store.policy.sandbox.is_relative_to(runtime)
    with service.store.engine.connect() as conn:
        canonical = load_state(conn, service.store.campaign_id)
    if canonical.sheets:
        mission.enable_private_subsystems(service)
        handler = GuildViewer(int(binding.handler_id), int(binding.guild_id), True, False)
        desk = MissionDesk(service)
        for key, objective, recipients in (
            ('solo', 'Synthetic relay inventory', [tester]),
            ('shared', 'Synthetic relay inspection', [tester, CONFIG.invited_user_id]),
        ):
            desk.perform(handler, 'decision-fixture:' + key, {
                'action': 'offer', 'objective': objective, 'pilots': recipients,
            })
bot_token = None
if inbox:
    from contextlib import nullcontext
    import campaign_bot

    def offline_commands(*_, notice_pending, **__):
        bound = catalog.bindings(CONFIG.client_id, CONFIG.guild_id)[1]
        item = (bound.id, 'scene_invite', 'unused-invite', bound.handler_id)
        assert notice_pending(bound, item) is False
        return nullcontext()

    campaign_bot.serve_commands = offline_commands
    bot_token = 'synthetic-bot-token'
if scene_dms:
    import campaign_bot
    from test_scene_notifications import fixture_protected_rooms, offline_delivery

    fixture_protected_rooms(runtime)
    campaign_bot.serve_commands = offline_delivery(runtime)
    bot_token = 'synthetic-bot-token'
from activity_ai_trial import ActivityAIHost, ActivityAITrial
from activity_ai_budget import ActivityAIBudget

trials = {}
if introduction_ai or bond_ai or scene_ai:
    import activity_ai_trial

    def opening_model(request, _timeout):
        body = json.loads(request.data)
        packet = json.loads(body['input'][1]['content'])['packet']
        if scene_ai and 'finalized_intro' in packet:
            assert body['model'] == 'synthetic-director'
            with (runtime / 'bible-model-calls.jsonl').open('a', encoding='utf-8') as calls:
                print(json.dumps(packet), file=calls)
            if (runtime / 'hold-bible').exists():
                from time import monotonic, sleep
                end = monotonic() + 8
                while (runtime / 'hold-bible').exists() and monotonic() < end:
                    sleep(0.05)
            if (runtime / 'bible-model-failure').exists():
                draft = {'invalid': True}
            else:
                source = {'sheet': 'sheet-1', 'intro': 'line-2'}
                draft = {
                    'themes': [
                        source | {'tension': 'Duty and care', 'counterpoint': 'Ask for help'}
                    ],
                    'arcs': [source | {'trigger': 'The relay falls silent',
                             'player_choice': 'Who gets the spare battery?',
                             'possible_consequences': ['The relay stays on', 'The clinic stays on'],
                             'if_declined': 'A local operator can take the battery'}],
                    'first_mission': source | {
                        'objective': 'Bring the relay battery to its caretaker.',
                        'opening_situation': 'The lights flicker',
                        'location_or_contact': 'Caretaker at the relay',
                        'briefing_options': ['Follow the service map', 'Ask the caretaker'],
                        'stakes': 'The clinic needs power',
                        'immediate_choice': 'Which route will you take?',
                        'approaches': ['Repair the access lift', 'Take the footpath'],
                        'way_out': 'Hand off to the caretaker',
                        'end_condition': 'The caretaker acknowledges the delivery',
                    },
                }
        elif scene_ai and 'scene' in packet:
            with (runtime / 'scene-model-calls.jsonl').open('a', encoding='utf-8') as calls:
                print(json.dumps({'model': body['model'], 'packet': packet}), file=calls)
            draft = {'text': (
                "The service lamps come on one by one."
                if body['model'] == 'synthetic-director' else
                "Sign the duty ledger and report your first concern."
            )}
        elif body['model'] == 'synthetic-pilot':
            with (runtime / 'bond-calls.jsonl').open('a', encoding='utf-8') as calls:
                print(json.dumps(packet), file=calls)
            stances = {'None': 'refuse', 'Personal': 'wait', 'Intense': 'accept'}
            if 'starting_prompts' in packet:
                draft = {'option': 0, 'prompt': 0, 'note': 'We could call that a shared patrol.'}
            elif 'candidates' in packet:
                counterpart = {'LARK': 'BOT ONE', 'WATCH': 'LARK'}.get(packet['pilot'])
                target = next((x for x in packet['candidates']
                               if x['callsign'] == counterpart), None)
                draft = {
                    'option': target['option'] if target else None,
                    'depth': target['available_depths'][0] if target else 1,
                    'note': "I'd like to take the next watch with you.",
                }
            else:
                draft = {
                    'stance': 'accept' if 'starting_prompt' in packet
                              else stances[packet['proposed_bond']],
                    'text': "I owe you a straight answer, " + packet['counterpart'] + ".",
                }
        else:
            assert body['model'] == 'synthetic-handler'
            with (runtime / 'introduction-calls.jsonl').open('a', encoding='utf-8') as calls:
                print(json.dumps(packet), file=calls)
            draft = {'text': (
                "The files are closed. Give me one day to assemble the assignment."
                if 'proposed_day' in packet else
                "Pilots, payroll will count this briefing against your time. Take a seat."
            )}
        return json.dumps({
            'status': 'completed',
            'output': [{'type': 'message', 'role': 'assistant', 'content': [
                {'type': 'output_text', 'text': json.dumps(draft)},
            ]}],
        }).encode()

    class OfflineReplies(activity_ai_trial.ReviewedResponses):
        def __init__(self, **options):
            super().__init__(**options, post=opening_model)

    activity_ai_trial.ReviewedResponses = OfflineReplies
    class FixtureTrial(ActivityAITrial):
        bonds_enabled = bool(bond_ai)

        def authorize(self, c, role):
            assert role == 'bonds' and self.bonds_enabled

    trial = FixtureTrial(service.store.campaign_id, None, 'synthetic-handler', 'offline-key',
                            pilot_model='synthetic-pilot' if bond_ai else None,
                            director_model='synthetic-director' if scene_ai else None,
                            budget=ActivityAIBudget(runtime / 'test-ai-usage.sqlite3', 30),
                            director_assigned=scene_ai == 'assigned')
    trials[trial.campaign] = trial
mission.ActivityAIHost.from_environment = classmethod(lambda cls, _path: ActivityAIHost(trials))
handler_activity = None
if ordinary_handler:
    from threading import Event
    from time import monotonic
    from ordinary_handler_reply import (
        DiscoveryDecision, DiscoveryPrompt, EscalationChoice, EscalationPrompt,
        HandlerActivityEnrollment, HandlerChoice,
        OpeningReplyPrompt, OrdinaryHandlerReplies, SharedBriefPrompt,
        ExpectationDecision, ExpectationPrompt, SupportDecision, SupportPrompt,
        MessTagDecision, MessTagPrompt, OffDutyLinkDecision, OffDutyLinkPrompt,
        PunishDecision, PunishPrompt,
        ObservationDecision, ObservationPrompt,
        RankedOrderDecision, RankedOrderPrompt, SensorAnswersDecision, SensorAnswersPrompt,
        HighFlirtBriefPrompt, SharedBriefDecision,
    )
    from girlframe.engine.m3_handler_consequences import active_handler
    from girlframe.services.m2_state import load_state

    with service.store.engine.connect() as c:
        actor = active_handler(load_state(c, service.store.campaign_id))
    assert actor is not None

    def clock():
        return float((runtime / 'ordinary-clock').read_text(encoding='utf-8'))

    service.store.clock = clock
    open_campaign = mission.open_managed_campaign

    def open_with_clock(*args, **kwargs):
        source = open_campaign(*args, **kwargs)
        source.store.clock = clock
        return source

    mission.open_managed_campaign = open_with_clock

    if ordinary_handler == 'escalation-crash':
        def fail_ack(*_):
            raise OSError('Synthetic acknowledgement failure')

        OrdinaryHandlerReplies._file_escalation = fail_ack

    if ordinary_handler in (
        'expectation-crash', 'support-crash', 'mess-crash', 'off-duty-crash',
        'order-crash', 'sensors-crash',
    ):
        from deferred_handler_play import DeferredHandlerPlay

        def fail_dispatch(*_):
            raise OSError('Synthetic process failure after saving the choice')

        DeferredHandlerPlay._dispatch = fail_dispatch

    if ordinary_handler == 'discovery-crash':
        from handler_discovery import HandlerDiscoveries

        def fail_discovery(*_):
            raise OSError('Synthetic restart before the native discovery response')

        HandlerDiscoveries._dispatch = fail_discovery

    if ordinary_handler == 'observation-crash':
        from handler_observation import HandlerObservations

        def fail_observation(*_):
            raise OSError('Synthetic crash after recording the original Observation selection')

        HandlerObservations._dispatch = fail_observation

    def choose(packet):
        if isinstance(packet, HighFlirtBriefPrompt):
            assert ordinary_handler.startswith('flirt-brief')
            with (runtime / 'flirt-brief-calls').open('a', encoding='utf-8') as log:
                print(json.dumps({'briefing': packet.wording}), file=log)
            if ordinary_handler.endswith('-hold'):
                deadline = monotonic() + 12
                while not (runtime / 'ordinary-release').exists() and monotonic() < deadline:
                    Event().wait(0.025)
                assert (runtime / 'ordinary-release').exists()
            action = 'WAIT' if ordinary_handler.endswith('-wait') else 'BRIEF'
            return SharedBriefDecision(choice=action)
        if isinstance(packet, (RankedOrderPrompt, SensorAnswersPrompt)):
            from dataclasses import asdict

            if isinstance(packet, RankedOrderPrompt):
                play, action, contract = 'order', 'ISSUE_ORDER', RankedOrderDecision
            else:
                play, action, contract = 'sensors', 'ANSWER_SENSORS', SensorAnswersDecision
            assert ordinary_handler.startswith(play)
            with (runtime / 'basic-handler-calls').open('a', encoding='utf-8') as log:
                print(json.dumps(asdict(packet)), file=log)
            if ordinary_handler.endswith('-hold'):
                deadline = monotonic() + 12
                while not (runtime / 'ordinary-release').exists() and monotonic() < deadline:
                    Event().wait(0.025)
                assert (runtime / 'ordinary-release').exists()
            return contract(choice='WAIT' if ordinary_handler.endswith('-wait') else action)
        if isinstance(packet, ObservationPrompt):
            assert ordinary_handler.startswith('observation')
            choices = tuple(packet.selections())
            with (runtime / 'observation-calls').open('a', encoding='utf-8') as log:
                print(json.dumps({'count': packet.count, 'choices': choices}), file=log)
            if ordinary_handler == 'observation-hold':
                deadline = monotonic() + 12
                while not (runtime / 'ordinary-release').exists() and monotonic() < deadline:
                    Event().wait(0.025)
                assert (runtime / 'ordinary-release').exists()
            return ObservationDecision(choice={
                'observation-duplicate': 'medical_probing+medical_probing',
                'observation-wait': 'WAIT',
            }.get(ordinary_handler, choices[0]))
        if isinstance(packet, DiscoveryPrompt):
            assert ordinary_handler.startswith('discovery')
            with (runtime / 'discovery-calls').open('a', encoding='utf-8') as log:
                print(json.dumps({'order': packet.order}), file=log)
            if ordinary_handler == 'discovery-hold':
                deadline = monotonic() + 12
                while not (runtime / 'ordinary-release').exists() and monotonic() < deadline:
                    Event().wait(0.025)
                assert (runtime / 'ordinary-release').exists()
            choice = 'WAIT' if ordinary_handler == 'discovery-wait' else 'DISCOVER'
            return DiscoveryDecision(choice=choice)
        if isinstance(packet, PunishPrompt):
            from dataclasses import asdict

            assert ordinary_handler.startswith('punish')
            with (runtime / 'punish-calls').open('a', encoding='utf-8') as log:
                print(json.dumps(asdict(packet)), file=log)
            return PunishDecision(choice={
                'punish-wait': 'WAIT', 'punish-moderate': 'STRICT_REGULATIONS',
                'punish-reduced': 'REDUCED_SOCIALIZATION',
                'punish-invalid': 'QUALITY_TIME',
            }.get(ordinary_handler, 'QUALITY_TIME'))
        if isinstance(packet, (MessTagPrompt, OffDutyLinkPrompt)):
            from dataclasses import asdict

            if isinstance(packet, MessTagPrompt):
                route, typed, choice = 'mess', MessTagDecision, 'TAG'
            else:
                route, typed, choice = 'off-duty', OffDutyLinkDecision, 'LINK_OFF_DUTY'
            assert ordinary_handler.startswith(route)
            with (runtime / (route + '-calls')).open('a', encoding='utf-8') as log:
                print(json.dumps(asdict(packet)), file=log)
            if ordinary_handler == route + '-hold':
                deadline = monotonic() + 12
                while not (runtime / 'ordinary-release').exists() and monotonic() < deadline:
                    Event().wait(0.025)
                assert (runtime / 'ordinary-release').exists()
            return typed(choice='WAIT' if ordinary_handler == route + '-wait' else choice)
        if isinstance(packet, SupportPrompt):
            from dataclasses import asdict

            assert ordinary_handler.startswith('support')
            with (runtime / 'support-calls').open('a', encoding='utf-8') as log:
                print(json.dumps(asdict(packet)), file=log)
            if ordinary_handler == 'support-hold':
                deadline = monotonic() + 12
                while not (runtime / 'ordinary-release').exists() and monotonic() < deadline:
                    Event().wait(0.025)
                assert (runtime / 'ordinary-release').exists()
            return SupportDecision(
                choice='WAIT' if ordinary_handler == 'support-wait' else 'SUPPORT'
            )
        if isinstance(packet, ExpectationPrompt):
            assert ordinary_handler.startswith('expectation')
            with (runtime / 'expectation-calls').open('a', encoding='utf-8') as log:
                print(json.dumps([packet.account, packet.detail, packet.stakes]), file=log)
            if ordinary_handler == 'expectation-hold':
                deadline = monotonic() + 12
                while not (runtime / 'ordinary-release').exists() and monotonic() < deadline:
                    Event().wait(0.025)
                assert (runtime / 'ordinary-release').exists()
            return ExpectationDecision(
                choice='WAIT' if ordinary_handler == 'expectation-wait' else 'EXPECTATION'
            )
        if isinstance(packet, EscalationPrompt):
            assert packet.actor == actor and packet.choices == ('ESCALATE', 'WAIT')
            with (runtime / 'ordinary-reply-calls').open('a', encoding='utf-8') as log:
                log.write(packet.request + '\\n')
            if ordinary_handler == 'escalation-hold':
                deadline = monotonic() + 12
                while not (runtime / 'ordinary-release').exists() and monotonic() < deadline:
                    Event().wait(0.025)
                assert (runtime / 'ordinary-release').exists()
            return EscalationChoice(
                choice='ESCALATE', account='The inspection needs attention now.',
                detail='The open hatch is now the immediate priority.',
                stakes='Leaving it open delays the inspection.',
            )
        if isinstance(packet, SharedBriefPrompt):
            assert packet.actor == actor and packet.choices == ('BRIEF', 'WAIT')
            assert packet.opening == 'The register is damp. Its tally is still unchecked.'
            assert not packet.voice and not packet.foundation_priority
            with (runtime / 'opening-calls').open('a', encoding='utf-8') as log:
                log.write(packet.source + '\\n')
            if ordinary_handler == 'brief-hold':
                deadline = monotonic() + 12
                while not (runtime / 'ordinary-release').exists() and monotonic() < deadline:
                    Event().wait(0.025)
                assert (runtime / 'ordinary-release').exists()
            return HandlerChoice('BRIEF')
        assert packet.actor == actor and packet.choices[:2] == ('SAY', 'WAIT')
        from ordinary_handler_reply import SceneReplyPrompt
        if isinstance(packet, SceneReplyPrompt):
            if ordinary_handler == 'radio':
                decisions = {
                    'I hear static.': ('CLARIFY_PUBLIC', 'Who should I ask?'),
                    'The hatch is visible.': ('SAY', 'Could you check the lower rail?'),
                    'Handler can you check the light?': ('REPLY', 'Could you check your side?'),
                    'Handler, is the signal strong?': ('SAY', 'I hear the wind.'),
                    'Handler, is the signal steady?': ('WAIT', ''),
                    'Handler, is the signal weak?': ('WAIT', ' '),
                }
                return HandlerChoice(*decisions[packet.opening])
            assert packet.opening == 'Handler, is the signal clear on your side?'
            log_name, source = 'transmission-calls', packet.source
            line = 'Foundation can take an unchecked tally. Keep your signature pending.'
        elif isinstance(packet, OpeningReplyPrompt):
            assert packet.opening == 'The register is damp. Its tally is still unchecked.'
            log_name, source = 'opening-calls', packet.source
            line = 'Foundation can take an unchecked tally. Keep your signature pending.'
        else:
            assert packet.transmission == 'The inspection hatch is still open.'
            assert packet.question == 'Can the Foundation log stay open?'
            log_name, source = 'ordinary-reply-calls', packet.request
            line = 'Foundation gets the open hatch on record. Leave your sign-off pending.'
        with (runtime / log_name).open('a', encoding='utf-8') as log:
            log.write(source + '\\n')
        if ordinary_handler == 'hold':
            deadline = monotonic() + 12
            while not (runtime / 'ordinary-release').exists() and monotonic() < deadline:
                Event().wait(0.025)
            assert (runtime / 'ordinary-release').exists()
        if ordinary_handler == 'wait':
            return HandlerChoice('WAIT')
        if isinstance(packet, SceneReplyPrompt) and 'REPLY' in packet.choices:
            return HandlerChoice('REPLY', line)
        return HandlerChoice('SAY', line)

    enrolled_actor = (
        actor.model_copy(update={'incarnation': 'retired-fixture-handler'})
        if ordinary_handler == 'wrong-enrollment' else actor
    )
    handler_activity = HandlerActivityEnrollment(
        binding, enrolled_actor, int(CONFIG.handler_user_id), choose
    )

maintenance = None
if maintenance_posts:
    from activity_maintenance import Gate
    os.environ['HARPY_ACTIVITY_BUILD_SHA'] = 'a' * 40
    maintenance = Gate(runtime / 'maintenance.sqlite3')
    get_bytes = Path.read_bytes

    def fixture_bytes(path):
        if path == mission.HERE / 'release-sdk.js':
            path = runtime / 'discord-sdk' / 'embedded-app.js'
        return get_bytes(path)

    Path.read_bytes = fixture_bytes
mission.serve(service, 0, True, DiscordSessions(config, provider),
              bound_roster=True, campaign_registry=catalog, campaign_roles_only=True,
              campaign_bot_token=bot_token, handler_activity=handler_activity,
              maintenance=maintenance)
"""
    child = subprocess.Popen(
        [
            sys.executable,
            "-B",
            "-c",
            script,
            str(candidate),
            str(runtime),
            tester,
            "bot-handler" if bot_handler else "human-handler",
            "decisions" if decisions else "",
            "notices" if inbox else "",
            "local" if local else "",
            json.dumps(rolls) if rolls else "",
            "session-zero" if session_zero_setup else "",
            "introduction-ai" if introduction_ai else "",
            "bond-ai" if bond_ai else "",
            "assigned" if scene_ai == "assigned" else ("scene-ai" if scene_ai else ""),
            "scene-dms" if scene_dms else "",
            ordinary_handler or "",
            "maintenance-posts" if maintenance_posts else "",
        ],
        cwd=candidate,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    timeout = Timer(40, child.kill)
    timeout.start()
    try:
        line = child.stdout.readline()
        timeout.cancel()
        if not line:
            _, stderr = child.communicate(timeout=5)
            raise AssertionError(stderr.decode("utf-8", errors="replace"))
        yield json.loads(line)
    finally:
        timeout.cancel()
        try:
            child.communicate(timeout=15)
        except subprocess.TimeoutExpired:
            child.kill()
            child.communicate()


def test_role_authorized_pilot_files_its_profile_after_starting_status(tmp_path, monkeypatch):
    import mission_lab
    from campaign_registry import CampaignRegistry

    from girlframe.services.m2_state import load_state

    with role_activity(tmp_path, bot_handler=True) as host:
        runtime = tmp_path / "role-runtime"
        catalog = CampaignRegistry(
            runtime
            / "playtest-campaigns"
            / "discord-offline-single-role"
            / "managed-fixture.sqlite3"
        )
        first = catalog.bindings(CONFIG.client_id, CONFIG.guild_id)[0]
        monkeypatch.setattr(mission_lab, "RUNTIME", runtime)
        service = mission_lab.open_managed_campaign(first, initialize=False)
        try:
            with service.store.transaction() as connection:
                state = load_state(connection, service.store.campaign_id)
                state.order = int(CONFIG.invited_user_id), int(CONFIG.other_user_id)
                state.handler = int(first.handler_id)
                service.game.event(
                    connection,
                    int(first.handler_id),
                    "fixture-existing-order",
                    "synthetic.starting_status",
                    state,
                )
        finally:
            service.store.engine.dispose()
        nonce = request(host, "/api/discord/challenge", data={})["nonce"]
        token = request(
            host,
            "/api/discord/session",
            data={
                "code": "role-pilot",
                "nonce": nonce,
                "guild_id": CONFIG.guild_id,
            },
        )["session"]
        setup = "/api/player-setup"
        selection = "?campaign=" + first.id
        profile = request(host, setup + selection, token)
        assert profile["stage"] == "profile"
        request(
            host,
            setup + "/profile" + selection,
            token,
            {
                "revision": profile["revision"],
                "callsign": "HALCYON",
                "girl_playbook": "AM",
                "frame_playbook": "PROJECT ANKOU",
            },
        )
        reopened = request(host, setup + selection, token)
        assert reopened["callsign"] == "HALCYON"
        assert reopened["options"]["girl"] == "AM"
        assert reopened["options"]["frame"] == "PROJECT ANKOU"
        assert "Wing placement filed" in " ".join(reopened["bot_enrollment"]["notes"])


def test_actual_tester_id_enrolls_its_own_sheet_in_only_its_role_campaign(tmp_path):
    with role_activity(tmp_path) as host:
        assert request(host, "/api/activity/config")["director_trial"] is False

        def sign_in(code, status=HTTPStatus.OK, guild_id=CONFIG.guild_id):
            nonce = request(host, "/api/discord/challenge", data={})["nonce"]
            return request(
                host,
                "/api/discord/session",
                data={
                    "code": code,
                    "nonce": nonce,
                    "guild_id": guild_id,
                },
                status=status,
            )

        sign_in("unapproved", HTTPStatus.FORBIDDEN)
        first = sign_in("role-pilot", guild_id=None)
        assert first["discord_user_id"] == TESTER
        token = first["session"]
        options = request(host, "/api/campaigns", token)["campaigns"]
        assert [item["name"] for item in options] == ["Northern Reach"]
        campaign = options[0]["id"]
        initial = request(host, "/api/player-setup", token)
        assert initial["stage"] == "profile"
        assert initial["enrollment"]["owner_id"] == TESTER
        assert request(host, "/api/director-trial", token)["training_available"] is False
        request(
            host,
            f"/api/player-setup/profile?campaign={campaign}",
            token,
            {"revision": initial["revision"], "callsign": "TESTER ROLE"},
        )
        reopened = sign_in("role-pilot")["session"]
        own = request(host, f"/api/player-setup?campaign={campaign}", reopened)
        assert own["callsign"] == "TESTER ROLE"
        assert own["enrollment"]["owner_id"] == TESTER
        other = sign_in("invited")["session"]
        peer = request(host, f"/api/player-setup?campaign={campaign}", other)
        assert peer["enrollment"]["owner_id"] != TESTER
        assert peer.get("callsign") != "TESTER ROLE"
        second = next(
            item
            for item in request(host, "/api/campaigns", other)["campaigns"]
            if item["name"] == "Southern Signal"
        )
        request(
            host, "/api/player-setup?campaign=" + second["id"], token, status=HTTPStatus.FORBIDDEN
        )


def test_starting_scenario_and_pilot_profile_reopen_during_introduction(tmp_path):
    from test_facilitator_handler_sheet import prepare_handler_campaign
    from test_handler_pilot_view import login

    zero = "/api/campaign-opening/session-zero"
    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        owner, pilot = (login(host, code) for code in ("handler", "invited"))
        campaign = request(host, "/api/campaigns", owner)["campaigns"][0]["id"]
        query = "?campaign=" + campaign
        prepare_handler_campaign(host, owner, pilot, query)
        for viewer in (owner, pilot):
            review = request(host, zero + query, viewer)
            request(host, zero + "-attach" + query, viewer, {"revision": review["revision"]})
        review = request(host, zero + query, owner)
        scenario = {"scenario": "disaster_management", "high": ["rebellion"]}
        request(
            host,
            zero + "-plan" + query,
            owner,
            {
                key: review[key]
                for key in ("revision", "difficulty", "goals", "seats", "facilitator")
            }
            | {"starting_scenario": scenario},
        )
        review = request(host, zero + query, owner)
        assert not review["plan_approved"]
        request(
            host,
            zero + "-plan-vote" + query,
            owner,
            {"proposal": review["plan_proposal"], "approve": True},
        )
        review = request(host, zero + query, owner)
        request(
            host,
            zero + "-open" + query,
            owner,
            {"revision": review["revision"], "introduction": "Report to the briefing."},
        )

    with role_activity(tmp_path, bot_handler=True, session_zero_setup=True) as host:
        pilot = login(host, "invited")
        profile = request(host, "/api/player-setup" + query, pilot)
        assert profile["stage"] == "active" and profile["scene"] is None
        assert all(room["id"] != "relay" for room in profile["directory"]["rooms"])
        saved = request(host, zero + query, pilot)
        assert saved["opening"]["starting_scenario"] == scenario
        assert saved["starting_scenario"]["levels"] == {
            "void": "low",
            "rebellion": "high",
            "budget": "low",
        }
        assert saved["starting_scenario"]["filed"] and saved["starting_scenario"]["locked"]
