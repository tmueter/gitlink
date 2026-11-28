#!/usr/bin/env python3
"""gitlink: deterministischer Teil des Skills `gitlink` (Ersteinrichtung Forgejo/Gitea/GitLab + Claude).

Jeder Unterbefehl gibt genau ein JSON-Objekt auf stdout aus:
  {"ok": true,  "result": {...}, "warnings": [...]}
  {"ok": false, "error": "<code>", "message": "<text>", "details": {...}}
Fortschrittsmeldungen gehen nach stderr. Geheimnisse erscheinen nie in der Ausgabe.

Aufbau: gemeinsamer Kern (Dateien, SSH, MCP-Registrierung, Migration, CLI) und je Plattform ein
Adapter. Forgejo und Gitea teilen sich `GiteaFamily`. Alle anderen Plattformen (GitLab, GitHub, Bitbucket,
Azure DevOps, jeder Git-Server per SSH) und Forgejo/Gitea ohne Admin-Zugang laufen im Konto-Modus: ohne Token
und ohne Bot, nur das Konto des Betreibers per SSH (`setup_account`, `cmd_connect`). Läuft unter Linux, macOS
und Windows (OpenSSH und Git im PATH).

Spezifikation: docs/spec-gitlink-skill.md
"""
import argparse
import base64
import hashlib
import io
import ipaddress
import json
import locale
import os
import platform
import queue
import re
import secrets
import shlex
import shutil
import socket
import ssl
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
import zipfile
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

NAME = "gitlink"
LEGACY = "igit"
BOT = "claude-bot"
BOT_FULLNAME = "Claude (Bot)"
RUN_TOKEN_PREFIX = f"{NAME}-lauf-"
CLIENT_TOKEN_PREFIX = f"{NAME}-"
LEGACY_PREFIXES = (f"{LEGACY}-lauf-", f"{LEGACY}-")
FORGEJO_IMAGE = "codeberg.org/forgejo/forgejo:16"
HOSTKEY_TYPES = ("ed25519", "ecdsa", "rsa")
MD_BEGIN, MD_END = f"<!-- {NAME}:begin -->", f"<!-- {NAME}:end -->"
LEGACY_MD = (f"<!-- {LEGACY}:begin -->", f"<!-- {LEGACY}:end -->")

WINDOWS = os.name == "nt"
EXE = ".exe" if WINDOWS else ""

LANG = "de"
SSL_CTX = None  # gesetzt durch use_ca(), wenn eine Instanz eine interne Zertifizierungsstelle nutzt

MSG = {
    "no_host_keys": {
        "de": "Kein SSH-Host-Key der Instanz auf Port {port} gefunden. Lösung: prüfen, ob der SSH-Server der Instanz läuft (`DISABLE_SSH`, `START_SSH_SERVER`, `SSH_PORT` in der app.ini).",
        "en": "No SSH host key of the instance found on port {port}. Fix: check that the instance's SSH server is running (`DISABLE_SSH`, `START_SSH_SERVER`, `SSH_PORT` in app.ini).",
    },
    "no_docker": {
        "de": "Docker ist nicht erreichbar (weder direkt noch per `sudo -n`).",
        "en": "Docker is not reachable (neither directly nor via `sudo -n`).",
    },
    "no_compose": {
        "de": "Weder `docker compose` noch `docker-compose` ist verfügbar.",
        "en": "Neither `docker compose` nor `docker-compose` is available.",
    },
    "port_busy": {
        "de": "Port {port} ist belegt. Freie Vorschläge: {free}.",
        "en": "Port {port} is in use. Free suggestions: {free}.",
    },
    "dir_exists": {
        "de": "Das Verzeichnis {dir} enthält bereits eine Installation.",
        "en": "The directory {dir} already contains an installation.",
    },
    "container_exists": {
        "de": "Ein Container bzw. Compose-Projekt namens {name} existiert bereits. Lösung: einen anderen Namen mit `--container` wählen oder den alten Container entfernen (`docker rm -f {name}`; sein Datenordner bleibt).",
        "en": "A container or Compose project named {name} already exists. Fix: choose another name with `--container` or remove the old container (`docker rm -f {name}`; its data folder stays).",
    },
    "w_leftover": {
        "de": "Alte {kind}-Daten gefunden: Container {name} (gestoppt), Daten in {dirs}. Nichts daran geändert. Brauchst du sie nicht mehr: `docker rm {name}` und den Ordner löschen.",
        "en": "Old {kind} data found: container {name} (stopped), data in {dirs}. Nothing was changed. If you no longer need it: `docker rm {name}` and delete the folder.",
    },
    "start_timeout": {
        "de": "Forgejo ist nach {sec} Sekunden unter {url} nicht erreichbar.",
        "en": "Forgejo is not reachable at {url} after {sec} seconds.",
    },
    "unsupported_platform": {
        "de": "Unter {url} ist keine bekannte Plattform zu erkennen. Lösung: die Plattform mit `--plattform` angeben (forgejo, gitea, gitlab, github, bitbucket, bitbucket-server, azure); für jeden anderen Git-Server per SSH `--plattform git`.",
        "en": "No known platform can be detected at {url}. Fix: give the platform with `--platform` (forgejo, gitea, gitlab, github, bitbucket, bitbucket-server, azure); for any other Git server over SSH use `--platform git`.",
    },
    "insecure_url": {
        "de": "{url} ist unverschlüsseltes HTTP und nicht Loopback. Tokens gehen so nicht über das Netz; `--ssh-host` (Tunnel) oder HTTPS verwenden.",
        "en": "{url} is plain HTTP and not loopback. Tokens will not be sent that way; use `--ssh-host` (tunnel) or HTTPS.",
    },
    "no_admin_access": {
        "de": "Kein Admin-Zugang zur Instanz gefunden: kein passender {platform}-Container. Lösung: mit `--container` oder `--admin-exec` angeben, oder mit `--konto` nur dein eigenes Konto per SSH verbinden (ohne Bot und MCP-Server).",
        "en": "No admin access to the instance found: no matching {platform} container. Fix: specify `--container` or `--admin-exec`, or use `--account` to connect only your own account over SSH (no bot, no MCP server).",
    },
    "auth_proxy": {
        "de": "{url} leitet auf {host} um: Vor der Instanz steht ein Anmelde-Proxy (z. B. Microsoft Entra Application Proxy). Programme kommen ohne Anmeldung im Browser nicht durch, auch nicht mit Token. Nötig ist ein Zugang ohne Proxy (VPN, Sprungrechner per `--ssh-host`) oder eine Ausnahme für `/api/v4` am Proxy.",
        "en": "{url} redirects to {host}: an authentication proxy (e.g. Microsoft Entra Application Proxy) sits in front of the instance. Programs cannot pass without a browser login, not even with a token. Needed: access without the proxy (VPN, jump host via `--ssh-host`) or an exception for `/api/v4` at the proxy.",
    },
    "operator_ambiguous": {
        "de": "Mehrere Admin-Konten gefunden: {admins}. Mit `--operator` wählen.",
        "en": "Several admin accounts found: {admins}. Choose one with `--operator`.",
    },
    "no_admin_user": {
        "de": "Die Instanz hat kein Admin-Konto.",
        "en": "The instance has no admin account.",
    },
    "api_error": {
        "de": "API-Fehler {status} bei {method} {path}: {body}",
        "en": "API error {status} on {method} {path}: {body}",
    },
    "dep_unknown": {
        "de": "Unbekannte Abhängigkeit: {names}.",
        "en": "Unknown dependency: {names}.",
    },
    "w_install_failed": {
        "de": "Installation von {name} fehlgeschlagen: {err}",
        "en": "Installing {name} failed: {err}",
    },
    "no_installer": {
        "de": "Keine bekannte Paketverwaltung gefunden (apt, dnf, pacman, zypper). Lösung: mit der Paketverwaltung des Systems von Hand installieren.",
        "en": "No known package manager found (apt, dnf, pacman, zypper). Fix: install it by hand with the system's package manager.",
    },
    "no_installer_mac": {
        "de": "Homebrew fehlt. Lösung: Homebrew installieren (https://brew.sh), dann erneut prüfen; Docker Desktop gibt es auch unter https://www.docker.com/products/docker-desktop/.",
        "en": "Homebrew is missing. Fix: install Homebrew (https://brew.sh), then check again; Docker Desktop is also available at https://www.docker.com/products/docker-desktop/.",
    },
    "no_installer_win": {
        "de": "winget fehlt. Lösung: den „App-Installer“ aus dem Microsoft Store installieren, dann erneut prüfen.",
        "en": "winget is missing. Fix: install \"App Installer\" from the Microsoft Store, then check again.",
    },
    "cmd_error": {
        "de": "Befehl fehlgeschlagen ({cmd}): {err}",
        "en": "Command failed ({cmd}): {err}",
    },
    "instance_data_missing": {
        "de": "Der Container {container} läuft, aber Konfiguration und Daten der Instanz fehlen ({path} gibt es nicht). Vermutlich wurde der Datenordner {source} gelöscht oder verschoben, während der Container lief. Lösung: Daten aus einem Backup zurückspielen und den Container neu starten, oder den Container entfernen und Forgejo neu installieren.",
        "en": "The container {container} is running, but the instance's configuration and data are missing ({path} does not exist). The data folder {source} was probably deleted or moved while the container was running. Fix: restore the data from a backup and restart the container, or remove the container and install Forgejo again.",
    },
    "config_not_found": {
        "de": "Die Konfigurationsdatei (app.ini) ist im Container {container} nicht zu finden (gesucht: {paths}). Lösung: den Pfad im Container mit `--config <pfad>` angeben.",
        "en": "The configuration file (app.ini) cannot be found in the container {container} (searched: {paths}). Fix: give its path inside the container with `--config <path>`.",
    },
    "git_identity_missing": {
        "de": "Für {dir} ist keine Git-Identität eingerichtet (Name und E-Mail für Commits). Lösung: Name und E-Mail erfragen und mit `--git-name` und `--git-email` erneut aufrufen; sie gelten nur für dieses Repo.",
        "en": "No Git identity is set for {dir} (name and email for commits). Fix: ask for name and email and call again with `--git-name` and `--git-email`; they apply to this repository only.",
    },
    "no_instance": {
        "de": "Keine eingerichtete Instanz gefunden. Zuerst `einrichten` ausführen.",
        "en": "No set-up instance found. Run `setup` first.",
    },
    "instance_ambiguous": {
        "de": "Mehrere eingerichtete Instanzen: {names}. Mit `--instanz` wählen.",
        "en": "Several set-up instances: {names}. Choose one with `--instance`.",
    },
    "owner_required": {
        "de": "Der Betreiber hat Organisationen bzw. Gruppen ({orgs}). Mit `--owner` den Eigentümer wählen.",
        "en": "The operator has organizations or groups ({orgs}). Choose the owner with `--owner`.",
    },
    "repo_exists": {
        "de": "Das Repository {repo} existiert bereits. Mit `--existing-ok` trotzdem einrichten.",
        "en": "The repository {repo} already exists. Use `--existing-ok` to set it up anyway.",
    },
    "repo_not_found": {
        "de": "Das Repository {repo} existiert nicht.",
        "en": "The repository {repo} does not exist.",
    },
    "confirm_mismatch": {
        "de": "Löschen nicht bestätigt: `--bestaetigen` muss genau {repo} lauten.",
        "en": "Deletion not confirmed: `--confirm` must be exactly {repo}.",
    },
    "client_required": {
        "de": "Welcher Client? Bekannte Clients: {clients}.",
        "en": "Which client? Known clients: {clients}.",
    },
    "client_unknown": {
        "de": "Der Client {client} ist auf der Instanz nicht bekannt.",
        "en": "The client {client} is not known on the instance.",
    },
    "bad_name": {
        "de": "Ungültiger Name {name}: erlaubt sind a-z, 0-9 und Bindestrich; nicht mit `lauf-` beginnend.",
        "en": "Invalid name {name}: allowed are a-z, 0-9 and hyphen; must not start with `lauf-`.",
    },
    "mcp_download": {
        "de": "{server} konnte nicht installiert werden: {err}",
        "en": "{server} could not be installed: {err}",
    },
    "w_local_kept": {
        "de": "Das Verzeichnis {dir} wurde nicht gelöscht: {reasons}.",
        "en": "The directory {dir} was not deleted: {reasons}.",
    },
    "r_not_git": {"de": "kein Git-Repository", "en": "not a Git repository"},
    "r_other_origin": {"de": "`origin` zeigt nicht auf dieses Repository", "en": "`origin` does not point to this repository"},
    "r_dirty": {"de": "enthält nicht committete Änderungen", "en": "contains uncommitted changes"},
    "r_unpushed": {"de": "enthält nicht gepushte Commits", "en": "contains unpushed commits"},
    "w_secret_key": {
        "de": "SECRET_KEY der Instanz ist leer. {platform} verwendet dann still einen öffentlich bekannten Standardschlüssel für verschlüsselte Daten (z. B. 2FA-Geheimnisse). Nachträgliches Setzen macht bereits verschlüsselte Daten unlesbar; der Skill ändert daher nichts.",
        "en": "The instance's SECRET_KEY is empty. {platform} then silently uses a publicly known default key for encrypted data (e.g. 2FA secrets). Setting it afterwards makes already encrypted data unreadable, so the skill changes nothing.",
    },
    "w_health_skipped": {
        "de": "Gesundheitsprüfung übersprungen: app.ini nicht lesbar.",
        "en": "Health check skipped: app.ini not readable.",
    },
    "w_ssh_disabled": {
        "de": "SSH ist in {platform} abgeschaltet (`DISABLE_SSH = true`); Push und Clone per SSH scheitern. Lösung: in der app.ini `DISABLE_SSH = false` und `START_SSH_SERVER = true` mit freiem `SSH_PORT` setzen, neu starten, `einrichten` wiederholen.",
        "en": "SSH is disabled in {platform} (`DISABLE_SSH = true`); push and clone over SSH fail. Fix: set `DISABLE_SSH = false` and `START_SSH_SERVER = true` with a free `SSH_PORT` in app.ini, restart, rerun `setup`.",
    },
    "w_run_token_left": {
        "de": "Der Admin-Token {name} des Betreibers konnte nicht gelöscht werden; der nächste Lauf entfernt ihn.",
        "en": "The operator's admin token {name} could not be deleted; the next run removes it.",
    },
    "w_remote_conflict": {
        "de": "`origin` zeigt bereits auf {current}; nicht geändert. Gewünscht wäre {wanted}.",
        "en": "`origin` already points to {current}; left unchanged. Wanted: {wanted}.",
    },
    "w_mcp_checksum_only": {
        "de": "{server} {version} installiert und per SHA-256 geprüft. Die Prüfsummendatei stammt vom selben Server; eine Signaturprüfung fand nicht statt.",
        "en": "{server} {version} installed and checked via SHA-256. The checksum file comes from the same server; no signature check was done.",
    },
    "w_restart": {
        "de": "Der MCP-Server `{server}` steht erst nach einem Neustart von Claude Code zur Verfügung.",
        "en": "The MCP server `{server}` is only available after restarting Claude Code.",
    },
    "w_mcp_check": {
        "de": "Der MCP-Server `{server}` antwortet nicht wie erwartet (Schritt {step}: {err}). Lösung: `einrichten` erneut ausführen; hilft das nicht, `{starter}` im Terminal starten und die Fehlermeldung lesen.",
        "en": "The MCP server `{server}` does not answer as expected (step {step}: {err}). Fix: run `setup` again; if that does not help, start `{starter}` in a terminal and read the error.",
    },
    "w_mcp_login": {
        "de": "Der MCP-Server `{server}` meldet sich als {login} an statt als {bot}. Lösung: {token} löschen und `einrichten` erneut ausführen.",
        "en": "The MCP server `{server}` logs in as {login} instead of {bot}. Fix: delete {token} and run `setup` again.",
    },
    "w_hostkey_tofu": {
        "de": "Host-Keys von {host}:{port} direkt über das Netz abgefragt und beim ersten Kontakt vertraut (TOFU). Vergleiche die Fingerprints mit {url}; ohne Zugang zum Host der Instanz (`--ssh-host`) geht es nicht sicherer.",
        "en": "Host keys of {host}:{port} fetched directly over the network and trusted on first use (TOFU). Compare the fingerprints with {url}; without access to the instance host (`--ssh-host`) it cannot be done more safely.",
    },
    "w_migrated": {
        "de": "Einrichtung von `{old}` auf `{new}` umgestellt ({inst}): Konfiguration, Schlüssel, SSH-Alias, known_hosts und MCP-Server.",
        "en": "Set-up migrated from `{old}` to `{new}` ({inst}): configuration, keys, SSH alias, known_hosts and MCP server.",
    },
    "w_migrate_remotes": {
        "de": "Andere Verzeichnisse mit `origin` auf `{old}:…` von Hand umstellen: `git remote set-url origin {new}:<eigentümer>/<repo>.git`.",
        "en": "Update other directories whose `origin` uses `{old}:…` by hand: `git remote set-url origin {new}:<owner>/<repo>.git`.",
    },
    "ssh_key_required": {
        "de": "Trage den öffentlichen Schlüssel dieses Clients in deinem {label}-Konto ein: {url} (Titel `{title}`). Danach `einrichten` erneut ausführen.",
        "en": "Add this client's public key to your {label} account: {url} (title `{title}`). Then run `setup` again.",
    },
    "mode_switch": {
        "de": "Die Instanz {inst} ist mit Bot-Konto und Token eingerichtet. Lösung: zuerst `widerrufen --client {client} --lokal` (entzieht dem Bot den Zugriff), dann `einrichten --konto`.",
        "en": "The instance {inst} is set up with a bot account and token. Fix: first run `revoke --client {client} --local` (removes the bot's access), then `setup --account`.",
    },
    "ssh_unreachable": {
        "de": "SSH auf {host}:{port} ist nicht erreichbar ({err}). Ist der Name intern auflösbar? Sonst die interne Adresse mit `--ssh-hostname` angeben.",
        "en": "SSH on {host}:{port} is not reachable ({err}). Does the name resolve internally? Otherwise give the internal address with `--ssh-hostname`.",
    },
    "account_unsupported": {
        "de": "Bei {label} verbindet der Skill nur dein Konto per SSH mit bestehenden Repos (`verbinden`). Repos anlegen, freigeben, archivieren, löschen und Abhängigkeiten gibt es dort nicht.",
        "en": "For {label} the skill only connects your account via SSH to existing repositories (`connect`). Creating, granting, archiving, deleting and dependencies are not available there.",
    },
    "ssh_key_required_generic": {
        "de": "Hinterlege den öffentlichen Schlüssel dieses Clients bei deinem Konto auf {host} (Weboberfläche oder `authorized_keys`, Titel `{title}`). Danach `einrichten` erneut ausführen.",
        "en": "Add this client's public key to your account on {host} (web interface or `authorized_keys`, title `{title}`). Then run `setup` again.",
    },
    "w_account_revoke_generic": {
        "de": "Entferne den Schlüssel `{title}` auch auf {host}.",
        "en": "Also remove the key `{title}` on {host}.",
    },
    "w_hostkey_tofu_generic": {
        "de": "Host-Keys von {host}:{port} direkt über das Netz abgefragt und beim ersten Kontakt vertraut (TOFU). Vergleiche die Fingerprints mit denen, die der Betreiber des Servers nennt.",
        "en": "Host keys of {host}:{port} fetched directly over the network and trusted on first use (TOFU). Compare the fingerprints with those published by the server's operator.",
    },
    "repo_no_access": {
        "de": "Kein Zugriff auf {remote}: Gibt es das Repository, und hat dein Konto Zugriff? ({err})",
        "en": "No access to {remote}: does the repository exist and does your account have access? ({err})",
    },
    "w_account_revoke": {
        "de": "Entferne den Schlüssel `{title}` auch in {label}: {url}",
        "en": "Also remove the key `{title}` in {label}: {url}",
    },
    "account_md": {
        "de": "Dieses Verzeichnis ist mit dem {label}-Repository `{repo}` auf `{inst}` verbunden (Konto @{account}, SSH-Alias `{alias}`). Claude leistet hier nur Hilfestellung: `git commit` und `git push` nur auf ausdrückliche Anforderung des Betreibers; keine Änderungen auf {label} selbst (Issues, Pull- bzw. Merge-Requests, Einstellungen).",
        "en": "This directory is connected to the {label} repository `{repo}` on `{inst}` (account @{account}, SSH alias `{alias}`). Claude only assists here: `git commit` and `git push` only when the operator explicitly asks; no changes on {label} itself (issues, pull or merge requests, settings).",
    },
    "connect_md": {
        "de": "Dieses Verzeichnis ist mit dem {platform}-Repository `{repo}` auf `{inst}` verbunden (SSH-Alias `{alias}`, MCP-Server `{server}`).",
        "en": "This directory is connected to the {platform} repository `{repo}` on `{inst}` (SSH alias `{alias}`, MCP server `{server}`).",
    },
    "c_einrichten": {
        "de": "Prüft die Einrichtung dieser Instanz und bringt sie auf den aktuellen Stand (Schlüssel, Host-Key, Token, MCP-Server); ändert nichts, was schon stimmt.",
        "en": "Checks this instance's set-up and brings it up to date (key, host key, token, MCP server); leaves everything that is already correct.",
    },
    "c_einrichten_konto": {
        "de": "Prüft den SSH-Zugang deines Kontos (Schlüssel, Host-Key, Alias); ändert nichts, was schon stimmt.",
        "en": "Checks your account's SSH access (key, host key, alias); leaves everything that is already correct.",
    },
    "c_verbinden": {
        "de": "Verbindet ein lokales Verzeichnis mit einem bestehenden Repo (setzt `origin`, schreibt den Hinweis in die CLAUDE.md).",
        "en": "Connects a local directory to an existing repository (sets `origin`, writes the note into CLAUDE.md).",
    },
    "c_verbinden_konto": {
        "de": "Verbindet ein lokales Verzeichnis mit einem bestehenden Repo deines Kontos. Danach hilft Claude nur; Commit und Push nur auf deine Anforderung.",
        "en": "Connects a local directory to an existing repository of your account. Afterwards Claude only assists; commit and push only when you ask.",
    },
    "c_repo": {
        "de": "Legt ein neues Repo an, trägt den Bot mit Schreibrecht ein, legt einen Meilenstein an und verbindet ein lokales Verzeichnis.",
        "en": "Creates a new repository, adds the bot with write access, creates a milestone and connects a local directory.",
    },
    "c_freigeben": {
        "de": "Gibt dem Bot Schreibzugriff auf bestehende Repos, z. B. solche, die du in der Weboberfläche angelegt hast.",
        "en": "Gives the bot write access to existing repositories, e.g. ones you created in the web interface.",
    },
    "c_abhaengigkeit": {
        "de": "Legt fest, welches Issue ein anderes blockiert, oder listet bzw. entfernt solche Abhängigkeiten.",
        "en": "Sets which issue blocks another, or lists or removes such dependencies.",
    },
    "c_archivieren": {
        "de": "Macht ein Repo schreibgeschützt; lässt sich rückgängig machen.",
        "en": "Makes a repository read-only; can be undone.",
    },
    "c_loeschen": {
        "de": "Löscht ein Repo endgültig, nach ausdrücklicher Bestätigung; auf Wunsch auch das lokale Verzeichnis, falls nichts Ungesichertes darin liegt.",
        "en": "Deletes a repository permanently after explicit confirmation; optionally the local directory too if nothing unsaved is in it.",
    },
    "c_widerrufen": {
        "de": "Entzieht einem Claude-Client den Zugriff (Token und SSH-Schlüssel); andere Clients bleiben unberührt.",
        "en": "Revokes a Claude client's access (token and SSH key); other clients are unaffected.",
    },
    "c_widerrufen_konto": {
        "de": "Entfernt den SSH-Zugang dieses Rechners lokal; den Schlüssel löschst du danach selbst auf der Plattform.",
        "en": "Removes this machine's SSH access locally; you then delete the key on the platform yourself.",
    },
    "c_neu": {
        "de": "Eine weitere Instanz oder ein Konto einrichten (Forgejo, Gitea, GitLab, GitHub, Bitbucket, Azure DevOps oder ein anderer Git-Server per SSH) oder Forgejo neu installieren.",
        "en": "Set up another instance or account (Forgejo, Gitea, GitLab, GitHub, Bitbucket, Azure DevOps or any other Git server over SSH) or install Forgejo from scratch.",
    },
    "log_starting": {"de": "starte Forgejo in {dir}", "en": "starting Forgejo in {dir}"},
    "board_hint": {
        "de": "Lege ein Projektboard an ({url}) und übernimm die Issues des Meilensteins „{milestone}“.",
        "en": "Create a project board ({url}) and add the issues of the milestone \"{milestone}\".",
    },
    "claude_md": {
        "de": "Dieses Verzeichnis gehört zum {platform}-Repository `{repo}` auf der Instanz `{inst}` (MCP-Server `{server}`). Ordne jedes neu angelegte Issue dem Meilenstein „{milestone}“ (ID {mid}) zu. Abhängigkeiten zwischen Issues setzt `gitlink abhaengigkeit`.",
        "en": "This directory belongs to the {platform} repository `{repo}` on the instance `{inst}` (MCP server `{server}`). Assign every newly created issue to the milestone \"{milestone}\" (ID {mid}). Set dependencies between issues with `gitlink dependency`.",
    },
}


