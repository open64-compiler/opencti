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
package scriptDriver;

use strict;
use Exporter ();
use vars qw( @ISA @EXPORT $VERSION );
@ISA = qw( Exporter );
@EXPORT = qw(&scriptDriver);
$VERSION = "1.00";

use Getopt::Long;
use FindBin;
use File::Path;

use lib "$FindBin::Bin/lib";
use CTI;
use chopSrcExtension;
use cti_error;
use collectTests;
use customizeOptions;
use driverEnv;
use getEnvVar;
use invokeScript;
use locateTools;
use emitScriptUtils;
use generateTriageScript;
use generateCompareScript;
use generateMetaScript;
use recordTestResult;
use refineTestList;

my $test_work_dir = "";
my $Opt_enum = "";
my $unit_src_dir = "";
my $this_unit = "";
my $me_fullpath = "";

#
# Return the collected test list and any collection error.
#
sub collectScriptTests {
  my $dir = shift;

  #
  # Locate and run the test collection hook, then read the 
  # output of the hook. No "limit" enforced here, so we 
  # could conceivably hang.
  #
  my $runhook = getRequiredEnvVar("SCRIPT_TEST_COLLECTION_HOOK");
  my $hookpath = locateRunHook($runhook);
  local (*PIPE);
  invokeScriptToPipe(\*PIPE, $hookpath, $dir) or
    return (undef, "cannot start script test collection hook $hookpath for $dir: $!");
  my $line;
  my @tlist = ();
  while ($line = <PIPE>) {
    my @files = split / /, $line;
    my $file;
    for $file (@files) {
      if ($file =~ /(\S+)/) {
	unshift @tlist, $1;
      }
    }
  }
  if (!close(PIPE)) {
    my $status = $?;
    my $reason = "cannot close pipe: $!";
    if ($status > 0) {
      my $signal = $status & 127;
      $reason = $signal ? "terminated by signal $signal" : "exited with status " . ($status >> 8);
    }
    return (undef, "script test collection hook $hookpath for $dir failed: $reason");
  }
  my $n = @tlist;
  if ($n == 0) {
    warning("test collection hook $hookpath $unit_src_dir returned no output");
  }
  return (\@tlist, undef);
}

sub generateInvokerScript {
  my ($invoker_script, $testbase, $test, $runout_file, $esave_file) = @_;

  my $invoker = getRequiredEnvVar("SCRIPT_TEST_INVOKER");
  # A relative glue script is part of the saved test working directory.
  my $invoker_path = substr($invoker, 0, 1) eq "." ? $invoker : locateRunHook($invoker);
  my $check_exit = envVarIsTrue("RUN_TESTS_CHECK_EXIT") ? 1 : 0;

  open(my $script, ">", $invoker_script) or error("can't open $invoker_script: $!");
  emitScriptPreamble($script, $test, "Invoke glue script", $me_fullpath, $esave_file);
  print {$script} "INVOKER=", shell_literal($invoker_path), "\n";
  print {$script} "TEST_CASE=", shell_literal($test), "\n";
  print {$script} "OUTFILE=", shell_literal("./$runout_file"), "\n";
  print {$script} "RESULTFILE=", shell_literal("./$testbase.result"), "\n";
  print {$script} "CHECK_EXIT=$check_exit\n";
  print {$script} <<'INVOKER_BODY';
capture_dir=$(mktemp -d ./.cti-invoker.XXXXXX) || exit 1

write_result() {
    if [ -d "$RESULTFILE" ]; then
        printf 'Cannot write script verdict %s\n' "$RESULTFILE" >&2
        return 1
    fi
    printf '%s\n' "$1" > "$capture_dir/result" &&
        mv -f "$capture_dir/result" "$RESULTFILE"
}

invoker_error() {
    printf '%s\n' "$1" >&2
    write_result ScriptInternalError
    if ! rmdir "$capture_dir" 2>/dev/null; then
        printf 'Script capture retained in %s\n' "$capture_dir" >&2
    fi
    exit 1
}

if [ ! -f "$INVOKER" ] || [ ! -x "$INVOKER" ]; then
    invoker_error "Cannot execute script invoker $INVOKER"
fi
if [ -L "$OUTFILE" ] || { [ -e "$OUTFILE" ] && [ ! -f "$OUTFILE" ]; }; then
    invoker_error "Cannot publish script output $OUTFILE"
fi

invoker_status=0
"$INVOKER" "$TEST_CASE" > "$capture_dir/stdout" 2> "$capture_dir/stderr" || invoker_status=$?
# Preserve the Classic stream order and replace only the completed output.
if ! cat "$capture_dir/stdout" "$capture_dir/stderr" > "$capture_dir/output"; then
    invoker_error "Cannot combine captured script output"
fi
if [ -L "$OUTFILE" ] || [ -d "$OUTFILE" ] || ! mv -f "$capture_dir/output" "$OUTFILE"; then
    invoker_error "Cannot publish script output $OUTFILE"
fi

status=0
if [ "$CHECK_EXIT" -eq 1 ] && [ "$invoker_status" -ne 0 ]; then
    write_result ScriptTestFailure || invoker_error "Cannot publish script failure verdict"
    status=$invoker_status
fi
rm -f "$capture_dir/stdout" "$capture_dir/stderr"
rmdir "$capture_dir"
exit "$status"
INVOKER_BODY
  close($script) or error("can't close $invoker_script: $!");
}

