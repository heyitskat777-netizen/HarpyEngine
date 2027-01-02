"""Private installer policy for a temporary global inbox pause. No launch or task edits."""

from pathlib import Path

OLD = "735228ac6b9fe0b9e63e688ac0c90faac1dc4897"
NEW = "12df2831fe26f2fc30544102d8dc25b71f366127"
ROUTES = {"ordinary": OLD, "candidate": NEW, "restart": NEW, "rollback": OLD}
FLAG = "--no-inbox-dms"
ACTION = "quarantine-one-unknown-and-hold-six-cleanups-never-replay"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def arguments(sha, argv):
    """Apply after the native controller has authorized a build, before service spawn."""
    require(sha in (OLD, NEW) and type(argv) is list, "unqualified release or argv")
    require(all(type(arg) is str and arg for arg in argv), "invalid launch arguments")
    require(argv.count("--discord") == argv.count("--bound-roster") == 1, "not managed")
    require(argv.count(FLAG) <= 1, "duplicate inbox setting")
    for arg in argv:
        name = arg.partition("=")[0]
        if name.startswith("--") and ("--inbox-dms".startswith(name) or FLAG.startswith(name)):
            require(arg == FLAG, "ambiguous or enabling inbox flag")
    return argv.copy() if FLAG in argv else [*argv, FLAG]


def verify(r, control, case, plan, report):
    """Bind installed bytes and the authenticated, attended installer evidence."""
    need = r.require
    cfg = r.load(r.read(control / "host.json"))
    launcher = r.direct(Path(cfg["private_launcher"]))
    need(launcher.suffix.lower() == ".ps1", "unexpected private launcher")
    launcher_pin = r.sha(r.read(launcher))
    need(launcher_pin == cfg["private_launcher_sha256"].lower(), "launcher drift")
    record = r.load(r.read(case / "startup.json"))
    files = record["files"]
    need(type(files) is dict and files, "missing installed controller files")
    for path, pin in files.items():
        file = r.direct(Path(path))
        need(
            file.is_relative_to(control)
            and file.suffix.lower() in (".py", ".ps1", ".psm1")
            and file != launcher
            and r.sha(r.read(file)) == pin,
            "installed controller drift",
        )
    policy_pin = r.sha(r.read(Path(__file__)))
    need(
        policy_pin in files.values()
        or FLAG.encode() in r.read(launcher)
        or FLAG.encode("utf-16le") in r.read(launcher),
        "missing installed inbox policy",
    )
    proofs = {}
    for name in ("installer", *ROUTES):
        raw = r.read(case / (name + ".proof"))
        need(raw.strip(), "missing native installation or route evidence")
        proofs[name] = r.sha(raw)
    need(len(set(proofs.values())) == len(proofs), "reused startup proof")
    for route, sha in ROUTES.items():
        observed_proof = r.load(r.read(case / (route + ".proof")))
        observed = observed_proof["argv"]
        need(arguments(sha, observed) == observed, "inbox hold not effective")
        need(
            observed.count("--port") == 1
            and observed[observed.index("--port") + 1 : observed.index("--port") + 2] == ["8799"],
            "unexpected Activity port",
        )
        notice = observed_proof["before"]
        need(
            len(notice) == 64 and all(x in "0123456789abcdef" for x in notice),
            "invalid notice preimage",
        )
        receipt = {
            "route": route,
            "sha": sha,
            "launcher": launcher_pin,
            "files": files,
            "argv": observed,
            "before": notice,
            "after": notice,
            "unresolved": 6,
            "cleanup_claims": 0,
            "evidence": proofs["installer"],
        }
        need(r.encode(observed_proof) == r.encode(receipt), "unqualified observed launch")
    expected = {
        "operation": plan["operation"],
        "plan": r.sha(r.encode(plan)),
        "inventory": r.sha(r.encode(report)),
        "launcher": launcher_pin,
        "host": plan["inputs"]["host"],
        "files": files,
        "installer": proofs["installer"],
        "routes": {name: proofs[name] for name in ROUTES},
        "all_launch_paths_enforced": True,
        "fallback_without_hold_refused": True,
    }
    need(r.encode(record) == r.encode(expected), "unqualified controller or launch path")
    return {
        "installation": r.sha(r.read(case / "startup.json")),
        "launcher": launcher_pin,
        "evidence": proofs,
        "policy": policy_pin,
    }
