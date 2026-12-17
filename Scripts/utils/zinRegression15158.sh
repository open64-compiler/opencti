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

if [ "$#" -ne 1 ] || [ -z "$1" ]; then
    printf 'Usage: %s diagnostic-file\n' "$0" >&2
    exit 2
fi

diagnostics=$1
case "$diagnostics" in
    -*) diagnostics=./$diagnostics ;;
esac
status=0
grep -F 'LOOP WAS VECTORIZED' "$diagnostics" || status=$?
# An empty filtered stream is valid. The comparison decides its verdict.
case "$status" in
    0|1) exit 0 ;;
    *) exit "$status" ;;
esac
