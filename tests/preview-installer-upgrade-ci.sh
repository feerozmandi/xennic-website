#!/usr/bin/env bash
# Disposable GitHub runner only; never run against an existing installation.
set -euo pipefail
[[ ${CI:-} == true && ${GITHUB_ACTIONS:-} == true && -n ${RUNNER_TEMP:-} ]] || exit 1
for p in /srv/xennic-preview /root/xennic-preview-install /usr/local/libexec/xennic-preview \
  /usr/local/libexec/.xennic-preview-update /usr/local/libexec/.xennic-preview-previous \
  /usr/local/libexec/.xennic-preview-before-network /usr/local/libexec/.xennic-preview-before-activation; do
  if sudo test -e "$p" || sudo test -L "$p"; then echo "Fixture path already exists: $p" >&2; exit 1; fi
done
if sudo docker volume inspect xennic-preview_preview_db >/dev/null 2>&1; then
  echo 'Fixture volume already exists' >&2; exit 1
fi
scratch=$(mktemp -d "$RUNNER_TEMP/xennic-upgrade.XXXXXX")
cleanup() {
  sudo docker volume rm xennic-preview_preview_db >/dev/null 2>&1 || true
  sudo rm -rf /srv/xennic-preview /root/xennic-preview-install /usr/local/libexec/xennic-preview \
    /usr/local/libexec/.xennic-preview-update /usr/local/libexec/.xennic-preview-previous \
    /usr/local/libexec/.xennic-preview-before-network /usr/local/libexec/.xennic-preview-before-activation
  rm -rf "$scratch"
}
trap cleanup EXIT
old=449a135c3c4b3bd7b0e03163e63258b1396329a0
git cat-file -e "$old^{commit}"
files=(preview-backup-sftp.py preview-backup-operation.py preview-pull-image.py preview-age-backup.py
  preview-deploy-readiness.py preview-deploy-state.py preview-deploy-manifest.py preview-deploy-backend.py
  preview-deploy-transaction.py preview-deploy-lock.py preview-internal-health.py preview-compose-operations.py
  preview-release-verifier.py preview-fixed-operations.py)
sudo install -d -m 0700 /root/xennic-preview-install /root/xennic-preview-install/incoming \
  /srv/xennic-preview /srv/xennic-preview/config /srv/xennic-preview/secrets \
  /srv/xennic-preview/state /srv/xennic-preview/work
sudo install -d -m 0755 /usr/local/libexec
for f in "${files[@]}" install-preview-sftp-helper.py; do
  git show "$old:scripts/$f" > "$scratch/$f"
  sudo install -o root -g root -m 0600 "$scratch/$f" "/root/xennic-preview-install/$f"
  if [[ $f == install-preview-sftp-helper.py ]]; then
    sudo install -o root -g root -m 0600 "scripts/$f" "/root/xennic-preview-install/incoming/$f"
  else
    git show "f18b3158cd23786da3e4ee4ff3eae70577dcdc97:scripts/$f" > "$scratch/new-$f"
    sudo install -o root -g root -m 0600 "$scratch/new-$f" "/root/xennic-preview-install/incoming/$f"
  fi
done
sudo chmod 0700 /root/xennic-preview-install/install-preview-sftp-helper.py \
  /root/xennic-preview-install/incoming/install-preview-sftp-helper.py
sudo /usr/bin/python3 /root/xennic-preview-install/install-preview-sftp-helper.py
printf 'synthetic secret; never print\n' | sudo tee /srv/xennic-preview/secrets/ci-private >/dev/null
sudo chmod 0600 /srv/xennic-preview/secrets/ci-private
printf 'synthetic configuration\n' | sudo tee /srv/xennic-preview/config/ci-config >/dev/null
sudo chmod 0600 /srv/xennic-preview/config/ci-config
before=$(sudo sha256sum /srv/xennic-preview/secrets/ci-private /srv/xennic-preview/config/ci-config | sha256sum)
installer=/root/xennic-preview-install/incoming/install-preview-sftp-helper.py

