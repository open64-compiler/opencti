#!/bin/sh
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

usage() {
   printf 'Usage: inview view-tag command args ...\n' >&2
   exit 1
}

# Classic schedule callers put environment assignments before the executable.
is_assignment() {
   case "$1" in
      *=*) ;;
      *) return 1 ;;
   esac
   case ${1%%=*} in
      ''|[0-9]*|*[!a-zA-Z0-9_]*) return 1 ;;
   esac
   return 0
}

[ "$#" -ge 2 ] && [ -n "$2" ] || usage
view=$1
case "$view" in
   ''|-*) usage ;;
esac
shift

if is_assignment "$1"; then
   for argument do
      is_assignment "$argument" || break
   done
   if is_assignment "$argument" || [ -z "$argument" ]; then
      usage
   fi
   set -- env "$@"
fi

if [ -n "${CLEARCASE_ROOT:-}" ] && [ "$view" = "$(basename "$CLEARCASE_ROOT")" ]; then
   exec "$@"
fi

if [ -n "${CTI_CLEARTOOL:-}" ]; then
   cleartool=$CTI_CLEARTOOL
elif [ -x /usr/eclipse/bin/cleartool ]; then
   cleartool=/usr/eclipse/bin/cleartool
else
   cleartool=cleartool
fi
if ! command -v "$cleartool" >/dev/null 2>&1; then
   printf 'inview: cannot find ClearCase client %s\n' "$cleartool" >&2
   exit 127
fi

# ClearCase takes a shell command string. Quote every argument for /bin/sh.
command_line=exec
for argument do
   command_line="$command_line '"
   while [ "${argument#*\'}" != "$argument" ]; do
      command_line=$command_line${argument%%\'*}"'\\''"
      argument=${argument#*\'}
   done
   command_line=$command_line$argument"'"
done
SHELL=/bin/sh
export SHELL
exec "$cleartool" setview -exec "$command_line" "$view"
