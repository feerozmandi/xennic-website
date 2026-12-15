#!/usr/bin/python3
"""Keep the live preview site up without deploying anything.

The public site is four containers: the application, its database, the Caddy
edge and the OAuth gate. Nothing in that stack declares a restart policy, so a
host reboot or a docker daemon restart leaves all four of them stopped, and
nothing notices: the deployment timer only acts when GitHub has a *new* release
for it, and the public check only runs right after a deployment. The site can
therefore stay down for days without a single line in any log saying so.

This program is the answer to that silence. Every few minutes it asks one
question - is the stack that the journal says is live actually running? - and
when the answer is no it starts that stack again with the image the journal
names, using the Compose files the operator installed. It never deploys a
release, never writes the journal, never runs a migration and never touches
the database: the release it restores is the one that is already live.

What it does and does not do is deliberately narrow:

  * it reads the release journal and restores that release, nothing else;
  * it starts containers that are stopped; it never replaces an image;
  * it holds the deployment lock while it works, so a deployment that is in
    flight is never interrupted and the guard never races it;
  * it restores at most once every fifteen minutes, so a stack that is broken
    for a real reason is not restarted over and over;
  * the public check is a report, never a decision: a DNS or TLS problem
    outside this host must not turn into a restart loop.

Run by systemd as root, one shot, no arguments.
"""
import importlib.machinery
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import urllib.error
import urllib.request

sys.dont_write_bytecode = True

ROOT = Path('/srv/xennic-preview')
HELPERS = Path(__file__).resolve().parent
DOCKER = '/usr/bin/docker'
COMPOSE = [DOCKER, 'compose', '--project-name', 'xennic-preview',
           '--env-file', str(ROOT / 'secrets/preview.env'),
           '-f', str(ROOT / 'config/compose.yml')]
GATEWAY_COMPOSE = [DOCKER, 'compose', '--project-name', 'xennic-preview-gateway',
                   '--env-file', str(ROOT / 'secrets/preview.env'),
                   '-f', str(ROOT / 'config/gateway.yml')]
SAFE_ENV = {'PATH': '/usr/bin:/bin', 'HOME': '/nonexistent', 'LANG': 'C'}
# The same public page the deployer checks after a deployment: a path the
# application itself serves, so a 200 proves the edge reaches the image that
# is live. See config/routes.caddy for the allowlist.
PUBLIC_CHECK_URL = 'https://xennic.ir/robots.txt'
# The attempt record lives in tmpfs on purpose: it is a rate limit, not a
# record of anything, and a host that rebooted has no reason to keep it.
ATTEMPT = Path('/run/xennic-preview/stack-guard.json')
# The log is root-owned and never holds anything but fixed strings.
LOG = Path('/var/log/xennic-stack-guard.log')
MAX_LOG_BYTES = 256 * 1024
KEEP_LOG_BYTES = 64 * 1024
# Two restores of the same broken stack in a quarter of an hour is a fault and
# not a recovery: the second one would only restart a container that is
# failing for the same reason again.
MIN_SECONDS_BETWEEN_ATTEMPTS = 900
# The four services of the live stack, in the order they have to come up.
# The project and the service are asked of docker itself, never of Compose:
# the Compose file needs the release image to interpolate, and a host where
# that variable is missing would then look like a host without containers.
SERVICES = (('xennic-preview', 'postgres'), ('xennic-preview', 'app'),
            ('xennic-preview-gateway', 'caddy'), ('xennic-preview-gateway', 'gate'))
# A reason that reaches a log or a chat message has to be safe to print.
SAFE_MESSAGE = re.compile(r"[A-Za-z0-9 .,'\-]{1,200}")


class GuardFailed(RuntimeError):
    """A step failed; the message is safe for a log and a notification."""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Refuse redirects: the sign-in page is not the public site."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


PUBLIC_OPENER = urllib.request.build_opener(NoRedirect)


