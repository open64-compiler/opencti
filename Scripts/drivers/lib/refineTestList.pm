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
package refineTestList;

use strict;
#use warnings;
use Exporter ();
use vars qw( @ISA @EXPORT $VERSION );
@ISA = qw( Exporter );
@EXPORT = qw(&refineTestList &filterTestList &canonicalSelectionPath);
$VERSION = "1.00";

use FindBin;
use File::Basename qw(dirname);
use File::Spec;
use lib "$FindBin::Bin/lib";
use getEnvVar;
use cti_error;
use invokeScript qw(readPythonOutput);

my $PYTHON_REFINER = File::Spec->rel2abs(File::Spec->catfile(dirname(__FILE__), "refine_test_list.py"));

# Unit, group, and qualified skip names are relative to CTI_GROUPS.
sub canonicalSelectionPath {
  my ($name) = @_;
  return undef if $name =~ m{\A/};
  my @parts = grep { length($_) && $_ ne "." } split m{/+}, $name;
  return undef if !@parts || grep { $_ eq ".." } @parts;
  return join "/", @parts;
}

# Private subroutine: apply_evar
#
# Usage: @new_test_list = apply_evar($var, <mode>, $unit, \@test_list);
#
# This routine refines a test list depending on the contents of an
# environment variable. If "mode" is set to "skip", then we skip any
# test listed in the env var. If "mode" is set to "include", then 
# we include only those tests listed in the environment variable.
#
sub apply_evar {
  my $var = shift;
  my $mode = shift;
  my $unit = shift;
  my $listref = shift;
  my @test_list = @$listref;

  my $var_contents = getEnvVar($var);
  if ($var_contents ne "") {
    my @arguments = ($mode, $unit, $var_contents, @test_list);
    my $converted;
    if (!grep { index($_, "\0") >= 0 || utf8::is_utf8($_) } @arguments) {
      $converted = readPythonOutput($PYTHON_REFINER, @arguments);
    }
    if (defined($converted) && ($converted eq "" || $converted =~ /\0\z/)) {
      my @pruned = split /\0/, $converted, -1;
      pop @pruned;
      my $tl = join " ", @pruned;
      verbose("after incorporating $var, test list is $tl");
      return @pruned;
    }

    # Older deployments and failed helpers retain the Classic selection.
    my @vlist = split ' ', $var_contents;
    my @pruned;
    if ($mode eq "skip") {
      my %skip = map { $_ => 1 } grep { defined } map { canonicalSelectionPath($_) } @vlist;
      @pruned = grep {
        my $path = canonicalSelectionPath("$unit/$_");
        !defined($path) || !$skip{$path}
      } @test_list;
    } else {
      my %include = map { $_ => 1 } @vlist;
      @pruned = grep { $include{$_} } @test_list;
    }
    my $tl = join " ", @pruned;
    verbose("after incorporating $var, test list is $tl");
    return @pruned;
  }
  return @test_list;
}

# Both drivers use exact TESTS names and apply qualified skips last.
sub filterTestList {
  my ($unit, $tests) = @_;
  my @included = apply_evar("TESTS", "include", $unit, $tests);
  return apply_evar("SKIP_SELECTIONS", "skip", $unit, \@included);
}

# Script callers also want a warning when an unfiltered unit is empty.
sub refineTestList {
  my ($unit, $tests) = @_;
  my @test_list = filterTestList($unit, $tests);

  # 
  # If test list is empty, something is probably wrong-- issue a
  # warning. Be conservative about the warning, however.
  #
  my $ntests = @test_list;
  if (! $ntests) {
    if (getEnvVar("SKIP_SELECTIONS") eq "" && 
	getEnvVar("TESTS") eq "" && 
	getEnvVar("LANG_TYPE") eq "ALL") {
      warning("no tests found in source dir");
    }
  }

  return @test_list;
}


1;

