---
name: gitlink
description: Forgejo/Gitea/GitLab/GitHub/Bitbucket/Azure DevOps + Claude einrichten / set up any Git platform for Claude. Use when the user wants to connect Claude to Forgejo, Gitea, GitLab, GitHub, Bitbucket, Azure DevOps or any other Git server over SSH (einrichten, setup, install Forgejo, anmelden, login), create a repository or connect a directory to an existing one (Repo anlegen, verbinden, create repo, connect), set issue dependencies (Abhängigkeit, blocked by), archive or delete a repository (archivieren, löschen, archive, delete), or revoke a Claude client's access (widerrufen, revoke).
---

# gitlink

Der Skill verbindet Claude mit einer Git-Plattform. Bei Forgejo und Gitea mit Admin-Zugang richtet er ein Bot-Konto mit Token und MCP-Server ein (**Admin-Modus**). Bei allen anderen Plattformen, die schon laufen (GitLab, GitHub, Bitbucket, Azure DevOps, jeder Git-Server per SSH, Forgejo/Gitea ohne Admin-Zugang), meldet er nur das Konto des Betreibers per SSH-Schlüssel an (**Konto-Modus**). Alles Deterministische erledigt das Skript `gitlink.py` im Basisverzeichnis dieses Skills; du stellst die Rückfragen und rufst es auf:

```
python3 <basisverzeichnis>/gitlink.py --lang <de|en> <unterbefehl> [optionen]
```

Unter Windows heißt der Interpreter meist `py -3` oder `python` statt `python3`. Das Skript läuft unter Linux, macOS und Windows; nötig sind Python 3.8+, Git und der OpenSSH-Client im `PATH`.

Jeder Aufruf gibt ein JSON-Objekt aus: bei `"ok": true` das Ergebnis in `result` und Hinweise in `warnings`, bei `"ok": false` einen `error` mit `details`. Geheimnisse (Tokens, Passwörter, private Schlüssel) liest und zeigst du nie; das Skript nennt nur Pfade. Öffentliche Schlüssel und Fingerprints darfst du zeigen.

## Gesprächsregeln

- **Sprache:** Antworte in der Sprache des Betreibers und übergib `--lang de` bzw. `--lang en`. Unterbefehle heißen auf Deutsch und Englisch (`einrichten`/`setup` …).
- **Eine Frage pro Schritt:** Bündle alles, was du für einen Schritt wissen musst, in eine einzige Rückfrage, und schlage für jeden Punkt einen Standardwert vor, den der Betreiber nur bestätigen muss.
- **Nur fragen, was das Skript nicht weiß:** Frag nie nach etwas, das `uebersicht` oder `finden` beantwortet.
- **Knappe Ergebnisse:** Nach jedem Befehl höchstens fünf Zeilen: was passiert ist, jede Warnung sinngemäß, und was der Betreiber jetzt tun muss, falls etwas.
- **Probleme:** Nenne die Ursache in einem Satz, dann ein bis drei kurze, einfache Lösungen, die naheliegendste zuerst. Steht in der `message` des Skripts schon eine („Lösung: …“), gib sie weiter, statt selbst nachzuforschen. Nichts Zerstörerisches ohne ausdrückliches Ja.
- **Instanz wählen:** Ist ein Befehl nur auf einer eingerichteten Instanz möglich (laut `uebersicht`), nimm sie und übergib `--instanz`. Frag nur, wenn mehrere passen.
- **Verzeichnis wählen:** Standard ist das aktuelle Verzeichnis, wenn es noch kein `origin` hat; sonst `<übergeordnetes Verzeichnis>/<repo-name>`.

## Erster Start: Abhängigkeiten

Gibt es `~/.config/gitlink/deps-ok` nicht, rufst du vor `uebersicht` bzw. `einrichten` zuerst `pruefen` auf. Ebenso, wenn ein Befehl mit `cmd_error` scheitert, weil ein Programm fehlt („not found“, „No such file“); das Skript hat die Markierung dann schon entfernt.

1. `pruefen`. `result.dependencies` nennt je Abhängigkeit `found`, `version`, `needed_for` (`always`, `admin` für den Admin-Modus, `install` für `installieren`), `install` (Befehl für dieses System oder `null`) und `admin` (braucht `sudo` bzw. Administratorrechte).
2. Fehlt nichts mit `needed_for` `always` oder `admin`: keine Rückfrage, weiter mit dem eigentlichen Befehl. Abhängigkeiten mit `install` sprichst du nur an, wenn der Betreiber Forgejo installieren will.
3. Sonst **eine** Frage, die alle fehlenden zusammen nennt, je mit dem Befehl und dem Hinweis, ob er `sudo` bzw. Adminrechte braucht; Vorschlag: installieren. Fehlt ein Befehl (`install` ist `null`), gib `hint` weiter.
4. Bei ausdrücklichem Ja: `pruefen --installieren <name> …`. Das Skript prüft danach selbst erneut. `result.installed` nennt, was installiert wurde. Was nur mit Passwort für `sudo` oder als Administrator geht, steht in `result.manual`: Schlag dem Betreiber vor, es selbst mit `! <befehl>` auszuführen (unter Windows in einer PowerShell als Administrator), und ruf danach `pruefen` erneut auf.

