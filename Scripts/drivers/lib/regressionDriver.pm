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
package regressionDriver;

use strict;
use Exporter ();
use vars qw( @ISA @EXPORT $VERSION );
@ISA = qw( Exporter );
@EXPORT = qw(&regressionDriver);
$VERSION = "1.00";

use diagnostics;
use File::Basename;
use Getopt::Long;
use FindBin;
use File::Path;

use lib "$FindBin::Bin/lib";
use chopSrcExtension;
use collectTests;
use cti_error;
use customizeOptions;
use driverEnv;
use emitScriptUtils;
use extToCompiler;
use generateCompareScript;
use generateTriageScript;
use generateMetaScript;
use getEnvVar;
use readListFile;
use recordTestResult;
use readTmConfigFile;

my $me_fullpath = "";
my $unit_src_dir = "";
my $this_unit = "";
my $Opt_enum = "";
my $test_work_dir = "";
my $unit_work_dir = "";
my $test_name = "";
my $src = "";
my $ct = "/usr/atria/bin/cleartool";
my $connect_timeout = 200;

my $Is_native_testing = $ENV{NATIVE_TESTING}      || '';
my $Compile_host_os   = $ENV{CTI_COMPILE_HOST_OS} || '';
my $Run_host_os       = $ENV{CTI_RUN_HOST_OS}     || '';
my $Cross_Windows_Linux  = $Is_native_testing eq 'false'    && $Compile_host_os eq 'Windows'  && $Run_host_os eq 'Linux';
my $Cross_HPUX_Linux     = $Is_native_testing eq 'false'    && $Compile_host_os eq 'HP-UX'  && $Run_host_os eq 'Linux';

sub regressionDriver {

  $this_unit = shift;
  shift;
  $me_fullpath = shift;

  saveUnitName($this_unit);

  #
  # Grab some commonly used environment vars
  #
  $test_work_dir = getRequiredEnvVar("TEST_WORK_DIR");
  $Opt_enum = getEnvVar("CTI_ENUMFILE");

  my $timeout_env  = getEnvVar("CTI_CONNECT_TIMEOUT");
  $connect_timeout = $timeout_env if ($timeout_env);

  #
  # Validate command line parameters
  #
  $unit_src_dir = getEnvVar("CTI_GROUPS") . "/$this_unit/Src";
  error("invalid/unspecified unit src dir: $unit_src_dir") unless (-d $unit_src_dir);
  $unit_work_dir = "$test_work_dir/$this_unit";
  if (! $Opt_enum && ! -d $unit_work_dir) {
    # unit driver depends on meta-driver to create unit work dir.
    error("meta-driver did not create unit work dir: $unit_work_dir");
  }

  #
  #-------------------------
  # 
  # Main portion of script
  #

  # change to unit work directory
  if (! $Opt_enum) {
    chdir $unit_work_dir or 
      error("can't change to dir $unit_work_dir");
  }

  #  
  # Customize options for the unit. Note that the non-leaf flag is still
  # set for this call, since we're going to have an additional customization
  # call for the test later on.
  #
  my %save_env = %ENV;
  customizeOptions($this_unit, "", 1);

  #
  # Collect list of tests to process
  #
  my %test_hash = collectTests($this_unit, $unit_src_dir);
  my @test_list = keys %test_hash;
  my $ntests = scalar @test_list;

  #
  # Early exit if CTI_ENUMFILE is set to a file. Here we simply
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
    for $test (@test_list) {
      verbose("regressionDriver.pm: processing test $test");
      $test_name = $test;
      saveTestName($test_name);
      my @source_list = @{$test_hash{$test}};
      processTest($test, @source_list);
    }
    $test_name = "";
    saveTestName($test_name);
  }

  unCustomizeOptions(\%save_env);
  # Get out of working directory so meta-driver can remove it.
  chdir "/tmp";
  return 0;
}

