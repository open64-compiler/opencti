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

use Cwd qw(abs_path getcwd);
use File::Basename qw(basename dirname);
use File::Find;
use File::Path;
use File::Spec;
use File::Temp qw(tempdir);

#-----------------------------------------------------------------------
# Link a source tree into a prepared workspace. Resolve only the selected
# root so a directory case can be an alias without traversing nested links.
sub treelink {
  my ($source, $destination) = @_;
  die "treelink: source and destination paths are required" unless $source && $destination;
  my $root = File::Spec->rel2abs($source);
  die "treelink: source path $source does not exist" unless -e $root;
  if (-d $root) {
    die "treelink: cannot read source directory $source" unless -r $root && -x $root;
    $root = abs_path($root) or die "treelink: cannot resolve source directory $source";
  }
  my $work = File::Spec->rel2abs($destination);
  find({no_chdir => 1, wanted => sub {
    my $entry = $File::Find::name;
    if ($entry ne $root && basename($entry) eq ".svn") {
      $File::Find::prune = 1;
      return;
    }
    my $target = $work . substr($entry, length($root));
    if (-d $entry && ! -l $entry) {
      return if -d $target && ! -l $target;
      if (-e $target || -l $target) {
        warn "treelink: cannot create directory $target: path already exists";
        $File::Find::prune = 1;
      } else {
        mkpath($target);
      }
    } elsif (-l $entry || -f $entry) {
      if (-e $target || -l $target) {
        warn "treelink: cannot create link $target: path already exists";
      } else {
        symlink($entry, $target) or warn "treelink: cannot link $target: $!";
      }
    }
  }}, $root);
}
#-----------------------------------------------------------------------

# Resolve a link's parent before moving the workspace. Keep its final
# component so that references to other links, including dangling ones,
# can be relocated along with their targets.
sub linkTargetPath {
  my ($link, $target) = @_;
  return $target if File::Spec->file_name_is_absolute($target);
  my $path = File::Spec->rel2abs($target, dirname($link));
  my $name = basename($path);
  return abs_path($path) if ($name eq "." || $name eq "..") && -d $path;
  my $parent = dirname($path);
  my @suffix = ($name);
  while (! -d $parent) {
    unshift @suffix, basename($parent);
    $parent = dirname($parent);
  }
  return File::Spec->catfile(abs_path($parent), @suffix);
}

sub relocatedEntryPath {
  my ($relative, $published, $staged, $moved) = @_;
  my ($entry) = split m{/}, $relative, 2;
  my $root = $moved->{$entry} ? $published : $staged;
  return "$root/$relative";
}

# Publish the flat workspace and keep colliding entries in staging.
# Determine both ends of every relative link from the actual moves.
sub relocateWorkspace {
  my ($workspace) = @_;
  return "cannot relocate $workspace: expected a working directory"
    unless -d $workspace && ! -l $workspace;
  opendir(my $entries, $workspace) or return "cannot read $workspace: $!";
  my @names = sort grep { $_ ne "." && $_ ne ".." } readdir($entries);
  closedir($entries);

  my $original = abs_path($workspace);
  my $published = getcwd();
  my %links;
  find({no_chdir => 1, wanted => sub {
    my $file = $File::Find::name;
    return unless -l $file;
    my $target = readlink($file);
    my $relative = substr($file, length($original) + 1);
    $links{$relative} = [$target, linkTargetPath($file, $target)] if defined $target;
  }}, $original);

  my $staging = eval { tempdir(".cti-relocate.XXXXXX", DIR => ".") };
  return "cannot stage $workspace: $@" unless defined $staging;

  my $from = "$staging/workspace";
  if (! rename($workspace, $from)) {
    my $message = "cannot stage $workspace: $!";
    rmdir($staging);
    return $message;
  }

  my (@warnings, %moved, %shared);
  for my $name (@names) {
    my $source = "$from/$name";
    my $destination = "./$name";
    if (-e $destination || -l $destination) {
      my $existing = readlink($destination);
      my $target = $links{$name} && $links{$name}[1];
      # Equal relative text from two directories can identify different
      # artifacts. Share only genuinely identical references outside the case.
      if (defined($existing) && defined($target) &&
          $target ne $original && index($target, "$original/") != 0 &&
          $target eq linkTargetPath("$published/$name", $existing) && unlink($source)) {
        $moved{$name} = $shared{$name} = 1;
      } else {
        push @warnings, "cannot relocate $name from $workspace: destination exists; retained at $source";
      }
    } elsif (rename($source, $destination)) {
      $moved{$name} = 1;
    } else {
      push @warnings, "cannot relocate $name from $workspace: $!; retained at $source";
    }
  }

  my $staged = File::Spec->rel2abs($from, $published);
  for my $relative (sort keys %links) {
    next if $shared{$relative};
    my ($target, $resolved) = @{$links{$relative}};
    next if File::Spec->file_name_is_absolute($target);
    my $link = relocatedEntryPath($relative, $published, $staged, \%moved);
    if ($resolved eq $original) {
      $resolved = index($link, "$staged/") == 0 ? $staged : $published;
    } elsif (index($resolved, "$original/") == 0) {
      my $entry = substr($resolved, length($original) + 1);
      $resolved = relocatedEntryPath($entry, $published, $staged, \%moved);
    }
    my $updated = File::Spec->abs2rel($resolved, dirname($link));
    next if $updated eq $target;
    my $replacement = "$staging/link";
    if (! symlink($updated, $replacement) || ! rename($replacement, $link)) {
      push @warnings, "cannot update relative link $link: $!";
      unlink($replacement);
    }
  }
  if (! @warnings && (! rmdir($from) || ! rmdir($staging))) {
    push @warnings, "cannot remove relocation staging directory $staging: $!";
  }
  return @warnings;
}

1;


