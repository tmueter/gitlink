# gitlink

`gitlink` ist ein Claude-Code-Skill, der die Ersteinrichtung zwischen einer Git-Plattform und Claude automatisiert: **Forgejo** und **Gitea** mit eigenem Bot-Konto, dazu **GitLab**, **GitHub**, **Bitbucket**, **Azure DevOps** und jeder andere Git-Server per SSH mit dem eigenen Konto. Er läuft unter Linux, macOS und Windows. Nach einem Lauf kann Claude über ein eigenes Bot-Konto Repositories anlegen, per SSH pushen und Issues verwalten, ohne dass Schlüssel, Tokens oder Remotes von Hand übertragen werden. Der Skill hieß früher `igit`; bestehende Einrichtungen stellt er beim ersten Lauf automatisch um.

Der Skill versteht Deutsch und Englisch: Er antwortet in der Sprache, in der man ihn anspricht, und alle Unterbefehle haben einen deutschen und einen englischen Namen.

## Plattformen

| Plattform | Stand | Admin-Zugang | MCP-Server |
|---|---|---|---|
| Forgejo 16 | vollständig, gegen echte Instanz getestet; der Skill kann Forgejo auch installieren | Forgejo-CLI im Container, vorübergehender Admin-Token | forgejo-mcp |
| Gitea 28 | vollständig, gegen echte Instanz getestet | Gitea-CLI im Container, vorübergehender Admin-Token | gitea-mcp |
| GitLab (selbst gehostet und gitlab.com) | Konto-Modus | keiner, kein Token | keiner |
| GitHub (github.com und Enterprise Server) | Konto-Modus; Host-Keys von github.com kommen per HTTPS aus `api.github.com/meta` | keiner, kein Token | keiner |
| Bitbucket Cloud und Data Center | Konto-Modus; Data Center über Port 7999 | keiner, kein Token | keiner |
| Azure DevOps (Services und Server) | Konto-Modus mit RSA-Schlüssel, Remote `v3/org/projekt/repo` | keiner, kein Token | keiner |
| Forgejo/Gitea ohne Admin-Zugang (z. B. Codeberg) | Konto-Modus mit `--konto` | keiner, kein Token | keiner |
| jeder andere Git-Server per SSH | Konto-Modus mit `--plattform git` | keiner, kein Token | keiner |

**Konto-Modus:** Die Plattform muss schon laufen; nötig ist nur die Anmeldung. Der Skill erzeugt einen Client-Schlüssel, pinnt den Host-Key und legt einen SSH-Alias an. Der Betreiber trägt den öffentlichen Schlüssel in seinem Konto ein, danach bestätigt der Skill die Anmeldung per `ssh -T` und verbindet Verzeichnisse mit bestehenden Repos. Claude hilft dort nur; Commit und Push nur auf Anforderung. Nur die Konto-Modus-Wege gegen gitlab.com, GitHub, Bitbucket und Azure DevOps sind bisher nicht gegen echte Dienste getestet.

## Inhalt

| Pfad | Inhalt |
|---|---|
| [`skill/gitlink/SKILL.md`](skill/gitlink/SKILL.md) | Anweisungen für Claude: Rückfragen und Abläufe |
| [`skill/gitlink/sonderfaelle.md`](skill/gitlink/sonderfaelle.md) | Nachschlagewerk für seltene Lagen und Fehlercodes |
| [`skill/gitlink/gitlink.py`](skill/gitlink/gitlink.py) | Skript für alle deterministischen Schritte (Python 3, nur Standardbibliothek) |
| [`tests/test_gitlink.py`](tests/test_gitlink.py) | Unit-Tests, laufen ohne Docker und ohne echte Instanz |
| [`docs/spec-gitlink-skill.md`](docs/spec-gitlink-skill.md) | Spezifikation: Ablauf, Dateien, Sicherheitsregeln, Plattformen, Umfang |
| [`CONTEXT.md`](CONTEXT.md) | Glossar der Fachbegriffe (Instanz, Betreiber, Bot-Konto, Client-Schlüssel …) |
| Branches `research/*` | Rechercheergebnisse mit Quellenangaben, auf die sich die Entscheidungen stützen |

Die Entscheidungen hinter der Spezifikation sind als geschlossene Issues zweier Wayfinder-Maps auf der Forgejo-Instanz des Autors dokumentiert. Diese Issues sind nicht öffentlich; die Spezifikation fasst ihre Ergebnisse vollständig zusammen.

