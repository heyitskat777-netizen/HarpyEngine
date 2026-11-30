"""Discord observations can veto an update, never retire a host view."""

import json
import re
import sqlite3
from http.client import HTTPException, HTTPSConnection
from threading import Event, Thread

from activity_maintenance import DISCORD_INSTANCE, MaintenanceError

SNOWFLAKE = re.compile(r"[0-9]{17,20}", re.ASCII)


def discord_occupied(application: str, bot_token: str, instance: str) -> bool | None:
    if not SNOWFLAKE.fullmatch(application) or not DISCORD_INSTANCE.fullmatch(instance):
        return None
    # Do not follow redirects with the bot credential. Do not log the response,
    # instance or Discord user IDs, even when the provider rejects a lookup.
    client = HTTPSConnection("discord.com", timeout=3)
    try:
        route = f"/api/v10/applications/{application}/activity-instances/{instance}"
        client.request("GET", route, headers={"Authorization": "Bot " + bot_token})
        response = client.getresponse()
        if response.status != 200:
            return None
        value = json.loads(response.read(65537))
        if (
            not isinstance(value, dict)
            or value.get("application_id") != application
            or value.get("instance_id") != instance
            or not isinstance(users := value.get("users"), list)
            or not all(isinstance(user, str) and SNOWFLAKE.fullmatch(user) for user in users)
        ):
            return None
        return bool(users)
    except (HTTPException, OSError, ValueError):
        return None
    finally:
        client.close()


def start_observer(gate, epoch, lookup):
    stopped = Event()

    def observe():
        while not stopped.is_set():
            try:
                for instance in gate.discord_instances():
                    if stopped.is_set():
                        return
                    gate.observe_discord(epoch, instance, lookup(instance))
            except (MaintenanceError, sqlite3.Error):
                # The last observation expires if the source cannot be reached.
                pass
            stopped.wait(5)

    Thread(target=observe, name="activity-instance-observer", daemon=True).start()
    return stopped
