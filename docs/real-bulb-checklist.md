# Real-bulb test checklist (after updating the laptop)

Backup first as in `docs/update.md` — exact path, saved to a file so a new
terminal can find it:

```sh
BACKUP="$HOME/.config/lampyrid.bak-$(date +%Y%m%d-%H%M%S)"
echo "$BACKUP" > "$HOME/.config/lampyrid-backup-path"
chmod 600 "$HOME/.config/lampyrid-backup-path"
cp -a "$HOME/.config/lampyrid" "$BACKUP"
chmod 700 "$BACKUP"
ls -la "$BACKUP"                    # bulbs.json, profiles.json, ... must be listed
```

Keep test PINs at 4 digits: the old version's keypad only accepts 4-digit
PINs, so a PIN longer than 4 digits cannot be typed after rolling back
(see `docs/update.md`).

## Web app / keypad

- [ ] Profile picker loads; each profile's PIN can be entered on the keypad
  (4 to 8 digits, OK key; dots appear only for digits typed). If a PIN was set
  to fewer than 4 or more than 8 digits it cannot be typed on the keypad.
- [ ] Wrong PIN shows "Wrong PIN — try again"; 5 misses then a wait message
  ("Too many attempts — try again in Ns").
- [ ] Guest profile logs in without a PIN and shows no schedules.
- [ ] Turning a bulb on and off from the page works; schedules page loads and
  shows no schedule as invalid.

## Fades

- [ ] **Fade, then turn the light off:** start a fade-off (schedule or preset
  with ramp), then press Off for that bulb during the fade. It must stay off
  and the fade must stop.
- [ ] **Fade-off on a light already off:** record the bulb as off (turn it
  off), then trigger a fade-off schedule for it. It should just send Off — no
  brightness steps, no flash, and its remembered brightness must not change.
- [ ] **Fade-on:** start a fade-on and watch for a bright flash. It now sets
  1% brightness and the colour/white first and ramps up from 1% (no
  full-power "on" first); confirm there is no flash at the start and that
  the rise is smooth (about one step per second).
- [ ] **Turn on after a fade-off:** fade a bulb off from e.g. 80%, then turn it
  on normally. It should come back at the remembered brightness (80%), not 1%.
- [ ] **Address 0 (only if you agree):** run the isolated two-bulb test from
  `docs/address-0.md` — power off every bulb except one `spare` and the bulb to
  be named, do the colour probe first, and only then the address-write probe.

## Rollback

If anything is wrong, follow the rollback section of `docs/update.md`
(`systemctl --user stop`, `git switch main`, reinstall requirements with
`~/.local/bin/uv`, start), and use the guarded restore block there only if
you need the backed-up data files. Remember: a PIN longer than 4 digits
cannot be typed after rolling back.
