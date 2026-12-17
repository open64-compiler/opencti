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
# Base error and output regression compare script. 
# 
# Command line parameters:
# $1 -- test name 
# $2 -- new error or output file to be compared against master
# $3 -- master error or output file
# $4 -- failure result if diff fails (e.g. DiffCcLdMsg)
#

use strict; 
use FindBin;
use lib "$FindBin::Bin/../../lib";
use Cwd qw(abs_path);
use File::Basename qw(dirname);
use File::Temp ();

#use warnings;

#---------------------------------------
#
# Command line args
#

# name of currently executing script
(my $me = $0) =~ s%.*/%%;

# test name
my $test = shift @ARGV || "";

# new error file
my $new_file = shift @ARGV || "";

# master error file
my $master_file = shift @ARGV || "";

# failure tag
my $fail_tag = shift @ARGV || "";

sub error {
  print STDERR "$me: ";
  print STDERR @_;
  print STDERR "\n";
  exit 1;
}

#
# Validate command line parameters
#
if ($test eq "" || $new_file eq "" || $master_file eq "" || $fail_tag eq "") {
  error("invalid parameter");
}
if (! -f $new_file) {
  error("can't access file $new_file");
}
if (!-r $master_file || (!-f $master_file && (abs_path($master_file) // "") ne "/dev/null")) {
  error("can't access master file $master_file");
}

my $destination = "$new_file.diff";
my @metadata = !-l $destination && -f $destination ? stat($destination) : ();
my $mode = @metadata ? ($metadata[2] & 0777) : (0666 & ~umask());
my $report = File::Temp->new(TEMPLATE => ".cti-diff.XXXXXX", DIR => dirname($destination));
my $staging = $report->filename;

my $pid = fork();
defined($pid) or error("can't start diff: $!");
if (!$pid) {
  open(STDOUT, ">&", $report) or die "can't redirect diff stdout: $!";
  open(STDERR, ">&", \*STDOUT) or die "can't redirect diff stderr: $!";
  my @operands = map { /^-/ ? "./$_" : $_ } ($new_file, $master_file);
  exec { "diff" } "diff", "-w", @operands or die "can't execute diff: $!";
}
waitpid($pid, 0) == $pid or error("can't wait for diff: $!");
my $status = $?;
close($report) or error("can't close $staging: $!");
chmod($mode, $staging) or error("can't set permissions on $staging: $!");
rename($staging, $destination) or error("can't publish $destination: $!");

if ($status == 256) {
  print "$fail_tag\n";
} elsif ($status != 0) {
  my $reason = $status & 127 ? "signal " . ($status & 127) : "status " . ($status >> 8);
  error("diff failed ($reason). See $destination");
}
exit 0;
