# Updating (and rolling back) the laptop

These are the exact steps for the laptop that runs the live app
(`~/lampyrid`, user service `lampyrid-web.service`). Run them by hand; the
update has not been applied for you. The new version was checked against a
private copy of the live data files, and the live `bulbs.json` does not use
any placeholder credential, so the startup refusal will not trigger.

## Before anything else: back up the config

```sh
cp -a ~/.config/lampyrid ~/.config/lampyrid.bak-$(date +%Y%m%d-%H%M%S)
chmod 700 ~/.config/lampyrid.bak-*
ls -la ~/.config/lampyrid.bak-*     # confirm bulbs.json, profiles.json, ... are there
```

Keep the backup path from `ls` (referred to as `$BACKUP` below).

## Update

```sh
cd ~/lampyrid
git status                          # expect clean, at the old commit (main)
systemctl --user status lampyrid-web.service   # note whether it is active
git fetch origin
git switch -c hardening origin/hardening        # or: git switch hardening
git log --oneline -1                # confirm the hardening tip
.venv/bin/pip install -r requirements.txt       # cync-lan is now pinned to 0.17.1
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

## Rollback

```sh
cd ~/lampyrid
systemctl --user stop lampyrid-web.service
git switch main                     # or: git switch --detach 87811ad
git log --oneline -1                # confirm the old commit
.venv/bin/pip install -r requirements.txt       # restores the old requirement line
# only if the new version changed data files (it does not migrate them):
# cp -a "$BACKUP"/. ~/.config/lampyrid/
systemctl --user start lampyrid-web.service
systemctl --user is-active lampyrid-web.service
journalctl --user -u lampyrid-web.service -n 30 --no-pager
```

The new version does not change the format of `bulbs.json`, `profiles.json`,
`schedules.json`, `groups.json`, `colors.json` or `state.json`, so a rollback
normally needs only the code and requirements rollback. Restoring `$BACKUP`
is a safe extra step if anything in `~/.config/lampyrid/` was edited during
testing.

## What is in the backup

`bulbs.json` (mesh credentials, bulb MACs, mesh addresses, location),
`profiles.json` (PIN hashes), `schedules.json`, `groups.json`, `colors.json`,
`state.json`, `saved_brightness.json`, `fade_state.json`, `fired.json` —
whatever existed at backup time. Keep it private (mode 700/600), do not commit
it or paste its contents into chat.
