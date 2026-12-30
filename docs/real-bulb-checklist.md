# Real-bulb test checklist (after updating the laptop)

Backup first (see `docs/update.md`):

```sh
cp -a ~/.config/lampyrid ~/.config/lampyrid.bak-$(date +%Y%m%d-%H%M%S)
chmod 700 ~/.config/lampyrid.bak-*
```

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
- [ ] **Fade-on:** start a fade-on and watch for a bright flash. The code
  sends power on before setting 1% brightness, so a brief flash at full
  brightness is possible; note whether it happens.
- [ ] **Turn on after a fade-off:** fade a bulb off from e.g. 80%, then turn it
  on normally. It should come back at the remembered brightness (80%), not 1%.
- [ ] **Address 0 (only if you agree):** run the isolated two-bulb test from
  `docs/address-0.md` — power off every bulb except one `spare` and the bulb to
  be named, do the colour probe first, and only then the address-write probe.

## Rollback

If anything is wrong, follow the rollback section of `docs/update.md`
(`systemctl --user stop`, `git switch main`, reinstall requirements, start).