#==============
#
# Build up the library search path for a test, based on LIBS_PATH. 
#
sub createLibrarySearchPath {
  my $unit_src_dir = shift;   # unit source directory
  my $search_path = "";

  # 
  # Do we have a libs path setting?
  #
  my $libs_path = getEnvVar("LIBS_PATH");
  if ($libs_path ne "") {
    #
    # Build up search path based on items in LIBS_PATH. 
    #
    my @lp_list = split /\s+/, $libs_path;
    for my $mdir (@lp_list) {
      # skip empty dir, this is happenning if $libs_path begins with
      # a space character.
      next if (! $mdir);
      # Any non-absolute path is relative to unit src dir, except
      # the ones starting with -L or $. Assume $var or ${var} is absolute too.
      my $dir = ( ($mdir =~ /^-L/) ? ${mdir} :
                  ( (($mdir =~ /^\//) || ($mdir =~ /^\$/)) ? "-L${mdir}" :
                                       "-L${unit_src_dir}/${mdir}") );
      $search_path .= " ${dir}";
    }
  }

  return $search_path;
}

#==============
#
# Decide whether we need a link script.
#
sub doLink {
  my $rt = envVarIsTrue("RUN_TESTS");
  my $lt = envVarIsTrue("LINK_TESTS");
  my $ctn = envVarIsTrue("CT_NEG");

  # 
  # Issue a warning if LINK_TESTS is false and RUN_TESTS is true
  #
  if ($lt == 0 && $rt != 0) {
    warning("inconsistent settings for LINK_TESTS (false) and RUN_TESTS (true)");
  }

  #
  # CT_NEG=true implies LINK_TESTS=false
  #
  if ($ctn) {
    return 0;
  }

  return $lt;
}

#==============
#
# Decide whether to apply CT_DIFF testing.  Return value is 1 or 0
# depending on whether we should generate ct diff.
#
sub doCtDiff {
  # 
  # If CT_DIFF_TESTING is not enabled, then no diff.
  #
  if (! envVarIsTrue("CT_DIFF_TESTING")) {
    return 0;
  }

  # 
  # If CT_DIFF for the test is not true, then no diff.
  #
  if (! envVarIsTrue("CT_DIFF")) {
    return 0;
  }

  # 
  # If CT_DIFF_OPT_LEVELS is set, then the current opt level must
  # match one of the elements in the list.
  #
  my $ctdiff_optlevels = getEnvVar("CT_DIFF_OPT_LEVELS");
  if ($ctdiff_optlevels eq "") {
    return 1;
  }
  my $cur_ol = getEnvVar("OPT_LEVEL");
  my @ols = split / /, $ctdiff_optlevels;
  my $ol;
  for $ol (@ols) {
    if ($ol =~ /^\d$/) {
      if ($ol == $cur_ol) {
	return 1;
      }
    } else {
      warning("CT_DIFF_OPT_LEVELS contains bad value $ol");
    }
  }
  return 0;
}

#==============
#
# Create a string that specifies the include paths needed for the
# test in question. 
#
sub includePathString
{
  my $test = shift;             # test name
  my $unit_src_dir = shift;     # unit source path

  #
  # Walk through INCLUDE_PATH to generate include string.
  #
  my $include = "";
  my $ip_setting = getEnvVar("INCLUDE_PATH");
  if ($ip_setting eq "") {
    return "";
  }
  my @ip_list = split / /, $ip_setting;
  my $dir;
  for $dir (@ip_list) {
    # Any non-absolute path is relative to unit src dir
    # Assume $var or ${var} is absolute too.
    my $fc = substr $dir, 0, 1;
    my $dir = (($fc eq "/" || $fc eq '$') ? "${dir}" : "${unit_src_dir}/${dir}");
    my $path = "-I$dir";
    $include = "$include $path";
  }
  return $include;
}
  
# Emit the shared diagnostic capture used by the compiler and linker recipes.
sub emitBuildDiagnostics {
  my ($script, $test, $errfile, $mode) = @_;
  print {$script} "ERRFILE=", shell_literal("./$errfile"), "\n";
  print {$script} "RESULTFILE=", shell_literal("./$test.result"), "\n";
  print {$script} <<'BUILD_DIAGNOSTICS';
diagnostic_dir=$(mktemp -d ./.cti-build-log.XXXXXX) || exit 1
diagnostic_log="$diagnostic_dir/${ERRFILE#./}"
ERRFILE1="$diagnostic_dir/stdout"
ERRFILE2="$diagnostic_dir/stderr"

write_build_result() {
    result="$diagnostic_dir/${RESULTFILE#./}"
    printf '%s\n' "$1" > "$result" && mv -f "$result" .
}

diagnostic_failure() {
    printf '%s\n' "$1" >&2
    printf 'Build diagnostic capture retained in %s\n' "$diagnostic_dir" >&2
    write_build_result DriverInternalError
    exit 1
}

prepare_diagnostic_log() {
    if [ -e "$ERRFILE" ] && [ ! -f "$ERRFILE" ]; then
        diagnostic_failure "Cannot prepare diagnostic log $ERRFILE"
    fi
    if [ "$1" = append ] && [ -f "$ERRFILE" ]; then
        cat "$ERRFILE" > "$diagnostic_log" ||
            diagnostic_failure "Cannot copy diagnostic log $ERRFILE"
    else
        : > "$diagnostic_log" ||
            diagnostic_failure "Cannot create diagnostic log $diagnostic_log"
    fi
}

append_build_output() {
    cat "$ERRFILE1" "$ERRFILE2" >> "$diagnostic_log" ||
        diagnostic_failure "Cannot capture output for $ERRFILE"
}

finish_build() {
    # Specify the directory so a directory at the destination is never
    # treated as a place in which to put the log.
    mv -f "$diagnostic_log" . ||
        diagnostic_failure "Cannot publish diagnostic log $ERRFILE"
    status=0
    if [ "$#" -gt 0 ]; then
        write_build_result "$1" ||
            diagnostic_failure "Cannot publish build verdict $RESULTFILE"
        status=${2:-1}
    fi
    rm -f "$ERRFILE1" "$ERRFILE2"
    rmdir "$diagnostic_dir"
    exit "$status"
}
BUILD_DIAGNOSTICS
  print {$script} "prepare_diagnostic_log $mode\n";
}

#==============
#
# Generate compile script
#
sub generateCompileScript
{
  my $comp_script = shift;  # script name
  my $test = shift;         # test name
  my $listref = shift;      # list of test src files
  my $comperr_file = shift; # error output file name
  my $src_dir = shift;      # path to unit sources
  my $esave_file = shift;   # env save file name

  my @test_list = @$listref;
  
  #
  # Given a test named "foo", the compile script will be named
  # "foo.compile.sh". 
  #
  local *SCRIPT;
  open (SCRIPT, "> $comp_script") or 
      error("can't open $comp_script (out of disk space?)");
  emitScriptPreamble(\*SCRIPT, $test, "Compile", $me_fullpath, $esave_file);

  # 
  # Generate string that specifies include paths
  #
  my $include_path = includePathString($test, $unit_src_dir);

  #
  # Extra arguments
  #
  my $extra_args = '$*';

  # 
  # Other misc setup
  #
  my $d = "\$";
  print SCRIPT "INCLUDE=\"$include_path\"\n";
  print SCRIPT "EXTRA_ARGS=\"\$\*\"\n";

  my $accumulate = envVarIsTrue("MULTIPLE_ITERATIONS_ERR_ACCUM") &&
                   getEnvVar("MULTIPLE_ITERATIONS") ne "" &&
                   getEnvVar("ITERATION") > 1;
  emitBuildDiagnostics(\*SCRIPT, $test, $comperr_file, $accumulate ? "append" : "reset");

  my @hooks = hookInvocations(getEnvVar("PRE_COMPILE_HOOKS"), "PRE_COMPILE_HOOKS");
  my $srcfile;
  for $srcfile (@test_list) {
    for my $hook (@hooks) {
      my $source_base = chopSrcExtension($srcfile);
      my $command = join(" ", map { shell_literal($_) } (@$hook, $source_base));
      print SCRIPT "HOOK_STATUS=0\n";
      print SCRIPT "$command || HOOK_STATUS=\$?\n";
      emitExplicitExitRecord(\*SCRIPT, "HOOK_STATUS");
      print SCRIPT 'if [ "$HOOK_STATUS" -ne 0 ]; then', "\n";
      my $label = shell_literal("PRE_COMPILE_HOOKS for $source_base");
      print SCRIPT "  printf '%s exited with status %s\\n' $label \"\$HOOK_STATUS\" >&2\n";
      print SCRIPT "  printf '%s exited with status %s\\n' $label \"\$HOOK_STATUS\" >> \"\$diagnostic_log\" || ",
                   "diagnostic_failure 'Cannot record pre-compile hook failure'\n";
      print SCRIPT '  finish_build ScriptInternalError "$HOOK_STATUS"', "\nfi\n";
    }

    #
    # Decide which compiler driver to use.
    # 
    my $driver = extToCompiler($srcfile);
    if ($driver eq "") {
      error("no extension -> FE mapping for source file $srcfile");
    }
    
    #
    # Front env invocation, with status check. If CT_NEG is set, then
    # we expect failure, not success.
    #
    my $statuscmp = (envVarIsTrue("CT_NEG") ? "=" : "!=");
    my $failtag = (envVarIsTrue("CT_NEG") ? "CompileBadPass" : "CompileErr");

    print SCRIPT "{\n";
    print SCRIPT "  ${d}${driver} ${d}${driver}_OPTIONS ${d}DATA_MODE_FLAG ${d}\{CTI_OPT_SIGN\}O${d}OPT_LEVEL -c \$INCLUDE $srcfile \$EXTRA_ARGS\n";
    print SCRIPT "  RET=${d}\?\n";
    print SCRIPT "} > \"${d}ERRFILE1\" 2> \"${d}ERRFILE2\" || diagnostic_failure 'Cannot open compiler output files'\n";
    print SCRIPT "append_build_output\n";
    my $ctck = envVarIsTrue("CT_CHECK_EXIT");
    my $src_test = "$unit_src_dir/$srcfile";
    my $day_val= 32;
    if (-e $ct && -e $src_test) {
	# if clearcase is available
        $day_val = generateDatediff($src_test);
        print SCRIPT "echo  $day_val:$srcfile:SrcFilechange > ./$srcfile.file\n" if (($day_val >= 0) && ($day_val < 30));
    } 

    if ($ctck) {
      print SCRIPT "if [ \"${d}RET\" $statuscmp 0 ]; then finish_build $failtag; fi\n";
    }
  }

  # 
  # Emit comments indicating what the compile will be
  #
  print SCRIPT "\#\n\# variable-expanded compile cmd(s):\n";
  for $srcfile (@test_list) {
     my $driver  = extToCompiler($srcfile);
     my $dm_flag = getDataModeFlag();
     my $exp_cmd = qq(${d}${driver} ${d}${driver}_OPTIONS $dm_flag ${d}\{CTI_OPT_SIGN\}O${d}OPT_LEVEL -c);
     $exp_cmd   .= qq( $include_path);
     $exp_cmd   .= qq( $srcfile);
     $exp_cmd   .= qq( $extra_args);
     print SCRIPT "\# " . readTmConfigFile::sourceItOut($exp_cmd) . "\n";
  }
  print SCRIPT "\#\n";
  print SCRIPT "finish_build\n";
  close SCRIPT;
  return scalar @hooks;
}

#==============
#
# Generate link script
#
sub generateLinkScript
{
  my $link_script = shift;    # script name
  my $test = shift;           # test name
  my $listref = shift;        # list of test src files
  my $comperr_file = shift;   # error output file name
  my $unit_src_dir = shift;   # unit source dir
  my $esave_file = shift;     # env save file

  my @test_list = @$listref;

  local *SCRIPT;
  open (SCRIPT, "> $link_script") or 
      error("can't open $link_script (out of disk space?)");
  emitScriptPreamble(\*SCRIPT, $test, "Link", $me_fullpath, $esave_file);
  
  # 
  # Other misc setup
  #
  my $d = "\$"; 
  emitBuildDiagnostics(\*SCRIPT, $test, $comperr_file, "append");
  my $srcfile;
  my $objlist = "";
  my $driver = "";
  for $srcfile (@test_list) {
    if ($driver eq "") {
      my $drv = extToCompiler($srcfile);
      $driver = "${d}${drv}";
    }
    my ($base, $ext) = splitSrcByExtension($srcfile);
    $objlist = "$objlist ${base}.o";
  }
  my $extra = "${driver}_OPTIONS";

  my $alt_comp = getEnvVar('ALT_LINK_COMPILER');
  if ($alt_comp ne "") {
    $driver = $alt_comp;
    $extra = getEnvVar('ALT_LINK_COMP_OPTIONS');
  }
  
  my $exec_ext = getEnvVar('RUN_TESTS_EXEC_EXTENSION');
  my $target = '-o ./' . ($exec_ext ? "${test}.$exec_ext" : $test);

  # 
  # If RUN_TESTS is false and LINK_TESTS_EXE is false,
  # then link to create a shared library.
  #
  my $target_exec = envVarIsTrue('RUN_TESTS');
  $target_exec = envVarIsTrue('LINK_TESTS_EXE') if (!$target_exec);
  if (! $target_exec) {
    my @optionList;
    if ($extra =~ /^\$(.+_OPTIONS)$/) {
      @optionList = split /\s+/, getEnvVar($1);
    } else {
      @optionList = split /\s+/, $extra;
    }
    my $add_r = 0;
    my $add_b = 1;
    foreach my $option (@optionList) {
      if ($option eq '-exec' || $option eq '-noshared' ||
	  $option eq '+kernel' || $option eq '-minshared' || $option =~ /^\+DC/) {
        $add_b = 0;
	$add_r = 1;
        last;
      }
    }
    $target .= '.so' if ($add_b && ! $exec_ext);

    if ($add_b) {
      if ($driver eq "\$FC") {
	# -b is now supported by the f90 driver, but we want to
	# make sure that we don't pull in any f90 libs (no point
	# in doing this under the circumstances).
	$target .= " -b +nolibs";
      } else {
        $target .= " -b";
      }
    }
    if ($add_r) {
        $target .= " -r";
    }
  }

  # 
  # Construct library search path, if there is one
  #
  my $lsearch_path = createLibrarySearchPath($unit_src_dir);

  #
  # Support for LT_NEG (expected fail on link).
  #
  my $statuscmp = (envVarIsTrue("LT_NEG") ? "=" : "!=");
  my $failtag = (envVarIsTrue("LT_NEG") ? "LinkBadPass" : "LinkErr");
  
  #
  # Link, with status check.
  #
  my $dataMode = ${driver} =~ /ld$/? '': "${d}DATA_MODE_FLAG ${d}\{CTI_OPT_SIGN\}O${d}OPT_LEVEL"; 
  print SCRIPT "{\n";
  print SCRIPT "  ${driver} $extra $dataMode $target $objlist ${lsearch_path} ${d}LIBS\n";
  print SCRIPT "  RET=${d}\?\n";
  print SCRIPT "} > \"${d}ERRFILE1\" 2> \"${d}ERRFILE2\" || diagnostic_failure 'Cannot open linker output files'\n";
  print SCRIPT "append_build_output\n";
  if (envVarIsTrue('CT_CHECK_EXIT')) {
    print SCRIPT "if [ \"${d}RET\" $statuscmp 0 ]; then finish_build $failtag; fi\n";
  }

  # 
  # Emit comments indicating what the link will be
  #
  print SCRIPT "\#\n\# variable-expanded link cmd:\n";
  my $dm_flag = getDataModeFlag();
  $dataMode =~ s/\$DATA_MODE_FLAG/$dm_flag/;
  my $exp_cmd = qq(${driver} $extra $dataMode $target $objlist ${lsearch_path} ${d}LIBS);
  print SCRIPT "\# " . readTmConfigFile::sourceItOut($exp_cmd) . "\n";
  print SCRIPT "\#\n";

  print SCRIPT "finish_build\n";
  
  close SCRIPT;
}

#==============
#
# Generate the local run recipe saved with the regression case.
#
sub generateRunScript {
  return generateCrossRunScript(@_) if $Cross_Windows_Linux || $Cross_HPUX_Linux;

  my ($run_script, $test, $runout_file, $esave_file, $run_options) = @_;
  open(my $script, ">", $run_script) or error("can't open $run_script: $!");
  emitScriptPreamble($script, $test, "run", $me_fullpath, $esave_file);
  emitRuntimeBody($script, $test, $runout_file, $run_options);
  close($script) or error("can't close $run_script: $!");
  return $run_script;
}

sub emitRuntimeBody {
  my ($script, $test, $runout_file, $run_options) = @_;
  my $exec_ext = getEnvVar("RUN_TESTS_EXEC_EXTENSION");
  my $executable = $exec_ext eq "" ? $test : "$test.$exec_ext";
  my $command = '$SIMULATOR ' . shell_literal("./$executable");
  my $stdin_input = getEnvVar("RUN_STDIN_INPUT");
  my $input_options = "";
  if ($stdin_input ne "") {
    -f $stdin_input or error("Input file $stdin_input does not exist");
    print {$script} "INFILE=", shell_literal("./$stdin_input"), "\n";
    $input_options = '< "$INFILE"';
  }

  print {$script} "OUTFILE=", shell_literal("./$runout_file"), "\n";
  print {$script} "RESULTFILE=", shell_literal("./$test.result"), "\n";
  if (envVarIsTrue("RUN_TESTS_ECHO_EXIT")) {
    print {$script} "case_name=", shell_literal($test), "\n";
  }
  print {$script} "run_dir=\$(mktemp -d ", shell_literal("./.$test.run.XXXXXX"), ") || exit 1\n";
  print {$script} <<'RUN_CAPTURE';
run_output="$run_dir/${OUTFILE#./}"

write_run_result() {
    result="$run_dir/${RESULTFILE#./}"
    printf '%s\n' "$1" > "$result" && mv -f "$result" .
}

run_capture_error() {
    printf '%s\n' "$1" >&2
    printf 'Runtime capture retained in %s\n' "$run_dir" >&2
    write_run_result DriverInternalError
    exit 1
}

finish_run() {
    if [ -n "$1" ]; then
        write_run_result "$1" || run_capture_error "Cannot publish runtime verdict $RESULTFILE"
    fi
    if [ -d "$run_dir/cores" ] || [ -d "$run_dir/previous-cores" ]; then
        printf 'Runtime evidence retained in %s\n' "$run_dir" >&2
    else
        rm -f "$run_dir/stdout" "$run_dir/stderr"
        rmdir "$run_dir"
    fi
    exit "$2"
}

if [ -e "$OUTFILE" ] && [ ! -f "$OUTFILE" ]; then
    run_capture_error "Cannot prepare runtime output $OUTFILE"
fi
RUN_CAPTURE

  my $check_core = envVarIsTrue("RUN_TESTS_CHECK_CORE");
  if ($check_core) {
    print {$script} <<'CORE_CAPTURE';
share_core() {
    archived_core="$core_dir/${1#./}"
    single_link=$(find "$archived_core" -type f -links 1 -print) ||
        run_capture_error "Cannot inspect $archived_core"
    if [ -z "$single_link" ]; then
        # Give the archive its own inode before changing permissions.
        core_copy=$(mktemp -d "$run_dir/core-copy.XXXXXX") ||
            run_capture_error "Cannot stage a private copy of $archived_core"
        cp -p "$archived_core" "$core_copy/" &&
            mv -f "$core_copy/${1#./}" "$core_dir/" ||
            run_capture_error "Cannot copy $archived_core privately"
        rmdir "$core_copy"
    fi
    chmod g+r "$archived_core" || run_capture_error "Cannot share $archived_core with the debugger group"
}

archive_cores() {
    core_count=0
    core_dir="$run_dir/$1"
    for core_file in ./core ./core.[0-9]*; do
        case "$core_file" in
            ./core) ;;
            *) case "${core_file#./core.}" in ''|*[!0-9]*) continue;; esac ;;
        esac
        if [ -L "$core_file" ]; then
            # Remove old links from the launch path without following them.
            [ "$1" = previous-cores ] || continue
        elif [ ! -f "$core_file" ]; then
            continue
        fi
        if [ "$core_count" -eq 0 ]; then
            mkdir "$core_dir" || run_capture_error "Cannot stage cores in $core_dir"
        fi
        mv "$core_file" "$core_dir/" ||
            run_capture_error "Cannot retain $core_file in $core_dir"
        if [ "$1" = cores ]; then
            share_core "$core_file"
        fi
        core_count=$((core_count + 1))
    done
    if [ "$1" = cores ] && [ "$core_count" -gt 0 ]; then
        chmod g+rx "$run_dir" "$core_dir" ||
            run_capture_error "Cannot share $core_dir with the debugger group"
    fi
}

archive_cores previous-cores
CORE_CAPTURE
  }

  print {$script} "{\n";
  print {$script} "  $command $run_options\n  RET=\$?\n";
  print {$script} "} $input_options > \"\$run_dir/stdout\" 2> \"\$run_dir/stderr\" || ",
                   "run_capture_error 'Cannot open runtime input or output files'\n";
  print {$script} "archive_cores cores\n" if $check_core;

  my $pad = envVarIsTrue("RUN_TESTS_PAD_OUTPUT");
  print {$script} "printf '\\n' > \"\$run_output\" || run_capture_error 'Cannot pad runtime output'\n" if $pad;
  print {$script} 'cat "$run_dir/stdout" "$run_dir/stderr" >> "$run_output" || ',
                   "run_capture_error 'Cannot combine runtime output'\n";
  print {$script} "printf '\\n' >> \"\$run_output\" || run_capture_error 'Cannot pad runtime output'\n" if $pad;
  if (envVarIsTrue("RUN_TESTS_ECHO_EXIT")) {
    print {$script} 'printf ', shell_literal('%s exit status: %s\n'), ' "$case_name" "$RET" >> "$run_output" || ',
                     "run_capture_error 'Cannot record runtime exit status'\n";
  }
  if ($runout_file =~ /\.log$/) {
    print {$script} <<'APPEND_RESULTS';
if [ -f "Results/$OUTFILE" ]; then
    cat "Results/$OUTFILE" >> "$run_output" || run_capture_error 'Cannot append runtime results'
fi
APPEND_RESULTS
  }
  # Passing "." as the destination replaces the output entry, leaving its
  # former link target alone. An existing directory causes mv to fail.
  print {$script} 'mv -f "$run_output" . || run_capture_error "Cannot publish runtime output $OUTFILE"', "\n";

  if (envVarIsTrue("RUN_TESTS_CHECK_EXIT")) {
    my $expect_failure = envVarIsTrue("RUN_TESTS_NEG");
    my $comparison = $expect_failure ? "=" : "!=";
    my $verdict = $expect_failure ? "ExecBadPass" : "ExecErr";
    my $status = $expect_failure ? "1" : '"$RET"';
    print {$script} "if [ \"\$RET\" $comparison 0 ]; then finish_run $verdict $status; fi\n";
  }
  print {$script} 'if [ "$core_count" -ne 0 ]; then finish_run ExecErr 9; fi', "\n" if $check_core;

  print {$script} "#\n# variable-expanded run cmd:\n";
  print {$script} "# ", readTmConfigFile::sourceItOut("$command $run_options $input_options"), "\n#\n";
  print {$script} "finish_run '' 0\n";
}

