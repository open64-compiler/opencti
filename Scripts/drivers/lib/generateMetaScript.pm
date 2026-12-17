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
package generateMetaScript;

use strict;

use Exporter ();
use vars qw( @ISA @EXPORT $VERSION );
@ISA = qw( Exporter );
@EXPORT = qw(&generateMetaScript &emitIterationHooks &emitRunTestsHooks &hookInvocations &emitExplicitExitRecord);
$VERSION = "1.00";

use File::Temp qw(tempfile);
use FindBin;
use Text::ParseWords qw(shellwords);
use lib "$FindBin::Bin/lib";
use getEnvVar;
use invokeScript;
use emitScriptUtils;
use locateTools;
use cti_error;

# Subroutine: generateMetaScript
#
# Usage: $script = generateMetaScript($testname,
#                                     $driverpath,
#                                     \%phase_logs,
#                                     $script1, $tag1, $longerr1,
#                                     $script2, $tag2, $longerr2,
#                                     ...);
#
# This routine emits a "meta-script" for invoking a series
# of lower-level scripts as part of a test invocation. The assumption
# is that each of the component scripts performs some particular
# step for the test, e.g. compile, link etc. 
#
# First argument for this routine is that test name, second argument
# is path of the calling driver module. The third argument maps stage
# scripts to their output or diagnostic files for collection. Remaining arguments are
# tuples of the form 
# 
#    <script,tag,longerrtag>
#
# "script" is a saved recipe filename, an array of hook arguments, or
# a recipe record for a phase that reports its explicit exit status.
# "tag" describes the phase, and "longerrtag" is the verdict on timeout.
#
# The convention for each of the component scripts is that they
# return non-zero exit status if the phase fails, in which case
# testing stops.
#
# The main additional thing that this script adds is the imposition
# of time limits on the various phases.
# 


