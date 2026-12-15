#!/usr/bin/env python3
"""The stack guard keeps the live site up without deploying anything."""
import importlib.util
import re
from pathlib import Path
import subprocess
import sys
import unittest
from unittest import mock

sys.dont_write_bytecode = True
p = Path(__file__).resolve().parents[1] / "scripts/preview-stack-guard.py"
spec = importlib.util.spec_from_file_location("preview_stack_guard", p)
guard = importlib.util.module_from_spec(spec)
spec.loader.exec_module(guard)

RELEASE = {"repository": "feerozmandi/xennic-website", "platform": "linux/amd64",
           "commit": "a" * 40, "digest": "sha256:" + "b" * 64, "run_number": 321}


class GuardTest(unittest.TestCase):
    def test_an_up_stack_is_left_alone(self):
        with mock.patch.object(guard, "live_release", return_value=RELEASE), \
             mock.patch.object(guard, "stopped_services", return_value=[]), \
             mock.patch.object(guard, "verify_internal") as verify, \
             mock.patch.object(guard, "restore") as restore, \
             mock.patch.object(guard, "log"), mock.patch.object(guard, "notify"):
            self.assertEqual(guard.check_and_restore(), 0)
        verify.assert_called_once()
        restore.assert_not_called()

    def test_a_stopped_stack_is_started_with_the_image_the_journal_names(self):
        commands = []
        def fake_run(args, **kwargs):
            commands.append((args, kwargs))
            return 0, b""
        with mock.patch.object(guard, "live_release", return_value=RELEASE), \
             mock.patch.object(guard, "stopped_services", return_value=["app"]), \
             mock.patch.object(guard, "last_attempt", return_value=0), \
             mock.patch.object(guard, "record_attempt"), \
             mock.patch.object(guard, "verify_internal"), \
             mock.patch.object(guard, "public_status", return_value=200), \
             mock.patch.object(guard, "log"), mock.patch.object(guard, "notify"), \
             mock.patch.object(guard, "run", side_effect=fake_run):
            self.assertEqual(guard.check_and_restore(), 0)
        self.assertEqual(len(commands), 2)
        app, gateway = commands[0][0], commands[1][0]
        self.assertIn("up", app)
        self.assertIn("--no-build", app)
        self.assertIn("--wait", app)
        # A container that is running but unhealthy is replaced, not waited on.
        self.assertIn("--force-recreate", app)
        self.assertIn("--force-recreate", gateway)
        self.assertEqual(app[1:4], ["compose", "--project-name", "xennic-preview"])
        self.assertEqual(gateway[1:4], ["compose", "--project-name", "xennic-preview-gateway"])
        # The image comes from the journal and from nowhere else.
        self.assertEqual(commands[0][1]["env"]["PREVIEW_IMAGE"],
                         "ghcr.io/feerozmandi/xennic-website@sha256:" + "b" * 64)
        self.assertEqual(commands[0][1]["env"]["PATH"], "/usr/bin:/bin")
        self.assertNotIn("PREVIEW_IMAGE", commands[1][1]["env"])

    def test_the_guard_never_writes_the_release_journal(self):
        commands = []
        def fake_run(args, **kwargs):
            commands.append(args)
            return 0, b""
        with mock.patch.object(guard, "live_release", return_value=RELEASE), \
             mock.patch.object(guard, "stopped_services", return_value=["caddy"]), \
             mock.patch.object(guard, "last_attempt", return_value=0), \
             mock.patch.object(guard, "record_attempt"), \
             mock.patch.object(guard, "verify_internal"), \
             mock.patch.object(guard, "public_status", return_value=200), \
             mock.patch.object(guard, "log"), mock.patch.object(guard, "notify"), \
             mock.patch.object(guard, "run", side_effect=fake_run):
            guard.check_and_restore()
        self.assertTrue(commands)
        for args in commands:
            self.assertNotIn("release-state.json", " ".join(args))

    def test_a_failing_restore_is_reported(self):
        with mock.patch.object(guard, "live_release", return_value=RELEASE), \
             mock.patch.object(guard, "stopped_services", return_value=["app"]), \
             mock.patch.object(guard, "last_attempt", return_value=0), \
             mock.patch.object(guard, "record_attempt"), \
             mock.patch.object(guard, "verify_internal"), \
             mock.patch.object(guard, "public_status", return_value=200), \
             mock.patch.object(guard, "restore", side_effect=guard.GuardFailed("the edge did not start")), \
             mock.patch.object(guard, "log"), mock.patch.object(guard, "notify") as notify:
            self.assertEqual(guard.check_and_restore(), 1)
        self.assertTrue(notify.called)

    def test_a_broken_stack_is_not_restored_over_and_over(self):
        with mock.patch.object(guard, "live_release", return_value=RELEASE), \
             mock.patch.object(guard, "stopped_services", return_value=["app"]), \
             mock.patch.object(guard, "last_attempt", return_value=guard.time.time()), \
             mock.patch.object(guard, "restore") as restore, \
             mock.patch.object(guard, "log"), mock.patch.object(guard, "notify"):
            self.assertEqual(guard.check_and_restore(), 0)
        restore.assert_not_called()

    def test_an_unhealthy_application_is_restored_even_when_it_runs(self):
        with mock.patch.object(guard, "live_release", return_value=RELEASE), \
             mock.patch.object(guard, "stopped_services", return_value=[]), \
             mock.patch.object(guard, "verify_internal", side_effect=[RuntimeError("no"), None]), \
             mock.patch.object(guard, "last_attempt", return_value=0), \
             mock.patch.object(guard, "record_attempt"), \
             mock.patch.object(guard, "restore") as restore, \
             mock.patch.object(guard, "log"), mock.patch.object(guard, "notify"):
            self.assertEqual(guard.check_and_restore(), 0)
        restore.assert_called_once()

    def test_nothing_live_means_nothing_to_do(self):
        with mock.patch.object(guard, "live_release", return_value=None), \
             mock.patch.object(guard, "restore") as restore, \
             mock.patch.object(guard, "log"), mock.patch.object(guard, "notify"):
            self.assertEqual(guard.check_and_restore(), 0)
        restore.assert_not_called()

    def test_a_deployment_in_flight_is_never_interrupted(self):
        class UnsafeLock(RuntimeError):
            pass
        locks = mock.Mock()
        locks.UnsafeLock = UnsafeLock
        locks.acquire_lock.side_effect = UnsafeLock("cannot open lock safely")
        with mock.patch.object(guard, "load", return_value=locks), \
             mock.patch.object(guard.os, "geteuid", return_value=0), \
             mock.patch.object(guard.sys, "argv", ["stack-guard"]), \
             mock.patch.object(guard, "restore") as restore, \
             mock.patch.object(guard, "log"), mock.patch.object(guard, "notify"):
            self.assertEqual(guard.main(), 0)
        restore.assert_not_called()

    def test_the_public_check_is_a_report_and_not_a_decision(self):
        with mock.patch.object(guard, "live_release", return_value=RELEASE), \
             mock.patch.object(guard, "stopped_services", return_value=[]), \
             mock.patch.object(guard, "verify_internal"), \
             mock.patch.object(guard, "public_status", return_value=0), \
             mock.patch.object(guard, "log"), mock.patch.object(guard, "notify"):
            self.assertEqual(guard.check_and_restore(), 0)

    @mock.patch.object(guard.subprocess, "run")
    def test_run_never_shows_stderr_or_keeps_the_environment(self, proc):
        proc.return_value = subprocess.CompletedProcess([], 0, stdout=b"id\n")
        self.assertEqual(guard.run(["/usr/bin/docker", "ps"]), (0, b"id\n"))
        self.assertEqual(proc.call_args.kwargs["env"], guard.SAFE_ENV)
        self.assertEqual(proc.call_args.kwargs["stderr"], subprocess.DEVNULL)
        self.assertEqual(proc.call_args.kwargs["stdin"], subprocess.DEVNULL)
        proc.return_value = subprocess.CompletedProcess([], 1, stdout=b"secret output")
        code, out = guard.run(["ignored"])
        self.assertEqual(code, 1)

    def test_only_fixed_strings_reach_a_log(self):
        self.assertEqual(guard.safe_detail(RuntimeError("the edge did not start")),
                         "the edge did not start")
        self.assertEqual(guard.safe_detail(RuntimeError("token=abc def")), "RuntimeError")

    def test_a_healthy_container_is_recognised(self):
        with mock.patch.object(guard, "run", return_value=(0, b"true\n")):
            self.assertTrue(guard.is_running("a" * 64))
        with mock.patch.object(guard, "run", return_value=(0, b"false\n")):
            self.assertFalse(guard.is_running("a" * 64))
        with mock.patch.object(guard, "run", return_value=(1, b"")):
            self.assertFalse(guard.is_running("a" * 64))

    def test_an_ambiguous_service_is_not_treated_as_running(self):
        with mock.patch.object(guard, "run", return_value=(0, b"a" * 64 + b"\n" + b"b" * 64 + b"\n")):
            self.assertIsNone(guard.container_id("xennic-preview", "app"))
        with mock.patch.object(guard, "run", return_value=(0, b"")):
            self.assertIsNone(guard.container_id("xennic-preview", "app"))
        with mock.patch.object(guard, "run", return_value=(0, b"a" * 64 + b"\n")):
            self.assertEqual(guard.container_id("xennic-preview", "app"), "a" * 64)


