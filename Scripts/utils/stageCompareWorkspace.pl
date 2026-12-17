# Copy the saved workspace for an alternate Classic comparison. Site
# comparators can use relative dependencies and create case-named sidecars.
use strict;
use warnings;
use Cwd qw(abs_path);
use File::Copy qw(copy);
use File::Basename qw(dirname);

my ($source, $destination) = @ARGV;
die "usage: stageCompareWorkspace.pl WORKSPACE DESTINATION\n" unless @ARGV == 2;
my $root = abs_path($source) or die "cannot resolve $source: $!\n";
mkdir($destination, 0700) or die "cannot create $destination: $!\n";
my $replay = dirname(abs_path($destination));

sub copyWorkspace {
  my ($from, $to, $ancestors, $top) = @_;
  my $physical = abs_path($from) or die "cannot resolve $from: $!\n";
  local $ancestors->{$physical} = 1;
  opendir(my $dir, $from) or die "cannot open $from: $!\n";
  for my $entry (readdir($dir)) {
    next if $entry eq "." || $entry eq "..";
    next if $top && $entry =~ /\A\.cti-compare(?:-work)?\./;
    my $path = "$from/$entry";
    my $copy = "$to/$entry";
    if (-d $path) {
      my $target = abs_path($path) or die "cannot resolve $path: $!\n";
      next if $ancestors->{$target} || $target eq $replay || index($target, "$replay/") == 0;
      # External directory links are not part of the saved case's workspace.
      next if -l $path && index($target, "$root/") != 0;
      mkdir($copy, 0700) or die "cannot create $copy: $!\n";
      copyWorkspace($path, $copy, $ancestors, 0);
    } elsif (-f $path) {
      # Copy dereferenced file bytes so writes cannot follow a saved link.
      my $mode = (stat($path))[2];
      copy($path, $copy) or die "cannot copy $path: $!\n";
      chmod(0600 | ($mode & 0111), $copy) or die "cannot set mode on $copy: $!\n";
    }
  }
  closedir($dir) or die "cannot close $from: $!\n";
}

copyWorkspace($root, $destination, {}, 1);
