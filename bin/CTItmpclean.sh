#!/bin/bash
# ====================================================================
#
# Copyright (C) 2011, Hewlett-Packard Development Company, L.P.
# All Rights Reserved.
#
# Open64 is free software; you can redistribute it and/or
# modify it under the terms of the GNU General Public License
# as published by the Free Software Foundation; either version 2
# of the License, or (at your option) any later version.
#
# Open64 is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program; if not, write to the Free Software
# Foundation, Inc., 51 Franklin Street, Fifth Floor, Boston,
# MA  02110-1301, USA.
#
# ====================================================================
#
# Sweep aged entries from host scratch while leaving Classic dTM in charge of
# its own work directories. A directory named dTM is excluded at every depth.
CLEANDIRS=(/tmp /var/tmp)
CLEANERR=.ctitmpcleanerr
CLEANMARKER=.ctitmpcleanmarker
DAYCUTOFF=7
remove=()

for option in "$@"; do
  case "$option" in
    -dryrun)
      remove=(echo)
      CLEANERR=${CLEANERR}.dryrun
      CLEANMARKER=${CLEANMARKER}.dryrun
      ;;
    -xmode) set -x ;;
    -cutoff=*) DAYCUTOFF=${option#-cutoff=} ;;
    -cleandir=*) CLEANDIRS=("${option#-cleandir=}") ;;
  esac
done

clean() (
  local dir=$1 dirlist candidate index
  local -a olddirs=()

  # A symlink as the cleanup root is outside the scope of the sweep.
  if [[ -L "$dir" || ! -d "$dir" ]]; then
    return 0
  fi
  cd -P -- "$dir" || return 1
  # Also protect an explicitly selected dTM root or a path under one.
  case "$PWD/" in
    */dTM/*) return 0 ;;
  esac

  dirlist=$(mktemp ./.ctitmpcleandirs.XXXXXXXXXX) || return 1
  trap 'rm -f -- "$dirlist"' EXIT
  rm -f -- "$CLEANERR" "$CLEANMARKER" || return 1
  # Create fresh logs without following an existing link.
  set -o noclobber
  exec 3> "$CLEANERR" || return 1

  # Collect old directories before deleting files changes their timestamps.
  # Pre-order traversal allows pruning; reversing the list gives child-first
  # removal. NUL delimiters preserve whitespace in directory names.
  find . \( -type d -o -type l \) -name dTM -prune -o \
    -type d ! -name . -mtime "+$DAYCUTOFF" -print0 >| "$dirlist" 2>&3 || return 1
  while IFS= read -r -d '' candidate; do
    olddirs+=("$candidate")
  done < "$dirlist"

  # Ordinary files and symlinks are eligible; sockets and dTM trees stay.
  find . \( -type d -o -type l \) -name dTM -prune -o \
    \( -type f -o -type l \) -mtime "+$DAYCUTOFF" \
    -exec "${remove[@]}" rm -f -- '{}' \; 2>&3 || return 1

  for ((index = ${#olddirs[@]} - 1; index >= 0; index--)); do
    "${remove[@]}" rmdir -- "${olddirs[index]}" 2>&3
  done

  printf 'cleaned at: %s\n' "$(date)" > "$CLEANMARKER" || return 1
  if (( ${#remove[@]} )); then
    printf 'Contents of %s/%s:\n' "$dir" "$CLEANERR"
    cat "$CLEANERR"
    printf 'Contents of %s/%s:\n' "$dir" "$CLEANMARKER"
    cat "$CLEANMARKER"
    rm -f -- "$CLEANERR" "$CLEANMARKER"
  fi
)

status=0
for directory in "${CLEANDIRS[@]}"; do
  clean "$directory" || status=1
done
exit "$status"
