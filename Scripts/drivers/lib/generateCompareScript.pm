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

use Time::Local;
use POSIX;

sub emitFilterCode
{
  my ($fh, $test, $tag, @filters) = @_;
  my $move = shell_literal(getRequiredEnvVar("CTI_TOOLDIR") . "/mv");
  my $raw = shell_literal("$test.raw.$tag");

  print $fh 'filter_input="$compare_prefix"', $raw, "\n";
  print $fh "if [ ! -f \"\$FILE\" ] || [ -d \"\$filter_input\" ] || ! $move -f \"\$FILE\" \"\$filter_input\"; then\n";
  print $fh "    compare_failure \"Cannot preserve unfiltered comparison input \$FILE\" FilterInternalError\n";
  print $fh "fi\n";

  my $count = 0;
  for my $filter (@filters) {
    my $filter_path = shell_literal(locateFilter($filter));
    my $interp = getScriptInterp($filter) // "";
    my $out = shell_literal("$test.$tag.filt." . ++$count);
    print $fh 'filter_output="$compare_prefix"', $out, "\n";
    print $fh "if [ -L \"\$filter_output\" ] || ! $interp $filter_path \"\$filter_input\" > \"\$filter_output\"; then\n";
    print $fh "    compare_failure ", shell_literal("Filter failed: $filter"), " FilterInternalError\n";
    print $fh "fi\n";
    print $fh 'filter_input="$filter_output"', "\n";
  }

  print $fh "if [ -d \"\$FILE\" ] || ! $move -f \"\$filter_input\" \"\$FILE\"; then\n";
  print $fh "    compare_failure \"Cannot publish filtered comparison input \$FILE\" FilterInternalError\n";
  print $fh "fi\n";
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
  open (SCRIPT, "> $compare_script") or 
      error("can't open $compare_script (out of disk space?)");
  emitScriptPreamble(\*SCRIPT, $test, "\*.${tag} comparison", 
                     "generateCompareScript", $esave_file);

  print SCRIPT "RESULT_FILE=", shell_literal("$test.result"), "\n";
  print SCRIPT <<'COMPARE_SETUP';
compare_failure() {
    printf '%s\n' "$1" >&2
    printf '%s\n' "$2" > "$RESULT_FILE"
    exit 1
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
      print SCRIPT "if [ ! -f ", shell_literal($emaster), " ]; then\n";
      print SCRIPT "    compare_failure ", shell_literal("Cannot find comparison master $emaster"), " ",
                   shell_literal($nomaster_tag), "\n";
      print SCRIPT "fi\n";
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
  print SCRIPT <<'COMPARE_INPUT';
compare_prefix=
if [ "$#" -gt 0 ] && [ -n "$1" ]; then
    alternate=$1
    case "$alternate" in
        -*) alternate=./$alternate ;;
    esac
    if [ ! -f "$alternate" ]; then
        compare_failure "Cannot read alternate comparison input $alternate" CompareInternalError
    fi
    compare_dir=$(mktemp -d ./.cti-compare.XXXXXX) ||
        compare_failure "Cannot create alternate comparison directory" CompareInternalError
    compare_prefix="$compare_dir/"
    FILE="$compare_prefix$FILE"
    cp "$alternate" "$FILE" ||
        compare_failure "Cannot copy alternate comparison input $alternate" CompareInternalError
    printf 'Alternate comparison files saved in %s\n' "$compare_dir" >&2
fi
COMPARE_INPUT

  # Use the same ordered filters for the campaign output and a replay input.
  my @filters = split " ", getEnvVar($filt_var);
  if (@filters) {
    verbose("*.$tag filters for $test: @filters");
    emitFilterCode(\*SCRIPT, $test, $tag, @filters);
  }

  # A comparator's exit status signals internal errors. Its stdout carries
  # the Classic result tag when the comparison finds a difference.
  my $csname = getEnvVar($cscript_var);
  if ($csname eq "") {
    error("compare script not specified (no setting for $cscript_var)");
  }
  my $cs = shell_literal(locateCompareScript($csname));
  my $cs_interp = getScriptInterp($csname) // "";
  my $tooldir = getRequiredEnvVar("CTI_TOOLDIR");
  my $remove = shell_literal("$tooldir/rm");
  my $move = shell_literal("$tooldir/mv");
  my $case = shell_literal($testname);
  print SCRIPT 'compare_report="$compare_prefix"', shell_literal("$test.$tag.res"), "\n";
  print SCRIPT "if ! $cs_interp $cs $case \"\$FILE\" \"\$MASTER\" > \"\$compare_report\"; then\n";
  print SCRIPT "    $remove -f \"\$compare_report\"\n";
  print SCRIPT "    compare_failure 'Comparison script failed' CompareInternalError\n";
  print SCRIPT "fi\n";
  print SCRIPT "if [ -s \"\$compare_report\" ]; then\n";
  print SCRIPT "    $move -f \"\$compare_report\" \"\$RESULT_FILE\"\n";
  print SCRIPT "    exit 1\n";
  print SCRIPT "fi\n";
  print SCRIPT "$remove -f \"\$compare_report\"\n";
  print SCRIPT "exit 0\n";

  close SCRIPT;
}

#------------------------------------------------------------------
 sub generateDatediff {
      my $delta = (time - (stat(shift))[9])/(60*60*24);
      return (floor($delta) < 32 ? floor($delta) : 32); 
}

#------------------------------------------------------------------
 

1;

