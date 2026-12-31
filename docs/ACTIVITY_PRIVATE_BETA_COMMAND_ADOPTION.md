# Private beta: adopt one existing Activity launch command

HarpyEngine's optional private beta mode uses the same `mission_lab.py`,
`SetupBot`, Discord SDK command tree, and native launch handler as the normal
Activity. It does not run another bot implementation. Normal startup and command
registration are unchanged when the option is omitted.

Use `--private-beta-launch PRIVATE_PROFILE` only with a verified installed
release, an existing bound registry, and `--discord --bound-roster --no-inbox-dms`
on a beta loopback port. Do not pass `--pilot-worker`, `--allow-dm`,
`--multi-server`, or command retirement. The normal private launcher still
supplies the separate OAuth and bot credentials. This profile contains **no
credentials**. It is deployment state, not something to commit.

The owner-controlled JSON profile has these keys:

- `deployment` must be `private-beta`, `machine` is the exact uppercase host,
  `candidate` is the installed build SHA, `runtime` its absolute private runtime,
  and `port` the matching private loopback port (not the normal launcher default).
- `app`, `guild`, `channel`, `owner`, `role`, and `command` pin the separately
  authorized private identities and existing guild slash command.
- `host` and the absolute `edge` directory pin the existing dedicated beta edge.
- `paths` is required and has no defaults. It contains distinct simple
  basenames for `permit` and `journal` under the profile directory, `edge_lock`
  under the edge directory, and `private_ready`, `public_ready`, `closed`, and
  `stop` under a run directory. `run_prefix` is the run directory name prefix,
  followed by a decimal sequence. Configure these names to match the existing
  private edge and journal. Do not reset the journal on promotion or copy live
  state. Store control and edge receipts in owner-controlled directories.

The native bot verifies application and guild scope, the private General binding,
owner and zero-permission tester role, and the exact registered launch-only
command. It performs read-only Discord metadata requests at identification and
when requalifying a recovered session. It never registers, syncs, deletes, or
updates a command in this mode. The public Entry Point, if separately enabled for
the private app, is not edited or adopted as a bot command.

The command passes through ordinary Discord parsing before beta-only admission.
The same native launch callback is used for an absent or explicitly empty leaf
options list. No native callback is invoked unless the authorized owner and
tester role, app/guild/channel, command identity, current registry binding and
a valid one-use public-preview permit all match. The matching listener lock,
ready receipt and absence of a stop/closed receipt are checked at admission and
again before response. A durable reservation is made before the one allowed
type-12 response, and an uncertain response is never replayed. Denied or stale
requests send no fallback response. This option only accepts the existing
bounded validation policy, not standing public exposure.

Offline certification tests must use disposable stores, synthetic credentials
or fake Discord HTTP methods, and no Sol traffic. It does not qualify a real
Discord launch, rejoin, or an unattended deployment. Do not run this profile
alongside the superseded private beta gateway or point it at a live task, data
path, bot credential, app or route.

## Native presence and credential qualification

For this profile, the dedicated edge preserves only validated native document
and Discord instance headers on the scoped sign-in, protected reads, and
authenticated POST /api/activity/presence. It never forwards arbitrary identity
headers, model routes, or room writes. The private native server binds a view
only after a successful exact-guild sign-in and the pinned tester role, and
requires the same owner, document and Discord instance for a heartbeat or
explicit departure. Rejoining or hiding the frame is not a leave. A removed
role is subject to the ordinary fresh-membership check/cache window; no new
session can be issued without role verification.

The owner-side Windows startup preflight is
harpy-activity-lab/windows/Invoke-PrivateBetaCredentialPreflight.ps1
-Mode ReadOnlyRegistration. Use only from the verified installed release and
normal approved private preflight context, with the private profile, verified
beta venv, exact beta runtime root, and an explicit owner-only JSON file
passed as `-OwnerReferences`. Do not package this file. Its only allowed keys
are `oauth_reference`, `bot_reference`, `oauth_owner_receipt`,
`bot_owner_receipt`, `runtime_receipt`, `application_receipt`, and
`registration_receipt`. Each value must be a distinct canonical absolute file
inside the beta root. There are no implicit vault locations. The wrapper
checks the profile, reference map, and credential ACLs and owner receipts,
requires the permit and public listener lock absent, and validates distinct
DPAPI purposes. The OAuth credential is locally format-validated and wiped,
never transmitted. The bot credential may authenticate just the seven fixed
Discord metadata GETs under the same native adoption verifier. No Gateway,
OAuth exchange, command registration, response, or state mutation is part of
this check. The only output is PASS or a fixed refusal code. Even a future
PASS will not qualify the separately gated Discord launch or rejoin.