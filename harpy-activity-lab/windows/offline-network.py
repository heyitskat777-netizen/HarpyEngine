"""Allow only local socket connections in synthetic Activity test processes."""

import ipaddress
import os
import socket

if os.environ.get("HARPY_ACTIVITY_LOOPBACK_ONLY") == "1":

    def require_loopback(host):
        if isinstance(host, bytes):
            host = host.decode()
        if host == "localhost":
            return
        try:
            if ipaddress.ip_address(host).is_loopback:
                return
        except (TypeError, ValueError):
            pass
        raise AssertionError("Only loopback traffic is allowed in offline Activity tests.")

    def restrict_connect(original):
        def guarded(sock, address):
            if sock.family in (socket.AF_INET, socket.AF_INET6):
                require_loopback(address[0])
            return original(sock, address)

        return guarded

    original_getaddrinfo = socket.getaddrinfo

    def guarded_getaddrinfo(host, *args, **kwargs):
        if host is not None:
            require_loopback(host)
        return original_getaddrinfo(host, *args, **kwargs)

    socket.getaddrinfo = guarded_getaddrinfo
    socket.socket.connect = restrict_connect(socket.socket.connect)
    socket.socket.connect_ex = restrict_connect(socket.socket.connect_ex)

    # This file is installed only as sitecustomize in the disposable runner.
    # Production launchers never load these synthetic transport boundaries.
    import json
    import subprocess
    import sys
    from contextlib import nullcontext
    from pathlib import Path

    control = Path(__file__).resolve().parents[1]
    if (control / "fixture-ci.json").is_file():
        real_check_output = subprocess.check_output

        def mocked_gh(args, *rest, **kwargs):
            if isinstance(args, list) and args[:2] == ["gh", "api"]:
                path = args[2]
                fixture = json.loads((control / "fixture-ci.json").read_bytes())
                if path.endswith("/zip"):
                    return (control / "fixture-artifact.zip").read_bytes()
                return json.dumps(fixture[path]).encode()
            return real_check_output(args, *rest, **kwargs)

        subprocess.check_output = mocked_gh

    if os.getenv("HARPY_REHEARSAL_DISCORD") == "1":
        here = Path(os.environ["HARPY_ACTIVITY_RELEASE_ROOT"])
        sys.path[:0] = [str(here / "harpy-activity-lab"), str(here / "src")]
        import activity_participants
        import campaign_bot
        import discord_session

        synthetic_account = "100000000000000003"
        guilds = {
            "100000000000000002": "100000000000000004",
            "100000000000000012": "100000000000000014",
        }

        def discord_request(path, *, token=None, form=None):
            if path == "/oauth2/token" and form and form["code"] == "synthetic-activity":
                return {
                    "access_token": "synthetic-session",
                    "expires_in": 3600,
                    "scope": "identify guilds.members.read guilds",
                }
            assert token == "synthetic-session"
            if path == "/users/@me":
                return {"id": synthetic_account}
            if path == discord_session.GUILDS_PATH:
                return [
                    {"id": guild, "name": f"Synthetic server {i}"}
                    for i, guild in enumerate(guilds, 1)
                ]
            for guild, role in guilds.items():
                if path == f"/users/@me/guilds/{guild}/member":
                    return {"user": {"id": synthetic_account}, "roles": [role], "pending": False}
            raise AssertionError("Unexpected synthetic OAuth request.")

        default_sessions = discord_session.DiscordSessions.__init__

        def mocked_sessions(self, config):
            default_sessions(self, config, discord_request)

        def participants(application, token, instance):
            assert application == "100000000000000001" and token == "synthetic-bot-fixture"
            return json.loads((control / "fixture-discord.json").read_bytes()).get(instance)

        discord_session.DiscordSessions.__init__ = mocked_sessions
        campaign_bot.serve_commands = lambda *args, **kwargs: nullcontext()
        activity_participants.discord_occupied = participants