sub processTest {
  my $test = shift;
  my $unit_work_dir = shift;
  my $testbase = chopSrcExtension($test);

  #
  # Create a separate subdir in the work dir in which we
  # will perform the test
  #
  if (! mkpath "./$testbase") {
    error("can't create ./$testbase (out of disk space?)");
  }
  if (! chdir "./$testbase" ) {
    error("can't access newly created dir ./$testbase");
  }
  
  #
  # Output file suffix
  #
  my $outtag = getRequiredEnvVar("OUTPUT_MASTER_SUFFIX");
  my $runout_file = "${testbase}.${outtag}";
  
  #  
  # Customize options for the test
  #
  customizeOptions($this_unit, $test, 0);

  #
  # Set up TESTNAME variable.  This needs to be done prior to
  # the creation of the env save file, since we want it to be captured.
  #
  $ENV{"TESTNAME"} = $test;
  
  #
  # Emit a file or a file that captures the environment. This file
  # will be sourced by various scripts that we generate.
  #
  my $esave_file = "./${testbase}.env";
  emitEnvSaveFile($esave_file, $this_unit);
  
  # 
  # We do not support multiple iterations yet (may never).
  #
  if (getEnvVar("MULTIPLE_ITERATIONS") ne "") {
    error("$me_fullpath: MULTIPLE_ITERATIONS feature not implemented");
  }

  # 
  # Populate the work subdir with soft links to the sources.  
  # Our convention is that if the test is a directory, we link
  # to everything in the dir, otherwise we pick up only the test
  # itself plus whatever is mentioned in TEST_AUXFILES.
  #
  if (-d "$unit_src_dir/$test") {
    local (*DIR);
    if (!  opendir(DIR,"$unit_src_dir/$test")) {
      error("can't open directory $unit_src_dir/$test");
    }
    my $direlem;
    while ( defined($direlem = readdir(DIR)) ) {
      next if ( $direlem eq "." || $direlem eq ".." );
      CTI::treelink("$unit_src_dir/$test/$direlem", "$unit_work_dir/$testbase/$direlem");
    }
    close DIR;
  } else {
    my @file_list = "$test";
    my $af_list = getEnvVar("TEST_AUXFILES");
    if ($af_list ne "") {
      push @file_list, split / /, $af_list;
    }
    my $f;
    for $f (@file_list) {
      # test may not exist-- this may fail
      symlink("$unit_src_dir/$f", "$f");
    }
  }
  
  # 
  # This variable holds a list of scripts that will be pasted
  # together to form the meta-script.
  #
  my @metascript_list = ();

  #
  # Handle RUN_TESTS_HOOK, if present
  #
  my $rt_hooks = getEnvVar("RUN_TESTS_HOOKS");
  if ($rt_hooks ne "") {
    emitRunTestsHooks(\@metascript_list, "RUN_TESTS_HOOKS", $rt_hooks, 
		      $this_unit, $test);
  }
  
  # 
  # Generate a script that invokes the glue script. The main reason
  # we have a separate script (as opposed to invoking the glue script
  # directly) is to capture environment variable settings so that
  # the test can be rerun. We also do it this way to make sure
  # that the time limit is enforced.
  #
  my $invoker_script = "${testbase}.invoker.sh";
  generateInvokerScript($invoker_script, $testbase, $test, $runout_file, $esave_file);
  push @metascript_list, ($invoker_script, "invoker",
			  "LongScriptTest");
  
  #
  # Output comparison
  #
  my $rdiff_script = "${testbase}.compare-${outtag}.sh";
  generateCompareScript($rdiff_script, $testbase, $test,
			$unit_src_dir, $runout_file,
			$outtag, "RUNTIME_OUTPUT_QUALIFIERS",
			"OUTPUT_MASTER_EMPTY",
			"NoMasterOut", "OUTPUT_FILTERS",
			"OUTPUT_COMPARE_SCRIPT", $esave_file);
  push @metascript_list, ($rdiff_script, 
			  "script output compare",
			  "LongCompare");
  
  #
  # String all of the scripts together into a meta-script, then 
  # execute the meta-script. 
  #
  my $meta_script = 
      generateMetaScript($testbase, $me_fullpath, { $invoker_script => $runout_file }, @metascript_list);
  
  # Perl for some reason installs a sigfpe handler that is 
  # different from the Unix default. This cause certain tests
  # that perform divide by zero to fail. Work around this.
  my $sigfpe = $SIG{FPE} || 'DEFAULT';
  $SIG{'FPE'} = 'DEFAULT';
  
  #
  # Run meta-script.
  #
  verbose("starting meta-script $meta_script");
  system("./$meta_script");
  verbose("meta-script $meta_script complete");
  
  # Restore Perl's buggered FPE handler
  if ( defined($sigfpe) ) {
    $SIG{'FPE'} = $sigfpe;
  } else {
    delete $SIG{'FPE'};
  }
  
  # 
  # Record the test result into CTI_MSGS_FILE and return the test result
  #
  my $res = readAndRecordTestResult("$this_unit/$test", $testbase);

  # uncustomize options for this test (now done by caller)
  #unCustomizeOptions($this_unit, $test, 0);

  #
  # Fix pathnames in keep/buildlog.xml for when it is moved to SAVED_TEST_WORK_DIR
  # (keep_dir is created only for triaging by setting HP_BE_DEBUG=KEEP)
  #
  my $keep_dir = getHpBeDebugKeepDir();
  fixTriageKeepDirectory($keep_dir, $this_unit, $testbase) if $keep_dir;

  #
  # Remove TESTNAME settings.
  #
  delete $ENV{"TESTNAME"};
  
  # return to top-level dir
  chdir ".." || error("can't change directory to .. after test ${test}: $!");
  
  #
  # Clean up
  #
  my $tooldir = getRequiredEnvVar("CTI_TOOLDIR");
  if ($res ne "SuccessExec" || ! envVarIsTrue("CLEAN") ) {
    #
    # Relocate everything in test dir to the parent. 
    #
    if (-d "$unit_src_dir/$test") {
      #
      # If the original test was a directory, then just rename
      # the subdir (if needed).
      #
      if ("$testbase" ne "$test") {
	rename "./$testbase", "./$test" ||
	    error("rename ./$testbase ./$test failed");
      }
    } else {
      rename "./$testbase", "./.$testbase" ||
	  error("rename ./$testbase ./.$testbase failed");
      system("${tooldir}/mv -f ./.$testbase/* ./.$testbase/.??* . 2> /dev/null");
      rmdir "./.$testbase";
    }
  } else {
    # 
    # Delete the entire subdir.
    #
    system("${tooldir}/rm -rf ./$testbase");
  }
}

