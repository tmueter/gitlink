# gitlink: Sonderfälle

Nachschlagewerk zu [SKILL.md](SKILL.md) für seltene Lagen. Die Gesprächsregeln dort gelten auch hier: eine gebündelte Frage mit Vorschlag, knappe Ergebnisse.

## Installation

Nur Forgejo wird installiert; Gitea und GitLab bedient der Skill nur, wenn sie schon laufen. Frag in einer Frage nach Benutzername und E-Mail des Betreiber-Kontos, dann `installieren --operator <name> --email <mail>` (Standard: `~/forgejo`, Ports 3000/2222). Nenne danach den Pfad aus `result.password_file` und fahre mit `einrichten --url <result.url>` fort. Bei `port_busy` schlag die Ports aus `details.free` vor (`--web-port`, `--ssh-port`). Meldet eine Warnung alte, gestoppte Container mit Daten, gib sie in einem Satz weiter; aufräumen nur auf Wunsch.

## Instanz ohne Daten

`data_missing` bei `finden` oder `instance_data_missing` bei `einrichten`: Der Container läuft, aber sein Datenordner ist leer, meist weil er bei laufendem Container gelöscht oder verschoben wurde. Die Weboberfläche kann trotzdem noch antworten. Zeig die `message` und frag in einer Frage nach einem der beiden Wege; schlag (a) vor, wenn es ein Backup gibt, sonst (b):

