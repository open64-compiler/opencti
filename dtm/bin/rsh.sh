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
if [ "$#" -lt 2 ]; then
   printf 'Usage: rsh.sh host command [argument ...]\n' >&2
   exit 2
fi
host=$1
shift
case "$host" in
   ''|-*|*[!a-zA-Z0-9_.@:%-]*)
      printf 'rsh.sh: invalid SSH destination: %s\n' "$host" >&2
      exit 2 ;;
esac
if [ -z "$1" ]; then
   printf 'rsh.sh: command is empty\n' >&2
   exit 2
fi

# OpenSSH sends one command line to the worker's login shell.
command_line=exec
for argument do
   command_line="$command_line '"
   while [ "${argument#*\'}" != "$argument" ]; do
      command_line=$command_line${argument%%\'*}"'\\''"
      argument=${argument#*\'}
   done
   command_line=$command_line$argument"'"
done
exec "${CTI_SSH:-ssh}" -n -- "$host" "$command_line"
