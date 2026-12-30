# Updating (and rolling back) the laptop

These are the exact steps for the laptop that runs the live app
(`~/lampyrid`, user service `lampyrid-web.service`). Run them by hand; the
update has not been applied for you. The new version was checked against a
private copy of the live data files, and the live `bulbs.json` does not use
any placeholder credential, so the startup refusal will not trigger.

## Before anything else: back up the config

Use an exact path (not a placeholder) and save it to a file so you can find
it again from a new terminal:

```sh
BACKUP="$HOME/.config/lampyrid.bak-$(date +%Y%m%d-%H%M%S)"
echo "$BACKUP" > "$HOME/.config/lampyrid-backup-path"
chmod 600 "$HOME/.config/lampyrid-backup-path"
cp -a "$HOME/.config/lampyrid" "$BACKUP"
chmod 700 "$BACKUP"
echo "backup is at $BACKUP"; ls -la "$BACKUP"     # bulbs.json, profiles.json, ... must be listed
```

In any later terminal the path is:

```sh
BACKUP="$(cat "$HOME/.config/lampyrid-backup-path")"
```

(`~/.config/lampyrid-backup-path` is a one-line file outside the config
folder; it survives closing the terminal. Keep it and the backup private:
mode 700/600, never commit them or paste their contents.)

## Install / reinstall the requirements on this laptop

The laptop's `~/lampyrid/.venv` has **no `pip` binary and no `pip` module**
(checked read-only), but `~/.local/bin/uv` is installed. Use:

```sh
cd ~/lampyrid
~/.local/bin/uv pip install --python .venv/bin/python -r requirements.txt
```

Fallback if `uv` is unavailable (the venv ships `ensurepip`):

```sh
.venv/bin/python -m ensurepip
.venv/bin/python -m pip install -r requirements.txt
```

## Update

```sh
cd ~/lampyrid
git status                          # expect clean, at the old commit (main)
systemctl --user status lampyrid-web.service   # note whether it is active
git fetch origin
git switch -c hardening origin/hardening        # or: git switch hardening
git log --oneline -1                # confirm the hardening tip
~/.local/bin/uv pip install --python .venv/bin/python -r requirements.txt   # cync-lan pinned to 0.17.1
systemctl --user restart lampyrid-web.service
sleep 2
systemctl --user is-active lampyrid-web.service
journalctl --user -u lampyrid-web.service -n 50 --no-pager
curl -s http://127.0.0.1:8765/api/public       # should list the profiles (no login needed)
```

If `journalctl` says `refusing to start: ... is still the example value`,
stop and restore the backup — the new version will not run with placeholder
mesh credentials. (The live `bulbs.json` was checked read-only and none of
`mesh_name`, `mesh_password`, `ltk` is a placeholder.)

Then open the web app on a phone, log in with each profile, and check the
profile picker, schedules page and a bulb command work. The old sessions die
on restart (tokens are in memory), so everyone re-enters a PIN.

## Restore the config backup (only if needed)

The new version does not change the format of any config file, so a rollback
normally needs only the code and requirements rollback. If you edited
`~/.config/lampyrid/` during testing and want the old files back, first make
sure `BACKUP` is set and actually holds `bulbs.json` — otherwise stop:

<!-- restore-check:start -->
```sh
CONFIG_DIR="$HOME/.config/lampyrid"
BACKUP="$(cat "$HOME/.config/lampyrid-backup-path" 2>/dev/null || true)"
if [ -z "${BACKUP:-}" ] || [ ! -f "$BACKUP/bulbs.json" ]; then
  echo "Refusing to restore: BACKUP is not set or has no bulbs.json" >&2
  false
else
  cp -a "$BACKUP"/. "$CONFIG_DIR"/
fi
```
<!-- restore-check:end -->

Run that block only after checking the printed `$BACKUP` path looks right.

## Rollback

```sh
cd ~/lampyrid
systemctl --user stop lampyrid-web.service
git switch main                     # or: git switch --detach 87811ad
git log --oneline -1                # confirm the old commit
~/.local/bin/uv pip install --python .venv/bin/python -r requirements.txt   # restores the old requirement line
systemctl --user start lampyrid-web.service
systemctl --user is-active lampyrid-web.service
journalctl --user -u lampyrid-web.service -n 30 --no-pager
```

If you also need the old data files, run the guarded restore block above
(it refuses when `BACKUP` is empty or has no `bulbs.json`) before starting
the service.

**Rollback caveat — PINs longer than 4 digits:** the old version's keypad
only accepts 4-digit PINs (it stops at 4 digits). If you change a PIN to a
longer than 4 digits (5–8) PIN while testing the new version, you cannot
type it after rolling back. Keep test PINs at 4 digits, or reset the profile
with `tools/add_profile.py` on the old version after rolling back.

## What is in the backup

`bulbs.json` (mesh credentials, bulb MACs, mesh addresses, location),
`profiles.json` (PIN hashes), `schedules.json`, `groups.json`, `colors.json`,
`state.json`, `saved_brightness.json`, `fade_state.json`, `fired.json` —
whatever existed at backup time. Keep it private (mode 700/600), do not commit
it or paste its contents into chat.
