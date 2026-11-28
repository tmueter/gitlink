"""Unit-Tests für gitlink.py. Laufen ohne Docker und ohne echte Forge.

GitLab wird durch einen nachgebauten API-Server im Prozess ersetzt; er bildet nur die Endpunkte ab,
die der Adapter nutzt, im Format der GitLab-Dokumentation.
"""
import io
import json
import os
import sys
import tempfile
import threading
import unittest
from contextlib import redirect_stdout
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock
from urllib.parse import parse_qs, unquote, urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "skill" / "gitlink"))
import gitlink  # noqa: E402


class SandboxHome(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("HOME")
        os.environ["HOME"] = self._tmp.name
        old_profile = os.environ.get("USERPROFILE")  # unter Windows maßgeblich
        os.environ["USERPROFILE"] = self._tmp.name
        self.addCleanup(lambda: os.environ.pop("USERPROFILE") if old_profile is None
                        else os.environ.__setitem__("USERPROFILE", old_profile))
        self.home = Path(self._tmp.name)
        for name, value in (("GIT_CONFIG_NOSYSTEM", "1"), ("GIT_CONFIG_GLOBAL", None)):  # keine fremde Git-Identität
            self.addCleanup(lambda n=name, v=os.environ.get(name): os.environ.pop(n, None) if v is None else os.environ.__setitem__(n, v))
            os.environ.pop(name, None) if value is None else os.environ.__setitem__(name, value)

    def tearDown(self):
        os.environ["HOME"] = self._old_home
        self._tmp.cleanup()

    def git(self, workdir, *args):
        gitlink.run(["git", "-C", str(workdir), "-c", "user.name=t", "-c", "user.email=t@t"] + list(args))


# --------------------------------------------------------------------------- nachgebaute Server

class FakeServer:
    """Startet einen HTTP-Server im Prozess; `routes` bildet (METHODE, Pfad) auf eine Funktion ab."""

    def __init__(self, handler):
        outer = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _do(self):
                length = int(self.headers.get("Content-Length") or 0)
                body = json.loads(self.rfile.read(length)) if length else None
                u = urlparse(self.path)
                status, payload = handler(self.command, u.path, parse_qs(u.query), body, self.headers)
                raw = json.dumps(payload).encode() if payload is not None else b""
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = do_PUT = do_PATCH = do_DELETE = _do

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        outer.calls = []

    def close(self):
        self.server.shutdown()
        self.server.server_close()


# --------------------------------------------------------------------------- Kern

class ReplaceBlock(unittest.TestCase):
    B, E = "# a begin", "# a end"

    def test_inserts_at_end(self):
        self.assertEqual(gitlink.replace_block("x\n", self.B, self.E, "# a begin\ny\n# a end\n"),
                         "x\n\n# a begin\ny\n# a end\n")

    def test_replaces_existing(self):
        self.assertEqual(gitlink.replace_block("x\n# a begin\nalt\n# a end\nz\n", self.B, self.E, "# a begin\nneu\n# a end\n"),
                         "x\n# a begin\nneu\n# a end\nz\n")

    def test_removes_with_empty_block(self):
        self.assertEqual(gitlink.replace_block("x\n# a begin\nalt\n# a end\nz\n", self.B, self.E, ""), "x\nz\n")


class SshFiles(SandboxHome):
    def test_block_is_prepended_before_wildcard_and_idempotent(self):
        cfg = self.home / ".ssh" / "config"
        cfg.parent.mkdir()
        cfg.write_text("Host *\n    StrictHostKeyChecking no\n")
        for _ in range(2):
            gitlink.update_ssh_config("localhost-3000", "localhost", 2222, "/k/gitlink_localhost-3000")
        text = cfg.read_text()
        self.assertTrue(text.startswith("# gitlink:localhost-3000 begin\nHost gitlink-localhost-3000\n"))
        self.assertEqual(text.count("Host gitlink-localhost-3000"), 1)
        self.assertIn("HostKeyAlias gitlink-localhost-3000", text)
        self.assertTrue(text.rstrip().endswith("StrictHostKeyChecking no"))
        self.assertEqual(cfg.stat().st_mode & 0o777, 0o600)
        gitlink.update_ssh_config("localhost-3000", "", 0, "", remove=True)
        self.assertEqual(cfg.read_text(), "Host *\n    StrictHostKeyChecking no\n")

    def test_known_hosts_replaces_only_own_alias(self):
        kh = self.home / ".ssh" / "known_hosts"
        kh.parent.mkdir()
        kh.write_text("other ssh-ed25519 AAA\ngitlink-x ssh-rsa OLD\n")
        gitlink.update_known_hosts("x", ["ssh-ed25519 NEW"])
        self.assertEqual(kh.read_text(), "other ssh-ed25519 AAA\ngitlink-x ssh-ed25519 NEW\n")
        gitlink.update_known_hosts("x", [], remove=True)
        self.assertEqual(kh.read_text(), "other ssh-ed25519 AAA\n")


class Config(SandboxHome):
    def test_pick_instance(self):
        with self.assertRaises(gitlink.Fail) as e:
            gitlink.pick_instance(None)
        self.assertEqual(e.exception.code, "no_instance")
        gitlink.save_config("a", {"url": "http://localhost:1"})
        self.assertEqual(gitlink.pick_instance(None)[0], "a")
        gitlink.save_config("b", {"url": "http://localhost:2"})
        with self.assertRaises(gitlink.Fail) as e:
            gitlink.pick_instance(None)
        self.assertEqual(e.exception.details["instances"], ["a", "b"])
        self.assertEqual((gitlink.inst_dir("a") / "config.json").stat().st_mode & 0o777, 0o600)


class McpRegistration(SandboxHome):
    GET_OUTPUT = ("gitlink-x:\n  Scope: User config (available in all your projects)\n  Status: ✔ Connected\n"
                  "  Type: stdio\n  Command: {cmd}\n  Args: {args}\n  Environment:\n")

    def fake_claude(self, get_code, get_stdout):
        calls = []

        def fake_run(cmd, check=True, **kw):
            calls.append(cmd[2])
            code = get_code if cmd[2] == "get" else 0
            return gitlink.subprocess.CompletedProcess(cmd, code, get_stdout if cmd[2] == "get" else "", "")

        original = gitlink.run
        gitlink.run = fake_run
        self.addCleanup(setattr, gitlink, "run", original)
        return calls

    def test_unchanged_registration_is_left_alone(self):
        calls = self.fake_claude(0, self.GET_OUTPUT.format(cmd="/s/start-mcp", args=""))
        self.assertEqual(gitlink.register_mcp("gitlink-x", ["/s/start-mcp"]), ("gitlink-x", False))
        self.assertEqual(calls, ["get"])

    def test_missing_or_different_registration_is_replaced(self):
        for code, out in ((1, ""), (0, self.GET_OUTPUT.format(cmd="/alt/start-mcp", args="")),
                          (0, self.GET_OUTPUT.format(cmd="/s/start-mcp", args="--x"))):
            calls = self.fake_claude(code, out)
            self.assertEqual(gitlink.register_mcp("gitlink-x", ["/s/start-mcp"]), ("gitlink-x", True))
            self.assertEqual(calls, ["get", "remove", "add"])

    def test_starter_reports_change_only_when_content_differs(self):
        cfg = {"mcp_url": "http://localhost:3000"}
        a, b = {"argv": ["/bin/a"], "token_env": "T"}, {"argv": ["/bin/b"], "token_env": "T"}
        self.assertTrue(gitlink.write_starter("x", cfg, a)[1])
        self.assertFalse(gitlink.write_starter("x", cfg, a)[1])
        self.assertTrue(gitlink.write_starter("x", cfg, b)[1])

    def test_windows_starter_is_python_and_registered_via_interpreter(self):
        self.addCleanup(setattr, gitlink, "WINDOWS", gitlink.WINDOWS)
        gitlink.WINDOWS = True
        cfg = {"mcp_url": "http://127.0.0.1:9", "ssh_host": "box", "mcp_port": 9, "web_port": 3000}
        path, _ = gitlink.write_starter("x", cfg, {"argv": ["C:/bin/forgejo-mcp.exe", "--url", "u"], "token_env": "T"})
        self.assertEqual(path.name, "start-mcp.py")
        compile(path.read_text(encoding="utf-8"), str(path), "exec")
        self.assertIn("TUNNEL = ('box', 9, 3000)", path.read_text(encoding="utf-8"))
        self.assertEqual(gitlink.starter_command(path), [sys.executable, str(path)])

    def test_windows_registration_compares_interpreter_and_args(self):
        calls = self.fake_claude(0, self.GET_OUTPUT.format(cmd="C:/py/python.exe", args="C:/s/start-mcp.py"))
        self.assertEqual(gitlink.register_mcp("gitlink-x", ["C:/py/python.exe", "C:/s/start-mcp.py"]), ("gitlink-x", False))
        self.assertEqual(calls, ["get"])


class McpCheck(SandboxHome):
    """Ein nachgebauter MCP-Server über stdio, wie Claude Code ihn startet."""

    SERVER = '''#!{python}
import json, sys, time
mode = {mode!r}
if mode == "silent":
    time.sleep(30)
if mode == "crash":
    sys.exit(1)
for line in sys.stdin:
    msg = json.loads(line)
    if "id" not in msg:
        continue
    if msg["method"] == "initialize":
        sys.stdout.write(json.dumps({{"jsonrpc": "2.0", "method": "notifications/message", "params": {{}}}}) + "\\n")
        res = {{"serverInfo": {{"name": "Fake MCP", "version": "1.0"}}}}
    elif msg["method"] == "tools/list":
        res = {{"tools": [{{"name": "get_my_user_info"}}, {{"name": "get_repo"}}]}}
    else:
        res = {{"content": [{{"type": "text", "text": json.dumps({{"Result": {{"login": {login!r}, "login_name": "x"}}}})}}]}}
    sys.stdout.write(json.dumps({{"jsonrpc": "2.0", "id": msg["id"], "result": res}}) + "\\n")
    sys.stdout.flush()
'''

    def starter(self, mode="ok", login="claude-bot"):
        path = self.home / f"start-{mode}"
        path.write_text(self.SERVER.format(python=sys.executable, mode=mode, login=login), encoding="utf-8")
        return [sys.executable, str(path)]

    def test_healthy_server(self):
        self.assertEqual(gitlink.mcp_check(self.starter(), "claude-bot"),
                         {"ok": True, "server": "Fake MCP 1.0", "tools": 2, "login": "claude-bot"})

    def test_wrong_login_crash_and_timeout(self):
        res = gitlink.mcp_check(self.starter(login="dreamer"), "claude-bot")
        self.assertEqual((res["ok"], res["step"], res["login"]), (False, "login", "dreamer"))
        res = gitlink.mcp_check(self.starter("crash"), "claude-bot")
        self.assertEqual((res["ok"], res["step"]), (False, "initialize"))
        res = gitlink.mcp_check(self.starter("silent"), "claude-bot", timeout=1)
        self.assertEqual((res["ok"], res["step"]), (False, "initialize"))
        self.assertIn("1 s", res["error"])
        res = gitlink.mcp_check([str(self.home / "fehlt")], "claude-bot")
        self.assertEqual(res["step"], "start")


class LocalDirBlockers(SandboxHome):
    REMOTE = "gitlink-x:dreamer/probe.git"

    def setUp(self):
        super().setUp()
        self.dir = self.home / "probe"
        self.dir.mkdir()
        self.git(self.dir, "init", "-q", "-b", "main")
        self.git(self.dir, "remote", "add", "origin", self.REMOTE)

    def test_fresh_repo_with_only_note_is_deletable(self):
        for begin, end in ((gitlink.MD_BEGIN, gitlink.MD_END), gitlink.LEGACY_MD):
            (self.dir / "CLAUDE.md").write_text(f"{begin}\nHinweis\n{end}\n")
            self.assertEqual(gitlink.local_dir_blockers(self.dir, self.REMOTE), [])

    def test_own_content_in_claude_md_blocks(self):
        (self.dir / "CLAUDE.md").write_text(f"Eigene Notiz\n{gitlink.MD_BEGIN}\nHinweis\n{gitlink.MD_END}\n")
        self.assertEqual(gitlink.local_dir_blockers(self.dir, self.REMOTE), [gitlink.t("r_dirty")])

    def test_unpushed_commit_and_other_origin_block(self):
        (self.dir / "a.txt").write_text("x")
        self.git(self.dir, "add", "a.txt")
        self.git(self.dir, "commit", "-qm", "a")
        self.assertEqual(gitlink.local_dir_blockers(self.dir, "gitlink-x:dreamer/anders.git"),
                         [gitlink.t("r_other_origin"), gitlink.t("r_unpushed")])

    def test_non_git_directory_blocks(self):
        plain = self.home / "plain"
        plain.mkdir()
        self.assertEqual(gitlink.local_dir_blockers(plain, self.REMOTE), [gitlink.t("r_not_git")])


class ClientToken(SandboxHome):
    """ensure_client_token behält gültige Tokens nur, wenn ihnen kein Scope fehlt."""

    class FakeAdapter:
        client_scopes = gitlink.GiteaFamily.client_scopes

        def __init__(self, scopes):
            self.scopes, self.created = scopes, []

        def bot_token_valid(self, token):
            return token == "alt"

        def bot_token_scopes(self, name):
            return self.scopes

        def client_token(self, name):
            self.created.append(name)
            return "neu", None

        def bot_token_names(self):
            return []

    def run_with(self, scopes):
        a = self.FakeAdapter(scopes)
        gitlink.write_private(gitlink.inst_dir("x") / "token", "alt\n")
        gitlink.ensure_client_token(a, "x", {}, "client")
        return a, (gitlink.inst_dir("x") / "token").read_text().strip()

    def test_client_scopes_include_read_organization(self):
        self.assertIn("read:organization", gitlink.GiteaFamily.client_scopes)

    def test_token_missing_a_scope_is_renewed(self):
        a, token = self.run_with(["write:repository", "write:issue", "read:user"])
        self.assertEqual((a.created, token), ([gitlink.CLIENT_TOKEN_PREFIX + "client"], "neu"))

    def test_token_with_all_scopes_is_kept(self):
        a, token = self.run_with(list(gitlink.GiteaFamily.client_scopes) + ["read:misc"])
        self.assertEqual((a.created, token), ([], "alt"))

    def test_unknown_scopes_keep_token(self):
        a, token = self.run_with(None)
        self.assertEqual((a.created, token), ([], "alt"))


class Validation(unittest.TestCase):
    def test_names(self):
        self.assertEqual(gitlink.valid_name("localhost-3000"), "localhost-3000")
        for bad in ("", "Gross", "a b", "lauf-1", "-x"):
            with self.assertRaises(gitlink.Fail):
                gitlink.valid_name(bad)

    def test_transport(self):
        gitlink.check_transport("http://localhost:3000")
        gitlink.check_transport("https://forge.example.org")
        with self.assertRaises(gitlink.Fail) as e:
            gitlink.check_transport("http://192.0.2.10:3000")
        self.assertEqual(e.exception.code, "insecure_url")

    def test_parse_ini_detects_empty_secret(self):
        ini = gitlink.parse_ini("[server]\nSSH_PORT = 2222\n[security]\nSECRET_KEY =\n")
        self.assertEqual(ini[("server", "SSH_PORT")], "2222")
        self.assertEqual(ini[("security", "SECRET_KEY")], "")

    def test_client_of_ignores_run_tokens_and_knows_legacy_names(self):
        self.assertEqual(gitlink.client_of("gitlink-box"), "box")
        self.assertEqual(gitlink.client_of("igit-box"), "box")
        self.assertIsNone(gitlink.client_of("gitlink-lauf-20260930-ab12"))
        self.assertIsNone(gitlink.client_of("igit-lauf-20260930-ab12"))
        self.assertIsNone(gitlink.client_of("anderer-token"))


class AdminExecHealth(SandboxHome):
    """Ohne Container (`--admin-exec`) liegt die app.ini direkt auf dem Host der Instanz."""

    def adapter(self, text):
        ini = self.home / "app.ini"
        ini.write_text(text)
        return gitlink.Forgejo({"url": "http://localhost:3000", "admin_exec": "forgejo", "config": str(ini)})

    def test_reads_ini_on_host(self):
        a = self.adapter("[server]\nSSH_DOMAIN = localhost\nSSH_PORT = 2222\n[security]\nSECRET_KEY = x\n")
        ini, warn = a.health()
        self.assertEqual(warn, [])
        self.assertEqual(a.ssh_endpoint(ini, "http://localhost:3000"), ("localhost", 2222))

    def test_host_keys_fall_back_to_ipv4_loopback_and_fail_when_empty(self):
        a = self.adapter("")
        seen = []
        orig = gitlink.keyscan
        self.addCleanup(setattr, gitlink, "keyscan", orig)
        gitlink.keyscan = lambda host, addr, port: seen.append(addr) or (["ssh-rsa AAA"] if addr == "127.0.0.1" else [])
        self.assertEqual(a.host_keys("localhost", 2222), ["ssh-rsa AAA"])
        gitlink.keyscan = lambda host, addr, port: []
        with self.assertRaises(gitlink.Fail) as e:
            a.host_keys("localhost", 2222)
        self.assertEqual(e.exception.code, "no_host_keys")

    def test_ssh_user_follows_platform_defaults(self):
        a = self.adapter("")
        P = gitlink.parse_ini
        self.assertEqual(a.ssh_user(P("")), "git")
        self.assertEqual(a.ssh_user(P("RUN_USER = dreamer\n")), "dreamer")
        self.assertEqual(a.ssh_user(P("RUN_USER = d\n[server]\nBUILTIN_SSH_SERVER_USER = b\n")), "b")
        self.assertEqual(a.ssh_user(P("RUN_USER = d\n[server]\nBUILTIN_SSH_SERVER_USER = b\nSSH_USER = s\n")), "s")
        self.assertIn("    User dreamer\n", gitlink.ssh_block("x", "h", 22, "/k", user="dreamer")[2])

    def test_warns_when_ssh_disabled(self):
        ini, warn = self.adapter("[server]\nDISABLE_SSH = true\n[security]\nSECRET_KEY = x\n").health()
        self.assertEqual(len(warn), 1)
        self.assertIn("DISABLE_SSH", warn[0])


class Cli(SandboxHome):
    def run_cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            code = gitlink.main(list(argv))
        return code, json.loads(buf.getvalue())

    def test_german_and_english_names_and_messages(self):
        code, out = self.run_cli("--lang", "de", "widerrufen")
        self.assertEqual((code, out["error"]), (1, "no_instance"))
        self.assertIn("Keine eingerichtete Instanz", out["message"])
        code, out = self.run_cli("--lang", "en", "revoke")
        self.assertIn("No set-up instance", out["message"])

    def test_every_message_has_both_languages(self):
        for key, texts in gitlink.MSG.items():
            self.assertEqual(set(texts), {"de", "en"}, key)

    def test_progress_messages_are_translated(self):
        import re
        source = Path(gitlink.__file__).read_text()
        self.assertEqual(re.findall(r'\blog\(f?["\']', source), [])  # Text nur über t(), nie fest

    def test_parser_flags(self):
        p = gitlink.build_parser()
        self.assertTrue(p.parse_args(["repo", "--name", "x", "--privat"]).private)
        self.assertFalse(p.parse_args(["repo", "--name", "x", "--public"]).private)
        a = p.parse_args(["abhaengigkeit", "--repo", "o/r", "--issue", "5", "--blockiert-durch", "3"])
        self.assertEqual((a.issue, a.blocker, a.remove), (5, 3, False))
        self.assertEqual(p.parse_args(["check", "--install", "git", "ssh"]).install, ["git", "ssh"])
        a = p.parse_args(["dependency", "--repo", "o/r", "--issue", "5", "--blocked-by", "3", "--remove"])
        self.assertTrue(a.remove)


# --------------------------------------------------------------------------- Abhängigkeiten

class Deps(SandboxHome):
    """`pruefen` mit nachgebautem `shutil.which`, `platform.system` und `/etc/os-release`."""

    ALL = {"git", "ssh", "ssh-keygen", "ssh-keyscan", "claude", "docker", "brew", "winget"}

    def env(self, system, present, os_release="ID=debian\n", sudo_ok=False):
        rel = self.home / "os-release"
        rel.write_text(os_release)
        self.ran = []

        def fake_run(cmd, check=True, input=None, timeout=120, env=None):
            self.ran.append(cmd)
            ok = cmd != ["sudo", "-n", "true"] or sudo_ok
            return gitlink.subprocess.CompletedProcess(cmd, 0 if ok else 1, "", "")

        for target, value in (("shutil.which", lambda n: f"/usr/bin/{n}" if n in present else None),
                              ("platform.system", lambda: system), ("gitlink.OS_RELEASE", str(rel)),
                              ("gitlink.tool_version", lambda argv: "1.0"), ("gitlink.run", fake_run)):
            patcher = mock.patch(target, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def check(self, *install):
        args = gitlink.build_parser().parse_args(["pruefen"] + (["--installieren", *install] if install else []))
        result, notes = gitlink.cmd_check(args)
        return result, {d["name"]: d for d in result["dependencies"]}, notes

    def test_nothing_missing_writes_marker(self):
        self.env("Linux", self.ALL)
        result, deps, _ = self.check()
        self.assertEqual(result["missing"], [])
        self.assertTrue(all(d["found"] and d["install"] is None for d in deps.values()))
        marker = json.loads((self.home / ".config" / "gitlink" / "deps-ok").read_text())
        self.assertEqual((marker["os"], marker["missing"]), ("Linux", []))

    def test_linux_package_managers_from_os_release(self):
        for rel, pm, cmd in (("ID=debian\n", "apt", "sudo apt-get update && sudo apt-get install -y git"),
                             ('ID="rocky"\nID_LIKE="rhel centos fedora"\n', "dnf", "sudo dnf install -y git"),
                             ("ID=arch\n", "pacman", "sudo pacman -S --needed --noconfirm git"),
                             ('ID="opensuse-tumbleweed"\nID_LIKE="opensuse suse"\n', "zypper",
                              "sudo zypper --non-interactive install git")):
            with self.subTest(pm=pm):
                self.env("Linux", self.ALL - {"git"}, rel)
                result, deps, _ = self.check()
                self.assertEqual((result["package_manager"], deps["git"]["install"], deps["git"]["admin"]),
                                 (pm, cmd, True))

    def test_linux_ssh_tools_share_package_and_missing_git_blocks_marker(self):
        marker = self.home / ".config" / "gitlink" / "deps-ok"
        gitlink.write_private(marker, "{}")
        self.env("Linux", self.ALL - {"git", "ssh-keyscan", "docker"}, "ID=ubuntu\nID_LIKE=debian\n")
        result, deps, _ = self.check()
        self.assertEqual(result["missing"], ["git", "ssh-keyscan", "docker", "docker compose"])
        self.assertIn("apt-get install -y openssh-client", deps["ssh-keyscan"]["install"])
        self.assertIn("docker-compose-v2", deps["docker compose"]["install"])
        self.assertEqual(deps["docker"]["needed_for"], "install")
        self.assertIsNone(result["marker"])
        self.assertFalse(marker.exists())

    def test_only_optional_missing_still_writes_marker(self):
        self.env("Linux", self.ALL - {"docker", "claude"})
        result, deps, _ = self.check()
        self.assertTrue(result["marker"])
        self.assertEqual(deps["claude"]["install"], "curl -fsSL https://claude.ai/install.sh | bash")
        self.assertFalse(deps["claude"]["admin"])

    def test_macos_with_and_without_brew(self):
        self.env("Darwin", self.ALL - {"git", "docker"})
        _, deps, _ = self.check()
        self.assertEqual((deps["git"]["install"], deps["docker"]["install"]), ("brew install git", "brew install --cask docker"))
        self.env("Darwin", self.ALL - {"git", "docker", "brew"})
        _, deps, _ = self.check()
        self.assertEqual(deps["git"]["install"], "xcode-select --install")
        self.assertIsNone(deps["docker"]["install"])
        self.assertIn("brew.sh", deps["docker"]["hint"])

    def test_windows_winget_and_openssh_capability(self):
        self.env("Windows", self.ALL - {"git", "ssh", "docker", "claude"})
        result, deps, _ = self.check()
        self.assertEqual(result["package_manager"], "winget")
        self.assertIn("winget install --id Git.Git -e", deps["git"]["install"])
        self.assertIn("Docker.DockerDesktop", deps["docker"]["install"])
        self.assertEqual(deps["ssh"]["install"], "Add-WindowsCapability -Online -Name OpenSSH.Client~~~~0.0.1.0")
        self.assertTrue(deps["ssh"]["admin"])
        self.assertNotIn("sudo", deps["ssh"]["install"])
        self.assertEqual(deps["claude"]["install"], "irm https://claude.ai/install.ps1 | iex")

    def test_install_without_sudo_returns_command_to_run_by_hand(self):
        self.env("Linux", self.ALL - {"git"}, sudo_ok=False)
        result, _, _ = self.check("git")
        self.assertEqual(result["installed"], [])
        self.assertEqual(result["manual"], [{"name": "git", "command": "sudo apt-get update && sudo apt-get install -y git"}])
        self.assertEqual([c for c in self.ran if c[:2] == ["sudo", "-n"] and c[2] != "true"], [])

    def test_install_with_sudo_runs_shared_steps_once(self):
        self.env("Linux", self.ALL - {"git", "ssh"}, sudo_ok=True)
        result, _, _ = self.check("git", "ssh")
        self.assertEqual(result["installed"], ["git", "ssh"])
        runs = [c[2:] for c in self.ran if c[:2] == ["sudo", "-n"] and c[2] != "true"]
        self.assertEqual(runs, [["apt-get", "update"], ["apt-get", "install", "-y", "git"],
                                ["apt-get", "install", "-y", "openssh-client"]])

    def test_deps_sharing_a_package_each_get_an_outcome(self):
        trio = {"ssh", "ssh-keygen", "ssh-keyscan"}
        self.env("Linux", self.ALL - trio, sudo_ok=False)
        result, _, _ = self.check(*sorted(trio))
        self.assertEqual(sorted(m["name"] for m in result["manual"]), sorted(trio))
        self.env("Linux", self.ALL - trio, sudo_ok=True)
        result, _, _ = self.check(*sorted(trio))
        self.assertEqual(sorted(result["installed"]), sorted(trio))
        self.assertEqual([c[2:] for c in self.ran if c[:2] == ["sudo", "-n"] and c[2] != "true"],
                         [["apt-get", "update"], ["apt-get", "install", "-y", "openssh-client"]])

    def test_sudo_is_checked_before_each_admin_dependency(self):
        self.env("Linux", self.ALL - {"git", "ssh"}, sudo_ok=True)
        self.check("git", "ssh")
        self.assertEqual(self.ran.count(["sudo", "-n", "true"]), 2)

    def test_unknown_name_is_refused(self):
        self.env("Linux", self.ALL)
        with self.assertRaises(gitlink.Fail) as e:
            self.check("node")
        self.assertEqual(e.exception.code, "dep_unknown")


class MissingProgramResetsMarker(SandboxHome):
    def test_not_found_forgets_check(self):
        marker = self.home / ".config" / "gitlink" / "deps-ok"
        gitlink.write_private(marker, "{}")
        with self.assertRaises(gitlink.Fail) as e:
            gitlink.run(["gitlink-gibt-es-nicht"])
        self.assertEqual(e.exception.code, "cmd_error")
        self.assertFalse(marker.exists())


# --------------------------------------------------------------------------- Plattform-Erkennung

class Detection(unittest.TestCase):
    def serve(self, table):
        srv = FakeServer(lambda m, path, q, b, h: table.get(path, (404, {"message": "404 Not Found"})))
        self.addCleanup(srv.close)
        return srv.url

    def test_auth_proxy_redirect_is_reported_not_parsed(self):
        login = self.serve({})  # steht für login.microsoftonline.com

        class Redirect(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                self.send_response(302)
                self.send_header("Location", login + "/oauth2/authorize")
                self.end_headers()

        from http.server import ThreadingHTTPServer as S
        srv = S(("127.0.0.1", 0), Redirect)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        url = f"http://localhost:{srv.server_address[1]}"
        with self.assertRaises(gitlink.Fail) as e:
            gitlink.detect_platform(url)
        self.assertEqual(e.exception.code, "auth_proxy")
        self.assertEqual(e.exception.details["redirect_host"], "127.0.0.1")
        with self.assertRaises(gitlink.Fail) as e:
            gitlink.Api(url, ("private", "t"), "/api/v4").call("GET", "/user")
        self.assertEqual(e.exception.code, "auth_proxy")

    def test_connect_on_forgejo_grants_bot_first(self):
        calls = []

        class FakeAdapter:
            warnings = []

            def __enter__(self):
                return self

            def __exit__(self, *e):
                pass

            def get_repo(self, full):
                calls.append(("get", full))
                return {"full_name": full}

            def grant(self, full):
                calls.append(("grant", full))

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        old_home = os.environ["HOME"]
        os.environ["HOME"] = tmp.name
        self.addCleanup(os.environ.__setitem__, "HOME", old_home)
        for name, fn in {"adapter": lambda cfg, op=None: FakeAdapter(),
                         "remote_access": lambda remote: (("grant", "d/r") in calls, "denied")}.items():
            self.addCleanup(setattr, gitlink, name, getattr(gitlink, name))
            setattr(gitlink, name, fn)
        gitlink.save_config("fj", {"url": "http://localhost:3000", "platform": "forgejo", "ssh_alias": "gitlink-fj"})
        buf = io.StringIO()
        with redirect_stdout(buf):
            gitlink.main(["--lang", "de", "verbinden", "--repo", "d/r", "--dir", str(Path(tmp.name) / "w"),
                          "--git-name", "T", "--git-email", "t@t"])
        out = json.loads(buf.getvalue())
        self.assertTrue(out["result"]["bot_granted"])
        self.assertEqual(calls, [("get", "d/r"), ("grant", "d/r")])

    def test_forgejo_gitea_gitlab_and_unknown(self):
        forgejo = self.serve({"/api/forgejo/v1/version": (200, {"version": "16.0.5+gitea-1.22.0"}),
                              "/api/v1/version": (200, {"version": "16.0.5+gitea-1.22.0"})})
        gitea = self.serve({"/api/v1/version": (200, {"version": "28.0.0"})})
        gitlab = self.serve({"/api/v4/version": (401, {"message": "401 Unauthorized"})})
        other = self.serve({})
        self.assertEqual(gitlink.detect_platform(forgejo), ("forgejo", "16.0.5+gitea-1.22.0"))
        self.assertEqual(gitlink.detect_platform(gitea), ("gitea", "28.0.0"))
        self.assertEqual(gitlink.detect_platform(gitlab), ("gitlab", None))
        self.assertEqual(gitlink.detect_platform(other), (None, None))


class FakeDockerHost:
    """Steht für `Host`: beantwortet `docker exec … sh -c` und `docker inspect` aus einem nachgebauten Container."""

    def __init__(self, files=(), dirs=(), env=None, args="/usr/local/bin/gitea web", mounts=None, stopped=""):
        self.files, self.dirs, self.env, self.args = set(files), set(dirs), env or {}, args
        self.mount_map = mounts or {"/data": "/srv/forgejo/data"}
        self.stopped = stopped
        self.calls = []

    def docker(self):
        return ["docker"]

    def mounts(self, container):
        return self.mount_map

    def run(self, argv, check=True, **kw):
        self.calls.append(argv)
        ok = lambda out="": gitlink.subprocess.CompletedProcess(argv, 0, out, "")  # noqa: E731
        no = gitlink.subprocess.CompletedProcess(argv, 1, "", "")
        if argv[1:3] == ["ps", "-a"]:
            return ok(self.stopped)
        script = argv[-1]
        if script == "ps -o args":
            return ok("PID   USER     TIME  COMMAND\n" + self.args + "\n")
        if script.startswith("printf"):
            return ok(f"{self.env.get('GITEA_APP_INI', '')}\n{self.env.get('GITEA_CUSTOM', '')}\n")
        if script.startswith("test -f "):
            return ok() if script[8:].strip("'") in self.files else no
        if script.startswith("test -d "):
            return ok() if script[8:].strip("'") in self.dirs else no
        raise AssertionError(argv)


class ConfigLookup(unittest.TestCase):
    def test_default_path_from_gitea_custom(self):
        h = FakeDockerHost(files={"/data/gitea/conf/app.ini"}, env={"GITEA_CUSTOM": "/data/gitea"})
        self.assertEqual(gitlink.locate_config(h, "forgejo"), "/data/gitea/conf/app.ini")

    def test_process_args_and_app_ini_win_over_default(self):
        h = FakeDockerHost(files={"/etc/forgejo/app.ini", "/data/gitea/conf/app.ini"},
                           args="/usr/local/bin/forgejo web --config /etc/forgejo/app.ini")
        self.assertEqual(gitlink.locate_config(h, "forgejo"), "/etc/forgejo/app.ini")
        h = FakeDockerHost(files={"/etc/gitea/app.ini"}, env={"GITEA_APP_INI": "/etc/gitea/app.ini"})
        self.assertEqual(gitlink.locate_config(h, "gitea"), "/etc/gitea/app.ini")

    def test_deleted_data_folder_is_reported_with_mount_source(self):
        h = FakeDockerHost(env={"GITEA_CUSTOM": "/data/gitea"})
        with self.assertRaises(gitlink.Fail) as e:
            gitlink.locate_config(h, "forgejo")
        self.assertEqual(e.exception.code, "instance_data_missing")
        self.assertIn("/srv/forgejo/data", e.exception.message)
        self.assertIn("backup", e.exception.message.lower())  # Lösungsvorschlag steht in der Meldung

    def test_config_elsewhere_or_wrong_given_path(self):
        h = FakeDockerHost(dirs={"/data/gitea"})
        with self.assertRaises(gitlink.Fail) as e:
            gitlink.locate_config(h, "forgejo")
        self.assertEqual(e.exception.code, "config_not_found")
        self.assertIn("--config", e.exception.message)
        with self.assertRaises(gitlink.Fail) as e:
            gitlink.locate_config(FakeDockerHost(files={"/data/gitea/conf/app.ini"}), "forgejo", "/x/app.ini")
        self.assertEqual(e.exception.details["searched"], ["/x/app.ini"])

    def test_cli_passes_found_config(self):
        h = FakeDockerHost(files={"/etc/forgejo/app.ini"}, env={"GITEA_APP_INI": "/etc/forgejo/app.ini"})
        a = gitlink.Forgejo({"container": "forgejo"})
        a.host = h
        answer, admin_calls = h.run, []
        h.run = lambda argv, check=True, **kw: (admin_calls.append(argv) or gitlink.subprocess.CompletedProcess(argv, 0, "", "")
                                                 if "admin" in argv else answer(argv, check, **kw))
        a.cli_run(["admin", "user", "list"])
        a.cli_run(["admin", "user", "list"])
        self.assertEqual(admin_calls[0], ["docker", "exec", "-u", "git", "forgejo", "forgejo",
                                          "--config", "/etc/forgejo/app.ini", "admin", "user", "list"])
        self.assertEqual(sum(1 for c in h.calls if c[-1] == "ps -o args"), 1)  # Pfad nur einmal gesucht


class Leftovers(unittest.TestCase):
    def test_stopped_containers_are_reported_not_touched(self):
        FakeDockerHost.stopped_containers = gitlink.Host.stopped_containers
        self.addCleanup(delattr, FakeDockerHost, "stopped_containers")
        h = FakeDockerHost(stopped="alt-forgejo\tcodeberg.org/forgejo/forgejo:16\nweb\tnginx:1\n")
        warnings = gitlink.leftover_warnings(h)
        self.assertEqual(len(warnings), 1)
        self.assertIn("alt-forgejo", warnings[0])
        self.assertIn("/srv/forgejo/data", warnings[0])
        self.assertEqual([c for c in h.calls if "rm" in c], [])
        self.assertEqual(gitlink.leftover_warnings(FakeDockerHost()), [])


class DiscoverMissingData(SandboxHome):
    def test_container_without_data_is_flagged(self):
        host = FakeDockerHost(env={"GITEA_CUSTOM": "/data/gitea"})
        host.containers = lambda: [{"name": "forgejo", "ports": {3000: 3000}}]
        for name, fn in {"Host": lambda ssh_host=None: host,
                         "detect_platform": lambda url: ("forgejo", "16.0.5")}.items():
            self.addCleanup(setattr, gitlink, name, getattr(gitlink, name))
            setattr(gitlink, name, fn)
        found = gitlink.cmd_discover(type("A", (), {"dir": str(self.home)})())["instances"]
        c = next(c for c in found if c.get("container") == "forgejo")
        self.assertTrue(c["data_missing"])
        self.assertIn("/srv/forgejo/data", c["message"])


class RepoIdentity(SandboxHome):
    """`repo` fragt nach einer Git-Identität, bevor es etwas anlegt, und meldet den ausstehenden ersten Commit."""

    def setUp(self):
        super().setUp()
        self.calls = []
        outer = self

        class FakeAdapter:
            warnings, operator, label, name = [], "dreamer", "Forgejo", "forgejo"

            def __enter__(self):
                return self

            def __exit__(self, *e):
                pass

            def user_info(self, name):
                return {"name": "Dreamer", "email": "d@example.org"}

            def owners(self):
                return []

            def get_repo(self, full):
                return None

            def create_repo(self, owner, name, private):
                outer.calls.append("create")
                return {"private": private}

            def grant(self, full):
                pass

            def ensure_milestone(self, full, title):
                return {"id": 1, "title": title}

            def board_url(self, full):
                return "http://x/projects/new"

            def repo_view(self, repo):
                return repo

        self.addCleanup(setattr, gitlink, "adapter", gitlink.adapter)
        gitlink.adapter = lambda cfg, op=None: FakeAdapter()
        gitlink.save_config("fj", {"url": "http://localhost:3000", "platform": "forgejo", "ssh_alias": "gitlink-fj"})

    def cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            gitlink.main(["--lang", "de", "repo", "--name", "p", "--privat", "--dir", str(self.home / "p")] + list(argv))
        return json.loads(buf.getvalue())

    def test_missing_identity_stops_before_creating(self):
        out = self.cli()
        self.assertEqual(out["error"], "git_identity_missing")
        self.assertEqual(out["details"]["suggestion"], {"name": "Dreamer", "email": "d@example.org"})
        self.assertEqual(self.calls, [])
        out = self.cli("--git-name", "Dreamer", "--git-email", "d@example.org")
        self.assertTrue(out["ok"])
        self.assertEqual(out["result"]["git_identity"], {"name": "Dreamer", "email": "d@example.org"})
        self.assertTrue(out["result"]["initial_commit_pending"])
        self.assertEqual(self.calls, ["create"])

    def test_global_identity_is_enough(self):
        gitlink.run(["git", "config", "--global", "user.name", "G"])
        gitlink.run(["git", "config", "--global", "user.email", "g@g"])
        out = self.cli()
        self.assertTrue(out["ok"])
        self.assertEqual(out["result"]["git_identity"], {"name": "G", "email": "g@g"})


class InternalCa(SandboxHome):
    """HTTPS mit einem Zertifikat einer eigenen Zertifizierungsstelle, wie bei einer Firmen-PKI."""

    def make_pki(self):
        d = self.home / "pki"
        d.mkdir()
        o = ["openssl"]
        gitlink.run(o + ["req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-subj", "/CN=Test Root CA",
                         "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign,cRLSign",
                         "-keyout", str(d / "ca.key"), "-out", str(d / "ca.pem")])
        gitlink.run(o + ["req", "-newkey", "rsa:2048", "-nodes", "-subj", "/CN=localhost",
                         "-keyout", str(d / "srv.key"), "-out", str(d / "srv.csr")])
        (d / "ext").write_text("subjectAltName=DNS:localhost\nauthorityKeyIdentifier=keyid\n")
        gitlink.run(o + ["x509", "-req", "-in", str(d / "srv.csr"), "-CA", str(d / "ca.pem"), "-CAkey", str(d / "ca.key"),
                         "-CAcreateserial", "-days", "2", "-extfile", str(d / "ext"), "-out", str(d / "srv.pem")])
        return d

    def test_ca_cert_makes_internal_https_trusted(self):
        import ssl
        d = self.make_pki()
        srv = FakeServer(lambda m, path, q, b, h: (401, {"message": "401 Unauthorized"}) if path == "/api/v4/version"
                         else (404, {"message": "404"}))
        self.addCleanup(srv.close)
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.load_cert_chain(str(d / "srv.pem"), str(d / "srv.key"))
        srv.server.socket = ctx.wrap_socket(srv.server.socket, server_side=True)
        url = srv.url.replace("http://127.0.0.1", "https://localhost")
        self.addCleanup(gitlink.use_ca, None)
        gitlink.use_ca(None)
        self.assertEqual(gitlink.detect_platform(url), (None, None))  # unbekannte Stelle: kein Vertrauen
        gitlink.use_ca(d / "ca.pem")
        self.assertEqual(gitlink.detect_platform(url), ("gitlab", None))

    def test_starter_exports_ca_for_mcp_servers(self):
        path, _ = gitlink.write_starter("x", {"mcp_url": "https://g", "ca_cert": "/c/ca.pem"}, {"argv": ["/bin/a"]})
        self.assertIn("export NODE_EXTRA_CA_CERTS=/c/ca.pem SSL_CERT_FILE=/c/ca.pem\n", path.read_text())


# --------------------------------------------------------------------------- GitLab-Adapter

class AccountSandbox(SandboxHome):
    """Konto-Modus ohne Netz: Host-Key-Scan, `ssh -T` und `git ls-remote` sind nachgebaut."""

    def setUp(self):
        super().setUp()
        self.user = None
        self.scans = []
        patches = {"keyscan": lambda host, name, port: self.scans.append((name, port)) or ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"],
                   "account_ssh_user": lambda plat, a, h, p: (self.user is not None, self.user),
                   "remote_access": lambda remote: (self.user is not None, "denied")}
        for name, fn in patches.items():
            self.addCleanup(setattr, gitlink, name, getattr(gitlink, name))
            setattr(gitlink, name, fn)

    def cli(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            gitlink.main(["--lang", "de"] + list(argv))
        return json.loads(buf.getvalue())

    def setup(self):
        return self.cli("einrichten", "--url", "https://gitlab.example.org", "--plattform", "gitlab",
                        "--ssh-hostname", "10.0.0.5", "--client", "box")



class GitLabAccount(AccountSandbox):
    """GitLab ohne Token: nur SSH-Schlüssel, Host-Key und Alias für das Konto des Betreibers."""

    def test_setup_asks_for_key_then_confirms_account(self):
        out = self.setup()
        self.assertEqual(out["error"], "ssh_key_required")
        d = out["details"]
        self.assertEqual(d["add_key_url"], "https://gitlab.example.org/-/user_settings/ssh_keys")
        self.assertEqual(d["title"], "gitlink-box")
        self.assertTrue(d["public_key"].startswith("ssh-ed25519 "))
        self.assertTrue(d["host_key_fingerprints"][0].startswith("SHA256:"))
        self.assertEqual(self.scans, [("10.0.0.5", 22)])
        conf = (self.home / ".ssh" / "config").read_text()
        self.assertIn("HostName 10.0.0.5", conf)
        self.user = "tmueter"
        out = self.setup()
        self.assertTrue(out["ok"])
        self.assertEqual((out["result"]["account"], out["result"]["mode"]), ("tmueter", "konto"))
        self.assertEqual(self.scans, [("10.0.0.5", 22)])  # Host-Key bleibt gepinnt, kein zweiter Scan
        self.cli("einrichten", "--url", "https://gitlab.example.org", "--plattform", "gitlab",
                 "--ssh-hostname", "10.0.0.5", "--ssh-port", "10022", "--client", "box")
        self.assertEqual(self.scans, [("10.0.0.5", 22), ("10.0.0.5", 10022)])  # neuer Port: neu pinnen
        self.assertFalse((gitlink.inst_dir("gitlab-example-org-443") / "token").exists())  # kein Token

    def test_connect_writes_commit_rule_and_origin(self):
        self.user = "tmueter"
        self.setup()
        work = self.home / "work"
        out = self.cli("verbinden", "--repo", "team/app", "--dir", str(work))
        self.assertEqual((out["error"], out["details"]["suggestion"]["name"]), ("git_identity_missing", "tmueter"))
        self.assertFalse(work.exists())  # vor jeder Änderung abgebrochen
        out = self.cli("verbinden", "--repo", "team/app", "--dir", str(work), "--git-name", "T M", "--git-email", "t@m")
        self.assertTrue(out["ok"])
        self.assertEqual(gitlink.git_identity(work), {"name": "T M", "email": "t@m"})
        self.assertEqual(gitlink.run(["git", "-C", str(work), "remote", "get-url", "origin"]).stdout.strip(),
                         "gitlink-gitlab-example-org-443:team/app.git")
        md = (work / "CLAUDE.md").read_text()
        self.assertIn("nur auf ausdrückliche Anforderung", md)
        self.assertIn("@tmueter", md)

    def test_discover_lists_configured_gitlab_even_without_http(self):
        self.user = "tmueter"
        self.setup()
        out = self.cli("finden", "--dir", str(self.home))
        gl = [i for i in out["result"]["instances"] if i.get("instance") == "gitlab-example-org-443"]
        self.assertEqual((gl[0]["platform"], gl[0]["http_detected"]), ("gitlab", False))

    def test_overview_offers_only_possible_commands(self):
        self.user = "tmueter"
        self.setup()
        gitlink.save_config("fj", {"url": "http://localhost:3000", "platform": "forgejo", "operator": "dreamer"})
        subcommands = set(gitlink.build_parser()._subparsers._group_actions[0].choices)
        for lang in ("de", "en"):
            buf = io.StringIO()
            with redirect_stdout(buf):
                gitlink.main(["--lang", lang, "uebersicht"])
            res = json.loads(buf.getvalue())["result"]
            by = {i["instance"]: [c["command"] for c in i["commands"]] for i in res["instances"]}
            self.assertEqual(len(by["gitlab-example-org-443"]), 3)
            self.assertEqual(len(by["fj"]), 8)
            for cmds in by.values():
                self.assertTrue(set(cmds) <= subcommands, cmds)
            self.assertTrue(all(c["description"] for i in res["instances"] for c in i["commands"]))

    def test_gitlab_accepts_plain_http_url_because_no_token_is_sent(self):
        out = self.cli("einrichten", "--url", "http://gitlab.intern.example", "--plattform", "gitlab",
                       "--ssh-hostname", "10.0.0.5", "--client", "box")
        self.assertEqual(out["error"], "ssh_key_required")  # nicht insecure_url

    def test_connect_without_access_fails_clearly(self):
        self.user = "tmueter"
        self.setup()
        self.user = None
        out = self.cli("verbinden", "--repo", "team/app", "--dir", str(self.home / "w"), "--git-name", "T", "--git-email", "t@t")
        self.assertEqual(out["error"], "repo_no_access")

    def test_other_commands_are_refused_and_revoke_is_local(self):
        self.user = "tmueter"
        self.setup()
        for argv in (["repo", "--name", "x", "--privat"], ["archivieren", "--repo", "a/b"], ["freigeben", "a/b"],
                     ["abhaengigkeit", "--repo", "a/b", "--issue", "1"]):
            self.assertEqual(self.cli(*argv)["error"], "account_unsupported", argv)
        out = self.cli("widerrufen", "--client", "box", "--lokal")
        self.assertTrue(out["ok"])
        self.assertIn("/-/user_settings/ssh_keys", out["warnings"][-1])
        self.assertFalse((self.home / ".ssh" / "gitlink_gitlab-example-org-443").exists())


class AnyGitProduct(AccountSandbox):
    """Konto-Modus für GitHub, Bitbucket, Azure DevOps, Forgejo ohne Admin-Zugang und jeden Git-Server per SSH."""

    def setUp(self):
        super().setUp()
        self.trusted = None
        self.keygen = []
        orig_run = gitlink.run

        def run(cmd, **kw):
            if cmd[0] == "ssh-keygen" and "-f" in cmd and "-lf" not in cmd:
                self.keygen.append(cmd)
            return orig_run(cmd, **kw)
        for name, fn in {"trusted_host_keys": lambda plat, url: self.trusted, "run": run}.items():
            self.addCleanup(setattr, gitlink, name, getattr(gitlink, name))
            setattr(gitlink, name, fn)

    def test_hosted_services_are_detected_by_name(self):
        for url, plat in (("https://github.com", "github"), ("https://gitlab.com", "gitlab"),
                          ("https://bitbucket.org", "bitbucket"), ("https://dev.azure.com/org", "azure"),
                          ("https://org.visualstudio.com", "azure"), ("https://codeberg.org", "forgejo")):
            self.assertEqual(gitlink.detect_platform(url), (plat, None), url)

    def test_github_pins_keys_from_https_without_tofu_warning(self):
        self.trusted = ["ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOMqqnkVzrm0SdG6UOoqKLsabgH5C9okWi0dh2l9GKJl"]
        out = self.cli("einrichten", "--url", "github.com", "--client", "box")
        self.assertEqual(out["error"], "ssh_key_required")
        self.assertEqual(out["details"]["add_key_url"], "https://github.com/settings/keys")
        self.assertIn("GitHub", out["message"])
        self.assertEqual(self.scans, [])  # kein ssh-keyscan
        self.assertEqual(out["details"]["warnings"], [])
        self.user = "octo"
        out = self.cli("einrichten", "--url", "https://github.com", "--client", "box")
        self.assertEqual((out["result"]["platform"], out["result"]["account"]), ("github", "octo"))
        work = self.home / "w"
        out = self.cli("verbinden", "--repo", "octo/app", "--dir", str(work), "--git-name", "O", "--git-email", "o@o")
        self.assertEqual(out["result"]["ssh_remote"], "gitlink-github-com-443:octo/app.git")
        self.assertIn("GitHub", (work / "CLAUDE.md").read_text(encoding="utf-8"))

    def test_azure_uses_rsa_ssh_host_and_v3_remote(self):
        out = self.cli("einrichten", "--url", "https://dev.azure.com/acme", "--client", "box")
        self.assertEqual(out["error"], "ssh_key_required")
        self.assertEqual(out["details"]["add_key_url"], "https://dev.azure.com/acme/_usersSettings/keys")
        self.assertIn("rsa", self.keygen[0])
        self.assertTrue(out["details"]["public_key"].startswith("ssh-rsa "))
        self.assertEqual(self.scans, [("ssh.dev.azure.com", 22)])
        self.user = "x"
        self.cli("einrichten", "--url", "https://dev.azure.com/acme", "--client", "box")
        cfg = gitlink.load_config("dev-azure-com-443")
        self.assertEqual(gitlink.account_remote(cfg, "acme/proj/app"), "gitlink-dev-azure-com-443:v3/acme/proj/app")

    def test_any_git_server_and_forgejo_without_admin(self):
        out = self.cli("einrichten", "--url", "https://git.example.net", "--plattform", "git", "--client", "box")
        self.assertEqual((out["error"], out["details"]["add_key_url"]), ("ssh_key_required_generic", None))
        self.assertTrue(any("TOFU" in w for w in out["details"]["warnings"]))
        out = self.cli("einrichten", "--url", "https://forge.example.net", "--plattform", "forgejo", "--konto",
                       "--client", "box")
        self.assertEqual(out["details"]["add_key_url"], "https://forge.example.net/user/settings/keys")
        self.user = "me"
        self.cli("einrichten", "--url", "https://forge.example.net", "--plattform", "forgejo", "--client", "box")
        self.assertEqual(self.cli("repo", "--name", "x", "--privat", "--instanz", "forge-example-net-443")["error"],
                         "account_unsupported")
        res = self.cli("uebersicht")["result"]["instances"]
        self.assertEqual([len(i["commands"]) for i in res if i["instance"] == "forge-example-net-443"], [3])

    def test_generic_server_keeps_path_and_ssh_user(self):
        self.user = "me"
        self.cli("einrichten", "--url", "https://git.example.net", "--plattform", "git", "--ssh-user", "thomas",
                 "--client", "box")
        self.assertIn("User thomas", (self.home / ".ssh" / "config").read_text(encoding="utf-8"))
        cfg = gitlink.load_config("git-example-net-443")
        self.assertEqual(gitlink.account_remote(cfg, "/srv/git/p"), "ssh://gitlink-git-example-net-443/srv/git/p")
        self.assertEqual(gitlink.account_remote(cfg, "p.git"), "gitlink-git-example-net-443:p.git")

    def test_switch_from_bot_to_account_requires_revoke_first(self):
        gitlink.save_config("forge-example-net-443", {"url": "https://forge.example.net", "platform": "forgejo",
                                                      "client": "box", "token_name": "gitlink-box", "mcp_server": "m"})
        out = self.cli("einrichten", "--url", "https://forge.example.net", "--konto", "--client", "box")
        self.assertEqual(out["error"], "mode_switch")

    def test_bitbucket_server_uses_port_7999_and_ssh_url(self):
        self.user = "me"
        self.cli("einrichten", "--url", "https://bb.example.net", "--plattform", "bitbucket-server", "--client", "box")
        self.assertEqual(self.scans, [("bb.example.net", 7999)])
        cfg = gitlink.load_config("bb-example-net-443")
        self.assertEqual(gitlink.account_remote(cfg, "PROJ/app"), "ssh://gitlink-bb-example-net-443/PROJ/app.git")


class AccountSshUser(unittest.TestCase):
    def answer(self, code, out, plat="github"):
        orig = gitlink.run
        gitlink.run = lambda cmd, **kw: gitlink.subprocess.CompletedProcess(cmd, code, "", out)
        try:
            return gitlink.account_ssh_user(plat, "a", "h", 22)
        finally:
            gitlink.run = orig

    def test_greetings_denial_and_unreachable(self):
        self.assertEqual(self.answer(1, "Hi octo! You've successfully authenticated, but GitHub does not provide shell access."),
                         (True, "octo"))
        self.assertEqual(self.answer(1, "Hi there, me! You've successfully authenticated", "forgejo"), (True, "me"))
        self.assertEqual(self.answer(255, "git@h: Permission denied (publickey)."), (False, None))
        self.assertEqual(self.answer(1, "remote: Shell access is not supported.", "azure"), (True, None))
        self.assertEqual(self.answer(255, "remote: Shell access is not supported.\nshell request failed on channel 0", "azure"),
                         (True, None))
        self.assertEqual(self.answer(1, "authenticated via ssh key.\nlogged in as tmueter.", "bitbucket"), (True, "tmueter"))
        with self.assertRaises(gitlink.Fail) as e:
            self.answer(255, "ssh: Could not resolve hostname h")
        self.assertEqual(e.exception.code, "ssh_unreachable")


# --------------------------------------------------------------------------- Migration

class Migration(SandboxHome):
    def test_legacy_setup_is_moved_and_relinked(self):
        old = self.home / ".config" / "igit"
        (old / "localhost-3000").mkdir(parents=True)
        (old / "forgejo-token").write_text("fremde Datei\n")
        cfg = {"url": "http://localhost:3000", "client": "box", "ssh_alias": "igit-localhost-3000",
               "ssh_hostname": "localhost", "ssh_port": 2222, "mcp_url": "http://localhost:3000"}
        (old / "localhost-3000" / "config.json").write_text(json.dumps(cfg))
        (old / "localhost-3000" / "token").write_text("t\n")
        ssh = self.home / ".ssh"
        ssh.mkdir()
        (ssh / "igit_localhost-3000").write_text("priv")
        (ssh / "igit_localhost-3000.pub").write_text("ssh-ed25519 AAA c")
        (ssh / "known_hosts").write_text("other k\nigit-localhost-3000 ssh-ed25519 HOST\n")
        gitlink.update_ssh_config("localhost-3000", "localhost", 2222, str(ssh / "igit_localhost-3000"), name="igit")
        work = self.home / "work"
        work.mkdir()
        self.git(work, "init", "-q", "-b", "main")
        self.git(work, "remote", "add", "origin", "igit-localhost-3000:dreamer/igit.git")
        (work / "CLAUDE.md").write_text("Oben\n<!-- igit:begin -->\nMCP-Server `igit-localhost-3000`\n<!-- igit:end -->\n")
        cwd = os.getcwd()
        os.chdir(work)
        try:
            notes = gitlink.migrate_legacy()
            self.assertEqual(gitlink.migrate_legacy(), [])  # idempotent
        finally:
            os.chdir(cwd)
        self.assertEqual(len(notes), 3)
        new = gitlink.load_config("localhost-3000")
        self.assertEqual((new["platform"], new["ssh_alias"], new["token_name"]), ("forgejo", "gitlink-localhost-3000", "igit-box"))
        self.assertEqual((old / "forgejo-token").read_text(), "fremde Datei\n")  # fremde Dateien bleiben
        self.assertTrue((ssh / "gitlink_localhost-3000").exists())
        self.assertFalse((ssh / "igit_localhost-3000").exists())
        self.assertEqual((ssh / "known_hosts").read_text(), "other k\ngitlink-localhost-3000 ssh-ed25519 HOST\n")
        conf = (ssh / "config").read_text()
        self.assertNotIn("igit", conf)
        self.assertIn("Host gitlink-localhost-3000", conf)
        self.assertEqual(gitlink.run(["git", "-C", str(work), "remote", "get-url", "origin"]).stdout.strip(),
                         "gitlink-localhost-3000:dreamer/igit.git")
        self.assertEqual((work / "CLAUDE.md").read_text(),
                         "Oben\n<!-- gitlink:begin -->\nMCP-Server `gitlink-localhost-3000`\n<!-- gitlink:end -->\n")


if __name__ == "__main__":
    unittest.main()