def load(name, filename):
    """Load an installed helper module; installed programs have no .py suffix."""
    path = HELPERS / filename
    loader = importlib.machinery.SourceFileLoader(name, str(path))
    spec = importlib.util.spec_from_file_location(name, str(path), loader=loader)
    if spec is None or spec.loader is None:
        raise GuardFailed('helper module cannot be loaded')
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def run(args, *, env=None, timeout=300):
    """Run a fixed command; stdout is read, stderr is never shown."""
    try:
        result = subprocess.run(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, env=env or SAFE_ENV,
                                timeout=timeout, check=False)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise GuardFailed('command failed') from exc
    return result.returncode, result.stdout


def safe_detail(exc):
    """Only the guard's own fixed strings may reach a log or a message."""
    text = str(exc)
    return text if SAFE_MESSAGE.fullmatch(text) else type(exc).__name__


def log(action, detail=''):
    """Append one line to the root-only log and to the journal of the unit."""
    line = '{0} {1}{2}\n'.format(time.strftime('%Y-%m-%dT%H:%M:%S%z'), action,
                                 (' ' + detail) if detail else '')
    try:
        if LOG.exists() and LOG.stat().st_size > MAX_LOG_BYTES:
            data = LOG.read_bytes()[-KEEP_LOG_BYTES:]
            keep = data[data.find(b'\n') + 1:]
            fd = os.open(LOG, os.O_WRONLY | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
            with os.fdopen(fd, 'wb', closefd=False) as stream:
                stream.write(keep)
        fd = os.open(LOG, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, 'wb', closefd=False) as stream:
            stream.write(line.encode('utf-8', 'replace'))
    except OSError:
        # A log that cannot be written must not stop the guard from working.
        pass
    print(line, end='')


def notify(text):
    """Best-effort message; silence when it is not configured, never fatal."""
    try:
        deployer = load('preview_stack_guard_deployer', 'ci-pull-deploy')
        return bool(deployer.notify(text))
    except Exception:
        return False


def live_release():
    """The release the journal says is live, or None when nothing is live."""
    states = load('preview_stack_guard_state', 'preview-deploy-state.py')
    journal = states.Journal()
    if journal.absent():
        return None
    data = journal.read()
    current = data.get('current')
    if current is None:
        return None
    return current


def container_id(project, service):
    """The one container of a service, whether it is running or not."""
    code, out = run([DOCKER, 'ps', '--all', '--no-trunc',
                     '--filter', 'label=com.docker.compose.project=' + project,
                     '--filter', 'label=com.docker.compose.service=' + service,
                     '--format', '{{.ID}}'])
    if code != 0:
        return None
    ids = out.decode('ascii', 'replace').split()
    if len(ids) != 1 or not re.fullmatch(r'[0-9a-f]{12,64}', ids[0]):
        return None
    return ids[0]


def is_running(container):
    code, out = run([DOCKER, 'inspect', '--format', '{{.State.Running}}', container])
    return code == 0 and out.strip() == b'true'


def stopped_services():
    """The services of the live stack that are not running."""
    stopped = []
    for project, service in SERVICES:
        container = container_id(project, service)
        if container is None or not is_running(container):
            stopped.append(service)
    return stopped


def last_attempt():
    """When the last restore was tried, or 0 when there was none."""
    try:
        info = os.lstat(ATTEMPT)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o077:
            return 0
        data = json.loads(ATTEMPT.read_bytes())
    except (OSError, ValueError):
        return 0
    when = data.get('at') if isinstance(data, dict) else None
    return when if isinstance(when, (int, float)) else 0


def record_attempt(when):
    """Remember the attempt so a broken stack is not restarted over and over."""
    try:
        directory = ATTEMPT.parent
        if not os.path.isdir(directory):
            os.makedirs(directory, mode=0o700, exist_ok=True)
        staged = ATTEMPT.with_name(ATTEMPT.name + '.staged')
        fd = os.open(staged, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
        with os.fdopen(fd, 'wb', closefd=False) as stream:
            stream.write(json.dumps({'at': when}, separators=(',', ':')).encode('ascii'))
        os.replace(staged, ATTEMPT)
    except OSError:
        pass


def image_reference(release):
    """The image reference the journal names, the way the deployment names it."""
    return 'ghcr.io/{0}@{1}'.format(release['repository'], release['digest'])


def restore(release):
    """Start the stack the journal names, with the image the journal names.

    The containers are recreated rather than only started: a container that is
    running but unhealthy would otherwise keep failing while the guard waits
    for it, and a restore that cannot repair that is not a restore. The image
    is the one the journal names and the Compose files are the installed ones,
    so the containers that come back are the reviewed ones.
    """
    code, _ = run(COMPOSE + ['up', '-d', '--no-build', '--force-recreate',
                             '--wait', '--wait-timeout', '300'],
                  env=dict(SAFE_ENV, PREVIEW_IMAGE=image_reference(release)), timeout=900)
    if code != 0:
        raise GuardFailed('the application and its database did not start')
    code, _ = run(GATEWAY_COMPOSE + ['up', '-d', '--no-build', '--force-recreate',
                                     '--wait', '--wait-timeout', '300'],
                  env=dict(SAFE_ENV), timeout=600)
    if code != 0:
        raise GuardFailed('the edge did not start')


def verify_internal(release):
    """The reviewed internal check: the database and the application answer.

    That check asks Compose about the running containers, and Compose needs
    the release image to interpolate the file it reads. The reviewed
    deployment path hands it that image the same way, and so does the guard:
    without it the check would fail on a host whose stack is perfectly fine.
    """
    health = load('preview_stack_guard_health', 'preview-internal-health.py')
    health.ENV = dict(health.ENV, PREVIEW_IMAGE=image_reference(release))
    health.check_once()


def public_status():
    """What the public site answers right now; a report, never a decision."""
    try:
        request = urllib.request.Request(PUBLIC_CHECK_URL,
                                         headers={'User-Agent': 'xennic-stack-guard'})
        with PUBLIC_OPENER.open(request, timeout=20) as response:
            return response.status
    except urllib.error.HTTPError as exc:
        return exc.code
    except (OSError, ValueError):
        return 0


def check_and_restore():
    """One tick: look, and start the stack again when it is down."""
    release = live_release()
    if release is None:
        log('skipped', 'no release is live on this host')
        return 0
    stopped = stopped_services()
    if not stopped:
        try:
            verify_internal(release)
        except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            stopped = ['health']
            log('unhealthy', safe_detail(exc))
    if not stopped:
        log('up', 'the live stack is up')
        return 0
    now = time.time()
    previous = last_attempt()
    if previous and now - previous < MIN_SECONDS_BETWEEN_ATTEMPTS:
        log('deferred', 'a restore was tried less than {0} seconds ago'.format(
            MIN_SECONDS_BETWEEN_ATTEMPTS))
        return 0
    record_attempt(now)
    log('restoring', 'not running: {0}'.format(' '.join(stopped)))
    try:
        restore(release)
        verify_internal(release)
    except (OSError, ValueError, KeyError, TypeError, RuntimeError) as exc:
        detail = safe_detail(exc)
        log('failed', detail)
        notify('Xennic: the preview stack is down and could not be started: {0}'.format(detail))
        return 1
    status = public_status()
    log('restored', 'the live stack is up again; the public check returned {0}'.format(status))
    notify('Xennic: the preview stack was down and has been started again '
           '(release {0}). The public check returned {1}.'.format(release['commit'][:7], status))
    return 0


def main():
    if os.geteuid() != 0 or len(sys.argv) != 1:
        print('stack guard requires root and no arguments', file=sys.stderr)
        return 1
    os.umask(0o077)
    try:
        locks = load('preview_stack_guard_lock', 'preview-deploy-lock.py')
    except (OSError, ValueError, RuntimeError) as exc:
        log('failed', safe_detail(exc))
        return 1
    try:
        with locks.acquire_lock(nonblocking=True):
            return check_and_restore()
    except locks.UnsafeLock as exc:
        # A deployment that is in flight owns the containers, and so does a
        # host whose lock cannot be used safely. Both mean: do not touch
        # anything now, and try again at the next tick.
        log('skipped', safe_detail(exc))
        return 0


if __name__ == '__main__':
    raise SystemExit(main())
