"""Discord observations can veto an update, never retire a host view."""

import json
import logging
import math
import re
import sqlite3
from http import HTTPStatus
from http.client import HTTPException, HTTPSConnection
from threading import Event, Thread
from time import monotonic

from activity_maintenance import DISCORD_INSTANCE, MaintenanceError
from discord_session import discord_retry_after

SNOWFLAKE = re.compile(r"[0-9]{17,20}", re.ASCII)
CHECK_SECONDS = 5
UNVERIFIED_RECHECK_SECONDS = 30
logger = logging.getLogger("harpy_activity.discord")


class LookupLimited(Exception):
    def __init__(self, delay: float):
        self.delay = delay


def discord_users(application: str, bot_token: str, instance: str) -> frozenset[str] | None:
    if not SNOWFLAKE.fullmatch(application) or not DISCORD_INSTANCE.fullmatch(instance):
        return None
    # Do not follow redirects with the bot credential. Do not log the response,
    # instance or Discord user IDs, even when the provider rejects a lookup.
    client = HTTPSConnection("discord.com", timeout=3)
    try:
        route = f"/api/v10/applications/{application}/activity-instances/{instance}"
        client.request("GET", route, headers={"Authorization": "Bot " + bot_token})
        response = client.getresponse()
        if response.status == HTTPStatus.TOO_MANY_REQUESTS:
            try:
                payload = json.loads(response.read(65537))
                body = payload.get("retry_after") if isinstance(payload, dict) else None
            except (HTTPException, OSError, ValueError):
                body = None
            delay = discord_retry_after(body, response.getheader("Retry-After"))
            logger.warning(
                "Discord Activity instance lookup returned HTTP 429 (retry=%ss)", math.ceil(delay)
            )
            raise LookupLimited(delay)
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
        if len(users) != len(set(users)):
            return None
        return frozenset(users)
    except (HTTPException, OSError, ValueError):
        return None
    finally:
        client.close()


def discord_occupied(application: str, bot_token: str, instance: str) -> bool | None:
    users = discord_users(application, bot_token, instance)
    return None if users is None else bool(users)


def discord_member(application: str, bot_token: str, instance: str, user: str) -> bool | None:
    if not SNOWFLAKE.fullmatch(user):
        return None
    try:
        users = discord_users(application, bot_token, instance)
    except LookupLimited:
        return None
    return None if users is None else user in users


def check_instances(gate, epoch, lookup, pending, stopped):
    for instance in gate.discord_instances():
        if stopped.is_set():
            break
        if pending.get(instance, 0) > monotonic():
            continue
        try:
            occupied = lookup(instance)
        except LookupLimited as error:
            try:
                gate.observe_discord(epoch, instance, None)
            except (MaintenanceError, sqlite3.Error):
                # The existing observation will expire while Discord's cooldown runs.
                pass
            return max(CHECK_SECONDS, error.delay)
        gate.observe_discord(epoch, instance, occupied)
        if occupied is None:
            pending[instance] = monotonic() + UNVERIFIED_RECHECK_SECONDS
    return CHECK_SECONDS


def start_observer(gate, epoch, lookup):
    stopped = Event()

    def observe():
        pending = {}
        while not stopped.is_set():
            now = monotonic()
            pending = {instance: due for instance, due in pending.items() if due > now}
            try:
                delay = check_instances(gate, epoch, lookup, pending, stopped)
            except (MaintenanceError, sqlite3.Error):
                # The last observation expires if the source cannot be reached.
                delay = CHECK_SECONDS
            stopped.wait(delay)

    Thread(target=observe, name="activity-instance-observer", daemon=True).start()
    return stopped