#==============
#
# Generate the cross-host runtime recipe and its worker-side phase.
#
sub generateCrossRunScript {
  my ($run_script, $test, $runout_file, $esave_file, $run_options) = @_;
  my $worker_script = $run_script;
  $worker_script =~ s/\.run\.sh$/.remote-run.sh/ or error("unexpected cross-host run recipe name $run_script");

  open(my $worker, ">", $worker_script) or error("can't open $worker_script: $!");
  emitScriptPreamble($worker, $test, "cross-host worker run", $me_fullpath);
  print {$worker} '. ', shell_literal($esave_file), ' || exit 1', "\n";
  emitRuntimeBody($worker, $test, $runout_file, $run_options);
  close($worker) or error("can't close $worker_script: $!");
  chmod(0755, $worker_script) or error("can't make $worker_script executable: $!");

  open(my $script, ">", $run_script) or error("can't open $run_script: $!");
  emitScriptPreamble($script, $test, "cross-host run", $me_fullpath);
  print {$script} '. ', shell_literal($esave_file), ' || exit 1', "\n";
  error("invalid Classic SSH connection timeout") unless $connect_timeout =~ /^\d+$/;
  print {$script} "connect_timeout=$connect_timeout\n";
  print {$script} "output_file=", shell_literal($runout_file), "\n";
  print {$script} "result_file=", shell_literal("$test.result"), "\n";
  print {$script} "runtime_prefix=", shell_literal(".$test.run."), "\n";
  print {$script} <<'CROSS_SETUP';
machine=${CTI_RUN_HOSTNAME:-}
workspace=
collected=false
staging=$(mktemp -d ./.cti-cross.XXXXXX) || exit 1

cross_failure() {
    printf '%s\n' "$1" >&2
    printf '%s\n' DriverInternalError > "$staging/$result_file" &&
        mv -f "$staging/$result_file" .
    exit 1
}

remote() {
    ssh -n -o "ConnectTimeout=$connect_timeout" -o BatchMode=yes -- "$machine" "$1"
}

transfer() {
    scp -prq -o "ConnectTimeout=$connect_timeout" -o BatchMode=yes -- "$@"
}

finish_cross_run() {
    final_status=$?
    trap - 0
    trap '' HUP INT TERM
    if [ -n "$workspace" ]; then
        if [ "$collected" = true ] && [ "$final_status" -eq 0 ]; then
            if ! remote "rm -rf '$workspace'"; then
                cross_failure "Could not remove worker directory $machine:$workspace"
            fi
        else
            printf 'Worker evidence retained at %s:%s\n' "$machine" "$workspace" >&2
        fi
    fi
    if [ "$collected" = true ]; then
        rm -rf "$staging"
    else
        printf 'Local cross-host staging retained in %s\n' "$staging" >&2
    fi
    exit "$final_status"
}

trap finish_cross_run 0
trap 'exit 129' HUP
trap 'exit 130' INT
trap 'exit 143' TERM

# Site connection options belong to the existing SSH configuration.
case "$machine" in
    ''|-*|*[!A-Za-z0-9_.@-]*) cross_failure 'Invalid Classic cross-host SSH destination' ;;
