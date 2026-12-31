#!/usr/bin/env bash
# Install one Playwright browser on a GitHub runner: scripts/install-browser.sh <browser>
# The runner's cloud mirror sometimes sends packages at a crawl. apt only leaves a mirror
# that stops, so one slow install could use up the whole job (#615).
set -u
browser=$1
tries=3
limit=90 # seconds; a normal install takes 20 to 40

for try in $(seq "$tries"); do
  timeout --kill-after=5s "${limit}s" npm exec -- playwright install --with-deps "$browser"
  status=$?
  [ "$status" -eq 0 ] && exit
  case $status in
    124 | 137) reason="was still running after ${limit}s, so it was stopped" ;;
    *) reason="failed with exit code $status" ;;
  esac
  echo "::warning title=Browser install::Try $try of $tries to install $browser $reason."

  # apt-get runs as root, so the timeout above can't stop it. The next try needs its lock.
  sudo pkill -x apt-get && sudo pidwait -x apt-get
  sudo pidwait -x dpkg # it finishes unpacking on its own
  sudo dpkg --configure -a
  # Leave out the cloud mirror, and use Ubuntu's own.
  sudo sed -i '/priority:1$/d' /etc/apt/apt-mirrors.txt
done

echo "::error title=Browser install failed::$browser could not be installed in $tries tries, so no tests ran. See the download speeds above, and https://status.canonical.com. Then run this job again."
exit 1