def t(key, **kw):
    return MSG[key][LANG].format(**kw)


class Fail(Exception):
    def __init__(self, code, details=None, **kw):
        self.code = code
        self.message = t(code, **kw) if code in MSG else code
        self.details = details or {}
        super().__init__(self.message)


def log(text):
    print(f"{NAME}: {text}", file=sys.stderr)


# --------------------------------------------------------------------------- Dateien

def home():
    # Windows: OpenSSH liest %USERPROFILE%\.ssh, auch wenn HOME (z. B. aus Git Bash) woanders hinzeigt.
    if WINDOWS:
        return Path(os.environ.get("USERPROFILE") or Path.home())
    return Path(os.environ.get("HOME") or Path.home())



def config_root(name=NAME):
    return home() / ".config" / name


def claude_cli():
    """Claude Code CLI; unter Windows oft `claude.cmd`, das nur über den vollen Pfad startet."""
    return shutil.which("claude") or "claude"


def private_dir(path):
    path.mkdir(parents=True, exist_ok=True)
    path.chmod(0o700)
    return path


def write_private(path, content, mode=0o600):
    private_dir(path.parent)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)
    path.chmod(mode)


def replace_block(text, begin, end, block, prepend=False):
    """Ersetzt den Abschnitt zwischen begin/end (inklusive) oder fügt ihn ein."""
    pattern = re.compile(re.escape(begin) + r".*?" + re.escape(end) + r"\n*", re.S)
    if pattern.search(text):
        return pattern.sub(lambda _: block, text, count=1)
    if not block:
        return text
    if prepend:
        return block + ("\n" if text and not block.endswith("\n\n") else "") + text
    sep = "" if not text or text.endswith("\n") else "\n"
    return text + sep + ("\n" if text else "") + block


def alias(inst, name=NAME):
    return f"{name}-{inst}"


def keyfile_for(inst, name=NAME):
    return home() / ".ssh" / f"{name}_{inst}"


def ssh_block(inst, hostname, port, keyfile, name=NAME, user="git"):
    begin, end = f"# {name}:{inst} begin", f"# {name}:{inst} end"
    body = (
        f"{begin}\n"
        f"Host {alias(inst, name)}\n"
        f"    HostName {hostname}\n"
        f"    Port {port}\n"
        f"    User {user}\n"
        f"    IdentityFile \"{Path(keyfile).as_posix()}\"\n"
        f"    IdentitiesOnly yes\n"
        f"    HostKeyAlias {alias(inst, name)}\n"
        f"    StrictHostKeyChecking yes\n"
        f"{end}\n"
    )
    return begin, end, body


def update_ssh_config(inst, hostname, port, keyfile, remove=False, name=NAME, user="git"):
    cfg = private_dir(home() / ".ssh") / "config"
    text = cfg.read_text(encoding="utf-8") if cfg.exists() else ""
    begin, end, body = ssh_block(inst, hostname, port, keyfile, name, user)
    # Vorn einfügen: In ssh_config gewinnt der erste Wert, ein späteres `Host *` überschreibt so nichts.
    write_private(cfg, replace_block(text, begin, end, "" if remove else body + "\n", prepend=True))


def update_known_hosts(inst, keys, remove=False, name=NAME):
    kh = private_dir(home() / ".ssh") / "known_hosts"
    prefix = alias(inst, name) + " "
    mode = kh.stat().st_mode & 0o777 if kh.exists() else 0o644
    lines = [line for line in (kh.read_text(encoding="utf-8").splitlines() if kh.exists() else []) if not line.startswith(prefix)]
    if not remove:
        lines += [prefix + k for k in keys]
    write_private(kh, "\n".join(lines) + ("\n" if lines else ""), mode=mode)


def inst_dir(inst):
    return config_root() / inst


def load_config(inst):
    p = inst_dir(inst) / "config.json"
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else None


def save_config(inst, cfg):
    write_private(inst_dir(inst) / "config.json", json.dumps(cfg, indent=2) + "\n")


def all_configs():
    out = {}
    if config_root().is_dir():
        for p in sorted(config_root().glob("*/config.json")):
            try:
                out[p.parent.name] = json.loads(p.read_text(encoding="utf-8"))
            except ValueError:
                pass
    return out


def pick_instance(name):
    cfgs = all_configs()
    if name:
        if name not in cfgs:
            raise Fail("no_instance")
        return name, cfgs[name]
    if not cfgs:
        raise Fail("no_instance")
    if len(cfgs) > 1:
        raise Fail("instance_ambiguous", {"instances": list(cfgs)}, names=", ".join(cfgs))
    return next(iter(cfgs.items()))


def valid_name(name):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,62}", name or "") or name.startswith("lauf-"):
        raise Fail("bad_name", name=name)
    return name


def slug(text):
    return re.sub(r"[^a-z0-9-]+", "-", text.lower()).strip("-") or "client"


def write_md_note(workdir, note):
    md = workdir / "CLAUDE.md"
    text = md.read_text(encoding="utf-8") if md.exists() else ""
    text = replace_block(text, *LEGACY_MD, "")
    md.write_text(replace_block(text, MD_BEGIN, MD_END, f"{MD_BEGIN}\n{note}\n{MD_END}\n"), encoding="utf-8")
    return md


# --------------------------------------------------------------------------- Prozesse

def run(cmd, check=True, input=None, timeout=120, env=None):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace",
                           input=input, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as e:
        if check:
            if isinstance(e, FileNotFoundError):
                forget_deps()  # ein Programm fehlt: beim nächsten Start Abhängigkeiten erneut prüfen
            raise Fail("cmd_error", cmd=shlex.join(cmd[:4]), err=str(e))
        return subprocess.CompletedProcess(cmd, 127, "", str(e))
    if check and p.returncode != 0:
        raise Fail("cmd_error", cmd=shlex.join(cmd[:4]), err=(p.stderr or p.stdout).strip()[-400:])
    return p