# Unknown data/journal and files or unsafe modes fail before replacing anything.
printf 'synthetic journal\n' | sudo tee /srv/xennic-preview/state/release-state.json >/dev/null
if sudo /usr/bin/python3 "$installer" --upgrade; then echo 'Existing journal accepted' >&2; exit 1; fi
sudo test -f /srv/xennic-preview/state/release-state.json
sudo rm /srv/xennic-preview/state/release-state.json # disposable fixture only
sudo docker volume create xennic-preview_preview_db >/dev/null
if sudo /usr/bin/python3 "$installer" --upgrade; then echo 'Existing volume accepted' >&2; exit 1; fi
sudo docker volume inspect xennic-preview_preview_db >/dev/null
sudo docker volume rm xennic-preview_preview_db >/dev/null # disposable fixture only
sudo touch /usr/local/libexec/xennic-preview/unknown-fixture
if sudo /usr/bin/python3 "$installer" --upgrade; then echo 'Unknown helper accepted' >&2; exit 1; fi
sudo test -f /usr/local/libexec/xennic-preview/unknown-fixture
sudo rm /usr/local/libexec/xennic-preview/unknown-fixture # disposable fixture only
sudo chmod 0644 /usr/local/libexec/xennic-preview/release-check
if sudo /usr/bin/python3 "$installer" --upgrade; then echo 'Unsafe helper mode accepted' >&2; exit 1; fi
sudo chmod 0700 /usr/local/libexec/xennic-preview/release-check
sudo chown "$(id -u):$(id -g)" /usr/local/libexec/xennic-preview/release-check
if sudo /usr/bin/python3 "$installer" --upgrade; then echo 'Unsafe helper owner accepted' >&2; exit 1; fi
sudo chown root:root /usr/local/libexec/xennic-preview/release-check
printf 'unknown version\n' | sudo tee /usr/local/libexec/xennic-preview/release-check >/dev/null
if sudo /usr/bin/python3 "$installer" --upgrade; then echo 'Modified alias accepted' >&2; exit 1; fi
sudo install -o root -g root -m 0700 /root/xennic-preview-install/preview-fixed-operations.py /usr/local/libexec/xennic-preview/release-check
printf 'unknown version\n' | sudo tee /root/xennic-preview-install/incoming/preview-deploy-state.py >/dev/null
if sudo /usr/bin/python3 "$installer" --upgrade; then echo 'Unknown new version accepted' >&2; exit 1; fi
sudo install -o root -g root -m 0600 "$scratch/new-preview-deploy-state.py" /root/xennic-preview-install/incoming/preview-deploy-state.py
sudo /usr/bin/python3 - "$installer" <<'PY'
import importlib.util, subprocess, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('ci_lock', '/usr/local/libexec/xennic-preview/preview-deploy-lock.py')
lock = importlib.util.module_from_spec(spec); spec.loader.exec_module(lock)
with lock.acquire_lock(nonblocking=True):
    result = subprocess.run(['/usr/bin/python3', sys.argv[1], '--upgrade'], check=False)
    if result.returncode == 0: raise AssertionError('update ignored deployment lock')
print('PASS: shared deployment lock rejects concurrent upgrade')
PY