Ist `result.marker` gesetzt, überspringt der nächste Start die Prüfung.

## Ohne Unterbefehl

Rufe `uebersicht` auf. Zeige je Instanz Plattform und Adresse und darunter **nur** die Befehle aus `result.instances[].commands` mit ihrer `description`, dazu `result.other`. Frag dann, was der Betreiber tun will.

## einrichten / setup

1. `finden --dir <verzeichnis>`. Eine Instanz: weiter. Mehrere: frag, welche. Keine: frag in einer Frage nach der Adresse (z. B. `github.com`, `gitlab.com`, `bitbucket.org`, `dev.azure.com/<org>` oder die eigene Instanz) oder ob Forgejo installiert werden soll ([Sonderfälle](sonderfaelle.md#installation)). Trägt eine Instanz `data_missing`: [Sonderfälle](sonderfaelle.md#instanz-ohne-daten).
2. `einrichten --url <url>`. Die Plattform erkennt das Skript selbst; scheitert das (`unsupported_platform`), frag nach ihr und übergib `--plattform <forgejo|gitea|gitlab|github|bitbucket|bitbucket-server|azure|git>` (`git` für jeden anderen Server per SSH). Bei Forgejo/Gitea ohne Admin-Zugang (`no_admin_access`) frag, ob nur das eigene Konto verbunden werden soll (`--konto`).
3. Je nach Ergebnis:
   - `missing_repos` nicht leer (Forgejo/Gitea): frag einmal, welche Repos Claude nutzen darf (Vorschlag: alle), dann `freigeben <repo> …`.
   - `ssh_key_required` bzw. `ssh_key_required_generic` (Konto-Modus): zeig `details.public_key`, `details.title`, den Link `details.add_key_url` (falls vorhanden) und `details.host_key_fingerprints`; enthält `details.warnings` einen TOFU-Hinweis, bitte um Vergleich mit der dort genannten Quelle. Der Betreiber trägt den Schlüssel ein (das ist die einzige Anmeldung); danach `einrichten` wiederholen. Kommt der Fehler trotz eingetragenem Schlüssel erneut: [Sonderfälle](sonderfaelle.md#ssh-port-im-konto-modus).
   - jeder andere Fehler: [Sonderfälle](sonderfaelle.md#fehlercodes).
4. Kurz zusammenfassen (Plattform, Konto bzw. Bot, SSH-Alias, MCP-Server). Im Konto-Modus gibt es keinen MCP-Server; Schritt 4 endet nach dem Konto. Den MCP-Server hat das Skript schon selbst getestet (`result.mcp_check`: Server, Anzahl Tools, angemeldetes Konto); nenne das Ergebnis in einer Zeile und teste nicht von Hand nach. Seine Tools stehen dir erst nach einem Neustart von Claude Code zur Verfügung. Ein erneutes `einrichten` prüft alles noch einmal, auch den MCP-Server.
5. Zum Schluss [Empfehlung](#empfehlung), außer im Konto-Modus.

## verbinden / connect

Verbindet ein Verzeichnis mit einem bestehenden Repo. Bei Forgejo/Gitea trägt das Skript den Bot dabei selbst ein.

1. Frag in einer Frage nach dem Repo (`eigentümer/name`; GitLab auch `gruppe/…/name`, Azure DevOps `org/projekt/name`, Bitbucket Data Center `PROJEKT/name`) und schlag das Verzeichnis vor.
2. `verbinden --repo <pfad> --dir <verzeichnis>`. Bei `git_identity_missing`: siehe [Git-Identität](#git-identität).

**Im Konto-Modus gilt danach:** Du arbeitest mit dem Konto des Betreibers und leistest nur Hilfestellung. `git commit` und `git push` nur auf ausdrückliche Anforderung, keine Änderungen auf der Plattform selbst. Die Regel steht auch in der `CLAUDE.md` des Verzeichnisses. Ein vorhandenes `gh`, `glab` oder `az` nutzt du nur, wenn der Betreiber es ausdrücklich verlangt.

## repo (Forgejo, Gitea)

1. `orgs` aufrufen.
2. **Eine** Frage: Name (falls nicht genannt), Sichtbarkeit (Vorschlag: privat), Eigentümer nur wenn `orgs` nicht leer, Verzeichnis als Vorschlag.
3. `repo --name <name> --privat|--oeffentlich [--owner <org>] --dir <verzeichnis>`. Bei `repo_exists` frag, ob das bestehende Repo eingerichtet werden soll (`--existing-ok`). Bei `git_identity_missing`: siehe [Git-Identität](#git-identität).
4. Ist `result.initial_commit_pending` wahr, biete an, die `CLAUDE.md` als ersten Commit auf `main` zu pushen (Vorschlag: ja). Gib `result.board_instruction` weiter, dann [Empfehlung](#empfehlung).

Jedes Issue, das du danach in diesem Repo anlegst, ordnest du dem Meilenstein `result.milestone_id` zu (steht auch in der `CLAUDE.md`).

## Git-Identität

`git_identity_missing` heißt: Commits im Verzeichnis hätten keinen Namen oder keine E-Mail; das Skript hat noch nichts geändert. Frag in **einer** Frage nach Name und E-Mail, mit `details.suggestion` als Vorschlag, und wiederhole denselben Aufruf mit `--git-name <name> --git-email <mail>`. Das Skript setzt beides nur für dieses Repo.

## abhaengigkeit / dependency (Forgejo, Gitea)

Abhängigkeiten setzt du immer über das Skript, nicht über den MCP-Server:
`abhaengigkeit --repo <repo> --issue <blockiert> [--blockiert-durch <blockierend> [--entfernen]]`; ohne `--blockiert-durch` listet es `result.blocked_by`.

## archivieren / archive (Forgejo, Gitea)

`archivieren --repo <repo>` (rückgängig mit `--rueckgaengig`); umkehrbar, ohne Rückfrage. Ist unklar, ob archivieren oder löschen gemeint ist, empfiehl Archivieren.

## löschen / delete (Forgejo, Gitea)

Eine Frage: „Repo `<repo>` samt Issues endgültig löschen? Lokales Verzeichnis `<verzeichnis>` mitlöschen?“ Nur bei ausdrücklichem Ja: `loeschen --repo <repo> --bestaetigen <repo> [--dir <verzeichnis>]`. Das Skript lässt ein Verzeichnis mit Ungesichertem stehen und sagt warum; lösch es nie selbst.

## widerrufen / revoke

`widerrufen` ohne `--client` listet in `details.clients` die Clients und in `details.this_client` den eigenen. Frag, welcher; für den eigenen zusätzlich `--lokal`. Im Konto-Modus gibt es nur den eigenen; das Skript nennt den Link, unter dem der Betreiber den Schlüssel auf der Plattform entfernt.

## Empfehlung

Einmal pro Sitzung als letzter Schritt nach `einrichten` oder `repo` (nicht im Konto-Modus). Prüfe mit `claude plugin list`, ob `mattpocock-skills` installiert ist.

**Nicht installiert:** Erkläre in höchstens vier Zeilen, was [`wayfinder`](https://github.com/mattpocock/skills/blob/main/docs/engineering/wayfinder.md) aus den [Skills von Matt Pocock](https://github.com/mattpocock/skills) bringt, und frag dann, ob es installiert werden soll (Vorschlag: ja). Die Vorteile:

- **Große Vorhaben:** Es plant Arbeit, die für eine Sitzung zu groß ist, und klärt den Weg, bevor gebaut wird.
- **Nichts geht verloren:** Karte und Entscheidungen liegen als Issues im Repo, jede neue Sitzung setzt dort an.
- **Klare Reihenfolge:** Offene Fragen werden als Tickets einzeln entschieden, Blocker bleiben sichtbar.

Bei Ja: `claude plugin install mattpocock-skills`, verfügbar nach einem Neustart. Bei Nein: Frag in dieser Sitzung nicht noch einmal.

**Installiert:** Sag in einer Zeile, dass der Betreiber ein großes Vorhaben mit `/mattpocock-skills:wayfinder` planen kann.

Beide Skills startet nur der Betreiber; du kannst sie nicht aufrufen (`disable-model-invocation`). Vor dem ersten Einsatz in einem Repo tippt er einmal `/mattpocock-skills:setup-matt-pocock-skills`. Es kennt Forgejo und Gitea nicht: Bei der Frage nach dem Issue-Tracker wählt er **Other** und gibt diesen Absatz an, den du mit den Werten aus `repo` füllst und ihm zum Einfügen zeigst:

> Issues liegen im <plattform>-Repo `<eigentümer>/<name>` auf `<url>`. Lies und schreibe sie über den MCP-Server `<mcp-server>`. Ordne jedes neue Issue dem Meilenstein „<name>“ (ID <id>) zu. Blocker setzt `python3 <basisverzeichnis>/gitlink.py abhaengigkeit --repo <eigentümer>/<name> --issue <blockiert> --blockiert-durch <blockierend>`.
