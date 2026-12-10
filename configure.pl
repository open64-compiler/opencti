#!/usr/bin/env perl
# Compatibility for deployments that still call perl configure.pl.
use strict;
use warnings;
use FindBin qw($RealBin);

exec 'python3', "$RealBin/configure.py", @ARGV;
die "Unable to start configure.py with python3: $!\n";
