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
package extToCompiler;

use strict;
#use warnings;
use Exporter ();
use vars qw( @ISA @EXPORT $VERSION );
@ISA = qw( Exporter );
@EXPORT = qw(&validSrcFileExtensions &extToCompiler &srcfileExtensionsForLangType);
$VERSION = "1.00";

use FindBin;
use lib "$FindBin::Bin/lib";
use getEnvVar;
use chopSrcExtension;
use cti_error;

# Use the same validated map for discovery, compilation, and comparison.
sub readMappings {
  my @mappings;
  for my $entry (split ' ', getRequiredEnvVar("EXT_TO_FE")) {
    error("can't parse entry $entry in EXT_TO_FE list") unless $entry =~ /\A(\w+):(\w+)\z/;
    push @mappings, [$1, $2];
  }
  return @mappings;
}

sub validSrcFileExtensions {
  return map { $_->[0] } readMappings();
}

# Prefer a mapped source extension and use TEST_LANG for unmapped sources.
sub extToCompiler {
  my ($source) = @_;
  my ($base, $extension) = splitSrcByExtension($source);
  if (defined($extension) && length($base)) {
    for my $mapping (readMappings()) {
      return $mapping->[1] if $extension eq $mapping->[0];
    }
  }
  return getEnvVar("TEST_LANG");
}

# Subroutine: srcfileExtensionsForLangType
#
# Usage: @ext_list = srcfileExtensionsForLangType();
#
# This helper routine examines the settings of the LANG_TYPE and EXT_TO_FE
# variables and returns a set of extensions corresponding to source files
# that should be processed for this test run (ex: "c", "cc", "C", "f90").
# For example, suppose that we have the following settings:
#
#         EXT_TO_FE="c:CC i:CXX q:CXX G:CXX f:FC f90:FC"
#         LANG_TYPE="CXX FORTRAN"
#
# For the settings above, this routine would return the list "i", "q",
# "G", "f", "f90". This would indicate to the caller that for this
# test run, any test case with these extensions should be processed.
# 
sub srcfileExtensionsForLangType
{
  my @mappings = readMappings();
  my $langtype_setting = getRequiredEnvVar("LANG_TYPE");
  my @ltlist = split ' ', $langtype_setting;

  verbose("srcfileExtensionsForLangType: LANG_TYPE is $langtype_setting");

  my @felist = ();
  my $lt_elem;
  for $lt_elem (@ltlist) {
    if ($lt_elem eq "ALL") {
      push @felist, "CC";
      push @felist, "CXX";
      push @felist, "FC";
    } elsif ($lt_elem eq "EXPLICIT") {
      # Do not look at any suffixes by default
    } elsif ($lt_elem eq "C") {
      push @felist, "CC";
    } elsif ($lt_elem eq "CXX") {
      push @felist, "CXX";
    } elsif ($lt_elem eq "FORTRAN") {
      push @felist, "FC";
    } elsif ($lt_elem eq "ASM") {
      push @felist, "ASM";
    } else {
    error("srcfileExtensionsForLangType: unknown value $lt_elem appearing in LANG_TYPE setting: valid values are 'ALL', 'EXPLICIT', 'C', 'CXX', 'FORTRAN', 'ASM'");
    }
  }

  my @extensions;
  for my $frontend (@felist) {
    push @extensions, map { $_->[0] } grep { $_->[1] eq $frontend } @mappings;
  }
  verbose("srcfileExtensionsForLangType: final return is " . join(" ", @extensions));
  return @extensions;
}

1;
