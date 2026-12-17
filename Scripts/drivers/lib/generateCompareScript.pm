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
package generateCompareScript;

use strict;

use Exporter ();
use vars qw( @ISA @EXPORT $VERSION );
@ISA = qw( Exporter );
@EXPORT = qw(&generateCompareScript &generateDatediff);
$VERSION = "1.00";

use FindBin;
use lib "$FindBin::Bin/lib";
use getEnvVar;
use emitScriptUtils;
use locateTools;
use locateMaster;
use invokeScript;
use extToCompiler;
use cti_error;

use Text::ParseWords qw(parse_line);
use Time::Local;
use POSIX;

# Use literal interpreter arguments and paths in the saved shell command.
sub comparisonCommand {
  my ($path) = @_;
  return join " ", map { shell_literal($_) } (getScriptInterpList($path), $path);
}

# Keep existing whitespace-delimited names literal. Quoted words are
# parsed separately so a legacy apostrophe in one name cannot absorb another.
sub comparisonFilters {
  my ($setting, $variable) = @_;
  my @filters;
  while ($setting =~ /\S/) {
    $setting =~ s/\A\s+//;
    my ($literal) = $setting =~ /\A(\S+)/;
    if (locateFilter($literal, 1)) {
      push @filters, $literal;
      substr($setting, 0, length($literal), "");
      next;
    }

    my ($word) = $setting =~ /\A((?:[^\s"'\\]++|'[^']*'|"(?:[^"\\]|\\.)*"|\\.)+)(?=\s|\z)/s;
    my ($filter) = defined($word) ? parse_line('\s+', 0, $word) : ();
    error("invalid filter path in $variable: $setting") unless defined($filter) && length($filter);
    push @filters, $filter;
    substr($setting, 0, length($word), "");
  }
  return @filters;
}

sub emitFilterCode
{
  my ($fh, $test, $tag, @filters) = @_;
  my $raw = shell_literal("$test.raw.$tag");
  print $fh 'filter_input="$compare_prefix"', $raw, "\n";
  print $fh <<'PRESERVE_RAW';
case "$filter_input" in -*) filter_input=./$filter_input ;; esac
if [ -d "$filter_input" ] ||
        ! cp -p "$FILE" "$compare_dir/raw" ||
        ! publish_compare_file "$compare_dir/raw" "$filter_input"; then
    compare_failure "Cannot preserve unfiltered comparison input $FILE" FilterInternalError
fi
PRESERVE_RAW

  my $count = 0;
  for my $filter (@filters) {
    my $command = comparisonCommand(locateFilter($filter));
    my $out = shell_literal("$test.$tag.filt." . ++$count);
    my $staged = '"$compare_dir/filter.' . $count . '"';
    print $fh 'filter_output="$compare_prefix"', $out, "\n";
    print $fh 'case "$filter_output" in -*) filter_output=./$filter_output ;; esac', "\n";
    print $fh "filter_dir=\"\$compare_dir/input.$count\"\n";
    print $fh <<'FILTER_COPY';
filter_copy="$filter_dir/${filter_input##*/}"
if [ -L "$filter_output" ] || [ -d "$filter_output" ] ||
        ! mkdir "$filter_dir" || ! cp "$filter_input" "$filter_copy" || ! chmod u+w "$filter_copy"; then
    compare_failure "Cannot stage filter input $filter_input" FilterInternalError
fi
FILTER_COPY
    print $fh "if ! $command \"\$filter_copy\" > $staged; then\n";
    print $fh "    compare_failure ", shell_literal("Filter failed: $filter"), " FilterInternalError\n";
    print $fh "fi\n";
    print $fh 'rm -f "$filter_copy" && rmdir "$filter_dir"', "\n";
    my $destination = $count == @filters ? '"$FILE"' : '"$filter_output"';
    print $fh "if ! publish_compare_file $staged $destination; then\n";
    print $fh "    compare_failure 'Cannot publish filtered comparison output' FilterInternalError\n";
    print $fh "fi\n";
    print $fh 'filter_input="$filter_output"', "\n";
  }
}

# Subroutine: generateCompareScript
#
# Usage: generateCompareScript($compare_script,
#                              $testbase, $test,
#			       $unit_src_dir,
#                              $output_file, 
#			       $output_tag,   # ex: 'err'
#                              $qualvar,      # ex: "ERROR_OUTPUT_QUALIFIERS",
#                              $nomasterr,    # ex: "NoMasterErr"
#                              $filtvar,      # ex: "ERROR_FILTERS",
#                              $cmpscript,    # ex: "ERROR_COMPARE_SCRIPT"
#                              $esave_file);
#
# This utility routine generates a script that performs a compiler/linker
# error output or runtime output compare. Filtering and invocation of 
# compare scripts is handled here.
#
sub generateCompareScript
{
  my $compare_script = shift;  # script name
  my $test = shift;            # test base name
  my $testname = shift;        # test src name
  my $unit_src_dir = shift;    # unit source directory
  my $new_file = shift;        # output or error output file
  my $tag = shift;             # either "err" or "ou"t
  my $qual_var = shift;        # {ERROR,RUNTIME}_OUTPUT_QUALIFIERS 
  my $empty_master = shift;    # {ERROR,OUTPUT}_EMPTY value
  my $nomaster_tag = shift;    # error condition if no master
  my $filt_var = shift;        # {ERROR,OUTPUT}_FILTER
  my $cscript_var = shift;     # {ERROR,OUTPUT}_COMPARE
  my $esave_file = shift;      # env save file name
  my $ct = "/usr/atria/bin/cleartool";
  local *SCRIPT;
  open (SCRIPT, ">", $compare_script) or
      error("can't open $compare_script (out of disk space?)");
  emitScriptPreamble(\*SCRIPT, $test, "\*.${tag} comparison", 
                     "generateCompareScript", $esave_file);

  my $move = shell_literal(getRequiredEnvVar("CTI_TOOLDIR") . "/mv");
  print SCRIPT "RESULT_FILE=", shell_literal("$test.result"), "\n";
  print SCRIPT "COMPARE_MOVE=$move\n";
  print SCRIPT <<'COMPARE_SETUP';
compare_prefix=
if [ "$#" -gt 0 ] && [ -n "$1" ]; then
    compare_dir=$(mktemp -d ./.cti-compare.XXXXXX) || exit 1
    compare_prefix="$compare_dir/"
    RESULT_FILE="$compare_prefix$RESULT_FILE"
    printf 'Alternate comparison files saved in %s\n' "$compare_dir" >&2
else
    compare_dir=$(mktemp -d ./.cti-compare-work.XXXXXX) || exit 1
fi
case "$RESULT_FILE" in -*) RESULT_FILE=./$RESULT_FILE ;; esac

publish_compare_file() {
    [ ! -d "$2" ] && "$COMPARE_MOVE" -f "$1" "$2"
}

compare_failure() {
    printf '%s\n' "$1" >&2
    printf '%s\n' "$2" > "$compare_dir/verdict" &&
        publish_compare_file "$compare_dir/verdict" "$RESULT_FILE" ||
        printf 'Cannot publish comparison verdict %s\n' "$RESULT_FILE" >&2
    printf 'Comparison evidence retained in %s\n' "$compare_dir" >&2
    exit 1
}

finish_compare() {
    if [ -z "$compare_prefix" ]; then
        rm -f "$compare_dir/comparator.stdout"
        rmdir "$compare_dir"
    fi
}
COMPARE_SETUP

  # 
  # Step 1: locate master file. If we can't find the appropriate
  # master, we embed an error into the script. If {ERROR,OUTPUT}_EMPTY
  # is set to "true", then use /dev/null for the master.
  # 
  my ($master_file, $emaster, $errmsg);
  if (envVarIsTrue($empty_master)) {
    $master_file = "/dev/null";
    $emaster = "/dev/null";
    print SCRIPT "MASTER=$emaster\n";
    $errmsg = "";
  } else {
    my $driver = extToCompiler($testname);
    my $symlname = "${test}.${tag}.master";
    ($master_file, $emaster, $symlname, $errmsg) =
	locateMaster($test, $driver, $tag, $qual_var, $unit_src_dir);
    my $day_val = 32;
    if (-e $ct && -e $master_file) {
	# if clearcase is available
        $day_val = generateDatediff($master_file);
        my @arr = split("\/", $emaster);
        my $m_file = $arr[-1];
        print SCRIPT "echo $day_val:$m_file:MasterFilechange > ./$testname.file\n" if (($day_val >= 0) && ($day_val < 30));
    }
    if ($master_file eq "") {
      print SCRIPT "\# EXPECTED MASTER LOCATION: $emaster\n";
      print SCRIPT "\# for test $test: $errmsg\n";
      $master_file = $emaster;
    }

    #
    # Step 1.5: symlink to master. In order to allow for auto
    # remaster to work, if we have a qualified error master file,
    # then make sure we also create a vanilla *.err.master link
    # that the auto script will pick up on.
    #
    unlink($symlname);
    symlink("$master_file", $symlname);
    print SCRIPT "MASTER=", shell_literal("./$symlname"), "\n";
    if ("$symlname" ne "${test}.${tag}.master") {
      my $auto_remaster_link = "${test}.${tag}.master";
      unlink($auto_remaster_link);
      symlink("$master_file", $auto_remaster_link);
    }
  }

  print SCRIPT "FILE=", shell_literal($new_file), "\n";
  print SCRIPT "MISSING_MASTER=", shell_literal($nomaster_tag), "\n";
  print SCRIPT "EXPECTED_MASTER=", shell_literal($emaster), "\n";
  my @filters = comparisonFilters(getEnvVar($filt_var), $filt_var);
  my $missing_file = @filters ? "FilterInternalError" : "CompareInternalError";
  print SCRIPT "MISSING_INPUT=$missing_file\n";
  print SCRIPT <<'COMPARE_INPUT';
if [ "$MASTER" != /dev/null ] && [ ! -f "$MASTER" ]; then
    compare_failure "Cannot find comparison master $EXPECTED_MASTER" "$MISSING_MASTER"
fi
if [ -n "$compare_prefix" ]; then
    alternate=$1
    case "$alternate" in -*) alternate=./$alternate ;; esac
    FILE="$compare_prefix$FILE"
    if [ ! -f "$alternate" ] || ! cp "$alternate" "$FILE"; then
        compare_failure "Cannot copy alternate comparison input $alternate" CompareInternalError
    fi
fi
case "$FILE" in -*) FILE=./$FILE ;; esac
if [ ! -f "$FILE" ]; then
    compare_failure "Cannot find comparison input $FILE" "$MISSING_INPUT"