## Voraussetzungen

- Claude Code
- Python 3.8 oder neuer (Linux, macOS oder Windows)
- OpenSSH-Client (`ssh`, `ssh-keygen`, `ssh-keyscan`) und Git im `PATH`; unter Windows der mitgelieferte OpenSSH-Client oder Git für Windows
- Forgejo und Gitea: Docker auf dem Rechner der Instanz, direkt oder per `sudo` ohne Passwortabfrage nutzbar, dazu `docker compose` oder `docker-compose` für die Installation. Für Installationen ohne Container gibt es `--admin-exec`.
- Konto-Modus: ein Konto, in dem du einen SSH-Schlüssel eintragen kannst, und SSH-Zugang zur Plattform.
- Für Clients auf anderen Rechnern: SSH-Zugang zum Host der Instanz.

Beim ersten Start prüft der Skill diese Voraussetzungen (`gitlink.py pruefen`) und merkt sich das Ergebnis in `~/.config/gitlink/deps-ok`. Fehlt etwas, nennt er es in einer Frage und installiert es auf Wunsch selbst: unter Linux mit `apt`, `dnf`, `pacman` oder `zypper`, unter macOS mit Homebrew (ohne Homebrew Git über `xcode-select --install`), unter Windows mit `winget`. Befehle, die `sudo` oder Administratorrechte brauchen, führt er nur nach ausdrücklicher Zustimmung aus; verlangt `sudo` ein Passwort, gibt er den Befehl zum Selbst-Ausführen aus.

forgejo-mcp und gitea-mcp müssen nicht vorab installiert sein. Fehlen sie, lädt der Skill die aktuelle Version aus den Releases des jeweiligen Projekts nach `~/.local/bin` und prüft die SHA-256-Prüfsumme.

## Installation

Den Skill für alle Claude-Code-Sitzungen verfügbar machen:

```sh
mkdir -p ~/.claude/skills
ln -s "$PWD/skill/gitlink" ~/.claude/skills/gitlink
```

Unter Windows (PowerShell): `New-Item -ItemType Junction -Path "$HOME\.claude\skills\gitlink" -Target "$PWD\skill\gitlink"`.

Der symbolische Link sorgt dafür, dass Änderungen im Repository sofort wirken. Wer eine feste Kopie bevorzugt, kopiert das Verzeichnis stattdessen mit `cp -r skill/gitlink ~/.claude/skills/`. Ein alter Link `~/.claude/skills/igit` kann entfernt werden.

Eine Instanz muss nicht vorab laufen. Findet der Skill keine, bietet er an, Forgejo per Docker Compose in `~/forgejo` einzurichten (Ports 3000 und 2222).

## Benutzung

In Claude Code genügt eine Aufforderung in eigenen Worten, zum Beispiel „Richte Forgejo für Claude ein“ oder „Set up Gitea for Claude“. Alternativ ruft man den Skill direkt auf:

| Aufruf | Wirkung |
|---|---|
| `/gitlink einrichten` bzw. `/gitlink setup` | Findet eine laufende Instanz und erkennt ihre Plattform oder installiert auf Wunsch Forgejo. Richtet Bot-Konto, Client-Schlüssel, Host-Key-Pinning, Token und den MCP-Server `gitlink-<instanz>` ein. Fragt zum Schluss, welche bestehenden Repositories Claude nutzen darf. Im Konto-Modus richtet er nur SSH für dein Konto ein; den Schlüssel trägst du selbst ein. |
| `/gitlink repo` | Legt ein Repository an. Fragt nach Eigentümer (falls Organisationen oder Gruppen existieren), Name und Sichtbarkeit, trägt das Bot-Konto ein, legt einen Meilenstein an und verbindet das Arbeitsverzeichnis per SSH. Am Ende folgt die Aufforderung, ein Projektboard anzulegen. |
| `/gitlink verbinden` bzw. `/gitlink connect` | Verbindet das Arbeitsverzeichnis mit einem bestehenden Repo. Im Konto-Modus gilt danach: Claude hilft nur, Commit und Push nur auf ausdrückliche Anforderung. |
| `/gitlink abhaengigkeit` bzw. `/gitlink dependency` | Setzt, entfernt oder listet Abhängigkeiten zwischen Issues. |
| `/gitlink archivieren` bzw. `/gitlink archive` | Macht ein Repository schreibgeschützt; lässt sich wieder aufheben. |
| `/gitlink löschen` bzw. `/gitlink delete` | Löscht ein Repository nach ausdrücklicher Bestätigung, auf Wunsch samt verbundenem lokalem Verzeichnis. Das Verzeichnis wird nur gelöscht, wenn es auf dieses Repository zeigt und keine ungesicherten Änderungen oder ungepushten Commits enthält. |
| `/gitlink pruefen` bzw. `/gitlink check` | Prüft Python, Git, den OpenSSH-Client, Claude Code und Docker und installiert fehlende auf Wunsch. Läuft beim ersten Start von selbst. |
| `/gitlink widerrufen` bzw. `/gitlink revoke` | Entzieht einem einzelnen Claude-Client den Zugriff, indem Token und SSH-Schlüssel gelöscht werden. Andere Clients bleiben unberührt. |

