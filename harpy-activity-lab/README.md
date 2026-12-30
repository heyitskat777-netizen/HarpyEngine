# Local HarpyEngine Activity lab

## Character Sheets

**Character Sheets** opens the local creation editor and snapshot viewer. Pick a Girl and Frame, then add the starting Assets, descriptions, and playbook choices. A valid creation file can be exported before setup is complete. The editor preserves omitted and null notes on round trip. Choose **Replace or clear engine notes** to include notes in the export. Leaving that field empty explicitly clears existing engine notes on import.

Use **Open a HarpyEngine JSON file** to load a v1 creation draft for editing or a v1 read-only snapshot for viewing. Draft changes stay in the browser tab until exported. Snapshot printing downloads scriptless HTML that can be opened locally and printed or saved as PDF. Owner notes are excluded unless you opt to include them. Public snapshots show the public projection.

Import the draft through the authoritative HarpyEngine application's preview and confirmation flow once that application runs the v0.1.4 transfer commands. The Activity has no import endpoint, and its existing guided campaign onboarding is separate from the file editor. File exchange supplies no campaign consent, resources, or activation.

Choose JANUS in the Frame dropdown before re-exporting an older draft that uses a retired label. Existing campaign ledgers and their registry-bound approvals require a separate upgrade before use with the renamed catalog.

The catalog, schemas, codec, and declarations under `character-sheets/` come from v0.1.4, commit `fe47d7ef0b558a1106f5dc48b25c277aff5f875b`. To regenerate the committed CSP-safe validators with the existing Node dependencies, run `node harpy-activity-lab/character-sheets/build-validators.cjs` from the app directory. Run `node harpy-activity-lab/verify-character-files.cjs <package.zip>` for the focused browser and packaged-parser checks.

The integrated lab uses the engine and registry from the same checkout. It binds
to IPv4 loopback and uses synthetic SQLite data. From a trusted shell you can set
`HARPY_ACTIVITY_ENGINE_ROOT` to deliberately select a different full checkout
and `HARPY_ACTIVITY_RUNTIME_ROOT` to isolate the SDK and saved lab data. The
default runtime directory is `.sites-runtime/harpyengine-mission-lab`. The two
local launch links require separate browser profiles or contexts.

## Run

```sh
uv sync --locked --all-groups
npm ci --prefix harpy-activity-lab
node harpy-activity-lab/build-discord-sdk.cjs
uv run --no-sync python -B harpy-activity-lab/mission_lab.py --campaign mission-offer
```

Open the **Invited pilot** link printed by the server to see the mission. Open **Other pilot** to create a Mockingbird pilot with a JANUS Frame. Choose a callsign, appearances, Assets, a Void-altered Asset, an NPC Bond, and a starting Bond prompt. Accept the starting Bond from the invited account, then check for updates as the recruit, save the activation review, activate, and join **Relay operations**. The lab sets the synthetic Handler and starting Status order. Each account makes its own Bond decisions. The one-account DM mode also runs the Keep Your Head test below.

Reuse the same `--campaign` name to reopen the same saved campaign, or choose a new lowercase name to seed a fresh offer. Keep test launch links local to the machine.

## Verify

```powershell
node 'harpy-activity-lab/verify-mission.cjs'
```

The verifier uses the locked Playwright package. Pass a local Chromium path,
or install its Chromium build with
`npm exec --prefix harpy-activity-lab -- playwright-core install chromium`.
The browser exercises synthetic logins, not live Discord. The explicit
standalone and integration Python suites also run in the workflow's
`full_suite=true` mode with separate results and loopback-only transport.

## P2 assisted local trial

The trial keeps its own synthetic ledger and starts on IPv4 loopback using the
selected engine. For a historical ledger, intentionally select its reviewed
engine before opening it. Do not use the fixture to migrate a live ledger.

From the integrated checkout:

```sh
uv run --no-sync python -B harpy-activity-lab/mission_lab.py --p2-trial rehearsal --port 8799
```

Open the two pilot launch links and the **GM and Handler** link in separate browser profiles. In each profile, open **Training terminal** and give consent using invented dialogue only. Open the same trial name to resume after stopping the local process. Launch links are regenerated at startup and grant access to their named synthetic account.