fi
COMPARE_INPUT

  emitFilterCode(\*SCRIPT, $test, $tag, @filters) if @filters;

  # Exit 0 plus a single verdict tag is the Classic difference convention.
  my $csname = getEnvVar($cscript_var);
  error("compare script not specified (no setting for $cscript_var)") if $csname eq "";
  my $path = locateCompareScript($csname);
  my $command = comparisonCommand($path);
  my $case = shell_literal($testname);
  my $stock = getRequiredEnvVar("CTI_HOME") . "/Scripts/utils";
  print SCRIPT <<'COMPARE_REPLAY';
compare_cwd=.
compare_file="$FILE"
compare_master="$MASTER"
if [ -n "$compare_prefix" ]; then
    compare_cwd="$compare_dir"
    compare_file="${FILE#"$compare_prefix"}"
COMPARE_REPLAY

  # Site comparators can consume other files in their working directory.
  # The two stock wrappers only read the supplied output and master.
  if ($path ne "$stock/outDiff.pl" && $path ne "$stock/errDiff.pl") {
    my $perl = shell_literal(getEnvVar("CTI_PERL") || $^X);
    my $stager = shell_literal("$stock/stageCompareWorkspace.pl");
    print SCRIPT "    compare_cwd=\"\$compare_dir/workspace\"\n";
    print SCRIPT "    if ! $perl $stager . \"\$compare_cwd\" || ! cp \"\$FILE\" \"\$compare_cwd/\$compare_file\"; then\n";
    print SCRIPT "        compare_failure 'Cannot prepare private comparator workspace' CompareInternalError\n";
    print SCRIPT "    fi\n";
  }

  print SCRIPT <<'COMPARE_MASTER';
    if [ "$MASTER" != /dev/null ]; then
        compare_master="./${MASTER##*/}"
        if ! cp "$MASTER" "$compare_cwd/$compare_master"; then
            compare_failure "Cannot copy comparison master $MASTER" CompareInternalError
        fi
    fi
