#!/usr/local/bin/perl -w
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
#
# Pre-run hook for building auxiliary modules object files.
#
# Description:
# ------------
# Some regressions tests may require to be linked with additional
# object files containing some support functions for running the
# tests. This harness file has to be compiled with the same flavor of
# compiler that we use for the test itself (e.g.  same architecture,
# same data mode, etc). Rather than rely on precompiled copies of the
# harness object file, we build the harness object on the fly as part
# of this hook.
#
# Notes:
# ------
# Ideally for a single run (which includes many units)
# we would do a single compile of the harness source file, then 
# use the resulting object file for all remaining tests. With
# distributed tets execution, this is hard to arrange, however, 
# since we can potentially have all units in the run launched
# in parallel. We deal with this by compiling the harness
# for every unit. This is wasteful in that we incur multiple
# harness compiles, but it does have certain advantages-- if
# there are process problems with machine X, those problems
# will only be seen by units launched to machine X.
#

#
# Arguments:
# $1 - unit name (ex: Regression/bbopt)
# $2 - unit work dir (full path)
# $3 - file to append output to
#



#
# Imported Stuff
#
use strict;
use FindBin;
use File::Spec;
use lib "$FindBin::Bin/../drivers/lib";
use chopSrcExtension;
use extToCompiler;
use getEnvVar;
use cti_error;


#
# Command line arguments
@ARGV == 3 or error("bad command line options: missing options");
my ($unit, $workdir, $outfile) = @ARGV;
saveScriptName($0);
saveUnitName($unit);

my $auxdir = getEnvVar("TEST_AUXMODDIR");
exit 0 if $auxdir eq "";
error("TEST_AUXMODDIR must name a directory under Src: '$auxdir'")
  if File::Spec->file_name_is_absolute($auxdir);

my @components = File::Spec->splitdir(File::Spec->canonpath($auxdir));
error("TEST_AUXMODDIR must name a directory under Src: '$auxdir'")
  if grep { $_ eq ".." || $_ eq "." || $_ eq "" } @components;

my $srcdir = File::Spec->rel2abs(File::Spec->catdir(getEnvVar("CTI_GROUPS"), $unit, "Src", @components));
opendir(my $source, $srcdir) or error("Cannot read auxiliary source directory '$srcdir': $!");
my @modules = split " ", getEnvVar("TEST_AUXMODFILES");
if (!@modules) {
  @modules = sort grep { !/^\./ && -f File::Spec->catfile($srcdir, $_) } readdir($source);
}
closedir($source);

my $builddir = File::Spec->rel2abs(File::Spec->canonpath($workdir));
error("Cannot access auxiliary unit workspace '$builddir'") unless -d $builddir && !-l $builddir;
for my $component (@components) {
  $builddir = File::Spec->catdir($builddir, $component);
  error("Cannot build through linked auxiliary workspace directory '$builddir'") if -l $builddir;
  mkdir($builddir) or error("Cannot create auxiliary workspace directory '$builddir': $!")
    unless -d $builddir;
}

if (length($outfile)) {
  open(my $out, ">>", $outfile) or error("Cannot open auxiliary hook log '$outfile': $!");
  close($out) or error("Cannot close auxiliary hook log '$outfile': $!");
}

chdir($builddir) or error("Cannot enter auxiliary workspace directory '$builddir': $!");

my $mode = getEnvVar("DATA_MODE_FLAG");
my $optimization = getEnvVar("CTI_OPT_SIGN") . "O" . getEnvVar("OPT_LEVEL");
for my $module (@modules) {
  error("Expected an auxiliary source filename in '$srcdir', got '$module'")
    if $module =~ m{/} || $module eq "." || $module eq "..";
  my $input = File::Spec->catfile($srcdir, $module);
  error("Missing auxiliary source '$input'") unless -f $input;

  my $driver = extToCompiler($module);
  error("no extension -> FE mapping for auxiliary file $module") if $driver eq "";
  my $compiler = getEnvVar($driver);
  error("Missing compiler setting '$driver' for '$module'") unless length($compiler);
  my $options = getEnvVar($driver . "_OPTIONS");
  my $stem = chopSrcExtension($module);
  my $object = "$stem.o";
  my $diagnostics = "$stem.err";
  error("Auxiliary source name conflicts with a build artifact: '$module'")
    if $module eq $object || $module eq $diagnostics;
  for my $output ($module, $object, $diagnostics) {
    error("Auxiliary workspace entry already exists: '$builddir/$output'") if -e $output || -l $output;
  }

  symlink($input, $module) or error("Cannot link auxiliary source '$input': $!");
  # Compiler settings retain Classic's whitespace-separated command and flags.
  # The source and log operands are single arguments.
  my $command = 'set -C; exec $1 $2 $3 $4 "$5" -c > "$6" 2>&1';
  my $status = system("/bin/sh", "-c", $command, "buildAuxiliaryModules",
                      $compiler, $options, $mode, $optimization, "./$module", "./$diagnostics");
  error("Auxiliary build for '$module' failed (wait status $status). See '$builddir/$diagnostics'")
    if $status != 0;
  error("Auxiliary build did not produce '$builddir/$object'") unless -f $object;
}

exit 0;
