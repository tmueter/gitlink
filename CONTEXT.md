# gitlink

Zero-Touch-Integration zwischen einer Git-Plattform (Forgejo, Gitea, GitLab, GitHub, Bitbucket, Azure DevOps, jeder Git-Server per SSH) und Claude-Clients unter Linux, macOS und Windows: Claude kann mit der Forge arbeiten, ohne dass ein Mensch Schlüssel, Tokens oder Remotes von Hand überträgt.

## Sprache

**Instanz**:
Ein Server einer Plattform, mit dem der Skill Claude verbindet: selbst betrieben oder ein öffentlicher Dienst wie github.com.
_Vermeiden_: Server, Forge (wenn die konkrete Installation gemeint ist)

**Betreiber**:
Der Mensch, der die Instanz betreibt und in dessen Auftrag Claude arbeitet.
_Vermeiden_: Admin, Owner, Nutzer (mehrdeutig mit Konten der Plattform und Repo-Eigentümern)

**Claude-Client**:
Ein Rechner oder eine Umgebung, in der Claude (z. B. Claude Code) läuft und über Git und die API mit der Instanz spricht.
_Vermeiden_: Agent-Host, Arbeitsplatz

**Bot-Konto**:
Das dedizierte Forgejo-Konto, über das jeder Claude-Client handelt; getrennt vom eigenen Konto des Betreibers, damit Claudes Zugriff eigenständig geprüft und widerrufen werden kann.
_Vermeiden_: Service-Account, Claude-User

**Client-Schlüssel**:
Das SSH-Schlüsselpaar eines Claude-Clients, dessen öffentliche Hälfte am Bot-Konto hinterlegt ist.

**Host-Key-Pinning**:
Das Hinterlegen des SSH-Host-Keys der Instanz auf einem Claude-Client vor der ersten Verbindung, sodass der Client nie einem unverifizierten Host vertraut.
_Vermeiden_: TOFU, known_hosts-Einrichtung

**Registrierung**:
Der Vorgang, durch den ein neuer Claude-Client an einer bestehenden Instanz Client-Schlüssel, Host-Key-Pinning und Token erhält.
_Vermeiden_: Enrollment, Onboarding

**Ersteinrichtung**:
Der Lauf des Skills, der eine Instanz findet oder installiert und Bot-Konto, Client-Schlüssel, Host-Key-Pinning und Token einrichtet. Wiederholte Läufe holen in der UI angelegte Repos per Abgleich nach.
_Vermeiden_: Installation (meint nur das Aufsetzen von Forgejo selbst), Setup

**Projekt**:
Ein Projektboard der Instanz, das der Betreiber als Board-Ansicht über die Issues eines Repos nutzt; er legt es auf allen Plattformen selbst an.
_Vermeiden_: Projekt im Sinne des Arbeitsverzeichnisses oder des Vorhabens

**Meilenstein**:
Die automatische Gruppierung der Issues eines Repos; der Skill legt ihn an, und Claude ordnet jedes neue Issue ihm zu.

**Plattform**:
Die Software einer Instanz: Forgejo, Gitea, GitLab, GitHub, Bitbucket, Azure DevOps oder `git` (jeder andere Server per SSH). Der Skill erkennt sie selbst, öffentliche Dienste am Hostnamen.

**Konto-Modus**:
Die Verbindung nur über das Konto des Betreibers per SSH-Schlüssel, ohne Bot-Konto, Token und MCP-Server. Gilt für alle Plattformen außer Forgejo und Gitea mit Admin-Zugang.
_Vermeiden_: GitLab-Modus

**Admin-Modus**:
Die Verbindung über ein Bot-Konto mit Token und MCP-Server; nur bei Forgejo und Gitea mit Admin-Zugang.

**Zero-Touch**:
Erfordert vom Betreiber keine manuelle Handlung über den Skill-Aufruf, die Rückfragen des Skills und das Anlegen des Projektboards hinaus; im Konto-Modus zusätzlich das Eintragen des öffentlichen Schlüssels im eigenen Konto.

## Beziehungen

- Eine **Instanz** hat genau ein **Bot-Konto**
- Ein **Bot-Konto** hat einen **Client-Schlüssel** pro **Claude-Client**
- Ein Repo hat einen **Meilenstein**, dem jedes von Claude angelegte Issue angehört
- Ein **Projekt** zeigt die Issues eines **Meilensteins** als Board
- Ein **Claude-Client** pinnt den Host-Key jeder **Instanz**, mit der er spricht

## Markierte Mehrdeutigkeiten

- "API-Key" in der ursprünglichen Idee: gemeint ist ein Forgejo-Access-Token des **Bot-Kontos**; ob er sich auf ein Repository beschränken lässt, war offen — Forgejo 16 unterstützt repo-beschränkte Tokens über die API.
