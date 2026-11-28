#!/usr/bin/python3
"""Privileged installation helper for MaxxedSUSE.

Invoked through pkexec by the graphical interface. It accepts only application
identifiers present in the catalog and never executes arbitrary input.
"""

import json
import os
import re
import shlex
import subprocess
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

if os.environ.get("MXX_DATADIR"):
    CATALOG_PATH = Path(os.environ["MXX_DATADIR"]) / "catalog" / "apps.json"
else:
    CATALOG_PATH = Path("/usr/share/maxxedsuse/catalog/apps.json")
    if not CATALOG_PATH.exists():
        CATALOG_PATH = Path(__file__).resolve().parent.parent / "catalog" / "apps.json"


def load_catalog():
    with CATALOG_PATH.open(encoding="utf-8") as handle:
        return {app["id"]: app for app in json.load(handle)}


def run(command, description, header=True):
    if header:
        print(f"==> {description}", flush=True)
    result = subprocess.run(command, shell=True, stdin=subprocess.DEVNULL, check=False)
    if result.returncode != 0:
        print(f"Command failed with status {result.returncode}: {command}", file=sys.stderr, flush=True)
    return result.returncode == 0


def has_conflict(result):
    text = f"{getattr(result, 'stdout', '')}{getattr(result, 'stderr', '')}".casefold()
    return any(word in text for word in (
        "conflito", "conflict", "solução", "solution", "escolha", "choose",
    ))


def run_checked(command, description):
    """Skip zypper jobs whose dependency conflicts cannot be resolved cleanly."""
    print(f"==> {description}", flush=True)
    for verb in ("install", "dup"):
        marker = f" {verb} "
        if marker not in command:
            continue
        dry_run = command.replace(marker, f"{marker}--dry-run ", 1)
        result = subprocess.run(dry_run, shell=True, stdin=subprocess.DEVNULL,
                                capture_output=True, text=True, check=False)
        if result.returncode != 0 and has_conflict(result):
            print("Skipping: unresolved package conflicts.", flush=True)
            return True
    return run(command, description, header=False)


def install(app):
    backend = app["backend"]
    name = app["name"]
    if backend == "zypper":
        packages = " ".join(shlex.quote(p) for p in app["packages"])
        return run_checked(f"{ZYPPER_INSTALL} {packages}", f"Installing {name}")
    if backend == "flatpak":
        app_id = app["packages"][0]
        return run(
            f"flatpak install flathub {shlex.quote(app_id)} -y",
            f"Installing {name} from Flathub",
        )
    if backend == "script":
        return run(app["script"], f"Installing {name}")
    print(f"Unknown backend for {name}: {backend}", file=sys.stderr)
    return False


REPO_ALIAS = "MaxxedSUSE"
REPO_URL = "https://download.opensuse.org/repositories/home:MaxxedSUSE/openSUSE_Tumbleweed/"
ZYPPER = "zypper --non-interactive --gpg-auto-import-keys"
ZYPPER_INSTALL = (f"{ZYPPER} install --no-force-resolution "
                  "--allow-unsigned-rpm --auto-agree-with-licenses")


def add_repository():
    result = subprocess.run(["zypper", "--non-interactive", "--xmlout", "lr"],
                            capture_output=True, text=True, check=False)
    if result.returncode == 0:
        try:
            repos = ET.fromstring(result.stdout)
        except ET.ParseError:
            repos = None
        if repos is not None and any(repo.get("alias") == REPO_ALIAS for repo in repos.iter("repo")):
            print("==> Adding the MaxxedSUSE repository", flush=True)
            print(f"Repository '{REPO_ALIAS}' is already configured.", flush=True)
            return True
    return run(f"{ZYPPER} addrepo --refresh {REPO_URL} {REPO_ALIAS}",
               "Adding the MaxxedSUSE repository")


SETUP_STEPS = [
    ("Adding the MaxxedSUSE repository", add_repository),
    ("Refreshing repositories", f"{ZYPPER} refresh"),
    ("Updating the system", f"{ZYPPER} dup --no-force-resolution --auto-agree-with-licenses --no-recommends"),
    ("Installing Flatpak", f"{ZYPPER_INSTALL} flatpak"),
    ("Adding Flathub",
     "flatpak remote-add --if-not-exists flathub https://dl.flathub.org/repo/flathub.flatpakrepo"),
    ("Installing media codecs",
     f"{ZYPPER_INSTALL} --allow-vendor-change ffmpeg-7 gstreamer-plugins-bad "
     "lame gstreamer-plugins-libav gstreamer-plugins-ugly libavresample4_0 libavdevice60 "
     "vlc-codec-gstreamer"),
]


def apply_hostname(hostname):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,62}", hostname) or ".." in hostname:
        print(f"Invalid hostname: {hostname}", file=sys.stderr, flush=True)
        return False
    return run(f"hostnamectl set-hostname {shlex.quote(hostname)}", "Setting hostname")


def setup_system(hostname=None):
    steps = []
    if hostname:
        steps.append(("Setting hostname", lambda: apply_hostname(hostname)))
    steps.extend(SETUP_STEPS)
    for description, command in steps:
        if callable(command):
            ok = command()
            if not ok:
                print(f"Step failed: {description}", file=sys.stderr, flush=True)
        else:
            ok = run_checked(command, description)
        if not ok:
            return False
    state = Path("/var/lib/maxxedsuse/state")
    state.mkdir(parents=True, exist_ok=True)
    (state / "setup.done").write_text("DONE\n", encoding="utf-8")
    return True


def main():
    if len(sys.argv) < 2 or sys.argv[1] not in ("install", "setup"):
        print("Usage: maxxedsuse-helper install APP_ID [APP_ID...] | maxxedsuse-helper setup [HOSTNAME]",
              file=sys.stderr)
        return 2
    if os.geteuid() != 0:
        print("This helper must run as root.", file=sys.stderr)
        return 2

    if sys.argv[1] == "setup":
        hostname = sys.argv[2].strip() if len(sys.argv) > 2 else None
        return 0 if setup_system(hostname) else 1

    catalog = load_catalog()
    ok = True
    for app_id in sys.argv[2:]:
        app = catalog.get(app_id)
        if not app:
            print(f"Unknown application: {app_id}", file=sys.stderr)
            ok = False
            continue
        if not install(app):
            ok = False
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