1. From a pilot account, file a line of dialogue or a specific Play request. For example, `GM, I choose Keep Your Head to hold the calibration needle steady.` To actually roll, use the existing native Play controls in Relay operations and enter the exact same line.
2. From the facilitator account, use **Open private GM desk** to see requests and engine-proved outcome sources. Bind the original request to the native action once both exist. For Keep, provide the typed task frame in the private GM desk and file the proposed judgment for the original owner's review. Use the source packet and [engine player-test guide](../docs/P2_PLAYER_TEST_GUIDE.md) for the proposal format.
3. The assigned account opens **Review my assigned proposal** and explicitly confirms the intended effects. Use the normal Activity controls for other native choices. An approved GM readback appears only where the viewer can inspect the original action. **Review retained references** assigns source-backed knowledge to specific roles or retires it from prompts.
4. Test **Safety pause**, reopen the trial, and compare what each account can see. Record the Play or proposal ID and any missing or excessive intervention, unexpected disclosure, confusing choice, or lost state.

Run `node harpy-activity-lab/verify-mission.cjs --director-trial-check` from `app` for automated verification of the three local accounts, consent, private review, restart, and safety pause. The trial uses a deterministic local provider and manual structured proposals. Its participant links are for a facilitator operating locally. Connected Discord P2, live data capture, real-model quality, and human acceptance are tracked separately.

### Private Discord P2 trial

`./start-unattended.ps1 -ValidateOnly -P2Trial rehearsal` checks the saved OAuth secret and the named two-pilot and Handler roster. `./start-unattended.ps1 -P2Trial rehearsal` runs the Discord P2 adapter on `127.0.0.1:8798`. The launcher uses the existing OAuth configuration. It skips the command listener and the ordinary campaign registry.

The trial's separate ledger binds the three fictional seats to the original verified Discord accounts. Each named account must pass the existing private-server membership check. The Handler seat also runs the private GM desk for this trial. Reuse the same trial name and roster to recover choices. A changed roster requires a new trial name. Existing Girl or Frame roles continue to apply to the ordinary Activity. The P2 trial uses the explicit named roster.

To run an in-Discord test, the unpublished development Activity's proxy must reach the P2 listener during the session. On launch, each tester signs in under their own Discord account and opens **Training terminal**. Use invented dialogue and the workflow above. A reopening uses a new OAuth session and the same saved seat. The existing Activity's normal origin and campaign listener can be kept separate.

Run `node harpy-activity-lab/verify-mission.cjs --director-discord-check` for the automated Discord iframe and OAuth simulation. It uses the actual Activity server and HarpyEngine store to verify the two pilots, Handler, private GM review, and pending and answered choices across a restart. A live OAuth exchange and Discord client launch need the configured testers to open the unpublished Activity.

## Private Discord build

Discord mode uses the Embedded App SDK to sign users in with `identify` and `guilds.members.read`. The lab verifies test guild membership and reads the user's roles once per sign-in. The Activity session lasts up to one hour or until the Discord OAuth credential expires, whichever comes first. An already open session can retain its prior Discord clearance until it expires. A new sign-in uses the current membership and roles. When accessing campaign records, the Activity still checks the session, current campaign binding, active HarpyEngine membership, and applicable ownership and action rules locally. The required Discord account maps to the invited pilot in the synthetic campaign. An optional second account can test the recruit flow, character creation, and independent Bond consent.

Build the browser SDK from the app directory.

```powershell
npm install --prefix '.sites-runtime/harpyengine-mission-lab/discord-sdk' --no-save --no-package-lock --ignore-scripts '@discord/embedded-app-sdk@2.5.0'
node 'harpy-activity-lab/build-discord-sdk.cjs'
```