Als letzten Schritt von `einrichten` und `repo` erklärt der Skill kurz die Vorteile von [`wayfinder`](https://github.com/mattpocock/skills/blob/main/docs/engineering/wayfinder.md) aus den [Skills von Matt Pocock](https://github.com/mattpocock/skills) und fragt, ob das Plugin installiert werden soll. `wayfinder` plant große Vorhaben als Karte von Entscheidungs-Issues im Repo, sodass jede Sitzung dort ansetzt. Ist das Plugin schon da, weist der Skill nur auf `wayfinder` hin. `/mattpocock-skills:wayfinder` und das vorher einmal je Repo nötige `/mattpocock-skills:setup-matt-pocock-skills` startest du selbst; Claude kann sie nicht aufrufen. Weil das Setup Forgejo und Gitea nicht kennt, gibt der Skill dir einen fertigen Absatz für die Tracker-Option „Other“ mit.

`einrichten` testet den MCP-Server am Ende selbst (Verbindung, Tools, angemeldetes Konto). Wird er neu registriert oder geändert, muss Claude Code einmal neu gestartet werden, bevor Claude seine Tools nutzen kann; der Skill sagt dann Bescheid. Alle Unterbefehle lassen sich gefahrlos wiederholen; sie legen nur an, was fehlt.

Ohne Unterbefehl (`/gitlink`) zeigt der Skill die eingerichteten Instanzen und bietet je Instanz nur die Befehle an, die auf ihrer Plattform möglich sind, jeweils mit einer kurzen Erklärung.

Das Skript lässt sich auch direkt aufrufen, etwa zur Fehlersuche. `python3 skill/gitlink/gitlink.py --help` listet die Unterbefehle; jeder gibt ein JSON-Objekt aus.

## Sicherheit

- Bei Forgejo und Gitea nutzt der Skill Admin-Rechte nur während eines Laufs und löscht den dafür erzeugten Admin-Token am Ende wieder. Im Konto-Modus bekommt Claude gar keinen Token, nur einen SSH-Schlüssel, den du selbst in deinem Konto einträgst.
- Das Bot-Konto `claude-bot` sieht nur Repositories, in die es ausdrücklich eingetragen ist (Forgejo/Gitea: `restricted`). Im Konto-Modus gibt es keinen Bot; Claude arbeitet dort nur lokal und pusht nur auf Anforderung.
- Jeder Claude-Client hat einen eigenen Token und einen eigenen SSH-Schlüssel.
- Geheimnisse liegen nur in Dateien, die allein der eigene Benutzer lesen kann (`~/.config/gitlink/`, `~/.ssh/`). Sie erscheinen nie im Chat und nicht in `~/.claude.json`.
- Tokens gehen nur über Loopback, HTTPS oder einen SSH-Tunnel, nie über unverschlüsseltes HTTP im Netz.
- Findet der Skill Schwächen einer Instanz, etwa ein leeres `SECRET_KEY`, meldet er sie, ändert aber nichts.

## Tests

```sh
python3 -m unittest tests/test_gitlink.py
```

Die Unit-Tests brauchen weder Docker noch eine echte Instanz. Den vollständigen Ablauf haben Wegwerf-Instanzen von Forgejo 16 und Gitea 28 in einem abgeschotteten Home-Verzeichnis geprüft; dieser Test ist nicht automatisiert. Der Konto-Modus ist gegen echte Dienste noch nicht vollständig getestet; Windows und macOS sind nur über die Unit-Tests abgedeckt, nicht auf echten Rechnern.