class Host:
    """Führt Befehle auf dem Rechner der Instanz aus: lokal oder per SSH."""

    def __init__(self, ssh_host=None):
        self.ssh_host = ssh_host
        self._docker = None

    def cmd(self, argv):
        if self.ssh_host:
            return ["ssh", "-o", "BatchMode=yes", self.ssh_host, shlex.join(argv)]
        return argv

    def run(self, argv, **kw):
        return run(self.cmd(argv), **kw)

    def docker(self):
        if self._docker is None:
            sudo = [] if WINDOWS and not self.ssh_host else [["sudo", "-n", "docker"]]
            for prefix in [["docker"], *sudo]:
                if self.run(prefix + ["ps", "-q"], check=False).returncode == 0:
                    self._docker = prefix
                    break
            else:
                raise Fail("no_docker")
        return self._docker

    def compose(self):
        d = self.docker()
        if self.run(d + ["compose", "version"], check=False).returncode == 0:
            return d + ["compose"]
        prefix = d[:-1] + ["docker-compose"]
        if self.run(prefix + ["version"], check=False).returncode == 0:
            return prefix
        raise Fail("no_compose")

    def containers(self, kinds=("forgejo", "gitea")):
        out = self.run(self.docker() + ["ps", "--format", "{{.Names}}\t{{.Image}}\t{{.Ports}}"]).stdout
        res = []
        for line in out.splitlines():
            parts = line.split("\t")
            kind = next((k for k in kinds if len(parts) == 3 and k in parts[1]), None)
            if kind:
                ports = {int(m.group(2)): int(m.group(1))
                         for m in re.finditer(r"(?:[\d.]+|\[::\]):(\d+)->(\d+)/tcp", parts[2])}
                res.append({"name": parts[0], "image": parts[1], "kind": kind, "ports": ports})
        return res

    def stopped_containers(self, kinds=("forgejo", "gitea")):
        out = self.run(self.docker() + ["ps", "-a", "--filter", "status=exited", "--filter", "status=created",
                                        "--format", "{{.Names}}\t{{.Image}}"], check=False).stdout
        return [{"name": n, "image": i, "kind": k} for n, i in (line.split("\t", 1) for line in out.splitlines() if "\t" in line)
                for k in [next((k for k in kinds if k in i), None)] if k]

    def mounts(self, container):
        """{Ziel im Container: Quelle auf dem Host} der Bind-Mounts und Volumes."""
        out = self.run(self.docker() + ["inspect", "--format", "{{range .Mounts}}{{.Destination}}\t{{.Source}}\n{{end}}",
                                        container], check=False).stdout
        return dict(line.split("\t", 1) for line in out.splitlines() if "\t" in line)


DEFAULT_CUSTOM = "/data/gitea"  # GITEA_CUSTOM in den Images von Forgejo und Gitea


def locate_config(host, container, given=None):
    """Pfad der app.ini im Container. Prüft nur, ob Dateien existieren; liest weder sie noch Umgebungswerte außer Pfaden."""
    def sh(script):
        return host.run(host.docker() + ["exec", container, "sh", "-c", script], check=False)

    cands = [given] if given else []
    if not given:
        for line in sh("ps -o args").stdout.splitlines():
            m = re.search(r"\b(?:forgejo|gitea)\b.*?\s(?:--config|-c)[=\s]+(\S+)", line)
            if m:
                cands.append(m.group(1))
        env = sh('printf "%s\\n%s\\n" "$GITEA_APP_INI" "$GITEA_CUSTOM"').stdout.split("\n")
        app_ini, custom = (env + ["", ""])[:2]
        cands += [p for p in (app_ini, f"{custom or DEFAULT_CUSTOM}/conf/app.ini") if p]
    cands = list(dict.fromkeys(cands))
    for path in cands:
        if sh(f"test -f {shlex.quote(path)}").returncode == 0:
            return path
    custom_dir = str(Path(cands[-1]).parent.parent)
    if not given and sh(f"test -d {shlex.quote(custom_dir)}").returncode != 0:
        mounts = host.mounts(container)
        source = next((src for dst, src in sorted(mounts.items(), key=lambda m: -len(m[0]))
                       if custom_dir == dst or custom_dir.startswith(dst.rstrip("/") + "/")), "?")
        raise Fail("instance_data_missing", {"container": container, "mounts": mounts, "missing": custom_dir},
                   container=container, path=custom_dir, source=source)
    raise Fail("config_not_found", {"container": container, "searched": cands},
               container=container, paths=", ".join(cands))


# --------------------------------------------------------------------------- HTTP

def is_loopback(hostname):
    try:
        return all(ipaddress.ip_address(info[4][0]).is_loopback for info in socket.getaddrinfo(hostname, None))
    except (socket.gaierror, ValueError):
        return False


def use_ca(path):
    """Vertraut zusätzlich der Zertifizierungsstelle in `path` (nur für Aufrufe an die Instanz)."""
    global SSL_CTX
    SSL_CTX = None
    if path:
        SSL_CTX = ssl.create_default_context()
        SSL_CTX.load_verify_locations(cafile=str(path))


def check_transport(url):
    u = urllib.parse.urlparse(url)
    if u.scheme == "http" and not is_loopback(u.hostname or ""):
        raise Fail("insecure_url", url=url)


class Api:
    """HTTP-Client. `auth` ist ("token", t), ("basic", user, t), ("private", t) oder None."""

    def __init__(self, base, auth=None, prefix="/api/v1"):
        self.base = base.rstrip("/")
        self.auth = auth
        self.prefix = prefix
        if auth:
            check_transport(self.base)

    def headers(self):
        if not self.auth:
            return {}
        kind = self.auth[0]
        if kind == "token":
            return {"Authorization": "token " + self.auth[1]}
        if kind == "basic":
            return {"Authorization": "Basic " + base64.b64encode(f"{self.auth[1]}:{self.auth[2]}".encode()).decode()}
        return {"PRIVATE-TOKEN": self.auth[1]}

    def call(self, method, path, body=None, ok=(200, 201, 202, 204), soft=()):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + self.prefix + path, data=data, method=method)
        req.add_header("Accept", "application/json")
        if data is not None:
            req.add_header("Content-Type", "application/json")
        for k, v in self.headers().items():
            req.add_header(k, v)
        try:
            with urllib.request.urlopen(req, timeout=30, context=SSL_CTX) as r:
                status, raw = r.status, r.read()
                check_redirect(self.base, r.geturl())
        except urllib.error.HTTPError as e:
            check_redirect(self.base, e.geturl())
            status, raw = e.code, e.read()
        except (urllib.error.URLError, OSError) as e:
            raise Fail("api_error", status="-", method=method, path=path, body=str(e))
        payload = None
        if raw:
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = raw.decode(errors="replace")[:200]
        if status in ok or status in soft:
            return status, payload
        raise Fail("api_error", status=status, method=method, path=path, body=str(payload)[:300])

    def paged(self, path, size="limit"):
        page, out = 1, []
        sep = "&" if "?" in path else "?"
        while True:
            _, items = self.call("GET", f"{path}{sep}{size}=50&page={page}")
            if not items:
                return out
            out += items
            if len(items) < 50 and size == "per_page":
                return out
            page += 1


def check_redirect(start, final):
    """Bricht ab, wenn eine Anfrage auf einen fremden Host umgeleitet wurde (Anmelde-Proxy)."""
    a, b = urllib.parse.urlparse(start), urllib.parse.urlparse(final)
    if (a.hostname, a.port) != (b.hostname, b.port):
        raise Fail("auth_proxy", {"url": start, "redirect_host": b.hostname}, url=start, host=b.hostname)


def get_json(url, timeout=5):
    """(status, json) ohne Authentifizierung; (None, None) bei Netzfehler."""
    try:
        with urllib.request.urlopen(url, timeout=timeout, context=SSL_CTX) as r:
            check_redirect(url, r.geturl())
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        check_redirect(url, e.geturl())
        try:
            return e.code, json.loads(e.read())
        except ValueError:
            return e.code, None
    except (urllib.error.URLError, OSError, ValueError):
        return None, None


def detect_platform(url):
    """Liefert (plattform, version) oder (None, None); öffentliche Dienste am Hostnamen, sonst per HTTP."""
    url = url.rstrip("/")
    hosted = hosted_platform(url)
    if hosted:
        return hosted, None
    status, data = get_json(url + "/api/forgejo/v1/version")
    if status == 200 and isinstance(data, dict) and data.get("version"):
        return "forgejo", data["version"]
    status, data = get_json(url + "/api/v1/version")
    if status == 200 and isinstance(data, dict) and data.get("version"):
        return ("forgejo" if "+gitea" in data["version"] else "gitea"), data["version"]
    status, data = get_json(url + "/api/v4/version")
    if status == 401 and isinstance(data, dict) and "401" in str(data.get("message", "")):
        return "gitlab", None
    if status == 200 and isinstance(data, dict) and "revision" in data:
        return "gitlab", data.get("version")
    status, data = get_json(url + "/api/v3/meta")
    if status == 200 and isinstance(data, dict) and "installed_version" in data:
        return "github", data["installed_version"]
    status, data = get_json(url + "/rest/api/1.0/application-properties")
    if status == 200 and isinstance(data, dict) and "Bitbucket" in str(data.get("displayName")):
        return "bitbucket-server", data.get("version")
    return None, None


# --------------------------------------------------------------------------- SSH-Tunnel

def free_port(preferred=None):
    for port in ([preferred] if preferred else []) + [0]:
        with socket.socket() as s:
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise RuntimeError("kein freier Port")


def port_free(port):
    with socket.socket() as s:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            s.bind(("0.0.0.0", port))
            return True
        except OSError:
            return False


def port_open(port, timeout=1.0):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=timeout):
            return True
    except OSError:
        return False


class Tunnel:
    """SSH-Portweiterleitung als Kindprozess; ohne ControlMaster, den OpenSSH unter Windows nicht kennt."""

    def __init__(self, ssh_host, remote_port, local_port=None, timeout=30):
        self.ssh_host = ssh_host
        self.remote_port = remote_port
        self.local_port = local_port or free_port()
        self.timeout = timeout
        self.proc = None

    def __enter__(self):
        argv = ["ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
                "-L", f"127.0.0.1:{self.local_port}:localhost:{self.remote_port}", self.ssh_host]
        self.err = err = tempfile.TemporaryFile()
        try:
            self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=err)
        except OSError as e:
            err.close()
            raise Fail("cmd_error", cmd=shlex.join(argv[:4]), err=str(e))
        deadline = time.time() + self.timeout
        while not port_open(self.local_port, 0.5):
            if self.proc.poll() is not None or time.time() > deadline:
                err.seek(0)
                msg = err.read().decode("utf-8", "replace").strip()[-400:] or f"> {self.timeout} s"
                self.__exit__()
                raise Fail("cmd_error", cmd=shlex.join(argv[:4]), err=msg)
            time.sleep(0.2)
        return f"http://127.0.0.1:{self.local_port}"

    def __exit__(self, *exc):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
        if getattr(self, "err", None):
            self.err.close()
            self.err = None


def ssh_resolved(ssh_host):
    out = run(["ssh", "-G", ssh_host]).stdout
    return dict(line.split(" ", 1) for line in out.splitlines() if " " in line).get("hostname", ssh_host)


def keyscan(host, hostname, port):
    out = host.run(["ssh-keyscan", "-p", str(port), hostname], check=False).stdout
    return [" ".join(line.split()[1:3]) for line in out.splitlines() if line and not line.startswith("#")]


def parse_ssh_url(ssh_url, default_host):
    """(host, port) aus `ssh://git@host:port/pfad.git` oder `git@host:pfad.git`."""
    m = re.match(r"ssh://[^@]+@([^:/]+)(?::(\d+))?/", ssh_url)
    if m:
        return m.group(1), int(m.group(2) or 22)
    m = re.match(r"[^@]+@([^:]+):", ssh_url)
    return (m.group(1), 22) if m else (default_host, None)


def parse_ini(text):
    section, out = "", {}
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            section = line[1:-1].strip()
        elif "=" in line and not line.startswith(("#", ";")):
            k, v = line.split("=", 1)
            out[(section, k.strip())] = v.strip().strip('"').strip("`")
    return out


# --------------------------------------------------------------------------- MCP-Server

def release_os(lower=True):
    """(Betriebssystem, Archiv-Endung) in der Schreibweise von GoReleaser."""
    name = platform.system()
    return (name.lower() if lower else name), ("zip" if WINDOWS else "tar.gz")


def release_binary(server, releases_url, archive_name, sums_name):
    """Lädt ein Release-Binary, prüft SHA-256 gegen die Prüfsummendatei und legt es nach ~/.local/bin."""
    target = home() / ".local" / "bin" / (server + EXE)
    for cand in (shutil.which(server), target):
        if cand and Path(cand).is_file() and os.access(cand, os.X_OK):
            return str(cand), None
    try:
        with urllib.request.urlopen(releases_url, timeout=30) as r:
            rel = json.loads(r.read())
        assets = {a["name"]: a["browser_download_url"] for a in rel["assets"]}
        version = rel["tag_name"].lstrip("v")
        archive, sums = archive_name(version), sums_name(version)
        if archive not in assets or sums not in assets:
            raise RuntimeError(f"kein Release-Archiv {archive}")
        with urllib.request.urlopen(assets[sums], timeout=30) as r:
            checksums = dict(reversed(line.split()) for line in r.read().decode().splitlines() if line.strip())
        with urllib.request.urlopen(assets[archive], timeout=120) as r:
            blob = r.read()
        if hashlib.sha256(blob).hexdigest() != checksums.get(archive):
            raise RuntimeError("SHA-256 stimmt nicht")
        if archive.endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(blob)) as zf:
                member = next(n for n in zf.namelist() if Path(n).name == server + EXE)
                data = zf.read(member)
        else:
            with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
                member = next(m for m in tar.getmembers() if Path(m.name).name == server and m.isfile())
                data = tar.extractfile(member).read()
    except Exception as e:  # noqa: BLE001 – jeder Fehler wird als mcp_download gemeldet
        raise Fail("mcp_download", server=server, err=str(e))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")

    tmp.write_bytes(data)
    tmp.chmod(0o755)
    tmp.replace(target)
    return str(target), t("w_mcp_checksum_only", server=server, version=version)


STARTER = """#!/bin/sh
# Erzeugt von {name}. Startet den MCP-Server für die Instanz {inst}; der Token wird aus der Datei gelesen.
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
{prelude}exec {argv}
"""

# Windows: kein /bin/sh und kein ControlMaster. Der Starter ist ein Python-Skript; einen nötigen Tunnel
# startet er als Kindprozess und beendet ihn mit dem MCP-Server.
STARTER_PY = '''# Erzeugt von {name}. Startet den MCP-Server für die Instanz {inst}; der Token wird aus der Datei gelesen.
import os
import socket
import subprocess
import sys
import time

DIR = os.path.dirname(os.path.abspath(__file__))
ARGV = {argv!r}
LOCAL = "127.0.0.1:%d" % {lport!r} if {lport!r} else None
ENV = {env!r}
TOKEN_ENV = {token_env!r}
TOKEN_FILE_ENV = {token_file_env!r}
TUNNEL = {tunnel!r}


def port_open(port):
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


env = dict(os.environ, **ENV)
token = os.path.join(DIR, "token")
if TOKEN_ENV:
    with open(token, encoding="utf-8") as f:
        env[TOKEN_ENV] = f.read().strip()
if TOKEN_FILE_ENV:
    env[TOKEN_FILE_ENV] = token
tunnel = None
if TUNNEL:
    # Jeder Start bekommt einen eigenen freien Port; so beendet keine Sitzung den Tunnel einer anderen.
    host, _, rport = TUNNEL
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        lport = s.getsockname()[1]
    ARGV = [a.replace(LOCAL, "127.0.0.1:%d" % lport) for a in ARGV]
    tunnel = subprocess.Popen(["ssh", "-N", "-o", "BatchMode=yes", "-o", "ExitOnForwardFailure=yes",
                               "-L", "127.0.0.1:%d:localhost:%d" % (lport, rport), host],
                              stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    deadline = time.time() + 30
    while not port_open(lport):
        if tunnel.poll() is not None or time.time() > deadline:
            tunnel.kill()
            sys.exit("{name}: SSH-Tunnel zu %s kam nicht zustande / SSH tunnel to %s failed" % (host, host))
        time.sleep(0.2)
try:
    sys.exit(subprocess.call(ARGV, env=env))
finally:
    if tunnel and tunnel.poll() is None:
        tunnel.terminate()
'''