#
#-------------------------
# 
# Main portion of script
#

sub scriptDriver {

  verbose("starting unit $this_unit srcdir=$unit_src_dir");

  $this_unit = shift;
  saveUnitName($this_unit);
  shift;
  $me_fullpath = shift;

  $test_work_dir = getRequiredEnvVar("TEST_WORK_DIR");
  $Opt_enum = getEnvVar("CTI_ENUMFILE");

  $unit_src_dir = getEnvVar("CTI_GROUPS") . "/$this_unit/Src";
  error("dir not accessible: $unit_src_dir") unless (-d $unit_src_dir);

  #
  # Change to unit working directory
  #
  my $unit_work_dir = "$test_work_dir/$this_unit";
  if (! $Opt_enum) {
    if (! -d $unit_work_dir) {
      error("unit work directory $unit_work_dir not present.");
    }
    chdir $unit_work_dir or 
      error("can't change to dir $unit_work_dir");
  }

  #  
  # Customize options for the unit. Note that the non-leaf flag is still
  # set for this call, since we're going to have an additional customization
  # call for the test later on.
  #
  customizeOptions($this_unit, "", 1);

  #
  # Collect list of tests to process. 
  #
  my ($raw_test_list, $collection_error) = collectScriptTests($unit_src_dir);
  if (defined($collection_error)) {
    error($collection_error) if $Opt_enum;
    # Let the meta-driver copy the unit result and diagnostics back from scratch.
    warning($collection_error);
    recordUnitResult($this_unit, "DriverInternalError");
    chdir "/tmp";
    return 0;
  }
  my @test_list = refineTestList($this_unit, $raw_test_list);
  my $ntests = scalar @test_list;

  #
  # Early exit if -enumerate option specified. Here we simply
  # record the tests we would have processed, we don't actually
  # execute any of the tests.
  #
  if ($Opt_enum && $ntests > 0) {
    enumerateTests($this_unit, $Opt_enum, \@test_list);
  } else {
    #
    # Main loop over all tests
    #
    my $test;
    my %save_env = %ENV;
    for $test (@test_list) {
      saveTestName($test);
      verbose("processing test $test");
      processTest($test, $unit_work_dir);
      unCustomizeOptions(\%save_env);
    }
    saveTestName("");
  }
  # Get out of working directory so meta-driver can remove it.
  chdir "/tmp";
  return 0;
}

1;
