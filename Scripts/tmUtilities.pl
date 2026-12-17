#!/usr/local/bin/perl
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
use strict;
use FindBin;
use File::Basename qw(dirname);
use File::Temp ();
use lib dirname(__FILE__) . "/drivers/lib";
use invokeScript qw(readPythonOutput);
use lib "$FindBin::Bin/../lib";
use CTI_lib;

sub readPythonUtility
{
   return readPythonOutput(dirname(__FILE__) . "/tmUtilities.py", @_);
}

# TM -s asks the Python timing reader first, using the same configured log
# path as the original reader. Keep the historical fallback for Classic
# installations that have no Python or have yet to deploy the helper.
sub sortUnitsByDuration
{
   my @units = @_;
   return () unless @units;
   my $log = "$CTI_lib::DTM_HOME/log/" . CTI_lib::get_dtm_log();
   my $converted = readPythonUtility("sort-units", $log, @units);
   return split(/\n/, $converted) if defined($converted);

   require sortUnitList;
   return sortUnitList::sortUnitList(\@units);
}

##############################################################################
#
# FUNCTION: singleLine( $file )
#
# ARGUMENTS : $file - source text file to be strait lined
#
# DESCRIPTION:
#
#     Return the contents of the file in a single line
#
##############################################################################
sub singleLine
{
   my $file = shift;
   my $converted = readPythonUtility("single-line", $file);
   return $converted if defined($converted);

   my @result;
   open(INP, "<$file") || die("can't open $file");
   while (<INP>) {
      # filter out blank or comment lines
      next if (/^\s+$/ || /^\s*#/);
      chomp;
      push @result, $_;
   }
   close INP;
   return "@result";
}

##############################################################################
#
# FUNCTION: countTotalTests( $workdir )
#
# ARGUMENTS : $workdir - work dir
#
# DESCRIPTION:
#
#     Count the total number of tests under the work dir's msg dir
#
##############################################################################
sub countEnumerationRecords
{
   my ($workdir) = @_;
   my $messages = "$workdir/TMmsgs";
   opendir(my $directory, $messages) or return 0;
   my @files = grep { /\Aenumfile\./ } readdir($directory);
   closedir($directory);

   my $count = 0;
   for my $name (@files) {
      my $path = "$messages/$name";
      return 0 unless -f $path;
      open(my $file, "<:raw", $path) or return 0;
      while (1) {
         my $bytes = read($file, my $block, 65536);
         return 0 unless defined $bytes;
         last unless $bytes;
         $count += $block =~ tr/\n/\n/;
      }
      close($file) or return 0;
   }
   return $count;
}

sub countTotalTests
{
   my $workdir = shift;
   my $testCount = readPythonUtility("count-tests", $workdir);
   $testCount = countEnumerationRecords($workdir) unless defined $testCount;
   return $testCount if ($testCount);
   print "No test found in the selections, Please double check" .
         " your settings to SELECTIONS\n";
   exit 1;
}

##############################################################################
#
# FUNCTION: loadOptions( $optfile )
#
# ARGUMENTS : $optfile - source options file, in ksh format
#
# DESCRIPTION:
#
#     Load the options from the ksh options file into %ENV hash.
#
##############################################################################
sub loadOptions
{
   my $optfile = shift;
   my $temp = File::Temp->newdir("cti-options-XXXXXXXX", TMPDIR => 1);
   my $envfile = $temp->dirname . "/environment";
   my $program = "$CTI_lib::CTI_HOME/Scripts/saveOpt2Env";
   my $status = system {$program} $program, "--null", $^X, $optfile, $envfile;
   die "Cannot execute $program: $!\n" if $status == -1;
   die "Options loader for '$optfile' was killed by signal " . ($status & 127) . "\n" if $status & 127;
   die "Options loader for '$optfile' exited with status " . ($status >> 8) . "\n" if $status;
   die "Options loader for '$optfile' produced no environment\n" unless -s $envfile;
   restoreExportedEnv($envfile);
}

##############################################################################
#
# FUNCTION: removeEmptyDirs( $root )
#
# ARGUMENTS : $root - path to root directory
#
# DESCRIPTION:
#
#     Remove all the empty subdirectories under $root.
#     Return 1 if $root is removed.     
#
##############################################################################
sub removeEmptyDirs {
  my $root = shift;

  local (*DIR);
  if (! opendir(DIR, $root)) {
    warn "Unable to open dir: $root";
    return;
  }
  my @files = readdir(DIR);
  close DIR;
  
  my $hasFiles = 0;
  foreach my $file (@files) {
    next if ($file eq '.' || $file eq '..');
    my $dir = "$root/$file";
    next if (! -l $dir && -d $dir && removeEmptyDirs($dir)); # removed
    $hasFiles = 1;
  }

  return 0 if ($hasFiles);
  rmdir $root || warn "Unable to delete dir: $root";
  return 1;
}

##############################################################################
#
# FUNCTION: saveEnv()
#
# ARGUMENTS : ARG1 - target file for current environment
#
# DESCRIPTION:
#
#     Saves the current environment into the provided file in the
#     format:
#             VARIABLE=VALUE
#
##############################################################################
my %unsavedList = ( '_' => 1, 'CLEARCASE_ROOT' => 1, 'PS1' => 1 );

sub saveEnv {
  my $envFile = $_[0];
  open(FILE,">$envFile") || die "Unable to open file $envFile: $@";
  while (my ($env, $val) = each %ENV) {
     next if (defined $unsavedList{$env});
     print FILE "export $env=\"$val\"\n";
  }
  close FILE;
}

##############################################################################
#
# FUNCTION: restoreExportedEnv( $envFile )
#
# ARGUMENTS : $envFile - source file from which to update the environment
#
# DESCRIPTION:
#
#    Sets the environment variables from the specified file or in the
#    %unsavedList (except for '_'). 
#
#    Only loadOptions() reads this NUL-separated snapshot. Classic dTM's
#    restoreEnv() reads its own separately generated environment file.
#
##############################################################################
sub restoreExportedEnv {
  my $envFile = $_[0];
  my %newENV;

  # keep the unsaved env. vars (other than '_') to %newENV
  foreach my $env (keys %unsavedList) {
    $newENV{$env} = $ENV{$env} if ($env ne '_' && defined $ENV{$env});
  } 

  # restore from the env file
  open(my $file, "<:raw", $envFile) or die "Unable to open file $envFile: $!";
  local $/ = "\0";
  while (my $record = <$file>) {
    chomp $record or die "Incomplete environment record in $envFile";
    next unless $record =~ /\A(\w+)=(.*)\z/s;
    $newENV{$1} = $2 if $1 ne '_';
  }
  close($file) or die "Unable to close file $envFile: $!";

  # overwrite the current %ENV. This way the ones that are not shown up
  # in an options file will be removed from the %ENV.
  #%ENV = %newENV; # This crashes perl on Windows (cygwin)
  for my $key (keys %ENV) {
     delete $ENV{$key};
  }

  for my $name (keys %newENV)
   {
    $ENV{$name} = $newENV{$name};
   }
}

1;
