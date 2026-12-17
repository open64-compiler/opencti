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

set -u
OS=$(uname -s) && ARCH=$(uname -m) || {
   printf 'Cannot determine the operating system and architecture for %s\n' "$0" >&2
   exit 1
}

if [ "$OS" = "HP-UX" ]; then
   case "$ARCH" in
      ia64|x86_64) ;;
      *) ARCH=PA_RISC ;;
   esac
fi

worker=$0.$OS.$ARCH
if [ ! -f "$worker" ]; then
   printf 'No executable variant for %s/%s. Expected %s\n' "$OS" "$ARCH" "$worker" >&2
   exit 127
fi
if [ ! -x "$worker" ]; then
   printf 'Platform variant is not executable: %s\n' "$worker" >&2
   exit 126
fi
exec "$worker" "$@"