esac

stage_input() {
    name=${1#./}
    case "$name" in
        ''|/*|..|../*|*/..|*/../*) cross_failure "Invalid cross-host input path $1" ;;
    esac
    [ -f "./$name" ] || cross_failure "Missing cross-host input $name"
    target="$staging/case/$name"
    mkdir -p "${target%/*}" && cp -p "./$name" "$target" ||
        cross_failure "Cannot stage cross-host input $name"
}
CROSS_SETUP

  my $exec_ext = getEnvVar("RUN_TESTS_EXEC_EXTENSION");
  my $executable = $exec_ext eq "" ? $test : "$test.$exec_ext";
  for my $name ($executable, $esave_file, getEnvVar("RUN_STDIN_INPUT"), split(" ", getEnvVar("TEST_AUXFILES"))) {
    print {$script} "stage_input ", shell_literal($name), "\n" if $name ne "";
  }
  print {$script} "cp -p ", shell_literal("./$worker_script"), ' "$staging/worker.sh" || cross_failure ',
                   shell_literal("Cannot stage the cross-host worker recipe"), "\n";

  print {$script} "cat > \"\$staging/collect.sh\" <<'CROSS_WORKER' || cross_failure 'Cannot stage the worker collector'\n";
  print {$script} "output_file=", shell_literal($runout_file), "\n";
  print {$script} "result_file=", shell_literal("$test.result"), "\n";
  print {$script} "runtime_prefix=", shell_literal(".$test.run."), "\n";
  print {$script} "mkdir result || exit 1\ncd case || exit 1\n";
  if ($Cross_Windows_Linux) {
    my $blocks = getEnvVar("FILESIZE_LIMIT");
    my $minutes = getEnvVar("TIME_LIMIT") || 10;
    error("invalid Windows cross-host resource limits")
      unless $blocks =~ /\A[0-9]*\z/ && $minutes =~ /\A[0-9]+\z/;

    # collect.sh runs under the Linux worker's POSIX sh, so -f counts
    # 512-byte blocks even when the saved worker recipe itself uses Bash.
    print {$script} "(\n";
    print {$script} "    ulimit -t ", ($minutes * 60), " || exit 1\n";
    print {$script} "    ulimit -f $blocks || exit 1\n" if $blocks ne "";
    print {$script} "    exec ../worker.sh\n)\n";
  }
  else {
    print {$script} "../worker.sh\n";
  }
  print {$script} <<'CROSS_WORKER_BODY';
status=$?
[ -d ../result ] && [ ! -L ../result ] || exit 1
for artifact in "./$output_file" "./$result_file"; do
    if [ -e "$artifact" ] || [ -L "$artifact" ]; then
        [ -f "$artifact" ] && [ ! -L "$artifact" ] &&
            mv "$artifact" ../result/ || exit 1
    fi
done
for capture in "./$runtime_prefix"??????; do
    [ -d "$capture" ] && [ ! -L "$capture" ] || continue
    # The copy client must never follow links out of a worker capture.
    links=$(find "$capture" -type l -print) || exit 1
    [ -z "$links" ] && mv "$capture" ../result/ || exit 1
done
printf '%s\n' "$status" > ../result/status
CROSS_WORKER
CROSS_WORKER_BODY

  print {$script} <<'CROSS_TRANSFER';
candidate=$(remote 'umask 077; mktemp -d /tmp/opencti-cross.XXXXXXXX') ||
    cross_failure 'Cannot allocate a private cross-host worker directory'
# Cleanup and copy requests operate only on the worker's reserved path.
case "$candidate" in
    /tmp/opencti-cross.????????)
        case "${candidate#/tmp/opencti-cross.}" in
            *[!A-Za-z0-9]*) cross_failure 'Invalid cross-host worker directory reply' ;;
        esac ;;
    *) cross_failure 'Invalid cross-host worker directory reply' ;;
esac
workspace=$candidate
transfer "$staging/case" "$staging/worker.sh" "$staging/collect.sh" "$machine:$workspace/" ||
    cross_failure 'Cannot transfer cross-host inputs'
remote "cd '$workspace' && /bin/sh ./collect.sh" ||
    cross_failure 'Cross-host execution or worker collection was interrupted'
transfer "$machine:$workspace/result" "$staging/" ||
    cross_failure 'Cannot collect cross-host results'

reply="$staging/result"
if [ ! -f "$reply/status" ] || [ -L "$reply/status" ] || ! IFS= read -r status < "$reply/status"; then
    cross_failure 'Missing cross-host run status'
fi
case "$status" in
    ''|*[!0-9]*|????*) cross_failure 'Invalid cross-host run status' ;;
esac
[ "$status" -le 255 ] || cross_failure 'Invalid cross-host run status'
if [ "$status" -eq 0 ]; then
    [ -f "$reply/$output_file" ] || cross_failure 'Missing cross-host output'
else
    [ -f "$reply/$result_file" ] || cross_failure 'Missing cross-host verdict'
fi

for artifact in "$reply/$output_file" "$reply/$result_file"; do
    [ -e "$artifact" ] || [ -L "$artifact" ] || continue
    [ -f "$artifact" ] && [ ! -L "$artifact" ] ||
        cross_failure "Invalid cross-host result $artifact"
    [ ! -d "./${artifact##*/}" ] ||
        cross_failure "Cross-host result conflicts with local directory ${artifact##*/}"
done
for capture in "$reply/$runtime_prefix"??????; do
    [ -e "$capture" ] || [ -L "$capture" ] || continue
    [ -d "$capture" ] && [ ! -L "$capture" ] ||
        cross_failure "Invalid cross-host capture $capture"
    destination="./${capture##*/}"
    if [ -e "$destination" ] || [ -L "$destination" ]; then
        cross_failure "Cross-host capture already exists: $destination"
    fi
done
for capture in "$reply/$runtime_prefix"??????; do
    [ -d "$capture" ] || continue
    mv "$capture" . || cross_failure "Cannot publish cross-host capture $capture"
done
for artifact in "$reply/$output_file" "$reply/$result_file"; do
    [ -f "$artifact" ] || continue
    mv -f "$artifact" . || cross_failure "Cannot publish cross-host result $artifact"
done
collected=true
CROSS_TRANSFER
  emitExplicitExitRecord($script, "status");
  print {$script} 'exit "$status"', "\n";
  close($script) or error("can't close $run_script: $!");
  return {recipe => $run_script};
}

