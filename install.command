#!/bin/sh
# macOS: double-click this file in Finder to install mole.
cd "$(dirname "$0")" || exit 1
sh ./install.sh
printf '\nPress Enter to close this window… '
read _