- (a) Daten aus dem Backup in den genannten Ordner zurückspielen, Container neu starten, `einrichten` wiederholen.
- (b) Container entfernen (`docker rm -f <container>`; der Ordner bleibt) und Forgejo neu installieren ([Installation](#installation)).

Führe (b) nur nach ausdrücklichem Ja aus.

## Instanz auf einem anderen Rechner (Forgejo, Gitea)

Hat der Betreiber SSH-Zugang zum Rechner der Instanz: `einrichten --url <adresse auf jenem rechner, meist http://localhost:3000> --ssh-host <host>`. Das Skript arbeitet dann über SSH und einen Tunnel.

## SSH-Port im Konto-Modus

Lehnt die Plattform den eingetragenen Schlüssel ab, läuft ihr Git-Zugang meist auf einem anderen Port oder Host (z. B. GitLab im Container; Port 22 ist dann der Login des Servers; Bitbucket Data Center nutzt standardmäßig 7999). Lass dir die SSH-Clone-URL eines Repos nennen (`benutzer@host:pfad`; weicht der Benutzer von `git` ab, `--ssh-user`) und wiederhole `einrichten` mit `--ssh-port` bzw. `--ssh-hostname`. Das Skript pinnt die Host-Keys neu; zeig die neuen Fingerprints zum Vergleich.

## Anmelde-Proxy

`auth_proxy`: Vor der Instanz steht ein Proxy mit eigener Anmeldung (z. B. Microsoft Entra). Kein Token hilft dagegen. Frag nach einem Zugang ohne Proxy: VPN mit interner Adresse, oder für Forgejo/Gitea ein Rechner im Netz der Instanz (`--ssh-host`). Im Konto-Modus genügt SSH: `--plattform <plattform>`, ggf. mit `--ssh-hostname <interne adresse>`.

## Interne Zertifizierungsstelle

Scheitert HTTPS an einem unbekannten Zertifikat (die Instanz wird dann per HTTP nicht erkannt), frag nach dem Zertifikat der internen Stelle als PEM-Datei und übergib `--ca-cert <datei>`. Es gilt nur für diese Instanz. Im Konto-Modus ist das unnötig, weil dort nur SSH genutzt wird. Unter Windows ignorieren forgejo-mcp und gitea-mcp `SSL_CERT_FILE` [Unsicher]; dann muss das Zertifikat in den Windows-Zertifikatsspeicher (Benutzer, „Vertrauenswürdige Stammzertifizierungsstellen“).

## Fehlercodes

| `error` | Was du tust |
|---|---|
| `instance_ambiguous` | Wähle die Instanz nach den Gesprächsregeln; sonst frag (`details.instances`), dann `--instanz`. |
| `no_instance` | Zuerst `einrichten`. |
| `operator_ambiguous` | Frag, welches Admin-Konto aus `details.admins` der Betreiber ist; `--operator`. |
| `owner_required` | Frag nach dem Eigentümer (Betreiber oder `details.orgs`); `--owner`. |
| `repo_exists` | Frag, ob das bestehende Repo eingerichtet werden soll; `--existing-ok`. |
| `git_identity_missing` | Siehe [Git-Identität](SKILL.md#git-identität). |
| `repo_not_found` | Prüfe den Namen mit dem Betreiber. |
| `repo_no_access` | Repo fehlt oder Konto ohne Zugriff; der Betreiber legt es an oder klärt die Rechte. |
| `confirm_mismatch` | Bestätigung erneut einholen; `--bestaetigen` muss genau den Repo-Namen tragen. |
| `instance_data_missing` | Siehe [Instanz ohne Daten](#instanz-ohne-daten). |
| `config_not_found` | Frag nach dem Pfad der `app.ini` im Container (oft in der Compose-Datei zu sehen); `--config`. |
| `no_admin_access` | Frag nach dem Container (`--container`) oder dem CLI-Aufruf der Plattform (`--admin-exec`); ohne Admin-Zugang biete `--konto` an. |
| `ssh_unreachable` | Frag, ob der Zugang (z. B. VPN) steht und wie die interne Adresse lautet (`--ssh-hostname`). |
| `mode_switch` | Die Instanz läuft mit Bot; erst `widerrufen --client <client> --lokal`, dann `einrichten --konto`. Nur nach ausdrücklichem Ja. |
| `account_unsupported` | Im Konto-Modus gibt es nur `einrichten`, `verbinden` und `widerrufen`. |
| `unsupported_platform` | Die Plattform ist nicht erkennbar; frag nach ihr (`--plattform`, für beliebige Server `git`) oder nach der richtigen Adresse. |
| `insecure_url` | Unverschlüsseltes HTTP über das Netz: frag nach `--ssh-host` oder einer HTTPS-Adresse. |
| `client_required` | Frag, welcher Client aus `details.clients` widerrufen werden soll (eigener: `details.this_client`). |
| `client_unknown` | Der genannte Client ist unbekannt; zeig `details.clients` und frag erneut. |
| `auth_proxy` | Siehe [Anmelde-Proxy](#anmelde-proxy). |
| `port_busy` | Siehe [Installation](#installation). |
| `dep_unknown` | Nur Namen aus `details.known` an `pruefen --installieren` übergeben. |
| `no_docker`, `cmd_error` mit „not found“ | Ein Programm fehlt: `pruefen` aufrufen, dann wie unter [Erster Start](SKILL.md#erster-start-abhängigkeiten). |
| alle anderen (z. B. `api_error`, `cmd_error`, `mcp_download`) | Die `message` erklärt die Ursache; gib sie in einem Satz weiter, schlag ein bis zwei einfache Lösungen vor und frag, welche. |

## Abhängigkeiten installieren

- **Linux:** Die Paketverwaltung erkennt das Skript über `ID` und `ID_LIKE` in `/etc/os-release` (`apt`, `dnf`, `pacman`, `zypper`), sonst über das vorhandene Programm. Alle Pakete brauchen `sudo`; läuft `sudo -n` nicht ohne Passwort, führt der Betreiber den Befehl selbst aus. Unter Ubuntu kommt Compose aus `docker-compose-v2`, sonst aus `docker-compose`. Unter RHEL und Rocky ist `moby-engine` oft nicht verfügbar [Unsicher]; dann Docker aus dem Repository von Docker installieren.
- **macOS:** `brew`. Ohne Homebrew installiert `xcode-select --install` Git und Python; Docker Desktop gibt es dann nur von Hand.
- **Windows:** `winget` für Git, Python und Docker Desktop. Der OpenSSH-Client kommt über `Add-WindowsCapability` und braucht eine PowerShell als Administrator. Nach der Installation ist das Programm oft erst in einem neuen Terminal im `PATH`; meldet `pruefen` es danach noch als fehlend, Claude Code neu starten.
- **Claude Code** (`claude`) installiert das Skript mit dem offiziellen Installer, ohne Adminrechte.

## Windows und macOS

- **Windows:** Der Starter des MCP-Servers ist `start-mcp.py`; Claude Code ruft ihn über den Python-Interpreter auf, mit dem `einrichten` lief. Wird Python später verschoben oder neu installiert, `einrichten` wiederholen. Ein SSH-Tunnel (`--ssh-host`) läuft dort als Kindprozess des MCP-Servers statt über `ControlMaster`. `installieren` braucht Docker Desktop.
- **Windows, SSH:** Git für Windows nutzt sein eigenes `ssh`, das dieselben Dateien unter `%USERPROFILE%\.ssh` liest. Meldet `ssh` „Bad permissions“, hat der Ordner fremde Leserechte; der Betreiber entfernt sie in den Eigenschaften des Ordners.
- **macOS:** wie Linux; `installieren` braucht Docker Desktop oder Colima.