#==============
#
# Process a single test.
#
sub processTest {
  my $test = shift;
  my @test_list = @_;

  # Issue a warning if we can't find all source files.
  # No warning if TESTS is set, though.
  if (getEnvVar("TESTS") eq "") {
    my $file;
    for $file (@test_list) {
      if (! -f "$unit_src_dir/$file") {
	warning("can't find file $file for test $test");
	return;
      }
    }
  }

  #
  # Set up TESTNAME/TESTBASE variables.  This needs to be done prior to
  # the creation of the env save file, since we want it to be captured.
  #
  my $testbase = chopSrcExtension($test);
  $ENV{"TESTNAME"} = $test;
  $ENV{"TESTBASE"} = $testbase;
  
  #
  # Set up HP_BE_DEBUG if triage is enabled. This needs to be done prior to the
  # creation of the env save, since we want it to be captured. Use local
  # pathname for the keep directory so that there is no need to manage the
  # testbase directory.
  #
  my $do_triage = doTriage();
  $ENV{"HP_BE_DEBUG"} = "KEEP=${testbase}.keep:NOCOPY" if $do_triage;
  my $keep_dir = getHpBeDebugKeepDir();

  #  
  # Customize options for the test
  #
  my %save_env = %ENV;
  customizeOptions($this_unit, $test, 0);

  trace("starting test $this_unit/$test");

  my $v;
  verbose("regressionDriver.pm: srcs for ${test}:");
  for $v (@test_list) {
    &verbose(" + $v");
  }

  #
  # Create a separate subdir in the work dir in which we
  # will perform the test
  #
  unlink "./$testbase";
  if (! mkpath "./$testbase") {
    error("can't create ./$testbase (out of disk space?)");
  }
  if (! chdir "./$testbase" ) {
    error("can't access newly created dir ./$testbase");
  }

  #
  # Handle RUN_TESTS_HOOK, if present
  #
  my @metascript_list = ();
  my %phase_logs;
  my @auxiliary_links;
  my $rt_hooks = getEnvVar("RUN_TESTS_HOOKS");
  if ($rt_hooks ne "") {
    emitRunTestsHooks(\@metascript_list, "RUN_TESTS_HOOKS", $rt_hooks, 
		      $this_unit, $test);
  }

  #
  # Set up for multiple iterations if enabled
  #
  my $iter;
  my $iterations = getEnvVar("MULTIPLE_ITERATIONS");
  my $single_iter = 1;
  if ($iterations ne "") {
    # Sanity checking
    if (! $iterations =~ /^\s*\d+\s*$/) {
      main:error("can't parse setting for MULTIPLE_ITERATIONS; $iterations");
    }
    $single_iter = 0;
    if (! symlink("./${testbase}.iter_1.env", "${testbase}.env")) {
      error("can't create symlink for main env file (out of disk space?)");
    }
  } else {
    $iterations = 1;
  }

  #
  # Main loop. We will go through this loop once in the normal case,
  # or several times if MULTIPLE_ITERATIONS is set.
  #
  my $i;
  foreach $i ( 1 .. $iterations ) {

    # 
    # Customize options for this iteration. Has to be done after setting
    # ITERATION for multi-iteration testing.
    #
    my $iterdesc = "";
    my $itertag = "";
    if (! $single_iter) {
      unCustomizeOptions(\%save_env);
      $ENV{"ITERATION"} = "$i";
      customizeOptions($this_unit, $test, 0);
      $iterdesc = " (iteration $i)";
      $itertag = ".iter_$i";
    }
    
    #
    # Set error and output suffixes, error and output filenames
    #
    my $errtag = getRequiredEnvVar("ERROR_MASTER_SUFFIX");
    my $outtag = getRequiredEnvVar("OUTPUT_MASTER_SUFFIX");
    my $comperr_file   = "${testbase}.${errtag}";
    my $runout_file    = "${testbase}.${outtag}";
    my $triageout_file = "${testbase}.triage.${outtag}";

    #
    # Emit a file or a file that captures the environment. This file
    # will be sourced by various scripts that we generate. 
    #
    my $esave_file = "./${testbase}${itertag}.env";
    emitEnvSaveFile($esave_file, $this_unit);

    # 
    # Here we take care of things that have to be done once for
    # the entire test (as opposed to things that are done on
    # each iteration
    #
    if ($i == 1) {
      # 
      # Populate the dir with soft links to the sources. We also create a 
      # link for the FLOW_DATA file, if there is one, as well as everything
      # that is listed in TEST_AUXFILES.
      #
      my $f;
      my @file_list = @test_list;
      my $fd = getEnvVar("FLOW_DATA");
      if ($fd ne "") {
	push @file_list, "$fd";
      }
      if ($test =~ /\S+\.list/) {
	push @file_list, $test;
      }
      my $af_list = getEnvVar("TEST_AUXFILES");
      if ($af_list ne "") {
	push @file_list, split / /, $af_list;
      }
      my $stdin_input = getEnvVar("RUN_STDIN_INPUT");
      if ($stdin_input) {
        -f "$unit_src_dir/$stdin_input" or error("Input file $unit_src_dir/$stdin_input does not exist");
        push @file_list, $stdin_input;
      }
      if (-f "$unit_src_dir/${testbase}.tmconfig") {
	push @file_list, "${testbase}.tmconfig";
      }
      for $f (@file_list) {
	# 
	# Don't symbolic link to anything that is already an 
	# absolute pathname.
	#
	my $fc = substr $f, 0, 1;
	if ($fc eq "/") {
	  next;
	}
	my $tf = "$unit_src_dir/$f";
	my $b = basename($f);
	unlink $b;
	# only link things that exist
	if (-e $tf) {
	  if (! symlink($tf, "$f")) {
	    error("can't create symlink for $f (out of disk space?)");
	  }
	}
      }
      # 
      # Populate the dir with soft links to files generated when
      # compiling the file in TEST_AUXMODDIR
      #
      my $test_auxmoddir = getEnvVar("TEST_AUXMODDIR");
      if ($test_auxmoddir ne "") {
        my $auxdir = "../$test_auxmoddir";
        opendir(my $aux, $auxdir) or error("can't open auxiliary build directory $auxdir: $!");
        for my $name (grep !/^\./, readdir($aux)) {
          my $target = "$auxdir/$name";
          next unless -e $target;
          unlink($name);
          symlink($target, $name) or error("can't create auxiliary symlink for $name: $!");
          push(@auxiliary_links, [$name, "$test_auxmoddir/$name"]);
        }
        closedir($aux);
      }
    }

    #
    # Pre-iteration hook, if present
    #
    my $pre_iter_hooks = getEnvVar("PRE_ITERATION_HOOKS");
    if ($pre_iter_hooks ne "") {
      emitIterationHooks(\@metascript_list, $pre_iter_hooks, $i,
			 "pre", "PRE_ITERATION_HOOKS", 
			 $this_unit, $test);
    }

    # 
    # Generate the compile script
    #
    my $comp_script = "${testbase}${itertag}.compile.sh";
    my $has_hooks = generateCompileScript($comp_script, $testbase, \@test_list,
                                          $comperr_file, $unit_src_dir, $esave_file);
    $phase_logs{$comp_script} = $comperr_file;
    my $compile_phase = $has_hooks ? {recipe => $comp_script} : $comp_script;
    push @metascript_list, ($compile_phase, "compile${iterdesc}",
			    "LongCompilation");

    # 
    # Now the link script
    #
    if (doLink()) {
      my $link_script = "${testbase}${itertag}.link.sh";
      generateLinkScript($link_script, $testbase, \@test_list, $comperr_file,
			 $unit_src_dir, $esave_file);
      $phase_logs{$link_script} = $comperr_file;
      push @metascript_list, ($link_script, "link${iterdesc}", "LongLinking");
    }
    
    # 
    # Run script, plus run output compare
    #
    if (envVarIsTrue("RUN_TESTS") && ! envVarIsTrue("CT_NEG")) {
      my $run_script = "${testbase}${itertag}.run.sh";
      my $run_options = getEnvVar("RUN_OPTIONS");
      my $run_phase = generateRunScript($run_script, $testbase, $runout_file, $esave_file,
                                        $run_options);
      $phase_logs{$run_script} = $runout_file;
      push @metascript_list, ($run_phase, "run${iterdesc}", "LongExec");

      if (envVarIsTrue("OUTPUT_COMPARE") && !envVarIsTrue("RUN_TESTS_NEG")) {
        my $rdiff_script = "${testbase}${itertag}.compare-${outtag}.sh";
        generateCompareScript($rdiff_script, $testbase, $test,
	  		      $unit_src_dir, $runout_file,
			      $outtag, "RUNTIME_OUTPUT_QUALIFIERS",
			      "OUTPUT_MASTER_EMPTY",
			      "NoMasterOut", "OUTPUT_FILTERS",
			      "OUTPUT_COMPARE_SCRIPT", $esave_file);
        push @metascript_list, ($rdiff_script, 
	  		        "execution output compare${iterdesc}",
			        "LongCompare");
      }
    }

    #
    # Compiler/linker error output diff, if enabled.
    #
    if (doCtDiff()) {
      my $cdiff_script = "${testbase}${itertag}.compare-${errtag}.sh";
      generateCompareScript($cdiff_script, $testbase, $test,
			    $unit_src_dir, $comperr_file,
			    $errtag, "ERROR_OUTPUT_QUALIFIERS",
			    "ERROR_MASTER_EMPTY",
			    "NoMasterErr", "ERROR_FILTERS",
			    "ERROR_COMPARE_SCRIPT", $esave_file);
      push @metascript_list, ($cdiff_script, 
			      "compiler/error output compare${iterdesc}",
			      "LongCompare");
    }

    #
    # Generate triage script if the keep directory is present
    #
    if ($keep_dir) {
        my $triage_script   = "${testbase}${itertag}.triage.sh";
        generateTriageScript($triage_script, $testbase, $itertag, 
                             $keep_dir, $triageout_file, $esave_file);
    }

    #
    # Post-iteration hook, if present
    #
    my $post_iter_hooks = getEnvVar("POST_ITERATION_HOOKS");
    if ($post_iter_hooks ne "") {
      emitIterationHooks(\@metascript_list, $post_iter_hooks, $i,
			 "post", "POST_ITERATION_HOOKS", 
			 $this_unit, $test);
    }
    unCustomizeOptions(\%save_env);
  }
  if (! $single_iter) {
    delete $ENV{"ITERATION"};
  }
  
  #
  # String all of the scripts together into a meta-script, then 
  # execute the meta-script. 
  #
  my $meta_script = 
      generateMetaScript($testbase, $me_fullpath, \%phase_logs, @metascript_list);

  # Perl for some reason installs a sigfpe handler that is 
  # different from the Unix default. This cause certain tests
  # that perform divide by zero to fail. Work around this.
  my $sigfpe = $SIG{FPE} || 'DEFAULT';
  $SIG{'FPE'} = 'DEFAULT';

  #
  # Run meta-script.
  #
  verbose("regressionDriver.pm: starting meta-script $meta_script");
  system("./$meta_script");
  verbose("regressionDriver.pm: meta-script $meta_script complete");

  # Restore Perl's buggered FPE handler
  if ( defined($sigfpe) ) {
    $SIG{'FPE'} = $sigfpe;
  } else {
    delete $SIG{'FPE'};
  }

  #
  # Record the test result into CTI_MSGS_FILE
  #
  my $res = readAndRecordTestResult("$this_unit/$test", $testbase);
  my $successful_test = ($res eq "SuccessExec")? 1 : 0;

  # uncustomize options for this test
  unCustomizeOptions(\%save_env);

  #
  # Remove TESTNAME/TESTBASE settings.
  #
  delete $ENV{"TESTNAME"};
  delete $ENV{"TESTBASE"};

  #
  # Clean up triage settings
  #
  if ($do_triage) {
      delete $ENV{"HP_BE_DEBUG"};
      cleanTriageKeepDirectory($keep_dir, $res);
  }
  
  #
  # Fix pathnames in keep/buildlog.xml for when it is moved to SAVED_TEST_WORK_DIR
  #
  fixTriageKeepDirectory($keep_dir, $this_unit, $testbase) if $keep_dir;

  # return to top-level dir
  chdir ".." || 
      error("can't change directory to .. after test $test");
  
  #
  # Clean up
  #
  my $tooldir = getRequiredEnvVar("CTI_TOOLDIR");
  if (! envVarIsTrue("CLEAN") || ! $successful_test) {
    # These links move from the case subdirectory to the unit directory.
    # Keep them relative to the copied support objects, not worker scratch.
    for my $link (@auxiliary_links) {
      my ($name, $target) = @$link;
      my $path = "./$testbase/$name";
      my $existing = readlink($path);
      next unless defined($existing) && $existing eq "../$target";
      unlink($path) && symlink($target, $path) or error("can't relocate auxiliary symlink for $name: $!");
    }
    #
    # Relocate everything in test dir to the parent.  Lots 
    # of non-portable stuff here (e.g. not portable to VMS).
    #
    rename "./$testbase", "./.$testbase" ||
	error("rename ./$testbase ./.$testbase failed");
    # system("${tooldir}/mv -f ./.$testbase/* ./.$testbase/.??* . 2> /dev/null");
    my $out = qx(${tooldir}/mv -f ./.$testbase/* ./.$testbase/.??* . 2>&1);
    verbose("regressionDriver.pm: ${tooldir}/mv -f ./.$testbase/* ./.$testbase/.??* . 2> /dev/null, out=$out, $!");
    rmdir "./.$testbase" || verbose("regressionDriver.pm: rmdir ./.$testbase , $!");
  } else {
    # 
    # Delete the entire subdir.
    #
    #system("${tooldir}/rm -rf ./$testbase");
    my $out = qx(${tooldir}/rm -rf ./$testbase 2>&1);
    verbose("regressionDriver.pm: ${tooldir}/rm -rf ./$testbase;\n result=$out");
  }

  trace("completed test $this_unit/$test; result=$res");
}

#------------- end -------------

1;