In the Discord Developer Portal, open the application that owns the Activity. Under **Activities → Settings**, enable Activities and choose the test platform. Under **OAuth2 → Redirects**, add `https://127.0.0.1` for Embedded App SDK sign-in. The test account needs access to the unpublished Activity as the app owner or a member of the owning developer team. It also needs to belong to the private test server. [Discord Activity setup](https://docs.discord.com/developers/activities/building-an-activity)

Map prefix `/` to the HTTPS tunnel hostname that forwards to `127.0.0.1:8799`. Enter the hostname only and leave Application URL Override off. [Discord local development](https://docs.discord.com/developers/activities/development-guides/local-development)

Set these process environment variables in the shell that starts the lab. Enter the development client secret locally with a masked prompt. Keep it out of the HTML, chat, and command history.

```powershell
$env:GIRLFRAME_ACTIVITY_DISCORD_CLIENT_ID = '<development application ID>'
$env:GIRLFRAME_ACTIVITY_DISCORD_GUILD_ID = '<private test server ID>'
$env:GIRLFRAME_ACTIVITY_DISCORD_INVITED_USER_ID = '<invited test account ID>'
# Optional for the recruit test: $env:GIRLFRAME_ACTIVITY_DISCORD_OTHER_USER_ID = '<second test account ID>'
$discordSecret = Read-Host 'Development Discord client secret' -AsSecureString
$env:GIRLFRAME_ACTIVITY_DISCORD_CLIENT_SECRET = [System.Net.NetworkCredential]::new('', $discordSecret).Password
$engineLab = Resolve-Path '.sites-runtime/harpyengine-mission-lab/HarpyEngine-playtest'
& "$engineLab/.venv/Scripts/python.exe" -B 'harpy-activity-lab/mission_lab.py' --discord --campaign discord-private
```

Launch the Activity from the Discord Developer Activity Shelf in the test server. Sign in with the invited account, accept the offer, close the Activity, and reopen it. It should display **Response saved · Accepted**. If a second account is configured, sign in with it and follow the character setup above. Its mission list should be empty. To confirm the saved event count, run the same Python command with `--audit` in another shell. The non-invited direct-submit and same-key retry checks are scripted below.

```powershell
node 'harpy-activity-lab/verify-mission.cjs' --discord-offline
```

The offline test uses stand-ins for Discord and its SDK handshake, with the real HTTP adapter, HarpyEngine mission service, and SQLite database. It checks both identities, exact retry, changed and stale retries, reopening the iframe, and restart persistence. Launch, OAuth consent, private app visibility, and proxy behavior still need a Discord client test with the development application configured. The lab does not use the live bot or campaign database.

### One-account DM test

For an unpublished Activity already configured to launch from a DM, add `--allow-dm` to the lab command above, or pass `-AllowDm` to the masked-prompt launcher under `.sites-runtime/harpyengine-mission-lab/tools/start-private-lab.ps1`. Use the same `discord-private` campaign name to reopen an existing receipt. DM sign-in still requires the configured account and active membership in the private test server. A launch from another server remains unavailable.

For the one-account launcher, pass `-RememberSettings` to save the test account and encrypt the Client Secret with Windows user encryption in `%LOCALAPPDATA%\HarpyEngineActivityLab`. Future one-account launches for the same application and private server reuse those settings under the same Windows profile. Run the launcher with `-ForgetSavedSettings` to remove that saved entry.

For a private roster, run `start-unattended.ps1 -SaveRoster -FirstPilotId <id> -SecondPilotId <id> -HandlerId <id>` under the same Windows profile. The startup task uses the saved secret and a separate `discord-private-roster` campaign. Each approved pilot starts in native HarpyEngine creation and owns its own sheet under its verified Discord ID. Both pilots save a callsign before proposing a starting Bond. After accepting the proposal, the receiving pilot selects **Use as starting Bond** in the Inbox, and each pilot saves their own activation review. The guided playtest uses MOCKINGBIRD / JANUS.

The appointed Handler signs in to Communications and their assigned scene decisions. The roster campaign uses its own scenes and sheets. The synthetic Battlefield drill belongs to the one-account and fixed-fixture lab modes.

In the private roster Activity, the Handler opens **Battlefield**, files the campaign map if needed, and reviews starting positions. Each pilot selects **Enter Battlefield** and proposes the position of their own activated sheet. The Handler then selects **Start turns**. Turns start in cadre order and persist in the same HarpyEngine campaign ledger as movement and Plays. Each pilot ends their own turn. An unresolved Play keeps its assigned responses available to their owners, including the Handler, and holds the turn.

Before starting turns, the Handler can use **Enemy deployment** to introduce an opposing guard NPC or add an existing visible, mapped NPC or Gorgon they control. Enemy turns follow the pilots and give the Handler **Move enemy** and **End turn**. A pilot in their own occupied Frame can select **Voluntary Core exposure** on their turn. HarpyEngine determines when the exposed Frame becomes an eligible **Go for the Core** target. Mixed casts expose the Activity's actor-aware Plays.

**Campaign Roster** lists bound members even when they are away or have enrollment pending. Online presence reflects a recent check-in from a visible Activity session. Campaign access uses Discord sign-in and the saved tester settings. Invitation codes apply to scenes.

The approved facilitator can open **Campaign Dossiers** for the selected campaign. Search by name, Girl, Frame, or job, or filter by record type. Pilot records respect their sheet's sharing settings. The campaign cast includes NPCs, Harpies, Gorgons, and the current Handler when they have a canonical record. Dossiers are read-only.

When HarpyEngine is on duty, open **Facilitator → Handler character sheet** to load an editable profile or start with **Custom**. File the draft with its starting relationships and send them to the assigned owners. Each owner answers from **Inbox → Assigned to you**. Synchronize the Handler sheet to see the replies and activate it once HarpyEngine clears the starting requirements. The facilitator can update the active Handler's private roleplay notes from the same sheet.

Run `node harpy-activity-lab/verify-mission.cjs --private-battlefield-check --tactical-tier=mid` for the isolated two-pilot and Handler check, including restart recovery.

Run `node harpy-activity-lab/verify-mission.cjs --bound-roster-check` from `app` for the isolated browser and engine scenario. Real Discord testers still need application test access and active membership in the configured test server.

### Bot-managed campaigns

For the existing private HarpyEngine application on Windows, run `./start-campaign-setup.ps1` once from the same Windows profile as the Activity task. Enter the bot token in the masked prompt. The launcher verifies the application, encrypts the token with Windows user protection, and restarts the existing private Activity task. On subsequent starts the task runs the command listener inside the Activity web process. Discord sign-in uses the separately stored OAuth client secret.

The setup bot registers `/discord-setup` and `/activity-campaign create`, `help`, and
`launch` for the configured guild. Invite HarpyEngine as a server-installed bot
with application commands, **Manage Channels**, **Manage Roles**, **View Channels**,
**Send Messages**, and **Read Message History**. Administrator is not needed. The
In single-server mode, the Activity host must already be configured for that
Discord server. For shared hosting, use the multi-server mode below. A configured
host with a setup-bot token can start before the first binding. It does not seed a
default campaign and can open the first real binding without restarting.

1. The server owner runs `/discord-setup name:<campaign name>`. It makes a welcome
   room with instructions in its topic, a private campaign text channel, and an
   access-only Discord role. Server administrators retain Discord's usual access.
   To reuse a role, choose it in the optional `role` field. It must be unprivileged
   and below the bot's highest role. Do not choose a role that grants unrelated access.
2. Use the private member picker to assign the role to everyone who should enter,
   including the owner and the Handler. Selecting an already-enrolled member does
   not grant it again. Run the same setup name to resume after a timeout or to
   add more members. A second campaign gets its own role and channel, and shares
   the welcome room. Setup does not take over rooms or roles by name.
3. Run `/activity-campaign create` with that name, role and campaign channel.
   Optionally choose a Handler and a Facilitator separately. The Handler defaults
   to the owner; the Facilitator does not. Pick a human who already has the
   campaign role. This appoints the initial Facilitator without granting a
   Discord role or approving Session Zero.
   Reuse the same name and bound channel to update the campaign in place. Its ID
   and history stay the same. Omit Handler or Facilitator to keep that assignment.
   The role is the access gate; changing it does not change Discord memberships
   or channel permissions. If the update is interrupted, rerun it with exactly
   the same options to finish; access stays closed until the binding verifies.
   After setup or play has begun, use the reviewed
   in-Activity workflows rather than replacing protected appointments here.
   An administrator
   who does not own the server cannot run setup or bind a campaign. Existing servers
   with the right channels and roles can still use `create` directly.

The bot initializes a separate HarpyEngine store and saves the channel and role binding in `.sites-runtime/harpyengine-mission-lab/activity-campaigns.sqlite3` by default. From the bound channel, a member with that role can type `/activity-campaign launch` to open HarpyEngine. The Activity uses the roles verified at sign-in to preselect the channel's campaign. Users with access to multiple campaigns can use **Switch campaign** in the header. The existing private test campaign remains available under its existing tester settings.

In Campaign Setup, the initial **Handler proposal** is approved or withdrawn
only by the campaign's named Facilitator, including when that person is the
proposed Handler. The owner can select a Facilitator by rerunning
`/activity-campaign create` with the existing campaign name, role, and bound
channel. A plan nomination or Discord role is not this appointment. Unopened
campaigns with only old group votes need the named Facilitator to approve
the current proposal once. An open campaign does not need to repeat it.

To change the Handler without recreating a campaign, use the private
[pre-opening Handler transfer review](../docs/ACTIVITY_PREZERO_HANDLER_TRANSFER.md).

The Windows Activity task also enables the DM version of `/activity-campaign launch`. The DM command is available in the bot's own DMs and, with Discord User Install configured and the app installed to the user, in other private chats. After sign-in, HarpyEngine opens the only role-bound campaign the member can access or shows **Choose a campaign** when several are available.

Open **Safety** in the Activity header or **Campaign safety** in the enrollment window. It works before character creation and without joining a scene. It pauses the same campaign as the scene safety controls. Anyone signed into that campaign can pause without a reason, and each person can clear only their own pause. If the Activity cannot confirm a pause, stop play and tell the group out of character.

Discord DM notifications use the bot's own Discord requests. Before sending a queued notice, the bot checks that the recipient still holds the campaign role. Checking the Activity Inbox uses the signed-in Activity session.
The bot records the Discord message reference for pending Inbox decisions and clears that reminder once the decision closes. The Activity keeps the underlying Inbox and delivery records.

HarpyEngine checks for a daily digest at 6 PM in the campaign's IANA time zone
(America/Chicago by default), with a 15-minute delivery window. The digest covers
eligible new dialogue or visible native roll receipts from another player or
the assigned Handler. A mission, Play, or Battlefield decision can prompt another
daily reminder while it still needs the recipient's response. Reading a scene
or simply belonging to it does not create an obligation. Explicit invitations
and newly actionable decisions still use their immediate notices.

The bot sends a generic digest without campaign names, scene details, or
participant names. Facilitators can pause it or change the time zone from
**Facilitator → Scene notifications**. Existing opt-outs carry over.

### Returning to a scene

In Shift Handover, open the first unread entry. **Mark this entry read** saves that
entry and focuses the next one. Opening a scene alone keeps the unread position.
A failed save leaves the entry available for retry. A long backlog starts at the
oldest unread entry in a page of up to 75, even if newer posts have arrived.
Dialogue progress in managed
campaigns follows the account. Play receipt markers remain local to the mailbox.
A Discord alert marked **Accepted by Discord** has a transport receipt. Device
notifications and reading are unknown.

Ordinary dialogue can contain 1,200 characters. Automatic replies accept up to
1,000 after trimming. The composer warns about a longer post and the filing
receipt confirms that it did not queue an automatic response. A draft over the
posting limit remains available for editing without truncating a paste.

In an eligible shared scene, begin a question with the Pilot's callsign or
**Handler,**. Open **AI replies** to see your pending questions, a deliberate
wait or an uncertain response. A reply to someone else cannot answer your
question. A question in a verified AI reply is offered to the original speaker.
An unknown @address or conflicting names hold an AI turn. Dismiss the notice or
start a fresh post with one listener. The original post stays in its scene.
To continue after an interruption, review the quoted context and add new words.
Sending is a new public post in that scene. Nothing is resent on reconnect.
The same cast must still have access for a question to follow you to another
scene. The relay stays separate. Dismissing a question affects only your list.
It does not make an agreement or resolve a Play.

The Mission Desk distinguishes accepting an offer from dispatch. The Handler
can see what is blocking the next action and open their own assigned work.
Campaign Setup shows when a single introductory scene still needs closure or
private bible review. Earlier campaigns retain their day-based introduction.

In the **Cadre introduction**, a facilitator who belongs to the approved group and has joined the room can use **Impersonate** to file dialogue for the current AI Handler. The transcript shows the Handler's name and credits the facilitator who filed the line.

Run `node harpy-activity-lab/verify-mission.cjs --campaign-switch-check` to switch between two active sheets in separate role-bound campaigns.
Run `node harpy-activity-lab/verify-mission.cjs --campaign-dm-check` to check both DM selection paths with synthetic accounts.

#### One Activity for several Discord servers

Use the same Discord application, bot token, OAuth client secret, and Activity URL
mapping for every server. Once the host is running with
`mission_lab.py --discord --bound-roster --multi-server --allow-dm`, invite that
application's bot to each server with Guild Install and the setup permissions
above. The owner in each server can run the same `/discord-setup` and
`/activity-campaign create` commands. Registering the global entry points may
take time to propagate in Discord. Inviting alone does not create campaigns.

For separate AI settings and shared host limits across campaigns, see
[AI setup for multiple Discord campaigns](../docs/ACTIVITY_MULTI_CAMPAIGN_AI.md).

Use the **same runtime directory and configured home guild ID** when upgrading an
existing installation. Keeping the home ID retains the existing Inbox outbox and
its saved delivery references. New servers don't need launcher changes, and a new
multi-server installation without a home guild can leave the ID unset. Existing
campaign bindings, separate campaign databases and campaign UUIDs are unchanged.
Without `--multi-server`, command registration and sign-in remain single-server.

For bot-driven role changes, enable **Server Members Intent** in the Discord
Developer Portal and set `GIRLFRAME_ACTIVITY_DISCORD_MEMBER_EVENTS=1` for the
managed Activity process. While the bot has a current Gateway connection for a
server, the Activity reuses a verified membership result through the signed-in
session's expiry. The session lasts up to one hour. Member changes clear that
person's result, and role deletion clears the server's results. A disconnect
clears the results and restores on-demand checks with the 20-second cache. If
Discord rejects the intent, the bot reconnects without it and the Activity uses
on-demand checks.

Before enabling member events on the live host, rehearse in a disposable
campaign with a test pilot in desktop and mobile Activity views. Type a draft,
remove the pilot's campaign role, and trigger a campaign request. Both views
should close the campaign and offer the authorized campaign picker. Restore the
role, select Recheck campaign access, and reopen the campaign to verify the
local draft. Repeat with the bot disconnected to exercise on-demand role checks.
Host warnings identify the Activity action and distinguish a fresh Discord HTTP
429 from an existing cooldown.

Multi-server registration does not bulk sync or retire guild commands.

A launch from a guild only lists campaigns in that guild. A private launch
requests the additional Discord `guilds` scope so the Activity can find the
caller's servers, intersect them with its own bindings, and verify the caller's
roles separately in each. Eligibility isn't taken from the launch URL or a role
in another server. The private campaign picker shows server labels alongside
campaign names. Multi-server role checks are cached for up to 20 seconds per
session and guild. DM reminders verify the recipient's role at send time. They
include the campaign name and a request type. A Comms reminder may also use the
saved sender label, but does not include the private communication or its subject.

For a first rollout, inventory the app's guild and global command registrations,
keep the current runtime and home guild ID, and verify the exact release with
two disposable guilds. For rollback, stop the multi-server listener and return
to the verified home-guild launcher without changing the runtime directory.
If DM launch was enabled before, the single-server listener restores its
DM-only global `/activity-campaign` group. Using the same verified bot
credential, remove only the new **global** `/discord-setup` registration by
command ID. If no global `/activity-campaign` existed before the rollout,
remove that new global registration as well. Leave guild registrations,
campaign databases, and Inbox history in place. Campaigns in other guilds stay
saved and are unavailable until shared hosting resumes.

#### Retire the old Discord command menu

Updating the code does not remove commands already registered with Discord. On the host, use the same checked-out Python environment and supply the existing setup bot credential through the host's usual secret loader. Inspect the installed command names without registering or deleting anything.

```text
python harpy-activity-lab/campaign_bot.py --application-id APP_ID --guild-id GUILD_ID --list-commands
```

1. Start the updated Activity listener normally and verify `/discord-setup` and the `/activity-campaign` group. Confirm Help, launch from the bound channel, and any DM or global launch path the group uses. Check that each of two members can pause and clear their own pause from the Activity header, even without a scene.
2. Verify existing campaign access, pending choices and receipts using the same store. Binding a brand-new campaign is not a migration. Preserve required workflows that are not exposed by the Activity, such as authoritative character file exchange, shelving intake, legacy ledger lookup, and any enabled specialist work. Resolve those paths before removing shortcuts the players still need. Stop any old listener that still syncs the legacy gameplay menu.
3. Set `GIRLFRAME_ACTIVITY_RETIRE_LEGACY_COMMANDS=1` in the managed Activity process for a controlled restart. This is read by the same process that uses `GIRLFRAME_ACTIVITY_SETUP_BOT_TOKEN`. For a standalone command listener, `--retire-legacy-commands` opts into the same behavior. The listener installs the Activity entry points first, then deletes only the named legacy **guild slash** entries for this application and guild. If `/discord-setup` cannot register, cleanup is skipped without stopping the existing launch and Inbox workers. Cleanup does not run a bulk sync, remove global launch, delete context-menu commands, change the campaign database, or turn off gameplay and Inbox workers.
4. Re-run `--list-commands` to check removal and try Help and launch again. Remove the opt-in flag to avoid repeating cleanup on later starts. The flag does not restore removed registrations. If rollback is necessary, the prior host runtime can re-register the previous menu using its original configuration. Keep and reuse the original campaign store.

### Foundation interface

**Scenes** lists rooms by location and offers **My scenes** for rooms you have joined. **Start scene** creates a local staging room. The Relay operations room uses the HarpyEngine scene. Joined pilots can add dialogue or narration to a saved transcript. The Inbox shows mission responses, starting Bond actions, and completed Play updates from any folder.

The transcript opens at the latest message, with the composer and Scene Plays below it. In the composer, `/play` jumps to the current room's Plays and `/play Keep Your Head` opens that Play. Created rooms get a HarpyEngine scene when a member first enters for Plays.

Select a card in **Pilot Profile → Sheet Plays** to choose an eligible scene, including joined created rooms. Use **Enter scene and open Play** to register for Plays in a new ordinary scene. You can keep ordinary scenes open in parallel. A pending Play blocks other Plays in its own scene, and its decisions and receipts stay with that scene. Explicitly cast roles still follow HarpyEngine's cast rules. A Battlefield selection opens the corresponding control in the separate drill when HarpyEngine lists it as ready. The roll still requires submission from the Play form.

The picker shows each scene's current blockers. If a Play needs another pilot, the scene host can open its binding-code invite right from that row. After the other pilot redeems the code and enters the scene for Plays, use **Refresh scene availability**.

**Communications** lists active characters. Direct messages stay in the isolated Activity database and appear in the recipient’s Inbox after a refresh. Pair histories are visible to the two participants, and the Foundation monitoring notice is in-world copy. To enable human Handler replies, set `GIRLFRAME_ACTIVITY_DISCORD_HANDLER_USER_ID` in the lab process to a separate approved Discord account in the test server. That login is scoped to Communications.

The native relay scene offers Keep Your Head, Check Sensors, Engage, and Flirt, with follow-through shown when assigned. Check Sensors and Engage run their base scene procedures. Tactical Engage uses the separate Battlefield drill. Flirt requires another active pilot in the same relay scene. The Test Handler controls stand in for the Handler’s scene choices. Each pilot can set or clear its own safety pause.

Run `verify-mission.cjs --discord-offline --communications-check --relay-plays-check` to verify private messages and the native relay flow with separate test accounts. Add `--relay-tier=high` to exercise the high-roll Tag branch.

**Invite to campaign** and **Invite to room** issue a binding code valid for 24 hours. An eligible test account can redeem it with **Join by binding code**. The first recipient is bound to the code. Discord sign-in and the configured test roster still apply. In a server channel, **Discord invite** opens Discord's own Activity invite dialog. In a DM, copy the binding code to share it manually. [Discord invite behavior](https://docs.discord.com/developers/activities/development-guides/user-actions#open-invite-dialog)

The portrait-free Pilot Profile, Cadre Status, and Frame Status folders link back to the scene or file that opened them. Pilot Profile reads HarpyEngine's current sheet and shows the pilot's Sheet Plays. The owner can see private Identities and playbook changes. Other viewers see public playbook references. A pilot can change the Activity description for its own Frame assets. Damage and Void exposure come from HarpyEngine. Discord sign-in opens a Foundation terminal panel that reports the authorization status.

In the one-account DM lab, **Battlefield** opens a separate HarpyEngine campaign for the relay perimeter drill. **Play** lists currently launchable Plays for the controlled pilot, with a character picker and expandable sheet reference. **Move**, **Engage**, **Check Sensors**, **Keep Your Head**, **All-Out Assault**, and **Go for the Core** use HarpyEngine's movement or Play services.

Use **Expose Core** to let the drill opponent willingly expose its Core through HarpyEngine. The engine determines who can be targeted and which Assets can strike. The test Handler must confirm the opening and reach for an Assault or Core strike. Core rolls use the engine's current Heat options and its intact-Asset penalty. HarpyEngine supplies the defender's counters and damage or final Handler choices. The drill supports Keep Your Head as a nested counter Play.

**Receive Orders** appears for the pilot who has a pending HarpyEngine order. Following it records a response without rolling. Choosing Disobey opens **Disobey Orders** for that same pilot and order. HarpyEngine validates the refusal, rolls it, and supplies the remaining pilot, Handler, and follower choices. **Test Handler · Issue drill order** creates a real order in the isolated drill for the signed-in pilot.

The two-account Discord lab opens a separate shared Battlefield. **Flirt** lists the other eligible pilot in the HarpyEngine scene. Each participant signs in as its own approved Discord account. The target can reopen Battlefield or use **Check for updates** to pick up its choice. The initiating account cannot submit the target's answer, return question, or follow-up choices. The shared lab uses its own drill sheets. To verify the flow offline, use `--discord-offline --flirt-check --tactical-tier=mid` with `verify-mission.cjs`. Low and high tiers can be tested with the same command.

**Put Someone Beneath You** also uses the shared two-account lab. The native outcome determines who chooses effects. The affected pilot supplies its own private Bond or Asset choice, and a pinned pilot can narrate a response or start Keep Your Head. Assigned minor Punishment can be applied by its HarpyEngine owner. Run `--discord-offline --beneath-check --tactical-tier=high` for the pin scenario. Use `--beneath-extra=punish` or `--beneath-extra=lock_tag` for the other high-roll branches.

If the confrontation damages the original pilot's last usable Frame Asset, **Required Defeat** opens in Battlefield for that pilot. HarpyEngine saves the roll using the remaining undamaged Girl Assets and assigns the consequences to that pilot, any optional Tag to the chosen pilot, and a ruinous alternative to the Handler. In the shared lab the synthetic Handler acts through the initiator's existing test controls. Only the affected pilot can accept or decline the saved offer. The original confrontation and Defeat receipts stay in Battlefield history. Run `--discord-offline --beneath-check --tactical-tier=low --defeat-case=mid` to verify the cockpit escape. Use `high`, `low`, or `death` to verify the Tag gift, Handler negotiation, or career archive.

The one-account fixture lets the signed-in tester act as pilot, test Handler, and drill opponent for its tactical tests. Flirt requires the separate two-account fixture. An owned Flirt follow-through appears in **Play**, and HarpyEngine applies the Bond change after the other player confirms it. Required Handler grants support **Brief**, **Escalate**, and **Place an Expectation**. The lab can record concrete ordinary collateral and show saved outcomes under **Past Battlefield Plays**. **Living Battery** appears for a JANUS pilot with an eligible reviewed neural connection.

See the [Activity coverage audit](ACTIVITY-COVERAGE.md) for the remaining basic Plays, Playbook actions, and continuations.

```powershell
node 'harpy-activity-lab/verify-mission.cjs' --discord-offline-dm
```

In **Scenes → Relay operations → Keep your head**, describe what the pilot is trying to endure and click **Roll Keep Your Head** to start the Play. This test uses zero Heat. Pass the Tag window for the pilot and separately for the synthetic Handler. Record the engine’s pilot choice, then enter the test Handler’s ruling. The result shows the original dice, total, traits, and ruling. Reopen the Activity and sign in to see the same result.

The one-account verifier simulates a Discord Activity launch with no server ID. It uses the real HarpyEngine worker and a local delivery adapter. It checks that the original Keep Your Head ruling and roll, mission receipt, moved position, and Battlefield Play results survive reopening and a lab restart. Use `--tactical-tier=low --core-case=low`, `--tactical-tier=high --core-case=mid`, or `--tactical-tier=high --core-case=high` to cover the Core branches. The high Core case seeds Heat only in the offline fixture. Use `--order-check --tactical-tier=low`, `mid`, or `high` to exercise following an order and that tier's refusal.
