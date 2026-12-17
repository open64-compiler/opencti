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
package generateUnitList;

use strict;
use Cwd qw(abs_path);
use FindBin;
use lib "$FindBin::Bin/./drivers/lib";
use getEnvVar;
use readTmConfigFile;
use recordTestResult;
use refineTestList qw(canonicalSelectionPath);


use Exporter ();
use vars qw( @ISA @EXPORT $VERSION );
@ISA = qw( Exporter );
@EXPORT = qw(&generateUnitList);
$VERSION = "1.00";


sub readChildren {
  my ($dir) = @_;
  my $config = (length($dir) ? $dir : ".") . "/tmconfig";
  my %settings = -f $config ? readTmConfigFile($config) : ();

  my $legacy = $dir;
  $legacy =~ s{/}{_}g;
  my $scope = $legacy;
  $scope =~ s/[^A-Za-z0-9_]/_/g;
  my $key = length($scope) ? $scope . "_CHILDREN" : "CHILDREN";
  my $legacy_key = length($legacy) ? $legacy . "_CHILDREN" : "CHILDREN";
  return split ' ', ($ENV{$key} // $ENV{$legacy_key} // $settings{"CHILDREN"} // "");
}

sub skippedSelection {
  my ($item, $skip) = @_;
  do {
    return 1 if $skip->{$item};
  } while ($item =~ s{/[^/]+\z}{});
  return 0;
}

# Flatten Classic group and unit selections in their historical order.
sub generateUnitList {
  my $cti_groups = getEnvVar("CTI_GROUPS");
  chdir($cti_groups) or die "can't change to $cti_groups: $!\n";

  my @selected = split ' ', getRequiredEnvVar("SELECTIONS");
  @selected = readChildren("") if @selected == 1 && $selected[0] eq ".all.";
  my %skip = map { $_ => 1 } grep { defined } map { canonicalSelectionPath($_) }
             split ' ', getEnvVar("SKIP_SELECTIONS");

  my @pending = map { [$_, {}] } @selected;
  my (%visited, @units);
  while (my $entry = pop @pending) {
    my ($raw, $ancestors) = @$entry;
    my $item = canonicalSelectionPath($raw);
    if (!defined($item)) {
      writeErrLog("Invalid unit or group selection: $raw");
      next;
    }
    next if $visited{$item}++ || skippedSelection($item, \%skip);

    if (!-d $item) {
      writeErrLog("Unknown unit or group: $item");
      next;
    }
    if (-d "$item/Src") {
      push @units, $item;
      next;
    }
    my $physical = abs_path($item);
    if (!defined($physical) || $ancestors->{$physical}) {
      writeErrLog("Cannot expand cyclic or unresolved Classic group: $item");
      next;
    }
    my %branch = (%$ancestors, $physical => 1);
    for my $child (reverse readChildren($item)) {
      my $name = canonicalSelectionPath($child);
      if (defined($name)) {
        push @pending, ["$item/$name", \%branch];
      } else {
        writeErrLog("Invalid CHILDREN entry for $item: $child");
      }
    }
  }
  return @units;
}

1;