class GuardInstallTest(unittest.TestCase):
    """The guard has to reach the host, or it is only a file in the repository."""

    @staticmethod
    def installer():
        return (Path(__file__).resolve().parents[1] / "scripts/install-preview-pull-deploy.py").read_text(
            encoding="utf-8")

    @staticmethod
    def refresh():
        return (Path(__file__).resolve().parents[1] / "scripts/refresh-preview-pull-deploy.sh").read_text(
            encoding="utf-8")

    def test_the_installer_ships_the_guard_and_its_units(self):
        installer = self.installer()
        self.assertIn("GUARD_SOURCE = SOURCE_DIR / 'preview-stack-guard.py'", installer)
        self.assertIn("write_atomic(GUARD_TARGET, guard, MODE_FILE)", installer)
        self.assertIn("xennic-stack-guard.service", installer)
        self.assertIn("xennic-stack-guard.timer", installer)
        self.assertIn("systemctl', 'enable', '--now', GUARD_TIMER.name", installer)

    def test_the_installer_only_installs_the_guard_next_to_helpers_the_host_has(self):
        installer = self.installer()
        body = installer.split('GUARD_REQUIRED = (')[1].split(')')[0]
        required = set(re.findall(r"'([A-Za-z0-9_.-]+)'", body))
        self.assertEqual(required, {"preview-deploy-state.py", "preview-deploy-lock.py",
                                    "preview-internal-health.py"})
        helper = (Path(__file__).resolve().parents[1] / "scripts/install-preview-sftp-helper.py").read_text(
            encoding="utf-8")
        installable = set(re.findall(r"'([a-z0-9-]+\.py)'", helper.split('FILES = (')[1].split(')')[0]))
        self.assertEqual(required - installable, set())

    def test_the_refresh_fetches_the_guard(self):
        self.assertIn('preview-stack-guard.py', self.refresh())

    def test_the_guard_never_deploys_and_never_writes_the_journal(self):
        source = (Path(__file__).resolve().parents[1] / "scripts/preview-stack-guard.py").read_text(
            encoding="utf-8")
        self.assertNotIn("preview-pull-deploy.py", source.replace("ci-pull-deploy", ""))
        self.assertNotIn("npm run", source)
        self.assertNotIn("preview:migrate", source)
        # The journal is read, never written.
        self.assertNotIn("release-state.json", source)


