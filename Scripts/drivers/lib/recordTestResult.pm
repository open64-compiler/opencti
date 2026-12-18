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
package recordTestResult;

use strict;
#use warnings;
use Exporter ();
use vars qw( @ISA @EXPORT $VERSION );
@ISA = qw( Exporter );
@EXPORT = qw(&readTestResultTypes &recordUnitResult &recordTestResult &readAndRecordTestResult &generateLogHeader &processUnitResult &generateLog &writeErrLog &appendErrLogToLog &readResultFilesIntoHash &rebuildSavedLog &setUnitList &saveUnitList &restoreUnitList);
$VERSION = "2.00";

use Fcntl qw(O_CREAT O_EXCL O_WRONLY);
use File::Basename;
use File::Spec;
use File::Temp ();
use Sys::Hostname;
use FindBin;
use lib "$FindBin::Bin/lib";
use readTmConfigFile;
use getEnvVar ();
use cti_error;

##################################################################################
#
# Subroutine: readTestResultTypes
#
# Usage:  readTestResultTypes();
#
# This routine reads TestResultTypes.conf file and puts the contents into both
# %resultTypes and @resultTypes, which are used in other functions in this package.
#
##################################################################################
my %resultTypes;
my @resultTypes;
 
sub readTestResultTypes
{
  # to prevent reread and to speed up
  return if (%resultTypes);
 
  my $res = getEnvVar::getEnvVar("CTI_HOME") . "/conf/TestResultTypes.conf";

  local(*FILE);
  open (FILE, "<$res") or cti_error::error("readTestResultTypes: can't open $res");
  while (<FILE>) {
    # ignore comments and blank lines
    next if (/^\s*\#/ || /^\s*$/); 
    
    chomp;
    my @fields = split /@/;
    my $errtype = shift @fields;
    push @resultTypes, $errtype;
    if (defined($resultTypes{$errtype})) {
      cti_error::error("readTestResultTypes: $res malformed " .
                  "-- duplicate definition of $errtype");
    }
    $resultTypes{$errtype} = \@fields;
  }
  close FILE;
}

##################################################################################
# 
# The information flow for test result processing is shown below.
#
# 1) When a single test finishs, the metadriver or unit driver invokes
#    readAndRecordTestResult() or recordTestResult() to record a single test
#    result into the unit result file (resilt.$uid).
#
# 2) When a unit finishes, runTM() invokes processUnitResult(), to get the
#    unit result appended to %testResult hash and genenate a partial log.
#
# 3) if CTI_USE_RESULT_FILE is not set to true, processUnitResult() itself
#    invokes appendUnitToResult() or appendCanceledUnitToResult() to get 
#    the unit test result into the %testResult hash; and then generate 
#    (partial) log by invoking generateLog().
#
# 4) if CTI_USE_RESULT_FILE is set to true, generateLog() invokes
#    appendUnitToResult() or appendCanceledUnitToResult() to get all test
#    result into the %testResult hash; and then generate (partial) log.
#    
# 
#    readAndRecordTestResult(), recordTestResult() or recordUnitResult()
#                     |
#                     |
#                     V
#    unit result file ($TestWorkDir/TMmsgs/result.$uid)
#         |    
#         |   unit enumfile ($TestWorkDir/TMmsgs/enumfile.$uid) 
#         |      /     \
#         |     /       \   unit cancelfile ($TestWorkDir/TMmsgs/dtm_cancel.$uid)
#         |    /         \           |
#         |   /           \          |
#         V  V             V         V
#   appendUnitToResult()  appendCanceledUnitToResult()
#             |             /
#             |            /
#             |           /
#             V          V
#           %testResult hash
#                |
#                V
#           generateLog()
#                |
#                V
#           log file ($ENV{'LOG'}) (accumulated partial log)
#
##################################################################################
#
# Subroutine: recordUnitResult
#
# Usage: recordUnitResult($unit, $testresult)
#
# For a unit, record its $testresult to the unit result file, specified by
# CTI_MSGS_FILE. It is called from metadriver to record some kinds of process
# error.
#
##################################################################################
sub recordUnitResult
{
  my $unit = shift;
  my $res = shift;
  chop $res if $res =~ /\r$/; # In Windows, we need to remove ctrl-M
  cti_error::verbose("recordUnitResult: recording result of $res for unit $unit");

  # Check to make sure that the specified result is legal.
  readTestResultTypes() unless %resultTypes;
  if (! defined( $resultTypes{$res} )) {
    cti_error::error("recordUnitResult: illegal test result $res specified");
  }

  # write the unit test result string to the messages file.
  my $file = getEnvVar::getRequiredEnvVar("CTI_MSGS_FILE");
  local (*FILE);
  open (FILE, ">$file") or cti_error::error("recordUnitResult: can't open $file");
  print FILE "UNIT $unit $res\n";
  close FILE;
}

##################################################################################
#
# Subroutine: recordTestResult
#
# Usage: recordTestResult($test, $testresult)
#
# For $test, record $testresult to the unit result file, specified by CTI_MSGS_FILE.
# It is called directly in metadriver and indirectly from unit drivers via 
# readAndRecordTestResult().
#
##################################################################################
sub recordTestResult
{
  my $test = shift;
  my $res = shift;
  chop $res if $res =~ /\r$/; # In Windows, we need to remove ctrl-M
  cti_error::verbose("recordTestResult: recording result of $res for test $test");

  # Check to make sure that the specified result is legal.
  readTestResultTypes() unless %resultTypes;
  if (! defined( $resultTypes{$res} )) {
    cti_error::error("recordTestResult: illegal test result $res specified");
  }

  # Append test string to the messages file.
  my $file = getEnvVar::getRequiredEnvVar("CTI_MSGS_FILE");
  local (*FILE);
  open (FILE, ">>$file") or cti_error::error("recordTestResult: can't open $file");
  print FILE "$test $res\n";
  close FILE;
}

##################################################################################
#
# Subroutine: readAndRecordTestResult
#
# Usage: readAndRecordTestResult($test, $testbase)
#
# get the test result from $testbase.result file and record it into
# the unit result file via recordTestResult(). The function is called
# from the unit drivers when a test run finishs.
#
##################################################################################
sub readAndRecordTestResult
{
  my ($test, $testbase) = @_;
  my $path = "./$testbase.result";
  my $result = "DriverInternalError";
  readTestResultTypes() unless %resultTypes;

  if (-f $path && open(my $input, "<", $path)) {
    my $saved = <$input>;
    close($input);
    if (defined($saved)) {
      $saved =~ s/\r?\n\z//;
      $saved =~ s/\r\z//;
    }
    if (defined($saved) && exists($resultTypes{$saved})) {
      $result = $saved;
    } else {
      cti_error::warning("invalid or empty saved result $path for $test");
    }
  } else {
    cti_error::warning("can't read saved result $path for $test");
  }

  recordTestResult($test, $result);
  return $result;
}

##################################################################################
#
# The following variables are used to manipulate the (partial and accumulated) result.
#
##################################################################################
my $unitList;
my %testResult = ();   # the whole (actually accumulated) test result
my $testFinished = 0;  # the number of tests in %testResult
my $testFailed = 0;    # the number of failed tests in %testResult

# Read a worker result as either a unit verdict or per-case verdicts.
sub readUnitResults
{
   my ($unitresult) = @_;
   my %runtest;
   my $unitResult;
   open(my $results, "<", $unitresult) or die "can't open $unitresult: $!";
   my $first = <$results>;
   if (defined($first) && $first =~ /^UNIT\s+(\S+)\s+(\S+)/) {
      $unitResult = $2;
   } else {
      my $line = $first;
      while (defined($line)) {
         $runtest{$1} = $2 if $line =~ /^(\S+)\s+(\S+)/;
         $line = <$results>;
      }
   }
   close($results);
   return ($unitResult, \%runtest);
}

# Reconcile a selected unit with its enumeration. Unreported cases in a
# completed unit are Missing, while a live unit can still report them later.
sub appendUnitResults
{
   my ($enumfile, $resultfile, $cancelled, $completed) = @_;
   my $reportPass = ($ENV{'CTI_REPORT_PASSES'} || '') eq 'true';
   readTestResultTypes() unless %resultTypes;
   my ($unitResult, $runtest) = $cancelled ? ("Cancelled", {})
                              : defined($resultfile) ? readUnitResults($resultfile) : (undef, {});

   my ($tests, $pending) = (0, 0);
   open(my $enumeration, "<", $enumfile) or die "can't open $enumfile: $!";
   while (<$enumeration>) {
      next unless /^(\S+)/;
      my $test = $1;
      ++$tests;
      my $result = $unitResult // $runtest->{$test};
      if (!defined($result) && !$completed) {
         ++$pending;
         next;
      }
      $result //= "Missing";
      $result = "DriverInternalError" unless exists $resultTypes{$result};
      ++$testFinished;
      next if $result eq "SuccessExec" && !$reportPass;
      ++$testFailed if $result ne "SuccessExec";
      push @{$testResult{$result}}, $test;
   }
   close($enumeration) or die "can't close $enumfile: $!";
   return ($tests, $pending);
}

# TMUnits is authoritative. A saved unit without enumeration prevents a
# reliable report, while unrelated files cannot add units to this campaign.
sub readResultFilesIntoHash
{
   my ($rebuilding, $campaignFinished) = @_;
   $unitList || restoreUnitList();
   my $messages = "$ENV{'TEST_WORK_DIR'}/TMmsgs";
   my ($tests, $remaining, $available) = (0, 0, 0);
   for my $id (1 .. @$unitList) {
      my $result = "$messages/result.$id";
      my $hasResult = -f $result;
      my $cancelled = -f "$messages/dtm_cancel.$id";
      my $completed = $campaignFinished || -f "$messages/unit_finished.$id";
      my $hasStatus = $completed || $cancelled || $hasResult;
      next unless $rebuilding || $hasStatus;

      my $enumeration = "$messages/enumfile.$id";
      if (!-f $enumeration) {
         die "Missing enumeration for unit $id ($unitList->[$id - 1]): $enumeration\n" if $rebuilding;
         next;
      }
      my ($count, $pending) = appendUnitResults(
         $enumeration, $hasResult ? $result : undef, $cancelled, $completed);
      $tests += $count;
      ++$available if $hasStatus;
      ++$remaining if !$hasStatus || $pending;
   }
   return ($tests, $remaining, $available);
}

# Older campaigns have no per-unit completion files. A retained report
# with the same campaign header and a final footer establishes completion.
sub savedLogFinished
{
   my ($path, $workdir) = @_;
   return 0 unless defined($path) && -f $path && open(my $log, "<", $path);
   open(my $header, "<", "$workdir/log.header") or return 0;
   while (my $expected = <$header>) {
      my $actual = <$log>;
      return 0 if !defined($actual) || $actual ne $expected;
   }
   return 0 unless tell($header) > 0;
   my $size = -s $log;
   seek($log, $size > 1024 ? $size - 1024 : 0, 0) or return 0;
   my $tail;
   return read($log, $tail, 1024) && $tail =~ /^# End Time was [^\r\n]+\r?\n\z/m;
}

sub rebuildSavedLog
{
   my ($priorLog) = @_;
   my $workdir = $ENV{'TEST_WORK_DIR'};
   restoreUnitList();
   my ($tests, $remaining, $available) = readResultFilesIntoHash(1, savedLogFinished($priorLog, $workdir));
   die "No unit results under $workdir/TMmsgs\n" unless $available;
   $ENV{'CTI_TOTAL_UNITS'} = scalar(@$unitList);
   $ENV{'CTI_TOTAL_TESTS'} = $tests;
   publishLog($remaining);
}

##################################################################################
#
# When a unit finishs, the function is called from runTM(). A unit run
# could end up with one of three cases:
# 
# 1) If a unit was canceled by dTM, we should see a file named 
#    dtm_cancel.$tid under msg dir; or
#
# 2) if it was working properly, we have a valid result.$tid file under
#    msg dir; otherwise
#
# 3) there is a process problem. 
#
# By calling appendUnitResults(), the
# function accumulates the finished unit result into hash %testResult. 
# Then it uses the contents in the hash to generate the partial log
# via generateLog().
# 
# By default, we don't set CTI_USE_RESULT_FILE, this means that we accumulate
# test results in the hash when a unit finishs its run. This will speed up
# the log file generation, by removing read operations to the result files.
#
# Set CTI_USE_RESULT_FILE to true if there are a fairly large number of
# tests that takes a huge chunk of memory for the hash %testResult; or
# you want to generate a log file using another tool: genTestLog, while the
# test is running.
#
##################################################################################
sub processUnitResult
{
  my $unit = shift;
  my $tid = shift;
  my $taskCount = shift;

  my $TestWorkDir = $ENV{'TEST_WORK_DIR'};
  my $unitresult = "$TestWorkDir/TMmsgs/result.$tid";
  my $cancelfile = "$TestWorkDir/TMmsgs/dtm_cancel.$tid";
  my $enumfile   = "$TestWorkDir/TMmsgs/enumfile.$tid";
  my $dTMcmdline = "$TestWorkDir/TMmsgs/dTMcmdline.$tid";
  my $warnfile =   "$TestWorkDir/TMmsgs/result.$tid.Warnings";
  my $errfile =    "$TestWorkDir/TMmsgs/result.$tid.Errors";
  
  # $cancelfile and $unitresult are NFS files, and requires some time
  # propagate to the dTM client machine. We try 3 times in 3 seconds.
  my $rCount = 3;
  while ($rCount-- && ! -f $cancelfile && ! -f $unitresult ) { sleep(1); }
  # The TM client receives completion separately from the worker's case
  # stream. Persist it in the campaign so standalone reports can recover it.
  my $finished = "$TestWorkDir/TMmsgs/unit_finished.$tid";
  if (!-f $finished) {
     sysopen(my $marker, $finished, O_WRONLY | O_CREAT | O_EXCL) or die "can't create $finished: $!";
     close($marker) or die "can't close $finished: $!";
  }

  if (! -f $cancelfile && ! -f $unitresult ) {
     my $emsg;
     if (! -e $enumfile) {
        $emsg = "PROCESS ERROR: neither $cancelfile file nor $unitresult file"
	. " found. Something was wrong while running $unit\n";
        } elsif (-s $enumfile) {
        $emsg = "WARNING: Finished unit $unit did not report results for its selected tests\n";
     } else {
        $emsg = "WARNING : Running empty unit or all the tests are skipped in $unit\n";
        }
    print $emsg;
    if (-f $dTMcmdline && open(CMDF, "<$dTMcmdline")) {
      my $cmdline = <CMDF>;
      close(CMDF);
      print "To reproduce the error, use the following command from the dTM server:\n";
      print "$cmdline\n\n";
    }
    writeErrLog($emsg);
  }

  # Look for errors/warnings and append them to error log.
  if (-f $errfile) {
    writeFileToErrLog($errfile);
  }
  if (-f $warnfile) {
    writeFileToErrLog($warnfile);
  }

  my $useresultfile = $ENV{'CTI_USE_RESULT_FILE'} || '';
  $useresultfile = '' unless ($useresultfile eq 'true');
  if (!$useresultfile && -f $enumfile) {
    appendUnitResults($enumfile, -f $unitresult ? $unitresult : undef, -f $cancelfile, 1);
  }
  generateLog($taskCount);
}

##################################################################################
#
# function setUnitList(\@unitlist)
#   pass the unit list down to this module, and set $unitList
#
##################################################################################
sub setUnitList
{
   $unitList = shift;
}
sub saveUnitList
{
   my $unitFile = "$ENV{'TEST_WORK_DIR'}/TMUnits";
   local(*UNIT);
   open(UNIT, ">$unitFile") || die "Error: cannot open file $unitFile\n";
   my $id = 1;
   foreach (@$unitList) {
      print UNIT "$id  $_\n";
      ++$id;
   }
   close(UNIT);
}
sub restoreUnitList
{
   my $unitFile = "$ENV{'TEST_WORK_DIR'}/TMUnits";
   open(my $units, "<", $unitFile) or die "can't open $unitFile: $!\n";
   my @uList;
   while (<$units>) {
      my $expected = @uList + 1;
      die "Invalid TMUnits entry $expected in $unitFile\n"
         unless /\A([1-9][0-9]*)[ \t]+(\S+)[ \t]*\r?\n?\z/ && $1 eq $expected;
      push @uList, $2;
   }
   close($units) or die "can't close $unitFile: $!\n";
   die "No campaign units in $unitFile\n" unless @uList;
   $unitList = \@uList;
   return 1;
}

##################################################################################
#
# function generateLog($remainingUnits)
#
# It is called by processUnitResult() once a unit finishs its run. It
# generates the (partial) log file, specified by env. var. LOG, from %testResult.
# Note that the partial log and the whole test log share the same function.
#
##################################################################################
sub generateLog
{
   my ($remainingUnits) = @_;
   $unitList || restoreUnitList();
   readResultFilesIntoHash() if ($ENV{'CTI_USE_RESULT_FILE'} || '') eq 'true';
   publishLog($remainingUnits);
}

sub publishLog
{
   my ($remainingUnits) = @_;
   my $workdir = $ENV{'TEST_WORK_DIR'};
   my $totalUnits = $ENV{'CTI_TOTAL_UNITS'};
   my $Log = File::Spec->rel2abs($ENV{'LOG'});
   my $logheader = "$workdir/log.header";
   my $reportPass = $ENV{'CTI_REPORT_PASSES'} || '';
   $reportPass = '' unless ($reportPass eq 'true');
   my $useresultfile = $ENV{'CTI_USE_RESULT_FILE'} || '';
   $useresultfile = '' unless ($useresultfile eq 'true');

   readTestResultTypes() unless %resultTypes;
   # Publish a complete summary and keep the previous one on any failure.
   open(SRC, "<", $logheader) or die "can't open $logheader: $!";
   my @mode = !-l $Log && -f $Log ? stat($Log) : ();
   my $permissions = @mode ? ($mode[2] & 0777) : (0666 & ~umask());
   my $summary = File::Temp->new(TEMPLATE => ".cti-summary.XXXXXX", DIR => dirname($Log));
   while (<SRC>) {  print {$summary} $_;  }
   close(SRC);

   #
   # append process error message to the log file
   # 
   my $errlog = "$workdir/log.errmsg";
   if (-s $errlog) {
      local(*ERR);
      if (open(ERR, "<$errlog")) {
	while (<ERR>) {  print {$summary} $_;  }
	close(ERR);
	print {$summary} "\n";
      } else {
	print STDERR "CTI: Can't open file: $errlog";
      }
   }

   my $testTotal = $ENV{'CTI_TOTAL_TESTS'};
   if (($remainingUnits == 0) && ($testTotal != $testFinished)) {
     print {$summary} "# Something is WRONG! Some of the tests did not run.\n";
     $testFailed = $testFailed + ($testTotal - $testFinished);
     $testFinished = $testTotal;
   }
   my $running = $testTotal - $testFinished;
   my $succ = $testFinished - $testFailed;
   print {$summary} "# TOTAL TESTS=$testTotal,  PASS=$succ,  FAIL=$testFailed,  RUNNING=$running\n";

   if ($testFinished == 0 && $totalUnits != $remainingUnits) {
     print {$summary} "# Something is WRONG! None of the tests ran.\n";
   } else {
     foreach my $err (@resultTypes) {
       # skip passed if CTI_REPORT_PASSES set to true
       next if ($err eq "SuccessExec" && ! $reportPass);
     
       # skip if there is no this type of errors
       next unless (defined $testResult{$err});

       my @errlist = sort(@{$testResult{$err}});
       my $msg = $resultTypes{$err}->[0];
       my $nfail = @errlist;
       print {$summary} "\n";
       print {$summary} "#_________________________________________________________\n";
       print {$summary} "#  $msg \n";
       print {$summary} "#_________________________________________________________\n";
       print {$summary} "# Total Number of $msg = $nfail\n";
       foreach my $test (@errlist) {  print {$summary} "$test\n";  }
     }
   }

   #
   # Read the current hook reports, ordered by unit and phase.
   my $messages = "$workdir/TMmsgs";
   opendir(my $directory, $messages) or die "can't open $messages: $!";
   my @reports;
   for my $file (readdir($directory)) {
      next unless $file =~ /\Arun\.([1-9][0-9]*)\.(Pre|Post)\z/i;
      my ($id, $phase) = ($1, lc($2));
      next if $id > @$unitList || !-f "$messages/$file";
      push @reports, [$unitList->[$id - 1], $phase eq 'pre' ? 0 : 1, $file];
   }
   closedir($directory);
   for my $report (sort {
      $a->[0] cmp $b->[0] || $a->[1] <=> $b->[1] || $a->[2] cmp $b->[2]
   } @reports) {
      open(SRC, "<", "$messages/$report->[2]") or next;
      while (<SRC>) { print {$summary} $_; }
      close(SRC);
   }

   # generate the last line of the log file
   chdir $workdir;
   my $start_time = $ENV{'CTI_START_TIME'};
   my $current_time = time();
   my $abs_time_taken = $current_time - $start_time;
   my $time_taken = sprintf "%02d:%02d:%02d", int($abs_time_taken / 3600) , int(($abs_time_taken % 3600 ) / 60 ), $abs_time_taken % 60;
   print {$summary} "\n# TIME_TAKEN --> $time_taken [$current_time - $start_time]\n";

   my $time = localtime($current_time);
   if ($remainingUnits) {
      if ($remainingUnits == 1) {
         print {$summary} "\n# At $time, there is 1 unit running\n";
      } else {
         print {$summary} "\n# At $time, there are $remainingUnits units running\n";
      }
   } else {
      print {$summary} "\n# End Time was $time\n";
   }
   my $path = $summary->filename;
   die "can't write summary $Log: $!" if $summary->error;
   close($summary) or die "can't close summary $Log: $!";
   chmod($permissions, $path) or die "can't set summary permissions for $Log: $!";
   rename($path, $Log) or die "can't publish summary $Log: $!";

   if ($useresultfile) {
      # to save memory, if result file is used, clean up the hash %testResult,
      # after generating the log.
      %testResult = ();
      $testFinished = 0;
      $testFailed = 0;
   }
}

##################################################################################
#
# generate a log header to the file specified by env. var. LOG. It is called 
# only once in runTM().
#
##################################################################################
sub generateLogHeader
{
  my $workdir = $ENV{'TEST_WORK_DIR'};
  my $header = "$workdir/log.header";
  my $time = localtime($ENV{'CTI_START_TIME'});
  my $host = hostname;

  local(*HDR);
  open(HDR, ">$header") or die("Can't open file: $header\n");
  print HDR "# Start time was $time on $host\n";
  print HDR "# TEST_WORK_DIR --> $ENV{'TEST_WORK_DIR'}\n";
  print HDR "# OPT_LEVEL     --> $ENV{'OPT_LEVEL'}\n";
  print HDR "# DATA_MODE     --> $ENV{'DATA_MODE'}\n";
  print HDR "# COMPILER_VERSION --> $ENV{'COMPILER_VERSION'}\n";
  print HDR "# CTI_GROUPS    --> $ENV{'CTI_GROUPS'}\n";
  print HDR "# REPOSITORY_TYPE --> $ENV{'REPOSITORY_TYPE'}\n";
  print HDR "# OPTIONS_FILE--> $ENV{'USER_OPTIONS_FILE'}\n";
  print HDR "# OPTIONSFILE2--> $ENV{'XFILE'}\n" if (defined $ENV{'XFILE'});
  print HDR "# SELECTIONS  --> $ENV{'SELECTIONS'}\n";
  print HDR "# TESTS       --> $ENV{'TESTS'}\n" if ($ENV{'TESTS'});

  if (defined $ENV{'WRKROOT'} && $ENV{'WRKROOT'}) {
      print HDR "# WRKROOT --> $ENV{'WRKROOT'}\n";
  }
  else {
      print HDR "# VIEW    --> $ENV{'CURRENT_VIEW'}\n";
  }
  
  print HDR "# DTM_POOL    --> $ENV{'DTM_POOL'}\n";
  print HDR "# DTM_CPUARCH --> $ENV{'DTM_CPUARCH'}\n";
  print HDR "# DTM_PRIORITY--> $ENV{'DTM_PRIORITY'}\n";
  print HDR "# DISTRIBUTED_TM --> $ENV{'DISTRIBUTED_TM'}\n";
  print HDR "# SEND_LOG    --> $ENV{'SEND_LOG'}\n";
  if (defined $ENV{'IPF_NATIVE_TEST'}) {
     print HDR "# NATIVE_TEST --> $ENV{'IPF_NATIVE_TEST'}\n";
  }
  if (defined $ENV{'SKIP_SELECTIONS'}) {
     print HDR "# SKIP_SELECTIONS--> $ENV{'SKIP_SELECTIONS'}\n";
  }
  if (%::Pxport) {
     print HDR "# -px";
     while (my ($key,$val) = each %::Pxport) { print HDR " \"$key=$val\""; }
     print HDR "\n";
  }
  if (%::Xport) {
     print HDR "# -x";
     while (my ($key,$val) = each %::Xport) { print HDR " \"$key=$val\""; }
     print HDR "\n";
  }
  my $cgi = $ENV{'CTI_WEB_CGI'} || '';
  my $url = "$cgi/cgi-bin/get-log-file.cgi?log=$ENV{'LOG'}";
  if ($ENV{OPENCTI_NATIVE_URL} && $ENV{OPENCTI_SCHEDULE}) {
    if (open(my $links, '-|', 'python3', '-I', "$ENV{CTI_HOME}/cti/classic_links.py", 'log', $ENV{LOG})) {
      my $native = <$links>;
      if (close($links) && defined($native)) {
        chomp $native;
        $url = $native;
      }
    }
  }
  print HDR "# $url\n";
  print HDR "# END OF HEADER\n\n";
  close HDR;
}

##################################################################################
#
# Internal function  writeErrLog($errmsg)
#
# Record process error message to the $TEST_WORK_DIR/log.errmsg file.
# It is only used in above unit level, e. g. TM, runTM() and the
# functions other than from the metadriver and unit driver.
#
##################################################################################
sub writeErrLog
{ 
   my $errmsg = shift;
   my $errlog = "$ENV{'TEST_WORK_DIR'}/log.errmsg";
   local(*ERR);
   if (open(ERR, ">>$errlog")) {
     print ERR "# $errmsg\n";
     close(ERR);
   } else {
     print STDERR "CTI: can't open file: $errlog";
   }
}
sub writeFileToErrLog
{ 
   my $errfile = shift;
   my $errlog = "$ENV{'TEST_WORK_DIR'}/log.errmsg";
   local(*INF);
   if (open(INF, "< $errfile")) {
     local(*ERR);
     if (open(ERR, ">>$errlog")) {
       my $line;
       while ($line = <INF>) {
	 if ($line =~ /^\#/) {
	   print ERR "$line";
	 } else {
	   print ERR "\# $line";
	 }
       }
       close ERR;
     } else {
       print STDERR "CTI: can't open file: $errlog";
     }
     close INF;
   } else {
     print STDERR "CTI: can't open warnings file: $errfile";
   }
}

##################################################################################
#
# Append the error log file to the log file. It is called in runTM() only.
#
##################################################################################
sub appendErrLogToLog
{
   my $log = $ENV{'LOG'};
   my $errlog = "$ENV{'TEST_WORK_DIR'}/log.errmsg";
   if (-f $errlog) {
      local(*LOG);
      local(*ERR);
      open(LOG, ">>$log") or die "Can't open $log\n";
      open(ERR, "<$errlog") or die "Can't open $errlog\n";
      while (<ERR>) {  print LOG $_;  }
      close ERR;
      close LOG;
   }
}

1;
