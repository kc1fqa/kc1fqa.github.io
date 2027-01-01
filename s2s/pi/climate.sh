#!/usr/bin/env bash
# Seed to Stash climate logger installer for a Raspberry Pi.
#   bash <(curl -fsSL https://kc1fqa.com/s2s/pi/climate.sh)
# Safe to run again: it updates the logger and keeps your logins and readings.
# Remove it:  bash <(curl -fsSL https://kc1fqa.com/s2s/pi/climate.sh) remove
set -euo pipefail
main() {
  local dir="${S2S_HOME:-$HOME/.seed-to-stash}" src="${S2S_SRC:-https://kc1fqa.com/s2s/pi}"
  local keys="https://github.com/kc1fqa/s2s-climate/settings/keys/new" tag="# seed-to-stash climate"
  if [ "$(id -u)" = 0 ] && [ -z "${S2S_TEST:-}" ]; then echo "Run this as your normal user, without sudo."; exit 1; fi
  if [ "${1:-}" = remove ]; then
    (crontab -l 2>/dev/null | grep -vF "$tag" || true) | crontab -
    rm -f "$dir/config.json" "$dir/state.json" "$dir/github_key" "$dir/github_key.pub"
    echo "Logger stopped and logins deleted. Your readings are still in $dir/climate.db"; exit 0
  fi
  echo; echo "Seed to Stash climate logger"; echo "============================"; echo
  local need=()
  command -v python3 >/dev/null || need+=(python3)
  command -v git >/dev/null || need+=(git)
  command -v ssh-keygen >/dev/null || need+=(openssh-client)
  command -v crontab >/dev/null || need+=(cron)
  if [ ${#need[@]} -gt 0 ]; then
    echo "Installing ${need[*]} (it may ask for your Pi password)..."
    sudo apt-get update -qq && sudo apt-get install -y -qq "${need[@]}"
  fi
  python3 -c 'import sys; sys.exit(sys.version_info < (3, 9))' || { echo "This needs Python 3.9 or newer. Update Raspberry Pi OS first."; exit 1; }
  mkdir -p "$dir"; chmod 700 "$dir"
  curl -fsSL "$src/climate.py" -o "$dir/climate.py.new"
  python3 -m py_compile "$dir/climate.py.new" && mv "$dir/climate.py.new" "$dir/climate.py"

  echo "Step 1 of 2: your logins. They stay on this Pi."; echo
  python3 "$dir/climate.py" setup

  echo; echo "Step 2 of 2: let this Pi send readings to your private s2s-climate repo."
  [ -f "$dir/github_key" ] || ssh-keygen -q -t ed25519 -N "" -C "seed-to-stash-pi" -f "$dir/github_key"
  if ! python3 "$dir/climate.py" push >/dev/null 2>&1; then
    echo; echo "1. Open this page and sign in to GitHub:"; echo "     $keys"
    echo "2. Title: Seed to Stash Pi"
    echo "3. Key: copy this whole line (select it, then Ctrl+Shift+C):"; echo
    cat "$dir/github_key.pub"; echo
    echo "4. Check \"Allow write access\", then click \"Add key\"."; echo
    [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ] && command -v xdg-open >/dev/null && (xdg-open "$keys" >/dev/null 2>&1 &) || true
    while true; do
      read -rp "Press Enter when it's added (or type skip to do it later): " a || a=skip
      [ "$a" = skip ] && { echo "OK. Readings are saved here until then. Run this command again to finish."; break; }
      local why
      if why=$(python3 "$dir/climate.py" push 2>&1); then echo "  Connected."; break; fi
      echo "  Not yet: $why"
      echo "  Check that the whole line was pasted and \"Allow write access\" is checked."
    done
  else echo "  Connected."; fi

  (crontab -l 2>/dev/null | grep -vF "$tag" || true
   echo "*/5 * * * * $(command -v python3) \"$dir/climate.py\" run > \"$dir/last.log\" 2>&1 $tag") | crontab -
  echo; echo "Done. It reads the tents every 5 minutes, and starts again by itself after a reboot."
  echo "To check on it any time:  python3 $dir/climate.py"; echo
}
main "$@"