sub generateMetaScript
{
  my $test = shift;
  my $driver_path = shift;
  my $phase_logs = shift;
  my $count = 1;

  my $meta_script = "${test}.sh";
  local *SCRIPT;
  open (SCRIPT, "> $meta_script") or 
      error("can't open $meta_script (out of disk space?)");
  emitScriptPreamble(\*SCRIPT, $test, "Top-level driver", $driver_path);

  my $tooldir = getRequiredEnvVar("CTI_TOOLDIR");
  print SCRIPT "${tooldir}/rm -f ${test}.result\n";
  print SCRIPT ". ./${test}.env\n";
  
  my $is_collect = $ENV{CTI_COLLECT_DATA} && $ENV{CTI_COLLECT_DATA} =~ /^true$/i;
  if ($is_collect) {
    my ($revision, $vendor) = split /\s+/, getEnvVar("COMPILER_VERSION"), 2;
    my $log_basename = shell_literal($test);
    print SCRIPT "COLLECT_TEST=$log_basename\n";
    print SCRIPT <<'COLLECT_SETUP';
# The collection folder may contain whitespace and other literal characters.
if [ -z "$CTI_COLLECT_DATA_LOGDIR" ]; then
    printf '%s\n' 'CTI_COLLECT_DATA_LOGDIR is required for data collection' >&2
    exit 1
fi
COLLECT_DIR=$CTI_COLLECT_DATA_LOGDIR
case "$COLLECT_DIR" in
    /*) ;;
    *) COLLECT_DIR=./$COLLECT_DIR ;;
esac
COLLECT_STEM="$COLLECT_DIR/$COLLECT_TEST.$(date +%Y_%m_%d).$$"
COLLECT_FILE="$COLLECT_STEM.log"

collection_error() {
    printf 'Cannot create Classic collection log %s\n' "$COLLECT_FILE" >&2
    exit 1
}

mkdir -p "$COLLECT_DIR" || collection_error
COLLECT_SEQUENCE=0
# Workers can reuse PIDs on the same day. Reserve each candidate exclusively
# so a concurrent worker cannot claim the same log.
while [ -e "$COLLECT_FILE" ] || [ -L "$COLLECT_FILE" ] ||
      ! (umask 077; set -C; : > "$COLLECT_FILE") 2>/dev/null; do
    if [ ! -e "$COLLECT_FILE" ] && [ ! -L "$COLLECT_FILE" ]; then
        collection_error
    fi
    COLLECT_SEQUENCE=$((COLLECT_SEQUENCE + 1))
    COLLECT_FILE="$COLLECT_STEM.$COLLECT_SEQUENCE.log"
done

collect_recipe() {
    # Log the saved command as text. Never interpret the recipe to report it.
    awk -v target="$2" '
        /^# variable-expanded / { expanded = 1; in_section = 1; next }
        in_section && /^#$/ { in_section = 0; next }
        in_section { print; next }
        target != "" && /(^|\/)gmake[[:space:]]/ && $0 ~ ("[[:space:]]" target "[[:space:]]") {
            fallback = fallback $0 "\n"
        }
        END { if (!expanded) printf "%s", fallback }
    ' "$1"
}

{
    printf '%s\n' '#--- Header' "DATE=$(date +%Y-%m-%d_%H%M)" "USER=$USER"
COLLECT_SETUP
    for my $entry ("TESTUNIT=" . get_test_unit(), "VENDOR=" . ($vendor // ''),
                   "REVISION=" . ($revision // ''), "OS_DISTRO=" . get_os_distro()) {
      print SCRIPT "    printf '%s\\n' ", shell_literal($entry), "\n";
    }
    print SCRIPT <<'COLLECT_HEADER';
    printf '%s\n\n' "HOSTNAME=$(hostname)"
    printf '%s\n' "C compiler=$CC" "CXX compiler=$CXX" "FC compiler=$FC"
    printf '%s\n' "Data mode flag=$DATA_MODE_FLAG" "OPT level=${CTI_OPT_SIGN}O$OPT_LEVEL"
    printf '%s\n' "C flags=$CFLAGS $CC_OPTIONS $EXTRA_CFLAGS"
    printf '%s\n' "CXX flags=$CXXFLAGS $CXX_OPTIONS $EXTRA_CXXFLAGS"
    printf '%s\n' "FC flags=$FC_OPTIONS $EXTRA_FFLAGS" "LD flags=$LDFLAGS $EXTRA_LDFLAGS"
    printf '%s\n' "ALL flags=$CFLAGS $CC_OPTIONS $EXTRA_CFLAGS $CXXFLAGS $CXX_OPTIONS $EXTRA_CXXFLAGS $FC_OPTIONS $EXTRA_FFLAGS $LDFLAGS $EXTRA_LDFLAGS"
} >> "$COLLECT_FILE" || exit 1
COLLECT_HEADER
  }

  # Each param after test is name of script
  while (@_) {
    my $scr = shift;
    my $tag = shift;
    my $longErrTag = shift;
    my $is_hook = ref($scr) eq "ARRAY";
    my $explicit_exit = ref($scr) eq "HASH";
    if ($is_hook) {
      $scr = generateHookScript($scr);
    }
    elsif ($explicit_exit) {
      $scr = $scr->{recipe};
    }

    my $fc = substr $scr, 0, 1;
    my $cmd = "$scr";
    if ($fc ne "/") {
      chmod 0777, "$scr" unless $is_hook;
      $cmd = "./$scr";
    }

    #
    # Pass on any pass on any top-level cmd line arguments to
    # *.compile.sh and *.link.sh. 
    #
    if ($scr =~ /\.compile.sh$/ || $scr =~ /\.link.sh$/) {
      $cmd = "$cmd \$\*";
    }

    my $limit_script = getEnvVar("LIMIT");
    my $limit_options = getEnvVar("LIMIT_OPTIONS");
    my $time_limit = getEnvVar("TIME_LIMIT");
    my $extra_post_time_limit = getEnvVar("EXTRA_POST_TIME_LIMIT");
    my $filesize_limit = getEnvVar("FILESIZE_LIMIT");
    my $do_limit = 0; 
    if ($time_limit ne "" || $filesize_limit ne "") {
      $do_limit = 1;
      if ($limit_script eq "") {
	error("can't apply filesize/time limit, since LIMIT var not set");
      }
      my $tl = "";
      if ($time_limit ne "") {
	$tl = " -m\$TIME_LIMIT";
      }
      my $fsl = "";
      if ($filesize_limit ne "") {
	$fsl = " -f\$FILESIZE_LIMIT";
      }
      my $lo = "";
      if ($limit_options ne "") {
	$lo = " $limit_options";
      }

# Calculation done if flexible value passed to EXTRA_POST_TIME_LIMIT

     if ($extra_post_time_limit ne "") {
     my @val =  split(//, $extra_post_time_limit);
     if ($val[0] eq "*") {
     if ($extra_post_time_limit =~ m/(\d+)/) {
     $time_limit = $time_limit * $1;
     print SCRIPT "\n# TIME_LIMIT in ${test}.env is updated when flexible value passed to EXTRA_POST_TIME_LIMIT \n";
     print SCRIPT "\nsed \'s\/export TIME_LIMIT=\"[^]]*\"\/export TIME_LIMIT=\"$time_limit\"\/g\' ${test}.env > tmp && mv tmp ${test}.env\n";
     print SCRIPT ". ./${test}.env\n";
      }
     }
    }
      $cmd = "\$LIMIT${tl}${fsl}${lo} $cmd";
      print SCRIPT "\#\n";
      print SCRIPT "\# Step $count: $tag\n";
      print SCRIPT "\#\n";
      $count ++;
    }

    my $record_phase_status = $do_limit && ($is_hook || $explicit_exit);
    my $hook_env = "";
    if ($record_phase_status) {
      print SCRIPT 'if ! hook_status_file=$(mktemp ./.cti-hook-status.XXXXXX); then', "\n";
      print SCRIPT "  printf '%s\\n' LimitInternalError > ", shell_literal("./$test.result"), "\n";
      print SCRIPT "  exit 1\nfi\n";
      $hook_env = 'CTI_HOOK_STATUS_FILE="$hook_status_file" ';
    }

    if ($is_collect) {
      my $label = ucfirst $tag;
      if ($is_hook) {
        print SCRIPT "printf '%s\\n' ", shell_literal("Hook recipe: ./$scr"), ' >> "$COLLECT_FILE"', "\n";
      }
      elsif (exists $phase_logs->{$scr}) {
        my ($phase) = split / /, $tag;
        my %targets = (compile => "compile", run => "validate");
        print SCRIPT "printf '\\n%s\\n' ", shell_literal("#--- $label CMD"), ' >> "$COLLECT_FILE"', "\n";
        print SCRIPT "printf '%s\\n' ", shell_literal("Recipe: ./$scr"), ' >> "$COLLECT_FILE"', "\n";
        print SCRIPT "collect_recipe ", shell_literal("./$scr"), " ", shell_literal($targets{$phase} // ''),
                     ' >> "$COLLECT_FILE"', "\n";
      }
      print SCRIPT "printf '\\n%s\\n' ", shell_literal("#---   $label started"), ' >> "$COLLECT_FILE"', "\n";
      print SCRIPT 'COLLECT_TMP=$(mktemp "$COLLECT_FILE.XXXXXX") || exit 1', "\n";
      print SCRIPT "$hook_env\$CTI_TIME_COMMAND $cmd > \"\$COLLECT_TMP\" 2>&1\n";
    }
    else {
      print SCRIPT "$hook_env$cmd\n";
    }

    print SCRIPT "RET=\$\?\n";
    if ($record_phase_status) {
      print SCRIPT 'hook_status=$(cat "$hook_status_file")', "\n";
      print SCRIPT 'rm -f "$hook_status_file"', "\n";
    }

    if ($is_collect) {
      if (exists $phase_logs->{$scr}) {
        my $stage_log = shell_literal("./$phase_logs->{$scr}");
        print SCRIPT "if [ -f $stage_log ]; then cat $stage_log >> \"\$COLLECT_FILE\"; fi\n";
      }
      print SCRIPT 'if cat "$COLLECT_TMP" >> "$COLLECT_FILE"; then rm -f "$COLLECT_TMP"; fi', "\n";
      print SCRIPT "printf '%s %s\\n' ", shell_literal("#---   " . ucfirst($tag) . " finished:"),
                   ' "$RET" >> "$COLLECT_FILE"', "\n";
      print SCRIPT 'if [ "$RET" -ne 0 ]; then printf "%s\n" Done. >> "$COLLECT_FILE"; fi', "\n";
    }

    if ($do_limit) {
      # Limit.pl has special returns codes:
      # 142: limit exceeded
      # 143: fatal error of some sort
      print SCRIPT 'if [ "$hook_status" != "$RET" ]; then', "\n" if $record_phase_status;
      print SCRIPT "if (test \$RET -eq 142) then echo $longErrTag > ${test}.result ; exit 1 ; fi\n";
      print SCRIPT "if (test \$RET -eq 143) then echo LimitInternalError > ${test}.result ; exit 1 ; fi\n";
      print SCRIPT "fi\n" if $record_phase_status;
    }
    if ($is_hook) {
      print SCRIPT 'if [ "$RET" -ne 0 ]; then', "\n";
      print SCRIPT "  printf '%s exited with status %s\\n' ", shell_literal($tag), ' "$RET" >&2', "\n";
      print SCRIPT "  printf '%s\\n' ScriptInternalError > ", shell_literal("./$test.result"), "\n";
      print SCRIPT '  exit "$RET"', "\nfi\n";
    }
    else {
      print SCRIPT "if (test \$RET -ne 0) then exit 1 ; fi\n";
    }
  }

  print SCRIPT "\#\n";
  print SCRIPT "\# test passed; script complete \n";
  print SCRIPT "echo SuccessExec > ${test}.result\n";
  print SCRIPT 'printf "%s\n" Done. >> "$COLLECT_FILE"', "\n" if $is_collect;
  print SCRIPT "exit 0\n";
  close SCRIPT;
  chmod 0777, "$meta_script";
  return $meta_script;
}

# The configured hook list allows quoting for filenames with whitespace.
# Shellwords parses the list without expansions. Keep the interpreter,
# its flags, the filename and each driver argument as separate values.
sub hookInvocations {
  my ($setting, $option, @args) = @_;
  return () unless $setting =~ /\S/;

  my @hooks = shellwords($setting);
  error("Invalid hook list for $option: $setting") unless @hooks;
  my @commands;
  for my $hook (@hooks) {
    error("Empty hook name in $option") if $hook eq "";
    my $path = locateRunHook($hook);
    push @commands, [getScriptInterpList($path), $path, @args];
  }
  return @commands;
}

# Classic's limiter joins its arguments into a shell command. Pass it a
# single, shell-safe filename and keep the hook's literal arguments here.
sub generateHookScript {
  my ($arguments) = @_;
  my ($script, $name) = tempfile(".cti-hook-XXXXXXXX", SUFFIX => ".sh");
  print {$script} "#!/bin/sh\nHOOK_STATUS=0\n";
  print {$script} join(" ", map { shell_literal($_) } @$arguments), ' || HOOK_STATUS=$?', "\n";
  emitExplicitExitRecord($script, "HOOK_STATUS");
  print {$script} 'exit "$HOOK_STATUS"', "\n";
  close($script) or error("can't close hook recipe $name: $!");
  chmod(0755, $name) or error("can't make hook recipe $name executable: $!");
  return $name;
}

# Explicit exits can use the limiter's reserved codes. Reuse the private
# phase status file for both hooks and completed cross-host runs.
sub emitExplicitExitRecord {
  my ($script, $status) = @_;
  print {$script} "explicit_exit=\$$status\n";
  print {$script} <<'EXIT_RECORD';
case "$explicit_exit" in
    142|143)
        if [ -n "${CTI_HOOK_STATUS_FILE:-}" ]; then
            printf '%s\n' "$explicit_exit" > "$CTI_HOOK_STATUS_FILE" || exit 1
        fi
        ;;
esac
EXIT_RECORD
}

sub emitIterationHooks {
  my ($phases, $setting, $iteration, $tag, $option, $unit, $test) = @_;
  my @args = ($iteration, $unit);
  push @args, $test if defined($test) && $test ne "";
  for my $command (hookInvocations($setting, $option, @args)) {
    push @$phases, ($command, "$tag-iter hook (iteration $iteration)", "LongIterationHook");
  }
}

sub emitRunTestsHooks {
  my ($phases, $option, $setting, $unit, $test) = @_;
  my @args = ($unit);
  push @args, $test if defined($test) && $test ne "";
  for my $command (hookInvocations($setting, $option, @args)) {
    push @$phases, ($command, "$option hook", "LongHook");
  }
}

sub get_os_distro {
    my $os_distro = 'Unknown';

    my $etc_issue = qx(cat /etc/issue 2>&1);
    if ($etc_issue =~ /(SUSE|Red Hat|Debian|openSUSE)\s+(.*?)[\(\[\]]/) {
        $os_distro = "$1 $2";
        $os_distro =~ s/SUSE Linux Enterprise Server/SLES/            if $os_distro =~ /SUSE/;
        $os_distro =~ s/Red Hat Enterprise Linux Server release/RHEL/ if $os_distro =~ /Red Hat/;
        $os_distro =~ s/openSUSE/SUSE/                                if $os_distro =~ /openSUSE/;
    }
    return $os_distro;
}

sub get_test_unit {
    my $test_unit = 'Unknown';
    if ($ENV{UNITSRCPATH} =~ /(Applications|SPEC|Regression|Lang)\/(.*)\/\S+$/ ) {
        $test_unit = qq($1/$2); 
        $test_unit =~ s|/|:|g;
    }
    return $test_unit;
}


1;