class GuardHostFactsTest(unittest.TestCase):
    """What the guard learned from the host it was installed on.

    The first version of the guard asked Compose whether a container was
    there. The Compose file needs the release image to interpolate, so on a
    host where that variable was missing every question came back empty, and
    a stack that was up and healthy was reported as down. The reviewed
    internal health check asks the same question and needs the same image.
    Both are answered differently now, and these tests hold that.
    """

    def test_the_containers_are_asked_of_docker_and_not_of_compose(self):
        commands = []
        def fake_run(args, **kwargs):
            commands.append(args)
            return 0, b"a" * 64 + b"\n"
        with mock.patch.object(guard, "run", side_effect=fake_run):
            guard.container_id("xennic-preview", "app")
        self.assertEqual(commands[0][0], "/usr/bin/docker")
        self.assertEqual(commands[0][1], "ps")
        self.assertIn("--all", commands[0])
        self.assertIn("label=com.docker.compose.project=xennic-preview", commands[0])
        self.assertIn("label=com.docker.compose.service=app", commands[0])
        self.assertNotIn("compose", commands[0])

    def test_the_health_check_is_given_the_release_image(self):
        health = mock.Mock()
        health.ENV = {"PATH": "/usr/bin:/bin"}
        with mock.patch.object(guard, "load", return_value=health):
            guard.verify_internal(RELEASE)
        self.assertEqual(health.ENV["PREVIEW_IMAGE"],
                         "ghcr.io/feerozmandi/xennic-website@sha256:" + "b" * 64)
        self.assertEqual(health.ENV["PATH"], "/usr/bin:/bin")
        health.check_once.assert_called_once()

    def test_the_image_reference_is_the_one_the_deployment_names(self):
        self.assertEqual(guard.image_reference(RELEASE),
                         "ghcr.io/feerozmandi/xennic-website@sha256:" + "b" * 64)

    def test_the_four_services_of_the_live_stack_are_asked_about(self):
        self.assertEqual([service for _, service in guard.SERVICES],
                         ["postgres", "app", "caddy", "gate"])
        self.assertEqual({project for project, _ in guard.SERVICES},
                         {"xennic-preview", "xennic-preview-gateway"})


if __name__ == "__main__":
    unittest.main()