TUNNEL = """SOCK="$DIR/tunnel.sock"
if ! ssh -S "$SOCK" -O check {host} 2>/dev/null; then
  ssh -f -N -M -S "$SOCK" -o BatchMode=yes -o ExitOnForwardFailure=yes -L 127.0.0.1:{lport}:localhost:{rport} {host}
fi
"""


def starter_path(inst):
    return inst_dir(inst) / ("start-mcp.py" if WINDOWS else "start-mcp")


def starter_command(starter):
    """Aufruf des Starters, wie Claude Code ihn ausführt: unter Windows über den Python-Interpreter."""
    return [sys.executable, str(starter)] if WINDOWS else [str(starter)]


def write_starter(inst, cfg, spec):
    """Schreibt den Starter für `spec` = {"argv", "token_env"?, "token_file_env"?}; liefert (pfad, geändert)."""
    # Node ergänzt seinen Zertifikatsspeicher, Go (forgejo-/gitea-mcp) ersetzt ihn unter Linux und macOS.
    env = {"NODE_EXTRA_CA_CERTS": cfg["ca_cert"], "SSL_CERT_FILE": cfg["ca_cert"]} if cfg.get("ca_cert") else {}
    path = starter_path(inst)
    if WINDOWS:
        tunnel = (cfg["ssh_host"], cfg["mcp_port"], cfg["web_port"]) if cfg.get("ssh_host") else None
        content = STARTER_PY.format(name=NAME, inst=inst, argv=list(spec["argv"]), env=env, tunnel=tunnel,
                                    lport=cfg.get("mcp_port") if tunnel else None,
                                    token_env=spec.get("token_env"), token_file_env=spec.get("token_file_env"))
    else:
        prelude = ""
        if cfg.get("ssh_host"):
            prelude = TUNNEL.format(host=shlex.quote(cfg["ssh_host"]), lport=cfg["mcp_port"], rport=cfg["web_port"])
        if env:
            prelude += "export " + " ".join(f"{k}={shlex.quote(v)}" for k, v in env.items()) + "\n"
        if spec.get("token_env"):
            prelude += f'{spec["token_env"]}="$(cat "$DIR/token")"\nexport {spec["token_env"]}\n'
        if spec.get("token_file_env"):
            prelude += f'export {spec["token_file_env"]}="$DIR/token"\n'
        content = STARTER.format(name=NAME, inst=inst, prelude=prelude, argv=shlex.join(map(str, spec["argv"])))
    changed = not path.exists() or path.read_text(encoding="utf-8") != content
    if changed:
        write_private(path, content, mode=0o700)
    return path, changed


def mcp_registered(server, command):
    """True, wenn `server` im Benutzer-Scope genau mit `command` (Liste) registriert ist."""
    out = run([claude_cli(), "mcp", "get", server], check=False)
    if out.returncode != 0:
        return False
    fields = dict(line.strip().split(":", 1) for line in out.stdout.splitlines() if ":" in line)
    return (fields.get("Scope", "").strip().startswith("User config")
            and fields.get("Command", "").strip() == command[0]
            and fields.get("Args", "").strip() == " ".join(command[1:]))


def mcp_check(command, bot, timeout=30):
    """Startet den MCP-Server wie Claude Code (stdio) und prüft Handshake, Tools und das angemeldete Konto.

    Liefert {"ok", "server", "tools", "login"} und bei einem Fehler `step` und `error`. stderr des Servers
    wird verworfen, Antworten werden nur auf diese Felder ausgewertet; so erscheint kein Geheimnis.
    """
    res = {"ok": False, "server": None, "tools": 0, "login": None}
    try:
        p = subprocess.Popen(list(map(str, command)), stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL, text=True, encoding="utf-8", errors="replace")
    except OSError as e:
        return {**res, "step": "start", "error": str(e)}
    lines = queue.Queue()

    def reader():
        try:
            for line in p.stdout:
                lines.put(line)
        except (OSError, ValueError):  # Pipe beim Aufräumen geschlossen
            pass
        lines.put(None)

    threading.Thread(target=reader, daemon=True).start()
    deadline = time.time() + timeout

    def call(ident, method, params=None):
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "id": ident, "method": method, "params": params or {}}) + "\n")
        p.stdin.flush()
        while True:
            try:
                line = lines.get(timeout=max(0.0, deadline - time.time()))
            except queue.Empty:
                raise TimeoutError(f"> {timeout} s") from None
            if line is None:
                raise EOFError("server exited")
            try:
                msg = json.loads(line)
            except ValueError:
                continue
            if msg.get("id") == ident:
                if "error" in msg:
                    raise RuntimeError(str(msg["error"].get("message", msg["error"]))[:200])
                return msg.get("result") or {}

    step = "initialize"
    try:
        info = call(1, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                      "clientInfo": {"name": NAME, "version": "1"}}).get("serverInfo", {})
        res["server"] = " ".join(filter(None, (info.get("name"), info.get("version"))))
        p.stdin.write(json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}) + "\n")
        p.stdin.flush()
        step = "tools/list"
        names = [tool.get("name") for tool in call(2, "tools/list").get("tools", [])]
        res["tools"] = len(names)
        if not names:
            raise RuntimeError("no tools")
        if "get_my_user_info" in names:
            step = "get_my_user_info"
            out = call(3, "tools/call", {"name": "get_my_user_info", "arguments": {}})
            text = "".join(c.get("text", "") for c in out.get("content", []))
            m = re.search(r'"(?:login|UserName|username)"\s*:\s*"([^"]+)"', text)
            if out.get("isError"):
                raise RuntimeError(text[:200])
            res["login"] = m.group(1) if m else None  # unbekanntes Antwortformat: Login bleibt offen
            if res["login"] and res["login"] != bot:
                step = "login"
                raise RuntimeError(res["login"])
        res["ok"] = True
        return res
    except (OSError, ValueError, RuntimeError, TimeoutError, EOFError) as e:
        return {**res, "step": step, "error": str(e)}
    finally:
        if p.poll() is None:
            p.terminate()
            try:
                p.wait(5)
            except subprocess.TimeoutExpired:
                p.kill()
        for pipe in (p.stdin, p.stdout):
            try:
                pipe.close()
            except OSError:
                pass


def register_mcp(server, command):
    """Registriert den MCP-Server nur, wenn er fehlt oder abweicht; liefert (name, geändert)."""
    command = list(map(str, command))
    if mcp_registered(server, command):
        return server, False
    run([claude_cli(), "mcp", "remove", server, "-s", "user"], check=False)
    run([claude_cli(), "mcp", "add", "-s", "user", server, "--", *command])
    return server, True


# --------------------------------------------------------------------------- Adapter: Forgejo und Gitea

class GiteaFamily:
    """Gemeinsamer Adapter für Forgejo und Gitea; Unterschiede stehen in den Unterklassen."""

    name = cli = label = None
    api_prefix = "/api/v1"
    admin_scopes = "write:admin,write:repository,write:user,write:issue,write:organization"
    # read:organization: forgejo-mcp und gitea-mcp lösen Labels immer auch gegen Org-Labels auf.
    client_scopes = ["write:repository", "write:issue", "read:user", "read:organization"]

    def __init__(self, cfg, operator=None):
        self.cfg = cfg
        self.host = Host(cfg.get("ssh_host"))
        self.container = cfg.get("container")
        self.admin_exec = cfg.get("admin_exec")
        self.operator = operator or cfg.get("operator")
        self.warnings = []
        self.api = None
        self._tunnel = None
        self._config = None

    # --- Admin-Zugang über die CLI der Plattform
    def config_path(self):
        """app.ini im Container; bei `--admin-exec` nur, wenn `--config` angegeben ist."""
        if self._config is None:
            self._config = (locate_config(self.host, self.container, self.cfg.get("config")) if self.container
                            else self.cfg.get("config") or "")
        return self._config

    def cli_run(self, args):
        config = ["--config", self.config_path()] if self.config_path() else []
        if self.admin_exec:
            return self.host.run(shlex.split(self.admin_exec) + config + args)
        return self.host.run(self.host.docker() + ["exec", "-u", "git", self.container, self.cli] + config + args)

    def read_file(self, path):
        """Datei im Container, bei `--admin-exec` direkt auf dem Host der Instanz."""
        prefix = self.host.docker() + ["exec", self.container] if self.container else []
        p = self.host.run(prefix + ["cat", path], check=False)
        return p.stdout if p.returncode == 0 else None

    def admins(self):
        names = []
        for line in self.cli_run(["admin", "user", "list", "--admin"]).stdout.splitlines()[1:]:
            cols = line.split()
            if len(cols) >= 2 and cols[0].isdigit():
                names.append(cols[1])
        return names

    # --- Sitzung mit vorübergehendem Admin-Token
    def __enter__(self):
        if not self.operator:
            admins = self.admins()
            if not admins:
                raise Fail("no_admin_user")
            if len(admins) > 1:
                raise Fail("operator_ambiguous", {"admins": admins}, admins=", ".join(admins))
            self.operator = admins[0]
        try:
            if self.cfg.get("ssh_host"):
                self._tunnel = Tunnel(self.cfg["ssh_host"], self.cfg["web_port"])
                self.base = self._tunnel.__enter__()
            else:
                self.base = self.cfg["url"]
            self.token_name = RUN_TOKEN_PREFIX + datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S") + "-" + secrets.token_hex(2)
            out = self.cli_run(["admin", "user", "generate-access-token", "-u", self.operator, "-t", self.token_name,
                                "--scopes", self.admin_scopes, "--raw"]).stdout.strip()
            self.api = Api(self.base, self.admin_auth(out.splitlines()[-1].strip()), self.api_prefix)
            for tok in self.list_tokens(self.operator):
                if tok["name"].startswith((RUN_TOKEN_PREFIX, LEGACY_PREFIXES[0])) and tok["name"] != self.token_name:
                    self.delete_token(self.operator, tok["id"])
        except BaseException:
            self.__exit__()
            raise
        return self

    def __exit__(self, *exc):
        try:
            if self.api:
                self.delete_token(self.operator, self.token_name)
        except Fail:
            self.warnings.append(t("w_run_token_left", name=self.token_name))
        finally:
            if self._tunnel:
                self._tunnel.__exit__()

    # --- Tokens (hier unterscheiden sich Forgejo und Gitea)
    def admin_auth(self, token):
        return ("token", token)

    def tokens_path(self, user):
        return f"/admin/users/{user}/tokens"

    def list_tokens(self, user):
        return self.api.call("GET", self.tokens_path(user))[1] or []

    def delete_token(self, user, ident):
        self.api.call("DELETE", f"{self.tokens_path(user)}/{ident}", soft=(404,))

    def create_token(self, user, name, scopes):
        return self.api.call("POST", self.tokens_path(user), {"name": name, "scopes": scopes})[1]["sha1"]

    # --- Einrichtung
    def health(self):
        text = self.read_file(self.config_path()) if self.config_path() else None
        if text is None:
            return {}, [t("w_health_skipped")]
        ini = parse_ini(text)
        warn = [] if ini.get(("security", "SECRET_KEY")) else [t("w_secret_key", platform=self.label)]
        if (ini.get(("server", "DISABLE_SSH")) or "").lower() == "true":
            warn.append(t("w_ssh_disabled", platform=self.label))
        return ini, warn

    def ssh_endpoint(self, ini, url):
        port = int(ini.get(("server", "SSH_PORT")) or 22)
        hostname = ssh_resolved(self.cfg["ssh_host"]) if self.cfg.get("ssh_host") else \
            (ini.get(("server", "SSH_DOMAIN")) or urllib.parse.urlparse(url).hostname)
        return hostname, port

    def ssh_user(self, ini):
        # Reihenfolge wie in Forgejo/Gitea; ohne Container ist RUN_USER meist nicht `git`.
        return (ini.get(("server", "SSH_USER")) or ini.get(("server", "BUILTIN_SSH_SERVER_USER"))
                or ini.get(("", "RUN_USER")) or "git")

    def host_keys(self, ssh_hostname, ssh_port):
        # Admin-Zugang läuft immer auf dem Host der Instanz; dort liegen die Keys, Scan nur über Loopback.
        keys = []
        for typ in HOSTKEY_TYPES:
            txt = self.read_file(f"/data/ssh/ssh_host_{typ}_key.pub")
            if txt:
                keys.append(" ".join(txt.split()[:2]))
        # `localhost` kann zuerst auf ::1 zeigen, während der Server nur auf 127.0.0.1 lauscht; daher beide.
        for addr in ("127.0.0.1", "::1"):
            if not keys:
                keys = keyscan(self.host, addr, ssh_port)
        if not keys:
            raise Fail("no_host_keys", port=ssh_port)
        return keys

    def ensure_bot(self):
        status, _ = self.api.call("GET", f"/users/{BOT}", soft=(404,))
        if status == 404:
            self.api.call("POST", "/admin/users", {
                "username": BOT, "email": f"{BOT}@noreply.localhost", "full_name": BOT_FULLNAME,
                "password": secrets.token_urlsafe(32), "must_change_password": False,
                "restricted": True, "send_notify": False})
        self.api.call("PATCH", f"/admin/users/{BOT}", {
            "login_name": BOT, "source_id": 0, "restricted": True,
            "max_repo_creation": 0, "allow_create_organization": False, "full_name": BOT_FULLNAME})

    def bot_keys(self):
        return [{"id": k["id"], "title": k["title"], "key": " ".join(k["key"].split()[:2])}
                for k in self.api.call("GET", f"/users/{BOT}/keys")[1] or []]

    def add_bot_key(self, title, pub):
        self.api.call("POST", f"/admin/users/{BOT}/keys", {"title": title, "key": pub, "read_only": False})

    def delete_bot_key(self, key_id):
        self.api.call("DELETE", f"/admin/users/{BOT}/keys/{key_id}", soft=(404,))

    def client_token(self, name):
        for tok in self.list_tokens(BOT):
            if tok["name"] == name:
                self.delete_token(BOT, tok["id"])
        return self.create_token(BOT, name, self.client_scopes), None

    def bot_token_valid(self, token):
        status, me = Api(self.base, ("token", token), self.api_prefix).call("GET", "/user", soft=(401, 403))
        return status == 200 and me.get("login") == BOT

    def bot_token_scopes(self, name):
        """Scopes des Bot-Tokens `name`; None, wenn es ihn nicht gibt oder die Plattform keine meldet."""
        for tok in self.list_tokens(BOT):
            if tok["name"] == name:
                return tok.get("scopes")
        return None

    def bot_token_names(self):
        return [tok["name"] for tok in self.list_tokens(BOT)]

    def revoke_token(self, name):
        for tok in self.list_tokens(BOT):
            if tok["name"] == name:
                self.delete_token(BOT, tok["id"])

    # --- Repositories
    def owners(self):
        return [o["username"] for o in self.api.paged("/user/orgs")]

    def user_info(self, name):
        """Name und E-Mail eines Kontos, als Vorschlag für die Git-Identität."""
        user = self.api.call("GET", f"/users/{name}")[1] or {}
        return {"name": user.get("full_name") or user.get("login") or name, "email": user.get("email") or None}

    def missing_repos(self):
        owners = {self.operator, *self.owners()}
        missing = []
        for repo in self.api.paged("/user/repos"):
            if repo["owner"]["login"] in owners:
                status, _ = self.api.call("GET", f"/repos/{repo['full_name']}/collaborators/{BOT}", soft=(404,))
                if status == 404:
                    missing.append(repo["full_name"])
        return missing

    def grant(self, full):
        self.api.call("PUT", f"/repos/{full}/collaborators/{BOT}", {"permission": "write"})

    def get_repo(self, full):
        status, repo = self.api.call("GET", f"/repos/{full}", soft=(404,))
        return None if status == 404 else repo

    def create_repo(self, owner, name, private):
        body = {"name": name, "private": private, "auto_init": False, "default_branch": "main"}
        path = "/user/repos" if owner == self.operator else f"/orgs/{owner}/repos"
        return self.api.call("POST", path, body)[1]

    def ensure_milestone(self, full, title):
        _, milestones = self.api.call("GET", f"/repos/{full}/milestones?state=all&limit=50")
        found = next((m for m in milestones or [] if m["title"] == title), None)
        return found or self.api.call("POST", f"/repos/{full}/milestones", {"title": title})[1]

    def repo_view(self, repo):
        return {"private": repo.get("private"), "html_url": repo.get("html_url"), "archived": repo.get("archived")}

    def board_url(self, full):
        return f"{self.cfg['url']}/{full}/projects/new"

    def archive(self, full, undo):
        return self.api.call("PATCH", f"/repos/{full}", {"archived": not undo})[1].get("archived")

    def delete_repo(self, full):
        self.api.call("DELETE", f"/repos/{full}")
        return []

    # --- Arbeit als Bot (Client-Token)
    @classmethod
    def bot_api(cls, base, token):
        return Api(base, ("token", token), cls.api_prefix)

    @classmethod
    def dependency(cls, api, full, issue, blocker, remove):
        owner, repo = full.split("/", 1)
        if blocker is not None:
            api.call("DELETE" if remove else "POST", f"/repos/{full}/issues/{issue}/dependencies",
                     {"owner": owner, "repo": repo, "index": blocker}, soft=(404,) if remove else ())
        _, deps = api.call("GET", f"/repos/{full}/issues/{issue}/dependencies")
        return [d["number"] for d in deps or []]

    # --- MCP-Server
    def mcp_setup(self, inst):
        raise NotImplementedError