fi
COMPARE_MASTER
  print SCRIPT "if ! (cd \"\$compare_cwd\" && $command $case \"\$compare_file\" \"\$compare_master\") > \"\$compare_dir/comparator.stdout\"; then\n";
  print SCRIPT <<'COMPARE_RESULT';
    compare_failure 'Comparison script failed' CompareInternalError
fi

if [ -s "$compare_dir/comparator.stdout" ]; then
    # Preserve the raw reply for diagnostics when it is not one result tag.
    if ! LC_ALL=C awk '{ sub(/\r$/, ""); if (NR != 1 || $0 !~ /^[a-zA-Z][a-zA-Z0-9_]*$/) exit 1 }' "$compare_dir/comparator.stdout"; then
        compare_failure 'Comparison script emitted an invalid verdict' CompareInternalError
    fi
    if ! publish_compare_file "$compare_dir/comparator.stdout" "$RESULT_FILE"; then
        printf 'Cannot publish comparison verdict %s. Evidence retained in %s\n' "$RESULT_FILE" "$compare_dir" >&2
        exit 1
    fi
    finish_compare
    exit 1
fi

if [ -n "$compare_prefix" ]; then
    printf '%s\n' SuccessExec > "$RESULT_FILE" || exit 1
fi
finish_compare
exit 0
COMPARE_RESULT

  close(SCRIPT) or error("can't close $compare_script: $!");
}

#------------------------------------------------------------------
 sub generateDatediff {
      my $delta = (time - (stat(shift))[9])/(60*60*24);
      return (floor($delta) < 32 ? floor($delta) : 32); 
}

#------------------------------------------------------------------
 

1;