# Force a failure after replacement, exercising the real installer rollback.
sudo /usr/bin/python3 - "$PWD/scripts/install-preview-sftp-helper.py" <<'PY'
import importlib.util, os, sys
from pathlib import Path
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('ci_installer', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
original = m.verify_backend
calls = 0
def fail_after_replace():
    global calls
    calls += 1
    if calls == 2: raise RuntimeError('intentional CI failure after swap')
    original()
m.verify_backend = fail_after_replace
try:
    m.upgrade()
    raise AssertionError('injected failure accepted')
except RuntimeError as exc:
    if str(exc) != 'intentional CI failure after swap': raise
old = m.verified_sources(m.SOURCE, m.OLD_MANIFEST)
m.installed_matches(m.TARGET, old)
if m.BACKUP.exists() or not m.NEW_DIR.exists(): raise AssertionError('rollback did not restore old helpers')
print('PASS: post-swap failure restored old helpers')
PY
sudo rm -rf /usr/local/libexec/.xennic-preview-update # only the disposable CI attempt
sudo /usr/bin/python3 "$installer" --upgrade
sudo /usr/bin/python3 - "$PWD/scripts/install-preview-sftp-helper.py" <<'PY'
import importlib.util, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('ci_installer_verify', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.installed_matches(m.TARGET, m.verified_sources(m.INCOMING, m.NEW_MANIFEST))
m.installed_matches(m.BACKUP, m.verified_sources(m.SOURCE, m.OLD_MANIFEST))
m.verify_backend()
print('PASS: installed new helpers, preserved exact prior helpers, permissions verified')
PY
if sudo /usr/bin/python3 "$installer" --upgrade; then echo 'Repeated update unexpectedly succeeded' >&2; exit 1; fi
after=$(sudo sha256sum /srv/xennic-preview/secrets/ci-private /srv/xennic-preview/config/ci-config | sha256sum)
[[ "$before" == "$after" ]] || { echo 'Protected fixture changed' >&2; exit 1; }
echo 'PASS: refusal, rollback, backup and protected-file preservation'

# Reproduce the VPS after its first bounded upgrade, including the exact old
# loopback Compose and retained 449a backup. Only disposable fixture files are
# removed between the deliberately failed attempt and the success attempt.
python3 - <<'PY' > "$scratch/old-compose.yml"
from pathlib import Path
s = Path('compose.preview.yml').read_text()
old = '    build:\n      context: .\n      dockerfile: Dockerfile.preview\n'
assert s.count(old) == 1
print(s.replace(old, '    image: ${PREVIEW_IMAGE:?required}\n    pull_policy: never\n'), end='')
PY
sudo install -o root -g root -m 0600 "$scratch/old-compose.yml" /srv/xennic-preview/config/compose.yml
sudo install -d -o root -g root -m 0700 /root/xennic-preview-install/incoming-network
for f in "${files[@]}"; do
  git show "09a9d00f25cee181a24fa39d645256869b6dc221:scripts/$f" > "$scratch/network-$f"
  sudo install -o root -g root -m 0600 "$scratch/network-$f" "/root/xennic-preview-install/incoming-network/$f"
done
sudo install -o root -g root -m 0600 scripts/install-preview-sftp-helper.py /root/xennic-preview-install/incoming-network/install-preview-sftp-helper.py
sudo install -o root -g root -m 0600 config/preview-compose.yml /root/xennic-preview-install/incoming-network/preview-compose.yml
for f in preview-gateway-compose.yml preview-Caddyfile routes.caddy oauth-gateway.caddy upstream.caddy; do
  git show "09a9d00f25cee181a24fa39d645256869b6dc221:config/$f" > "$scratch/network-config-$f"
  sudo install -o root -g root -m 0600 "$scratch/network-config-$f" "/root/xennic-preview-install/incoming-network/$f"
done
new_installer=/root/xennic-preview-install/incoming-network/install-preview-sftp-helper.py
printf 'unknown gateway\n' | sudo tee /srv/xennic-preview/config/Caddyfile >/dev/null
sudo chmod 0600 /srv/xennic-preview/config/Caddyfile
if sudo /usr/bin/python3 "$new_installer" --upgrade; then echo 'Existing gateway accepted' >&2; exit 1; fi
sudo grep -qx 'unknown gateway' /srv/xennic-preview/config/Caddyfile
sudo rm /srv/xennic-preview/config/Caddyfile # disposable fixture only
printf 'unknown gateway version\n' | sudo tee /root/xennic-preview-install/incoming-network/routes.caddy >/dev/null
if sudo /usr/bin/python3 "$new_installer" --upgrade; then echo 'Unknown gateway source accepted' >&2; exit 1; fi
sudo install -o root -g root -m 0600 "$scratch/network-config-routes.caddy" /root/xennic-preview-install/incoming-network/routes.caddy
printf 'unknown compose\n' | sudo tee /srv/xennic-preview/config/compose.yml >/dev/null
if sudo /usr/bin/python3 "$new_installer" --upgrade; then echo 'Unknown previous compose accepted' >&2; exit 1; fi
sudo install -o root -g root -m 0600 "$scratch/old-compose.yml" /srv/xennic-preview/config/compose.yml
printf 'synthetic journal\n' | sudo tee /srv/xennic-preview/state/release-state.json >/dev/null
if sudo /usr/bin/python3 "$new_installer" --upgrade; then echo 'Network upgrade accepted journal' >&2; exit 1; fi
sudo test -f /srv/xennic-preview/state/release-state.json
sudo rm /srv/xennic-preview/state/release-state.json # disposable fixture only
sudo /usr/bin/python3 - "$PWD/scripts/install-preview-sftp-helper.py" <<'PY'
import importlib.util, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('network_upgrade_ci', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
original = m.verify_backend
calls = 0
def fail_after_replace():
    global calls
    calls += 1
    if calls == 2: raise RuntimeError('injected after both replacements')
    original()
m.verify_backend = fail_after_replace
try:
    m.upgrade_network()
    raise AssertionError('injected failure accepted')
except RuntimeError as e:
    if str(e) != 'injected after both replacements': raise
m.installed_matches(m.TARGET, m.verified_sources(m.INCOMING, m.NEW_MANIFEST))
m.installed_matches(m.BACKUP, m.verified_sources(m.SOURCE, m.OLD_MANIFEST))
if m.read_private(m.COMPOSE) != m.read_private(m.COMPOSE_BACKUP): raise AssertionError('old Compose not restored')
if m.BACKUP_NETWORK.exists() or not m.NEW_DIR.exists(): raise AssertionError('old helper directory not restored')
if any((m.ROOT / 'config' / name).exists() for name in m.GATEWAY_FILES): raise AssertionError('created gateway files survived rollback')
print('PASS: network upgrade failure restored previous helper and Compose, removed only created gateway files')
PY
sudo rm -rf /usr/local/libexec/.xennic-preview-update # disposable fixture only
sudo rm /srv/xennic-preview/config/.compose-before-network.yml # disposable fixture only
sudo /usr/bin/python3 "$new_installer" --upgrade
sudo /usr/bin/python3 - "$PWD/scripts/install-preview-sftp-helper.py" <<'PY'
import importlib.util, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('network_upgrade_verify', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.installed_matches(m.TARGET, m.verified_sources(m.INCOMING_NETWORK, m.NETWORK_MANIFEST))
m.installed_matches(m.BACKUP_NETWORK, m.verified_sources(m.INCOMING, m.NEW_MANIFEST))
m.installed_matches(m.BACKUP, m.verified_sources(m.SOURCE, m.OLD_MANIFEST))
if m.read_private(m.COMPOSE_BACKUP) == m.read_private(m.COMPOSE): raise AssertionError('Compose not upgraded')
import hashlib
for name, (source, expected) in m.GATEWAY_FILES.items():
    if hashlib.sha256(m.read_private(m.ROOT / 'config' / name)).hexdigest() != expected:
        raise AssertionError('gateway file not installed exactly')
m.verify_backend()
print('PASS: isolated-network helpers, Compose and fixed gateway installed; previous helpers and Compose retained')
PY
after=$(sudo sha256sum /srv/xennic-preview/secrets/ci-private /srv/xennic-preview/config/ci-config | sha256sum)
[[ "$before" == "$after" ]] || { echo 'Protected fixture changed' >&2; exit 1; }

# Upgrade the exact installed 09a helpers without touching configuration, data,
# or either preserved historical helper set. All files here are disposable CI.
# This scenario reproduces the reviewed activation upgrade itself, so every
# source stays pinned to the release that defined it; later releases must not
# silently change the fixture.
sudo install -d -o root -g root -m 0700 /root/xennic-preview-install/incoming-activation
for f in "${files[@]}" preview-deploy-receiver.py install-preview-sftp-helper.py; do
  git show "da6487b626c163092e33fd576f04594fb6fe7f97:scripts/$f" > "$scratch/activation-$f"
  sudo install -o root -g root -m 0600 "$scratch/activation-$f" "/root/xennic-preview-install/incoming-activation/$f"
done
# The routes file this release shipped, not today's: the staged installer pins
# that hash, and a later route change must not rewrite history here.
git show "da6487b626c163092e33fd576f04594fb6fe7f97:config/routes.caddy" > "$scratch/activation-routes.caddy"
sudo install -o root -g root -m 0600 "$scratch/activation-routes.caddy" /root/xennic-preview-install/incoming-activation/routes.caddy
activation=/root/xennic-preview-install/incoming-activation/install-preview-sftp-helper.py
before_config=$(sudo sha256sum /srv/xennic-preview/config/compose.yml /srv/xennic-preview/config/gateway.yml /srv/xennic-preview/config/Caddyfile /srv/xennic-preview/config/oauth-gateway.caddy /srv/xennic-preview/config/upstream.caddy /srv/xennic-preview/secrets/ci-private /srv/xennic-preview/config/ci-config | sha256sum)
printf 'unknown routes\n' | sudo tee /root/xennic-preview-install/incoming-activation/routes.caddy >/dev/null
if sudo /usr/bin/python3 "$activation" --upgrade; then echo 'Unknown activation routes accepted' >&2; exit 1; fi
sudo install -o root -g root -m 0600 "$scratch/activation-routes.caddy" /root/xennic-preview-install/incoming-activation/routes.caddy
printf 'unknown helper\n' | sudo tee /root/xennic-preview-install/incoming-activation/preview-deploy-backend.py >/dev/null
if sudo /usr/bin/python3 "$activation" --upgrade; then echo 'Unknown activation source accepted' >&2; exit 1; fi
sudo install -o root -g root -m 0600 "$scratch/activation-preview-deploy-backend.py" /root/xennic-preview-install/incoming-activation/preview-deploy-backend.py
printf 'synthetic journal\n' | sudo tee /srv/xennic-preview/state/release-state.json >/dev/null
if sudo /usr/bin/python3 "$activation" --upgrade; then echo 'Activation upgrade accepted journal' >&2; exit 1; fi
sudo test -f /srv/xennic-preview/state/release-state.json
sudo rm /srv/xennic-preview/state/release-state.json # disposable fixture only
# Same release's installer as the staged files: it is the code that pinned the
# routes hash this scenario installs, so today's installer must not stand in.
sudo /usr/bin/python3 - "$scratch/activation-install-preview-sftp-helper.py" <<'PY'
import importlib.util, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('activation_upgrade_ci', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
original = m.verify_backend
calls = 0
def fail_after_replace():
    global calls
    calls += 1
    if calls == 2: raise RuntimeError('intentional activation failure')
    original()
m.verify_backend = fail_after_replace
try:
    m.upgrade_activation()
    raise AssertionError('injected failure accepted')
except RuntimeError as e:
    if str(e) != 'intentional activation failure': raise
m.installed_matches(m.TARGET, m.verified_sources(m.INCOMING_NETWORK, m.NETWORK_MANIFEST))
if m.BACKUP_ACTIVATION.exists() or not m.NEW_DIR.exists(): raise AssertionError('helper rollback failed')
if m.read_private(m.ROUTES) != m.read_private(m.ROUTES_BACKUP): raise AssertionError('routes rollback failed')
print('PASS: activation upgrade failure restored prior helpers and routes')
PY
sudo rm -rf /usr/local/libexec/.xennic-preview-update # disposable CI attempt only
sudo rm /srv/xennic-preview/config/.routes-before-activation.caddy # disposable CI attempt only
sudo /usr/bin/python3 "$activation" --upgrade
sudo /usr/bin/python3 - "$PWD/scripts/install-preview-sftp-helper.py" <<'PY'
import importlib.util, sys
sys.dont_write_bytecode = True
spec = importlib.util.spec_from_file_location('activation_upgrade_verify', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.installed_matches(m.TARGET, m.verified_sources(m.INCOMING_ACTIVATION, m.ACTIVATION_MANIFEST, m.ACTIVATION_FILES))
m.installed_matches(m.BACKUP_ACTIVATION, m.verified_sources(m.INCOMING_NETWORK, m.NETWORK_MANIFEST))
m.installed_matches(m.BACKUP_NETWORK, m.verified_sources(m.INCOMING, m.NEW_MANIFEST))
m.installed_matches(m.BACKUP, m.verified_sources(m.SOURCE, m.OLD_MANIFEST))
if m.read_private(m.ROUTES) != m.read_private(m.INCOMING_ACTIVATION / 'routes.caddy'):
    raise AssertionError('new routes were not installed')
if m.read_private(m.ROUTES_BACKUP) != m.read_private(m.INCOMING_NETWORK / 'routes.caddy'):
    raise AssertionError('previous routes not retained')
m.verify_backend()
print('PASS: exact activation helpers and routes installed; previous versions retained')
PY
if sudo /usr/bin/python3 "$activation" --upgrade; then echo 'Repeated activation upgrade accepted' >&2; exit 1; fi
after_config=$(sudo sha256sum /srv/xennic-preview/config/compose.yml /srv/xennic-preview/config/gateway.yml /srv/xennic-preview/config/Caddyfile /srv/xennic-preview/config/oauth-gateway.caddy /srv/xennic-preview/config/upstream.caddy /srv/xennic-preview/secrets/ci-private /srv/xennic-preview/config/ci-config | sha256sum)
[[ "$before_config" == "$after_config" ]] || { echo 'Protected configuration changed' >&2; exit 1; }

# The refresh path is the one that runs on a host that is already deployed:
# it replaces the helper files and nothing else, and it keeps the set it
# replaced. A host with a journal is exactly the host the first-install
# paths refuse, so this scenario is the one that proves the refresh works
# there and touches nothing but the helper directory.
sudo install -d -o root -g root -m 0700 /root/xennic-preview-refresh
for f in "${files[@]}" preview-deploy-receiver.py; do
  sudo install -o root -g root -m 0600 "scripts/$f" "/root/xennic-preview-refresh/$f"
done
printf 'synthetic journal\n' | sudo tee /srv/xennic-preview/state/release-state.json >/dev/null
sudo chmod 0600 /srv/xennic-preview/state/release-state.json
before_state=$(sudo sha256sum /srv/xennic-preview/state/release-state.json /srv/xennic-preview/config/compose.yml | sha256sum)
if sudo /usr/bin/python3 "$PWD/scripts/install-preview-sftp-helper.py" --upgrade; then
  echo 'First-install path accepted a host with a journal' >&2; exit 1
fi
sudo /usr/bin/python3 "$PWD/scripts/install-preview-sftp-helper.py" --refresh
after_state=$(sudo sha256sum /srv/xennic-preview/state/release-state.json /srv/xennic-preview/config/compose.yml | sha256sum)
[[ "$before_state" == "$after_state" ]] || { echo 'Refresh changed the preview data' >&2; exit 1; }
sudo /usr/bin/python3 - "$PWD/scripts/install-preview-sftp-helper.py" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location('ci_installer_refresh', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
m.installed_matches(m.TARGET, m.verified_sources(m.REFRESH_SOURCE, m.REFRESH_MANIFEST, m.ACTIVATION_FILES))
m.verify_backend()
print('PASS: helper refresh installed the reviewed set and preserved the previous one')
PY
# A refresh has to be repeatable on the same host. The second one rotates the
# backup instead of refusing, and it needs no manual cleanup: the set that is
# live now becomes the backup of this refresh, and the older generation goes
# only after the new set is in place and has been verified.
sudo /usr/bin/python3 "$PWD/scripts/install-preview-sftp-helper.py" --refresh
sudo /usr/bin/python3 - "$PWD/scripts/install-preview-sftp-helper.py" <<'PY'
import importlib.util, sys
spec = importlib.util.spec_from_file_location('ci_installer_refresh_twice', sys.argv[1])
m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)
reviewed = m.verified_sources(m.REFRESH_SOURCE, m.REFRESH_MANIFEST, m.ACTIVATION_FILES)
m.installed_matches(m.TARGET, reviewed)
m.installed_matches(m.REFRESH_BACKUP, reviewed)
m.verify_backend()
if (m.PARENT / '.xennic-preview-before-refresh-superseded').exists():
    raise AssertionError('the older generation was not cleared')
print('PASS: a repeated refresh rotated the backup and kept the reviewed set')
PY
after_state=$(sudo sha256sum /srv/xennic-preview/state/release-state.json /srv/xennic-preview/config/compose.yml | sha256sum)
[[ "$before_state" == "$after_state" ]] || { echo 'Repeated refresh changed the preview data' >&2; exit 1; }
echo 'PASS: refresh replaced only the helpers and can be run again'
