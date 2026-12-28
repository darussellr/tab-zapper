#!/bin/bash
# Needs a Mac, and is meant for a throwaway one: installs Vivaldi, adds the script,
# and checks that Tab Zapper can really see its tabs.
set -eu
py=.venv/bin/python
app=mac/tab_zapper_mac.py
data="$HOME/Library/Application Support/Tab Zapper"
mkdir -p shots

brew install --cask vivaldi >/dev/null
xattr -dr com.apple.quarantine /Applications/Vivaldi.app   # nobody here to click "Open"
open -a /Applications/Vivaldi.app "https://example.com" && sleep 15
echo "--- should refuse while Vivaldi is open"
if $py $app --install-vivaldi-mod; then echo "it didn't refuse"; exit 1; fi
pkill -x Vivaldi
for _ in $(seq 20); do pgrep -x Vivaldi >/dev/null || break; sleep 1; done

echo "--- install"
fw="/Applications/Vivaldi.app/Contents/Frameworks/Vivaldi Framework.framework/Versions"
fingerprint() { (cd "$fw/$1/Resources/vivaldi" && find . -type f -print0 | sort -z | xargs -0 shasum | shasum); }
version=$(readlink "$fw/Current")
before=$(fingerprint "$version")
$py $app --install-vivaldi-mod
$py $app --start-at-login
sleep 3
open -a /Applications/Vivaldi.app "https://example.com"
sleep 5
open -a /Applications/Vivaldi.app "https://example.org"
open -a /Applications/Vivaldi.app "https://example.net"
for _ in $(seq 30); do
  $py $app --list | tee list.txt | grep -q "Example Domain" && break
  sleep 2
done
cat list.txt
$py $app --now
sleep 4
screencapture -x shots/6-desktop.png || true
cat "$data/tab_zapper.log"
grep -q "connected: yes" list.txt
grep -q "Example Domain" list.txt

echo "--- stop it"
$py $app --no-start-at-login
sleep 2
$py $app --list | grep "isn't running"
echo "--- close a real tab"
$py mac/tests/check_close.py
echo "--- take the script out"
pkill -x Vivaldi
for _ in $(seq 20); do pgrep -x Vivaldi >/dev/null || break; sleep 1; done
$py $app --remove-vivaldi-mod
# Vivaldi updates itself in the background, so compare the version we started with.
echo "started with $version, now has: $(ls "$fw" | tr '\n' ' ')"
if [ "$before" != "$(fingerprint "$version")" ]; then echo "Vivaldi's files weren't restored"; exit 1; fi
echo "Vivaldi's files are back to exactly how they were"
codesign --verify -vv /Applications/Vivaldi.app || true