class Forgejo(GiteaFamily):
    name, cli, label = "forgejo", "forgejo", "Forgejo"

    def mcp_setup(self, inst):
        arch = {"x86_64": "amd64", "amd64": "amd64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())
        osname, ext = release_os()
        binary, note = release_binary(
            "forgejo-mcp", "https://git.b4mad.industries/api/v1/repos/agentic-forges/forgejo-mcp/releases/latest",
            lambda v: f"forgejo-mcp_{v}_{osname}_{arch}.{ext}", lambda v: f"forgejo-mcp_{v}_checksums.txt")
        spec = {"argv": [binary, "--transport", "stdio", "--url", self.cfg["mcp_url"]], "token_env": "FORGEJO_ACCESS_TOKEN"}
        return spec, [note] if note else []


class Gitea(GiteaFamily):
    name, cli, label = "gitea", "gitea", "Gitea"

    # Gitea kennt keine /admin/users/{u}/tokens; /users/{u}/tokens verlangt Basic-Authentifizierung.
    def admin_auth(self, token):
        return ("basic", self.operator, token)

    def tokens_path(self, user):
        return f"/users/{user}/tokens"

    def mcp_setup(self, inst):
        arch = {"x86_64": "x86_64", "amd64": "x86_64", "aarch64": "arm64", "arm64": "arm64"}.get(platform.machine().lower())
        osname, ext = release_os(lower=False)
        binary, note = release_binary(
            "gitea-mcp", "https://gitea.com/api/v1/repos/gitea/gitea-mcp/releases/latest",
            lambda v: f"gitea-mcp_{osname}_{arch}.{ext}", lambda v: f"gitea-mcp_{v}_checksums.txt")
        spec = {"argv": [binary, "-t", "stdio", "-H", self.cfg["mcp_url"]], "token_file_env": "GITEA_ACCESS_TOKEN_FILE"}
        return spec, [note] if note else []


# --------------------------------------------------------------------------- Konto-Modus: jede Plattform per SSH

# Plattformen, die schon laufen und bei denen nur das Konto des Betreibers per SSH-Schlüssel angemeldet wird.
# keys: Seite zum Eintragen des Schlüssels; greeting: Antwort von `ssh -T` mit dem Kontonamen;
# fingerprints: Quelle zum Vergleich der Host-Keys; remote: Form der Remote-URL.
ACCOUNT_PRODUCTS = {
    "gitlab": {"label": "GitLab", "keys": "{url}/-/user_settings/ssh_keys", "greeting": r"Welcome to GitLab, @([\w.-]+)!",
               "fingerprints": "{url}/help/instance_configuration#ssh-host-keys-fingerprints"},
    "github": {"label": "GitHub", "keys": "{url}/settings/keys", "greeting": r"Hi ([\w.-]+)! You've successfully authenticated",
               "fingerprints": "https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/githubs-ssh-key-fingerprints"},
    "bitbucket": {"label": "Bitbucket", "keys": "https://bitbucket.org/account/settings/ssh-keys/",
                  "greeting": r"logged in as ([\w-]+(?:\.[\w-]+)*)", "fingerprints": "https://bitbucket.org/site/ssh"},
    "bitbucket-server": {"label": "Bitbucket Data Center", "keys": "{url}/plugins/servlet/ssh/account/keys",
                         "ssh_port": 7999, "remote": "ssh"},
    # Azure DevOps nimmt nur RSA-Schlüssel an.
    "azure": {"label": "Azure DevOps", "keys": "{url}/_usersSettings/keys", "key_type": "rsa", "remote": "v3",
              "fingerprints": "https://learn.microsoft.com/azure/devops/repos/git/use-ssh-keys-to-authenticate"},
    "forgejo": {"label": "Forgejo", "keys": "{url}/user/settings/keys", "greeting": r"Hi there, ([\w.-]+)!"},
    "gitea": {"label": "Gitea", "keys": "{url}/user/settings/keys", "greeting": r"Hi there, ([\w.-]+)!"},
    "git": {"label": "Git", "keys": None},
}
HOSTED = {"github.com": "github", "gitlab.com": "gitlab", "bitbucket.org": "bitbucket", "dev.azure.com": "azure",
          "ssh.dev.azure.com": "azure", "codeberg.org": "forgejo", "gitea.com": "gitea"}
# Antworten nach erfolgreicher Anmeldung, wenn der Server nur die Shell verweigert (ssh endet dann teils mit 255).
SSH_AUTHENTICATED = ("Shell access is not supported", "shell request failed", "Interactive git shell is not enabled",
                     "does not provide shell access", "successfully authenticated")
SSH_UNREACHABLE = ("Could not resolve", "Connection refused", "timed out", "No route to host", "Network is unreachable",
                   "Host key verification failed", "Connection closed", "Connection reset", "kex_exchange")


def hosted_platform(url):
    """Plattform eines bekannten öffentlichen Dienstes anhand des Hostnamens; None für eigene Instanzen."""
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    return "azure" if host.endswith(".visualstudio.com") else HOSTED.get(host)


def is_account(cfg):
    """True, wenn die Instanz nur mit dem Konto des Betreibers per SSH verbunden ist (ohne Bot und Token)."""
    return cfg.get("mode") == "konto" or cfg.get("platform", "forgejo") not in PLATFORMS


def label_of(cfg):
    return ACCOUNT_PRODUCTS.get(cfg.get("platform", "forgejo"), {}).get("label") or cfg.get("platform")


def default_ssh_hostname(plat, host):
    if plat == "azure" and (host == "dev.azure.com" or host.endswith(".visualstudio.com")):
        return "ssh.dev.azure.com"
    return host


def account_remote(cfg, repo):
    """Remote-URL über den SSH-Alias; `repo` ist eigentümer/name, gruppe/…/name bzw. org/projekt/name."""
    if is_account(cfg) and cfg.get("platform") == "git":  # Pfad wie angegeben; absolut bleibt absolut
        return f"ssh://{cfg['ssh_alias']}{repo}" if repo.startswith("/") else f"{cfg['ssh_alias']}:{repo}"
    repo = repo.strip("/")
    repo = repo[:-4] if repo.endswith(".git") else repo
    form = ACCOUNT_PRODUCTS.get(cfg.get("platform"), {}).get("remote") if is_account(cfg) else None
    if form == "v3":
        return f"{cfg['ssh_alias']}:v3/{repo}"
    if form == "ssh":
        return f"ssh://{cfg['ssh_alias']}/{repo}.git"
    return f"{cfg['ssh_alias']}:{repo}.git"


def account_ssh_user(plat, ssh_alias, host, port):
    """(angemeldet, konto) für den Client-Schlüssel; konto ist None, wenn die Plattform ihn nicht nennt."""
    p = run(["ssh", "-T", "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", ssh_alias], check=False, timeout=30)
    out = p.stdout + p.stderr
    rx = ACCOUNT_PRODUCTS.get(plat, {}).get("greeting")
    m = re.search(rx, out) if rx else None
    if m:
        return True, m.group(1)
    if "Permission denied" in out:
        return False, None
    if any(e in out for e in SSH_AUTHENTICATED):
        return True, None
    # ssh meldet eigene Fehler mit 255; jede andere Antwort kommt vom Server, der den Schlüssel angenommen hat.
    if p.returncode == 255 or any(e in out for e in SSH_UNREACHABLE):
        raise Fail("ssh_unreachable", {"host": host, "port": port}, host=host, port=port, err=out.strip()[-200:] or "-")
    return True, None


def trusted_host_keys(plat, url):
    """Host-Keys aus einer HTTPS-Quelle des Anbieters (GitHub, Bitbucket Cloud); None, wenn es keine gibt."""
    u = urllib.parse.urlparse(url)
    host = u.hostname
    if u.scheme != "https":  # über HTTP könnte jeder Host-Keys unterschieben
        return None
    try:
        if plat == "github":
            status, data = get_json("https://api.github.com/meta" if host == "github.com" else url + "/api/v3/meta", 10)
            keys = data.get("ssh_keys") if status == 200 and isinstance(data, dict) else None
            return [" ".join(k.split()[:2]) for k in keys] or None if keys else None
        if plat == "bitbucket" and host == "bitbucket.org":
            with urllib.request.urlopen("https://bitbucket.org/site/ssh", timeout=10) as r:
                text = r.read().decode("utf-8", "replace")
            keys = []
            for parts in (line.split() for line in text.splitlines()):
                i = next((i for i, tok in enumerate(parts[:-1]) if tok.startswith(("ssh-", "ecdsa-"))), None)
                if i is not None:
                    keys.append(f"{parts[i]} {parts[i + 1]}")
            return keys or None
    except (Fail, urllib.error.URLError, OSError, ValueError):
        return None
    return None


def fingerprints(keys):
    out = run(["ssh-keygen", "-lf", "-"], input="".join(f"x {k}\n" for k in keys), check=False).stdout
    return [" ".join(line.split()[i] for i in (1, 3)) for line in out.splitlines() if len(line.split()) >= 4]


def setup_account(args, cfg, inst, client, warnings):
    """Ohne Token: Client-Schlüssel, Host-Key-Pinning und SSH-Alias für das Konto des Betreibers."""
    plat = cfg["platform"]
    prod = ACCOUNT_PRODUCTS[plat]
    url_host = urllib.parse.urlparse(cfg["url"]).hostname
    standard = default_ssh_hostname(plat, url_host)
    hostname = args.ssh_hostname or cfg.get("ssh_hostname") or standard
    port = args.ssh_port or cfg.get("ssh_port") or prod.get("ssh_port", 22)
    keyfile = keyfile_for(inst)
    private_dir(keyfile.parent)
    if not keyfile.exists():
        typ = ["-t", "rsa", "-b", "4096"] if prod.get("key_type") == "rsa" else ["-t", "ed25519"]
        run(["ssh-keygen", "-q", *typ, "-N", "", "-C", f"{NAME}-{client}@{inst}", "-f", str(keyfile)])
    pub = " ".join(Path(str(keyfile) + ".pub").read_text(encoding="utf-8").split()[:2])
    if cfg.get("pinned") != [hostname, port] or not cfg.get("host_keys"):
        keys = trusted_host_keys(plat, cfg["url"]) if hostname == standard and port == 22 else None
        if not keys:
            keys = keyscan(Host(), hostname, port)
            if not keys:
                raise Fail("ssh_unreachable", {"host": hostname, "port": port}, host=hostname, port=port, err="ssh-keyscan")
            if not is_loopback(hostname):
                source = (prod.get("fingerprints") or "").format(url=cfg["url"])
                warnings.append(t("w_hostkey_tofu", host=hostname, port=port, url=source) if source
                                else t("w_hostkey_tofu_generic", host=hostname, port=port))
        update_known_hosts(inst, keys)
        cfg["host_keys"] = fingerprints(keys)
        cfg["pinned"] = [hostname, port]
    ssh_user = args.ssh_user or cfg.get("ssh_user") or "git"
    update_ssh_config(inst, hostname, port, keyfile, user=ssh_user)
    for key in ("bot", "container", "admin_exec", "config", "mcp_server", "mcp_port", "mcp_url", "token_name"):
        cfg.pop(key, None)
    cfg.update({"ssh_alias": alias(inst), "ssh_hostname": hostname, "ssh_port": port, "ssh_user": ssh_user,
                "mode": "konto"})
    save_config(inst, cfg)
    authenticated, account = account_ssh_user(plat, alias(inst), hostname, port)
    if not authenticated:
        keys_url = prod["keys"].format(url=cfg["url"]) if prod.get("keys") else None
        details = {"public_key": pub, "title": f"{NAME}-{client}", "add_key_url": keys_url,
                   "host_key_fingerprints": cfg["host_keys"], "warnings": warnings}
        if keys_url:
            raise Fail("ssh_key_required", details, label=prod["label"], url=keys_url, title=f"{NAME}-{client}")
        raise Fail("ssh_key_required_generic", details, host=hostname, title=f"{NAME}-{client}")
    cfg["account"] = account
    save_config(inst, cfg)
    return {"instance": inst, "url": cfg["url"], "platform": plat, "mode": "konto", "account": account,
            "client": client, "ssh_alias": alias(inst), "ssh_hostname": hostname, "ssh_port": port,
            "host_key_fingerprints": cfg["host_keys"]}, warnings


PLATFORMS = {"forgejo": Forgejo, "gitea": Gitea}


def adapter(cfg, operator=None):
    if is_account(cfg):
        raise Fail("account_unsupported", label=label_of(cfg))
    use_ca(cfg.get("ca_cert"))
    return PLATFORMS[cfg.get("platform", "forgejo")](cfg, operator)


# --------------------------------------------------------------------------- Migration von igit

def migrate_legacy():
    """Stellt Einrichtungen des Vorgängers `igit` auf `gitlink` um; idempotent, nur lokale Daten."""
    notes = []
    old_root = config_root(LEGACY)
    if not old_root.is_dir():
        return notes
    for old_cfg in sorted(old_root.glob("*/config.json")):
        inst = old_cfg.parent.name
        if inst_dir(inst).exists():
            continue
        cfg = json.loads(old_cfg.read_text(encoding="utf-8"))
        private_dir(config_root())
        shutil.move(str(old_cfg.parent), str(inst_dir(inst)))
        for suffix in ("", ".pub"):
            src = Path(str(keyfile_for(inst, LEGACY)) + suffix)
            if src.exists():
                src.rename(Path(str(keyfile_for(inst)) + suffix))
        kh = home() / ".ssh" / "known_hosts"
        old_prefix = alias(inst, LEGACY) + " "
        keys = [line[len(old_prefix):] for line in (kh.read_text(encoding="utf-8").splitlines() if kh.exists() else [])
                if line.startswith(old_prefix)]
        update_known_hosts(inst, [], remove=True, name=LEGACY)
        update_known_hosts(inst, keys)
        update_ssh_config(inst, "", 0, "", remove=True, name=LEGACY)
        if cfg.get("ssh_hostname"):
            update_ssh_config(inst, cfg["ssh_hostname"], cfg.get("ssh_port", 22), keyfile_for(inst),
                              user=cfg.get("ssh_user", "git"))
        old_server = cfg.pop("mcp_server", None)
        if old_server:
            run([claude_cli(), "mcp", "remove", old_server, "-s", "user"], check=False)
        cfg.update({"platform": cfg.get("platform", "forgejo"), "instance": inst, "ssh_alias": alias(inst),
                    "token_name": LEGACY_PREFIXES[1] + cfg.get("client", ""), "migrated_from": LEGACY})
        cfg["dirs"] = sorted(set(cfg.get("dirs", [])) | {str(Path.cwd())})
        for d in cfg["dirs"]:
            relink_dir(Path(d), inst)
        starter_path(inst).unlink(missing_ok=True)
        save_config(inst, cfg)
        if old_server:
            try:
                spec, _ = adapter(cfg).mcp_setup(inst)
                if spec:
                    starter, _ = write_starter(inst, cfg, spec)
                    cfg["mcp_server"], _ = register_mcp(alias(inst), starter_command(starter))
                    save_config(inst, cfg)
            except Fail:
                pass
        notes += [t("w_migrated", old=LEGACY, new=NAME, inst=inst), t("w_restart", server=alias(inst)),
                  t("w_migrate_remotes", old=alias(inst, LEGACY), new=alias(inst))]
    if old_root.is_dir() and not any(old_root.iterdir()):
        old_root.rmdir()
    return notes


def relink_dir(workdir, inst):
    """Stellt `origin` und den CLAUDE.md-Hinweis eines Verzeichnisses vom alten auf den neuen Alias um."""
    git = ["git", "-C", str(workdir)]
    cur = run(git + ["remote", "get-url", "origin"], check=False).stdout.strip()
    old = alias(inst, LEGACY) + ":"
    if cur.startswith(old):
        run(git + ["remote", "set-url", "origin", alias(inst) + ":" + cur[len(old):]], check=False)
    md = workdir / "CLAUDE.md"
    if md.exists() and LEGACY_MD[0] in md.read_text(encoding="utf-8"):
        text = md.read_text(encoding="utf-8")
        block = re.search(re.escape(LEGACY_MD[0]) + r"\n(.*?)\n" + re.escape(LEGACY_MD[1]), text, re.S)
        if block:
            note = block.group(1).replace(alias(inst, LEGACY), alias(inst))
            md.write_text(replace_block(text, *LEGACY_MD, f"{MD_BEGIN}\n{note}\n{MD_END}\n"), encoding="utf-8")


# --------------------------------------------------------------------------- Unterbefehle

def cmd_discover(args):
    cands = {}

    def add(url, source, **extra):
        c = cands.setdefault(url.rstrip("/"), {"url": url.rstrip("/"), "sources": []})
        if source not in c["sources"]:
            c["sources"].append(source)
        c.update(extra)

    for name, cfg in all_configs().items():
        add(cfg["url"], "config", instance=name)
    for line in run(["git", "-C", args.dir, "remote", "-v"], check=False).stdout.splitlines():
        remote = line.split()[1] if len(line.split()) > 1 else ""
        m = re.match(r"(https?://[^/]+)", remote)
        if m:
            add(m.group(1), "git-remote")
        m = re.match(r"(?:ssh://)?[^@/]+@([^:/]+)[:/]", remote)  # git@github.com:… bzw. ssh://git@host/…
        if m and hosted_platform("https://" + m.group(1)):
            org = re.search(r"[:/]v3/([^/]+)/", remote)  # Azure DevOps: Organisation gehört zur Adresse
            host = m.group(1)
            if hosted_platform("https://" + host) == "azure":
                host = "dev.azure.com" + (f"/{org.group(1)}" if org else "")
            add("https://" + host, "git-remote")

        m = re.match(rf"(?:{NAME}|{LEGACY})-([a-z0-9-]+):", remote)
        if m and load_config(m.group(1)):
            add(load_config(m.group(1))["url"], "git-remote", instance=m.group(1))
    try:
        for c in Host().containers():
            if 3000 in c["ports"]:
                add(f"http://localhost:{c['ports'][3000]}", "docker", container=c["name"])
    except Fail:
        pass
    add("http://localhost:3000", "default-port")
    found = []

    def check_data(c):
        if not c.get("container"):
            return
        try:
            locate_config(Host(), c["container"])
        except Fail as e:
            if e.code == "instance_data_missing":
                c.update({"data_missing": True, "message": e.message})

    for c in cands.values():
        try:
            plat, version = detect_platform(c["url"])
        except Fail as e:
            known = load_config(c["instance"]) if c.get("instance") else None
            c.update({"platform": known.get("platform") if known else None, "http_detected": False,
                      "error": e.code, "redirect_host": e.details.get("redirect_host")})
            found.append(c)
            continue
        if plat:
            c.update({"platform": plat, "version": version})
            if plat in PLATFORMS:
                check_data(c)
            found.append(c)
        elif c.get("instance") and load_config(c["instance"]):
            # Eingerichtet, aber per HTTP nicht erkennbar (z. B. interne Zertifizierungsstelle, nur SSH genutzt)
            c.update({"platform": load_config(c["instance"]).get("platform"), "version": None, "http_detected": False})
            found.append(c)
    return {"instances": found}


def leftover_warnings(host):
    """Hinweise auf gestoppte Forgejo-/Gitea-Container und ihre Datenordner; ändert nichts."""
    out = []
    for c in host.stopped_containers():
        mounts = host.mounts(c["name"])
        dirs = [src for dst, src in mounts.items() if dst == "/data" or dst.startswith("/data/")] or list(mounts.values())
        out.append(t("w_leftover", kind=c["kind"].capitalize(), name=c["name"], dirs=", ".join(dirs) or "-"))
    return out


def cmd_install(args):
    host = Host()
    compose = host.compose()
    target = Path(args.dir).expanduser()
    if (target / "docker-compose.yml").exists():
        raise Fail("dir_exists", dir=str(target))
    if host.run(host.docker() + ["inspect", args.container], check=False).returncode == 0:
        raise Fail("container_exists", name=args.container)
    for port in (args.web_port, args.ssh_port):
        if not port_free(port):
            free = [p for p in range(port + 1, port + 200) if port_free(p)][:3]
            raise Fail("port_busy", {"port": port, "free": free}, port=port, free=", ".join(map(str, free)))
    inst = valid_name(args.instanz or f"localhost-{args.web_port}")
    warnings = leftover_warnings(host)
    url = f"http://localhost:{args.web_port}"
    # Eigener Projektname: Compose leitet ihn sonst aus dem Verzeichnisnamen ab und würde fremde
    # Container desselben Projekts (z. B. ein anderes Verzeichnis namens `forgejo`) neu erzeugen.
    project = alias(inst)
    if host.run(host.docker() + ["ps", "-aq", "--filter", f"label=com.docker.compose.project={project}"]).stdout.strip():
        raise Fail("container_exists", name=project)
    compose_yml = f"""version: "3"
services:
  server:
    image: {FORGEJO_IMAGE}
    container_name: {args.container}
    restart: always
    environment:
      - USER_UID={getattr(os, "getuid", lambda: 1000)()}
      - USER_GID={getattr(os, "getgid", lambda: 1000)()}
      - FORGEJO__security__INSTALL_LOCK=true
      - FORGEJO__security__SECRET_KEY={secrets.token_hex(32)}
      - FORGEJO__server__ROOT_URL={url}/
      - FORGEJO__server__SSH_DOMAIN=localhost
      - FORGEJO__server__SSH_PORT={args.ssh_port}
      - FORGEJO__service__DISABLE_REGISTRATION=true
    volumes:
      - ./data:/data
    ports:
      - "{args.web_port}:3000"
      - "{args.ssh_port}:22"
"""
    private_dir(target)
    write_private(target / "docker-compose.yml", compose_yml)
    log(t("log_starting", dir=target))
    run(compose + ["-p", project, "-f", str(target / "docker-compose.yml"), "up", "-d"], timeout=600)
    deadline = time.time() + args.timeout
    while detect_platform(url)[0] != "forgejo":
        if time.time() > deadline:
            raise Fail("start_timeout", sec=args.timeout, url=url)
        time.sleep(2)
    password = secrets.token_urlsafe(24)
    for _ in range(15):  # die Datenbank-Migration kann den ersten Aufruf noch ablehnen
        p = host.run(host.docker() + ["exec", "-u", "git", args.container, "forgejo", "admin", "user", "create",
                                      "--admin", "--username", args.operator, "--email", args.email,
                                      "--password", password, "--must-change-password=false"], check=False)
        if p.returncode == 0 or "already exists" in (p.stderr + p.stdout):
            break
        time.sleep(2)
    else:
        raise Fail("cmd_error", cmd="forgejo admin user create", err=(p.stderr or p.stdout).strip()[-400:])
    pw_file = inst_dir(inst) / "betreiber-passwort"
    write_private(pw_file, password + "\n")
    save_config(inst, {"url": url, "platform": "forgejo", "instance": inst, "container": args.container,
                       "compose_dir": str(target), "compose_project": project,
                       "web_port": args.web_port, "operator": args.operator})
    return {"instance": inst, "url": url, "platform": "forgejo", "operator": args.operator,
            "password_file": str(pw_file), "compose_file": str(target / "docker-compose.yml")}, warnings


def ensure_client_key(a, inst, client):
    keyfile = keyfile_for(inst)
    private_dir(keyfile.parent)
    if not keyfile.exists():
        run(["ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-C", f"{NAME}-{client}@{inst}", "-f", str(keyfile)])
    pub = " ".join(Path(str(keyfile) + ".pub").read_text(encoding="utf-8").split()[:2])
    keys = a.bot_keys()
    if any(k["key"] == pub for k in keys):
        return keyfile
    for k in keys:
        if k["title"] == client:
            a.delete_bot_key(k["id"])
    a.add_bot_key(client, pub)
    return keyfile


def ensure_client_token(a, inst, cfg, client):
    """Behält einen gültigen Token mit aktuellem Namen und allen Scopes; sonst neu erzeugen und Altlasten entfernen."""
    path = inst_dir(inst) / "token"
    name = CLIENT_TOKEN_PREFIX + client
    if path.exists() and cfg.get("token_name", name) == name and a.bot_token_valid(path.read_text(encoding="utf-8").strip()):
        scopes = a.bot_token_scopes(name)
        if scopes is None or set(a.client_scopes) <= set(scopes):
            return None
    token, expires = a.client_token(name)
    write_private(path, token + "\n")
    legacy = LEGACY_PREFIXES[1] + client
    if legacy in a.bot_token_names():
        a.revoke_token(legacy)
    cfg["token_name"] = name
    return expires


def cmd_setup(args):
    migrate_notes = migrate_legacy()
    client = valid_name(args.client or slug(socket.gethostname()))
    url = args.url.rstrip("/")
    if "://" not in url:
        url = "https://" + url
    u = urllib.parse.urlparse(url)
    web_port = u.port or (443 if u.scheme == "https" else 80)
    remote = args.ssh_host
    inst = valid_name(args.instanz or slug(f"{remote.split('@')[-1] if remote else u.hostname}-{web_port}"))
    old = load_config(inst) or {}
    ca = old.get("ca_cert")
    if args.ca_cert:
        ca = str(inst_dir(inst) / "ca.pem")
        write_private(Path(ca), Path(args.ca_cert).expanduser().read_text(encoding="utf-8"))
    use_ca(ca)
    plat = args.platform or old.get("platform")
    if not plat:  # Erkennung ohne Token; hinter einem Anmelde-Proxy geht sie nicht, dann `--plattform`
        if remote:
            with Tunnel(remote, web_port) as base:
                plat, _ = detect_platform(base)
        else:
            plat, _ = detect_platform(url)
    if not plat:
        raise Fail("unsupported_platform", url=url)
    admin_given = bool(args.container or args.admin_exec)
    account = (plat not in PLATFORMS or args.account or hosted_platform(url) is not None
               or (old.get("mode") == "konto" and not admin_given))
    if account and old and not is_account(old) and (old.get("token_name") or old.get("mcp_server")):
        raise Fail("mode_switch", {"client": old.get("client")}, inst=inst, client=old.get("client") or client)
    if not account and not remote:
        check_transport(url)  # nur im Admin-Modus gehen Tokens über HTTP
    cfg = {**old, "url": url, "platform": plat, "instance": inst, "ssh_host": remote, "web_port": web_port,
           "client": client, "bot": BOT, "ca_cert": ca}
    if args.ssh_port:
        cfg["ssh_port"] = args.ssh_port
    if not account:
        container, admin_exec = args.container or old.get("container"), args.admin_exec or old.get("admin_exec")
        if not container and not admin_exec:
            for c in Host(remote).containers():
                if c["kind"] == plat and c["ports"].get(3000) == web_port:
                    container = c["name"]
            if not container:
                raise Fail("no_admin_access", platform=PLATFORMS[plat].label)
        cfg.update({"container": container, "admin_exec": admin_exec})
        if args.config:
            cfg["config"] = args.config
    if args.operator:
        cfg["operator"] = args.operator
    warnings = list(migrate_notes)
    if account:
        return setup_account(args, cfg, inst, client, warnings)
    cfg.pop("mode", None)
    with adapter(cfg, args.operator) as a:
        cfg["operator"] = a.operator
        ini, health = a.health()
        warnings += health
        ssh_hostname, ssh_port = a.ssh_endpoint(ini, url)
        a.ensure_bot()
        keyfile = ensure_client_key(a, inst, client)
        keys = a.host_keys(ssh_hostname, ssh_port)
        update_known_hosts(inst, keys)
        ssh_user = a.ssh_user(ini)
        update_ssh_config(inst, ssh_hostname, ssh_port, keyfile, user=ssh_user)
        cfg.update({"ssh_alias": alias(inst), "ssh_hostname": ssh_hostname, "ssh_port": ssh_port, "ssh_user": ssh_user})
        if remote:
            cfg["mcp_port"] = old.get("mcp_port") or free_port()
            cfg["mcp_url"] = f"http://127.0.0.1:{cfg['mcp_port']}"
        else:
            cfg["mcp_url"] = url
        ensure_client_token(a, inst, cfg, client)
        missing = a.missing_repos()
    warnings += a.warnings
    server = check = None
    if not args.no_mcp:
        spec, notes = a.mcp_setup(inst)
        warnings += notes
        if spec:
            starter, starter_changed = write_starter(inst, cfg, spec)
            command = starter_command(starter)
            server, registration_changed = register_mcp(alias(inst), command)
            cfg["mcp_server"] = server
            check = mcp_check(command, BOT)
            if check.get("step") == "login":
                warnings.append(t("w_mcp_login", server=server, login=check["login"], bot=BOT,
                                  token=inst_dir(inst) / "token"))
            elif not check["ok"]:
                warnings.append(t("w_mcp_check", server=server, step=check["step"], err=check["error"], starter=starter))
            if starter_changed or registration_changed or notes:
                warnings.append(t("w_restart", server=server))
    save_config(inst, cfg)
    return {"instance": inst, "url": url, "platform": plat, "operator": cfg["operator"], "bot": BOT,
            "client": client, "ssh_alias": cfg["ssh_alias"], "host_keys_pinned": len(keys),
            "mcp_server": server, "mcp_check": check, "missing_repos": missing}, warnings


def cmd_grant(args):
    notes = migrate_legacy()
    inst, cfg = pick_instance(args.instanz)
    with adapter(cfg) as a:
        for full in args.repos:
            a.grant(full)
    return {"instance": inst, "granted": args.repos}, notes + a.warnings


def cmd_orgs(args):
    notes = migrate_legacy()
    inst, cfg = pick_instance(args.instanz)
    with adapter(cfg) as a:
        orgs = a.owners()
    return {"instance": inst, "platform": cfg.get("platform", "forgejo"), "operator": a.operator, "orgs": orgs}, notes + a.warnings


def git_identity(workdir):
    """{"name", "email"} der Git-Konfiguration, die für Commits in `workdir` gilt; None, wenn eines fehlt."""
    top = run(["git", "-C", str(workdir), "rev-parse", "--show-toplevel"], check=False).stdout.strip() \
        if workdir.is_dir() else ""
    # Git meldet unter Windows `C:/…` statt `C:\…`, unter macOS aufgelöste Symlinks: als Pfade vergleichen.
    own = bool(top) and Path(top).resolve() == workdir.resolve()
    base = ["git", "-C", str(workdir) if own else str(Path(workdir.anchor or "/"))]  # sonst nur global/system
    ident = {k: run(base + ["config", "--get", f"user.{k}"], check=False).stdout.strip() for k in ("name", "email")}
    return ident if all(ident.values()) else None


def require_identity(args, workdir, suggestion):
    """Bricht vor jeder Änderung ab, wenn Commits in `workdir` keine Identität hätten; `suggestion` ist eine Funktion."""
    if not (args.git_name and args.git_email) and not git_identity(workdir):
        raise Fail("git_identity_missing", {"dir": str(workdir), "suggestion": suggestion()}, dir=str(workdir))


def set_identity(args, workdir):
    for key, value in (("name", args.git_name), ("email", args.git_email)):
        if value:
            run(["git", "-C", str(workdir), "config", f"user.{key}", value])


def has_commits(workdir):
    return run(["git", "-C", str(workdir), "rev-parse", "--verify", "-q", "HEAD"], check=False).returncode == 0


def cmd_repo(args):
    warnings = migrate_legacy()
    inst, cfg = pick_instance(args.instanz)
    workdir = Path(args.dir).resolve()
    with adapter(cfg) as a:
        require_identity(args, workdir, lambda: a.user_info(a.operator))
        owner = args.owner
        if not owner:
            orgs = a.owners()
            if orgs:
                raise Fail("owner_required", {"orgs": orgs, "operator": a.operator}, orgs=", ".join(orgs))
            owner = a.operator
        full = f"{owner}/{args.name}"
        repo = a.get_repo(full)
        created = repo is None
        if not created and not args.existing_ok:
            raise Fail("repo_exists", repo=full)
        if created:
            repo = a.create_repo(owner, args.name, args.private)
        a.grant(full)
        milestone = a.ensure_milestone(full, args.name)
        board = a.board_url(full)
    warnings += a.warnings
    remote = f"{cfg['ssh_alias']}:{full}.git"
    if run(["git", "-C", str(workdir), "rev-parse", "--git-dir"], check=False).returncode != 0:
        workdir.mkdir(parents=True, exist_ok=True)
        run(["git", "-C", str(workdir), "init", "-q", "-b", "main"])
    current = run(["git", "-C", str(workdir), "remote", "get-url", "origin"], check=False)
    if current.returncode != 0:
        run(["git", "-C", str(workdir), "remote", "add", "origin", remote])
    elif current.stdout.strip() != remote:
        warnings.append(t("w_remote_conflict", current=current.stdout.strip(), wanted=remote))
    set_identity(args, workdir)
    server = cfg.get("mcp_server") or alias(inst)
    md = write_md_note(workdir, t("claude_md", platform=a.label, repo=full, inst=inst, server=server,
                                  milestone=milestone["title"], mid=milestone["id"]))
    cfg["dirs"] = sorted(set(cfg.get("dirs", [])) | {str(workdir)})
    save_config(inst, cfg)
    return {"instance": inst, "platform": a.name, "repo": full, "created": created, **a.repo_view(repo),
            "ssh_remote": remote, "milestone": milestone["title"], "milestone_id": milestone["id"],
            "claude_md": str(md), "git_identity": git_identity(workdir), "initial_commit_pending": not has_commits(workdir),
            "board_instruction": t("board_hint", url=board, milestone=milestone["title"])}, warnings


def cmd_archive(args):
    notes = migrate_legacy()
    inst, cfg = pick_instance(args.instanz)
    with adapter(cfg) as a:
        if a.get_repo(args.repo) is None:
            raise Fail("repo_not_found", repo=args.repo)
        archived = a.archive(args.repo, args.undo)
    return {"instance": inst, "repo": args.repo, "archived": archived}, notes + a.warnings


def local_dir_blockers(workdir, remote):
    """Gründe, die gegen das Löschen eines lokalen Verzeichnisses sprechen; leer heißt: gefahrlos."""
    git = ["git", "-C", str(workdir)]
    if run(git + ["rev-parse", "--git-dir"], check=False).returncode != 0:
        return [t("r_not_git")]
    reasons = []
    if run(git + ["remote", "get-url", "origin"], check=False).stdout.strip() != remote:
        reasons.append(t("r_other_origin"))
    dirty = [line[3:] for line in run(git + ["status", "--porcelain"]).stdout.splitlines()]
    md = workdir / "CLAUDE.md"
    if dirty == ["CLAUDE.md"]:
        rest = replace_block(replace_block(md.read_text(encoding="utf-8"), MD_BEGIN, MD_END, ""), *LEGACY_MD, "")
        if not rest.strip():
            dirty = []  # nur der Hinweis, den `repo` selbst geschrieben hat
    if dirty:
        reasons.append(t("r_dirty"))
    if run(git + ["log", "--branches", "--not", "--remotes", "--oneline"]).stdout.strip():
        reasons.append(t("r_unpushed"))
    return reasons


def cmd_delete(args):
    warnings = migrate_legacy()
    inst, cfg = pick_instance(args.instanz)
    if args.confirm != args.repo:
        raise Fail("confirm_mismatch", repo=args.repo)
    workdir = Path(args.dir).expanduser().resolve() if args.dir else None
    remote = f"{cfg['ssh_alias']}:{args.repo}.git"
    # Vor dem Löschen prüfen: danach gibt es keinen Server mehr, gegen den unpushte Commits zählen.
    blockers = local_dir_blockers(workdir, remote) if workdir and workdir.exists() else []
    with adapter(cfg) as a:
        if a.get_repo(args.repo) is None:
            raise Fail("repo_not_found", repo=args.repo)
        warnings += a.delete_repo(args.repo)
    warnings += a.warnings
    local_deleted = False
    if workdir and workdir.exists():
        if blockers:
            warnings.append(t("w_local_kept", dir=str(workdir), reasons=", ".join(blockers)))
        else:
            rmtree(workdir)
            local_deleted = True
    if workdir:
        cfg["dirs"] = [d for d in cfg.get("dirs", []) if d != str(workdir) or not local_deleted]
        save_config(inst, cfg)
    return {"instance": inst, "repo": args.repo, "deleted": True,
            "local_dir": str(workdir) if workdir else None, "local_deleted": local_deleted}, warnings


def rmtree(path):
    """Wie shutil.rmtree; unter Windows sind Git-Objekte schreibgeschützt und werden vorher freigegeben."""
    def unlock(fn, p, _exc):
        os.chmod(p, 0o700)
        fn(p)
    shutil.rmtree(path, **({"onexc": unlock} if sys.version_info >= (3, 12) else {"onerror": unlock}))


def client_of(token_name):
    for prefix in (CLIENT_TOKEN_PREFIX, LEGACY_PREFIXES[1]):
        if token_name.startswith(prefix) and not token_name.startswith((RUN_TOKEN_PREFIX, LEGACY_PREFIXES[0])):
            return token_name[len(prefix):]
    return None


def revoke_local(inst, cfg):
    if cfg.get("mcp_server"):
        run([claude_cli(), "mcp", "remove", cfg["mcp_server"], "-s", "user"], check=False)
    update_ssh_config(inst, "", 0, "", remove=True)
    update_known_hosts(inst, [], remove=True)
    for suffix in ("", ".pub"):
        Path(str(keyfile_for(inst)) + suffix).unlink(missing_ok=True)
    for name in ("token", "start-mcp", "start-mcp.py", "config.json"):
        (inst_dir(inst) / name).unlink(missing_ok=True)


def cmd_revoke(args):
    notes = migrate_legacy()
    inst, cfg = pick_instance(args.instanz)
    if is_account(cfg):
        client = cfg.get("client")
        if not args.client:
            raise Fail("client_required", {"clients": [client], "this_client": client}, clients=client)
        if args.client != client:
            raise Fail("client_unknown", {"clients": [client]}, client=args.client)
        revoke_local(inst, cfg)
        keys = ACCOUNT_PRODUCTS.get(cfg.get("platform"), {}).get("keys")
        hint = (t("w_account_revoke", title=f"{NAME}-{client}", label=label_of(cfg), url=keys.format(url=cfg["url"]))
                if keys else t("w_account_revoke_generic", title=f"{NAME}-{client}", host=cfg.get("ssh_hostname")))
        return {"instance": inst, "revoked": client, "local_cleanup": True}, notes + [hint]
    with adapter(cfg) as a:
        names = a.bot_token_names()
        keys = a.bot_keys()
        clients = sorted({c for c in map(client_of, names) if c} | {k["title"] for k in keys})
        if not args.client:
            raise Fail("client_required", {"clients": clients, "this_client": cfg.get("client")},
                       clients=", ".join(clients) or "-")
        if args.client not in clients:
            raise Fail("client_unknown", {"clients": clients}, client=args.client)
        for prefix in (CLIENT_TOKEN_PREFIX, LEGACY_PREFIXES[1]):
            if prefix + args.client in names:
                a.revoke_token(prefix + args.client)
        for k in keys:
            if k["title"] == args.client:
                a.delete_bot_key(k["id"])
    local = args.local and args.client == cfg.get("client")
    if local:
        revoke_local(inst, cfg)
    return {"instance": inst, "revoked": args.client, "local_cleanup": local}, notes + a.warnings


def cmd_dependency(args):
    notes = migrate_legacy()
    inst, cfg = pick_instance(args.instanz)
    if is_account(cfg):
        raise Fail("account_unsupported", label=label_of(cfg))
    token = (inst_dir(inst) / "token").read_text(encoding="utf-8").strip()
    use_ca(cfg.get("ca_cert"))
    cls = PLATFORMS[cfg.get("platform", "forgejo")]
    tunnel = Tunnel(cfg["ssh_host"], cfg["web_port"]) if cfg.get("ssh_host") else None  # eigener freier Port
    try:
        base = tunnel.__enter__() if tunnel else cfg["url"]
        blocked_by = cls.dependency(cls.bot_api(base, token), args.repo, args.issue, args.blocker, args.remove)
    finally:
        if tunnel:
            tunnel.__exit__()
    return {"instance": inst, "repo": args.repo, "issue": args.issue, "blocked_by": blocked_by}, notes


def remote_access(remote):
    """(ok, fehlertext) für einen Lesezugriff auf das entfernte Repository."""
    p = run(["git", "ls-remote", remote], check=False, timeout=60)
    return p.returncode == 0, (p.stderr or p.stdout).strip()[-200:]


def cmd_connect(args):
    notes = migrate_legacy()
    inst, cfg = pick_instance(args.instanz)
    workdir = Path(args.dir).resolve()
    remote = account_remote(cfg, args.repo)
    granted = False
    if not is_account(cfg):  # Bot eintragen, sonst hätte er keinen Zugriff
        with adapter(cfg) as a:
            require_identity(args, workdir, lambda: a.user_info(a.operator))
            if a.get_repo(args.repo) is None:
                raise Fail("repo_not_found", repo=args.repo)
            a.grant(args.repo)
            granted = True
        notes += a.warnings
    else:
        require_identity(args, workdir, lambda: {"name": cfg.get("account"), "email": None})
    ok, err = remote_access(remote)
    if not ok:
        raise Fail("repo_no_access", {"remote": remote}, remote=remote, err=err)
    if run(["git", "-C", str(workdir), "rev-parse", "--git-dir"], check=False).returncode != 0:
        workdir.mkdir(parents=True, exist_ok=True)
        run(["git", "-C", str(workdir), "init", "-q", "-b", "main"])
    current = run(["git", "-C", str(workdir), "remote", "get-url", "origin"], check=False)
    if current.returncode != 0:
        run(["git", "-C", str(workdir), "remote", "add", "origin", remote])
    elif current.stdout.strip() != remote:
        notes.append(t("w_remote_conflict", current=current.stdout.strip(), wanted=remote))
    set_identity(args, workdir)
    plat = cfg.get("platform", "forgejo")
    if is_account(cfg):
        note = t("account_md", label=label_of(cfg), repo=args.repo, inst=inst, account=cfg.get("account") or "?",
                 alias=cfg["ssh_alias"])
    else:
        note = t("connect_md", platform=PLATFORMS[plat].label, repo=args.repo, inst=inst, alias=cfg["ssh_alias"],
                 server=cfg.get("mcp_server") or alias(inst))
    md = write_md_note(workdir, note)
    cfg["dirs"] = sorted(set(cfg.get("dirs", [])) | {str(workdir)})
    save_config(inst, cfg)
    return {"instance": inst, "platform": plat, "repo": args.repo, "ssh_remote": remote, "bot_granted": granted,
            "claude_md": str(md)}, notes


# --------------------------------------------------------------------------- Abhängigkeiten

OS_RELEASE = "/etc/os-release"
CLAUDE_SH = "curl -fsSL https://claude.ai/install.sh | bash"
CLAUDE_PS = "irm https://claude.ai/install.ps1 | iex"
PKG = "<pkg>"  # Platzhalter für den Paketnamen in PMS

# Paketverwaltung: (Distro-IDs aus /etc/os-release, Schritte, braucht Adminrechte). Programm = erstes Wort der Schritte.
PMS = {
    "apt": (("debian", "ubuntu", "linuxmint", "raspbian", "pop"),
            [["apt-get", "update"], ["apt-get", "install", "-y", PKG]], True),
    "dnf": (("fedora", "rhel", "centos", "rocky", "almalinux"), [["dnf", "install", "-y", PKG]], True),
    "pacman": (("arch", "manjaro", "endeavouros"), [["pacman", "-S", "--needed", "--noconfirm", PKG]], True),
    "zypper": (("suse", "opensuse", "sles"), [["zypper", "--non-interactive", "install", PKG]], True),
    "brew": ((), [["brew", "install", PKG]], False),
    "winget": ((), [["winget", "install", "--id", PKG, "-e", "--accept-source-agreements",
                     "--accept-package-agreements"]], False),
}

# name: (needed_for, Pakete). needed_for: always | admin (Admin-Modus, MCP) | install (`installieren`).
# Pakete: je Paketverwaltung, `pm:ID` für eine Distro-Abweichung; ein String verweist auf die Abhängigkeit mit gleichem Paket.
DEPS = {
    "python": ("always", {"apt": "python3", "dnf": "python3", "pacman": "python", "zypper": "python3",
                          "brew": "python", "winget": "Python.Python.3.13"}),
    "git": ("always", {"apt": "git", "dnf": "git", "pacman": "git", "zypper": "git", "brew": "git",
                       "winget": "Git.Git"}),
    "ssh": ("always", {"apt": "openssh-client", "dnf": "openssh-clients", "pacman": "openssh",
                       "zypper": "openssh-clients", "brew": "openssh"}),
    "ssh-keygen": ("always", "ssh"),
    "ssh-keyscan": ("always", "ssh"),
    "claude": ("admin", {}),
    "docker": ("install", {"apt": "docker.io", "dnf": "moby-engine", "pacman": "docker", "zypper": "docker",
                           "brew": "--cask docker", "winget": "Docker.DockerDesktop"}),
    "docker compose": ("install", {"apt": "docker-compose", "apt:ubuntu": "docker-compose-v2", "dnf": "docker-compose",
                                   "pacman": "docker-compose", "zypper": "docker-compose", "brew": "--cask docker",
                                   "winget": "Docker.DockerDesktop"}),
}


def os_release(path=None):
    try:
        text = Path(path or OS_RELEASE).read_text(encoding="utf-8")
    except OSError:
        return {}
    return {k: v.strip().strip('"') for k, _, v in (line.partition("=") for line in text.splitlines()) if v}


def package_manager(system, rel):
    """Paketverwaltung dieses Rechners oder None. `rel`: Inhalt von /etc/os-release."""
    if system in ("Darwin", "Windows"):
        candidates = ["brew" if system == "Darwin" else "winget"]
    else:
        ids = [i for i in [rel.get("ID", "")] + rel.get("ID_LIKE", "").split() if i]
        linux = [pm for pm, (known, _, _) in PMS.items() if known]
        by_id = next((pm for pm in linux if any(i.startswith(PMS[pm][0]) for i in ids)), None)
        if by_id:
            return by_id
        candidates = linux
    return next((pm for pm in candidates if shutil.which(PMS[pm][1][0][0])), None)


def install_steps(name, system, pm, rel):
    """(Schritte als argv-Listen, braucht Adminrechte) oder (None, False)."""
    pkgs = DEPS[name][1]
    if isinstance(pkgs, str):
        name, pkgs = pkgs, DEPS[pkgs][1]
    if name == "claude":
        if system == "Windows":
            return [["powershell", "-NoProfile", "-Command", CLAUDE_PS]], False
        return [["sh", "-c", CLAUDE_SH]], False
    if system == "Windows" and name == "ssh":
        return [["powershell", "-NoProfile", "-Command",
                 "Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0"]], True
    if system == "Darwin" and pm is None and name in ("git", "python"):
        return [["xcode-select", "--install"]], False  # Command Line Tools bringen git und python3 mit
    pkg = pm and (pkgs.get(f"{pm}:{rel.get('ID')}") or pkgs.get(pm))
    if not pkg:
        return None, False
    _, template, admin = PMS[pm]
    return [[x for a in step for x in (pkg.split() if a == PKG else [a])] for step in template], admin


def sudo(admin, system, *flags):
    """`sudo`-Präfix für einen Schritt mit Adminrechten; unter Windows fragt das System selbst."""
    return ["sudo", *flags] if admin and system != "Windows" else []


def show_steps(steps, admin, system):
    if not steps:
        return None
    return " && ".join(s[-1] if s[0] in ("sh", "powershell") else shlex.join(sudo(admin, system) + s) for s in steps)


def run_steps(steps, admin, system):
    """Schritte nacheinander ausführen; gibt den ersten gescheiterten Prozess zurück oder None."""
    for s in steps:
        p = run(sudo(admin, system, "-n") + s, check=False, timeout=900)
        if p.returncode != 0:
            return p
    return None


def tool_version(argv):
    """Versionsnummer aus der Ausgabe von `argv` oder None, wenn der Befehl fehlt oder scheitert."""
    p = run(argv, check=False, timeout=20)
    m = re.search(r"\d+(?:\.\d+)+", (p.stdout or "") + (p.stderr or ""))
    return m.group(0) if p.returncode == 0 and m else None


def probe(name):
    """(gefunden, version)"""
    if name == "python":
        return sys.version_info >= (3, 8), platform.python_version()
    if name == "docker compose":
        if shutil.which("docker"):
            v = tool_version(["docker", "compose", "version"])
            if v:
                return True, v
        if shutil.which("docker-compose"):
            return True, tool_version(["docker-compose", "version"])
        return False, None
    exe = shutil.which(name)
    if not exe:
        return False, None
    if name in ("ssh-keygen", "ssh-keyscan"):
        return True, None  # kein Versionsschalter; gehört zum OpenSSH-Client
    return True, tool_version([exe, "-V" if name == "ssh" else "--version"])


def marker_path():
    return config_root() / "deps-ok"


def forget_deps():
    """Markierung entfernen, damit der nächste Start erneut prüft."""
    try:
        marker_path().unlink()
    except OSError:
        pass


def check_deps(system, pm, rel):
    """(Einträge für die Ausgabe, Installationsschritte je Name)."""
    deps, steps = [], {}
    for name, (needed, _) in DEPS.items():
        found, version = probe(name)
        steps[name], admin = (None, False) if found else install_steps(name, system, pm, rel)
        deps.append({"name": name, "found": found, "version": version, "needed_for": needed,
                     "install": show_steps(steps[name], admin, system), "admin": admin})
    return deps, steps


def is_windows_admin():
    try:
        import ctypes
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except (AttributeError, OSError, ImportError):
        return False


def can_elevate(system):
    """Adminrechte ohne Rückfrage verfügbar? Je Abhängigkeit neu prüfen: ein sudo-Ticket kann während langer Schritte ablaufen."""
    return is_windows_admin() if system == "Windows" else run(["sudo", "-n", "true"], check=False).returncode == 0


def cmd_check(args):
    wanted = set(args.install or ())
    unknown = sorted(wanted - set(DEPS))
    if unknown:
        raise Fail("dep_unknown", {"known": list(DEPS)}, names=", ".join(unknown))
    system, rel = platform.system(), os_release()
    pm = package_manager(system, rel)
    deps, steps = check_deps(system, pm, rel)
    notes, installed, manual = [], [], []
    results = {}  # Schritt -> "manual", gescheiterter Prozess oder None (gelaufen); gemeinsame Schritte nur einmal
    for d in (d for d in deps if d["name"] in wanted and not d["found"]):
        own = steps[d["name"]]
        if not own:
            manual.append({"name": d["name"], "command": None})
            continue
        new = [s for s in own if tuple(s) not in results]
        if new:
            res = "manual" if d["admin"] and not can_elevate(system) else run_steps(new, d["admin"], system)
            results.update((tuple(s), res) for s in new)
        res = [results[tuple(s)] for s in own]
        failed = next((r for r in res if r not in (None, "manual")), None)
        if "manual" in res:
            manual.append({"name": d["name"], "command": d["install"]})
        elif failed:
            notes.append(t("w_install_failed", name=d["name"], err=(failed.stderr or failed.stdout).strip()[-300:]))
        else:
            installed.append(d["name"])
    if installed:
        deps, _ = check_deps(system, pm, rel)  # erneut prüfen
    for d in deps:
        if not d["found"] and d["install"] is None:
            d["hint"] = t({"Darwin": "no_installer_mac", "Windows": "no_installer_win"}.get(system, "no_installer"))
    missing = [d["name"] for d in deps if not d["found"]]
    blocking = [d["name"] for d in deps if not d["found"] and d["needed_for"] == "always"]
    marker = None
    if not blocking:
        marker = marker_path()
        write_private(marker, json.dumps({"date": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                                          "os": system, "missing": missing}) + "\n")
    else:
        forget_deps()
    return {"os": system, "package_manager": pm, "dependencies": deps, "missing": missing,
            "installed": installed, "manual": manual, "marker": str(marker) if marker else None}, notes


COMMANDS = {
    "forgejo": ["einrichten", "verbinden", "repo", "freigeben", "abhaengigkeit", "archivieren", "loeschen", "widerrufen"],
    "gitea": ["einrichten", "verbinden", "repo", "freigeben", "abhaengigkeit", "archivieren", "loeschen", "widerrufen"],
    "konto": ["einrichten", "verbinden", "widerrufen"],
}
EN_NAMES = {"einrichten": "setup", "verbinden": "connect", "freigeben": "grant", "abhaengigkeit": "dependency",
            "archivieren": "archive", "loeschen": "delete", "widerrufen": "revoke", "repo": "repo"}


def cmd_overview(args):
    """Eingerichtete Instanzen und je Plattform nur die Befehle, die dort möglich sind."""
    notes = migrate_legacy()
    instances = []
    for inst, cfg in all_configs().items():
        plat = cfg.get("platform", "forgejo")
        cmds = []
        mode = "konto" if is_account(cfg) else plat
        for c in COMMANDS[mode]:
            key = f"c_{c}_{mode}" if f"c_{c}_{mode}" in MSG else f"c_{c}"
            cmds.append({"command": c if LANG == "de" else EN_NAMES[c], "description": t(key)})
        instances.append({"instance": inst, "platform": plat, "url": cfg.get("url"),
                          "account": cfg.get("account") or cfg.get("operator"), "commands": cmds})
    return {"instances": instances, "other": {"command": "einrichten" if LANG == "de" else "setup",
                                              "description": t("c_neu")}}, notes


# --------------------------------------------------------------------------- CLI

def build_parser():
    p = argparse.ArgumentParser(prog=NAME, description="Forgejo/Gitea/GitLab + Claude einrichten / set up")
    p.add_argument("--lang", choices=["de", "en"], help="Sprache der Meldungen / message language")
    sub = p.add_subparsers(dest="cmd", required=True)

    def inst_arg(sp):
        sp.add_argument("--instanz", "--instance", dest="instanz")

    def identity_args(sp):
        sp.add_argument("--git-name", help="Git-Name für Commits in diesem Repo / Git name for this repository")
        sp.add_argument("--git-email", help="Git-E-Mail für Commits in diesem Repo / Git email for this repository")

    u = sub.add_parser("uebersicht", aliases=["overview"], help="eingerichtete Instanzen und mögliche Befehle / set-up instances and possible commands")
    u.set_defaults(fn=cmd_overview)

    c = sub.add_parser("pruefen", aliases=["check"], help="Abhängigkeiten prüfen und installieren / check and install dependencies")
    c.add_argument("--installieren", "--install", dest="install", nargs="+", metavar="NAME",
                   help="fehlende Abhängigkeiten installieren / install missing dependencies")
    c.set_defaults(fn=cmd_check)

    d = sub.add_parser("finden", aliases=["discover"], help="laufende Instanzen suchen / find running instances")
    d.add_argument("--dir", default=".")
    d.set_defaults(fn=cmd_discover)

    i = sub.add_parser("installieren", aliases=["install"], help="Forgejo per Docker Compose installieren / install Forgejo")
    i.add_argument("--operator", required=True)
    i.add_argument("--email", required=True)
    i.add_argument("--dir", default=str(home() / "forgejo"))
    i.add_argument("--web-port", type=int, default=3000)
    i.add_argument("--ssh-port", type=int, default=2222)
    i.add_argument("--container", default="forgejo")
    i.add_argument("--timeout", type=int, default=180)
    inst_arg(i)
    i.set_defaults(fn=cmd_install)

    s = sub.add_parser("einrichten", aliases=["setup"], help="Bot, Schlüssel, Token, MCP einrichten / set up")
    s.add_argument("--url", required=True)
    s.add_argument("--plattform", "--platform", dest="platform", choices=list(ACCOUNT_PRODUCTS))
    s.add_argument("--konto", "--account", dest="account", action="store_true",
                   help="nur das eigene Konto per SSH verbinden, ohne Bot und MCP-Server / own account over SSH only")

    s.add_argument("--ssh-host")
    s.add_argument("--ssh-port", type=int)
    s.add_argument("--ssh-hostname", help="SSH-Ziel, falls abweichend vom Web-Host (z. B. interne Adresse)")
    s.add_argument("--ssh-user", help="SSH-Benutzer im Konto-Modus (Standard: git) / SSH user in account mode")

    s.add_argument("--ca-cert", help="Zertifikat einer internen Zertifizierungsstelle (PEM) / internal CA certificate")
    s.add_argument("--container")
    s.add_argument("--admin-exec")
    s.add_argument("--config", help="Pfad der app.ini im Container bzw. für `--admin-exec` / app.ini path")
    s.add_argument("--operator")
    s.add_argument("--client")
    s.add_argument("--no-mcp", action="store_true")
    inst_arg(s)
    s.set_defaults(fn=cmd_setup)

    g = sub.add_parser("freigeben", aliases=["grant"], help="Bot in Repos eintragen / grant bot access")
    g.add_argument("repos", nargs="+")
    inst_arg(g)
    g.set_defaults(fn=cmd_grant)

    o = sub.add_parser("orgs", help="Organisationen/Gruppen des Betreibers / operator's organizations or groups")
    inst_arg(o)
    o.set_defaults(fn=cmd_orgs)

    r = sub.add_parser("repo", help="Repository anlegen / create repository")
    r.add_argument("--name", required=True)
    vis = r.add_mutually_exclusive_group(required=True)
    vis.add_argument("--privat", "--private", dest="private", action="store_true")
    vis.add_argument("--oeffentlich", "--public", dest="private", action="store_false")
    r.add_argument("--owner")
    r.add_argument("--dir", default=".")
    r.add_argument("--existing-ok", action="store_true")
    identity_args(r)
    inst_arg(r)
    r.set_defaults(fn=cmd_repo)

    w = sub.add_parser("widerrufen", aliases=["revoke"], help="Claude-Client widerrufen / revoke client")
    w.add_argument("--client")
    w.add_argument("--lokal", "--local", dest="local", action="store_true")
    inst_arg(w)
    w.set_defaults(fn=cmd_revoke)

    a = sub.add_parser("archivieren", aliases=["archive"], help="Repository archivieren / archive repository")
    a.add_argument("--repo", required=True, help="eigentümer/name")
    a.add_argument("--rueckgaengig", "--undo", dest="undo", action="store_true")
    inst_arg(a)
    a.set_defaults(fn=cmd_archive)

    x = sub.add_parser("loeschen", aliases=["delete"], help="Repository endgültig löschen / delete repository")
    x.add_argument("--repo", required=True, help="eigentümer/name")
    x.add_argument("--bestaetigen", "--confirm", dest="confirm", required=True,
                   help="noch einmal eigentümer/name / eigentümer/name again")
    x.add_argument("--dir", help="lokales Verzeichnis mitlöschen / also delete local directory")
    inst_arg(x)
    x.set_defaults(fn=cmd_delete)

    v = sub.add_parser("verbinden", aliases=["connect"], help="Verzeichnis mit bestehendem Repo verbinden / connect directory to existing repo")
    v.add_argument("--repo", required=True, help="eigentümer/name bzw. gruppe/…/name")
    v.add_argument("--dir", default=".")
    identity_args(v)
    inst_arg(v)
    v.set_defaults(fn=cmd_connect)

    b = sub.add_parser("abhaengigkeit", aliases=["dependency"], help="Issue-Abhängigkeiten / issue dependencies")
    b.add_argument("--repo", required=True, help="eigentümer/name")
    b.add_argument("--issue", type=int, required=True, help="Nummer des blockierten Issues / blocked issue number")
    b.add_argument("--blockiert-durch", "--blocked-by", dest="blocker", type=int,
                   help="Nummer des blockierenden Issues; ohne: nur auflisten / blocking issue; omit to list")
    b.add_argument("--entfernen", "--remove", dest="remove", action="store_true")
    inst_arg(b)
    b.set_defaults(fn=cmd_dependency)
    return p


def main(argv=None):
    global LANG
    args = build_parser().parse_args(argv)
    sys_lang = (os.environ.get("LANG") or locale.getlocale()[0] or "").lower()  # Windows: `German_Germany`
    LANG = args.lang or ("de" if sys_lang.startswith(("de", "german")) else "en")

    for stream in (sys.stdout, sys.stderr):  # Windows-Konsolen nutzen sonst cp1252 und scheitern an „…“
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    try:
        res = args.fn(args)
        result, warnings = res if isinstance(res, tuple) else (res, [])
        print(json.dumps({"ok": True, "result": result, "warnings": warnings}, ensure_ascii=False, indent=2))
        return 0
    except Fail as e:
        print(json.dumps({"ok": False, "error": e.code, "message": e.message, "details": e.details},
                         ensure_ascii=False, indent=2))
        return 1


if __name__ == "__main__":
    sys.exit(main())
