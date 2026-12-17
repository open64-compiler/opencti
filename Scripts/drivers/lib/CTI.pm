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
package CTI;

use File::Find;
use File::Path;
use File::Temp qw(tempdir);

#-----------------------------------------------------------------------
sub treelink # recursive symbolic link for all files in s_dir to t_dir
{ my @caller = caller;
  my $s_dir = shift or die("@caller" . ": treelink: Please specify a source directory !");
  my $t_dir = shift or die("@caller" . ": treelink: Please specify a target directory !");
  die("@caller" . ": treelink: $s_dir directory doesn\'t exist !") unless -e $s_dir;

  find sub
    { my $s = $File::Find::name;
      return if $s =~ m|/\.svn$| || $s =~ m|/\.svn/|;
      (my $t = $s) =~ s|$s_dir||;
      $t = "$t_dir${t}";
      if(-e $t)       { print STDERR "@caller" . ": treelink: $t already exist\n"; }
      elsif(-f || -l) { symlink $s, $t or warn("@caller" . ": treelink: Couldn\'t create $t link, $!"); } # it\'s a file or a link
      elsif(-d)       { mkpath $t or warn("@caller" . ": treelink: Couldn\'t create $t directory, $!"); } # it\'s a directory
    }, $s_dir;
}
#-----------------------------------------------------------------------

# Make the working name available for an artifact with that same name.
# Move entries by name, keeping any that could not be published in staging.
sub relocateWorkspace {
  my ($workspace) = @_;
  return "cannot relocate $workspace: expected a working directory"
    unless -d $workspace && ! -l $workspace;
  opendir(my $entries, $workspace) or return "cannot read $workspace: $!";
  my @names = sort grep { $_ ne "." && $_ ne ".." } readdir($entries);
  closedir($entries);

  my $staging = eval { tempdir(".cti-relocate.XXXXXX", DIR => ".") };
  return "cannot stage $workspace: $@" unless defined $staging;

  my $from = "$staging/workspace";
  if (! rename($workspace, $from)) {
    my $message = "cannot stage $workspace: $!";
    rmdir($staging);
    return $message;
  }

  my @warnings;
  for my $name (@names) {
    my $source = "$from/$name";
    my $destination = "./$name";
    if (-l $source && -l $destination && readlink($source) eq readlink($destination)) {
      unlink($source) or push @warnings, "cannot remove duplicate link $source: $!";
    } elsif (-e $destination || -l $destination) {
      push @warnings, "cannot relocate $name from $workspace: destination exists; retained at $source";
    } elsif (! rename($source, $destination)) {
      push @warnings, "cannot relocate $name from $workspace: $!; retained at $source";
    }
  }
  if (! @warnings) {
    if (! rmdir($from) || ! rmdir($staging)) {
      push @warnings, "cannot remove relocation staging directory $staging: $!";
    }
  }
  return @warnings;
}

1;


