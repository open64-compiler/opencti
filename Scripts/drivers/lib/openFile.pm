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
package openFile;

use strict; 
#use warnings;
use Exporter ();
use vars qw( @ISA @EXPORT $VERSION );
@ISA = qw( Exporter );
@EXPORT = qw(&openFile);
$VERSION = "1.00";

use FindBin;
use lib "$FindBin::Bin/lib";
use cti_error;
use getEnvVar;

# Return a readable handle for either the original records or filepp output.
# Callers must check close so a failed preprocessor cannot leave usable records.
sub openFile
{
  my ($path) = @_;
  open(my $input, "<", $path) or error("openFile: can't open $path: $!");

  my $preprocess = 0;
  while (<$input>) {
    if (/^\s*%\s*if/) {
      $preprocess = 1;
      last;
    }
  }
  seek($input, 0, 0) or error("openFile: can't rewind $path: $!");
  return $input unless $preprocess;

  my $program = getEnvVar("CTI_HOME") . "/bin/filepp";
  my @options = ("-kc", "%", "-c", "-b");
  for my $name (qw(CTI_TARGET_COMPILER CTI_TARGET_OS CTI_TARGET_OS_RELEASE
                   CTI_TARGET_ARCH CTI_COMPILE_HOST_OS CTI_RUN_HOST_OS)) {
    push @options, "-D$name=$ENV{$name}" if defined $ENV{$name};
  }
  my $pid = open(my $output, "-|");
  defined($pid) or error("openFile: can't start filepp for $path: $!");
  if (!$pid) {
    # Keep stdin-based includes relative to the caller, as in Classic.
    open(STDIN, "<&", $input) or die "filepp: can't read $path: $!";
    exec { $program } $program, @options or die "filepp: can't execute $program: $!";
  }
  return $output;
}

1;
