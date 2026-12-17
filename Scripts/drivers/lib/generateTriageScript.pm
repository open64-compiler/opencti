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
package generateTriageScript;

use strict;

use Exporter ();
use vars qw( @ISA @EXPORT $VERSION );
@ISA = qw( Exporter );
@EXPORT = qw(&generateTriageScript &doTriage &getHpBeDebugKeepDir &fixTriageKeepDirectory &cleanTriageKeepDirectory);
$VERSION = "1.00";

use Cwd qw(getcwd);
use File::Basename qw(dirname);
use File::Spec;
use File::Temp qw(tempfile);
use FindBin;
use lib "$FindBin::Bin/lib";
use getEnvVar;
use emitScriptUtils;
use locateTools;
use locateMaster;
use invokeScript;
use extToCompiler;
use cti_error;


#
# Decide whether to create a triage script.
#
sub doTriage {
  # do triaging if CTI option TRIAGE is set and HP_BE_DEBUG and
  # MULTIPLE_ITERATIONS are not set
  my $triage = envVarIsTrue("TRIAGE");
  my $hp_be_debug_conflict         = getEnvVar("HP_BE_DEBUG") ne "";
  my $multiple_iterations_conflict = getEnvVar("MULTIPLE_ITERATIONS") ne "";
  return $triage && !$hp_be_debug_conflict && !$multiple_iterations_conflict;
}


#
# Returns true if HP_BE_DEBUG is set and KEEP is set
#
sub getHpBeDebugKeepDir 
{
    my $hp_be_debug = getEnvVar("HP_BE_DEBUG");
    return if (!$hp_be_debug);
    foreach my $option (split(/:/, $hp_be_debug)) { 
        next if !($option =~ /^KEEP/);
        return "keep" if $option eq "KEEP";
        $option =~ /^KEEP=(.*)$/;
        my $keep_dir = `echo $1`; # for shell variable expansion
        chomp($keep_dir);
        return $keep_dir
    }
}


#
# build hash table of result type and their triage type (rt or ct)
#
sub buildResultTypes {
  my $res = getEnvVar("CTI_HOME") . "/conf/TestResultTypes.conf";
  my %types = ();

  local(*FILE);
  open (FILE, "<$res") or cti_error::error("generateTriageScript: can't open $res");
  while (<FILE>) {
    # ignore comments and blank lines
    next if (/^\s*\#/ || /^\s*$/); 
    chomp;
    my @fields = split /@/;
    my $result = $fields[0];
    my @props  = split(/ /, $fields[2]);
    foreach my $prop (@props) {
        $types{$result} = "rt" if $prop eq "RT_TRIAGEABLE";
        $types{$result} = "ct" if $prop eq "CT_TRIAGEABLE";
    }
  }
  close FILE;
  return \%types;
}


#
# Fix metadata before the worker moves the test into the saved workspace.
# Regression and script cases lose the temporary basename directory.
sub fixTriageKeepDirectory
{
  my ($triage_keep_dir, $test_dir, $testbase) = @_;
  my $worker = getEnvVar("TEST_WORK_DIR");
  my $saved = getEnvVar("SAVED_TEST_WORK_DIR");
  return unless length($worker) && length($saved);

  if ($test_dir && $testbase) {
    $worker = "$worker/$test_dir/$testbase";
    $saved = "$saved/$test_dir";
  }
  return if $worker eq $saved;

  # A configured KEEP directory can outlive the worker outside its workspace.
  # Normalize trailing separators before checking the directory itself for a link.
  my $keep = File::Spec->canonpath($triage_keep_dir);
  if (!-l $keep && -d $keep) {
    relocate_file("$keep/buildlog.xml", [$worker, xml_path($worker)], xml_path($saved));
  }

  opendir(my $directory, ".") or return cti_error::warning("Cannot list triage recipes: $!");
  my $case = defined($testbase) ? qr/\Q$testbase\E/ : qr/.+/;
  my $old_shell_path = substr(shell_literal($worker), 1, -1);
  my $new_shell_path = substr(shell_literal($saved), 1, -1);
  for my $name (readdir($directory)) {
    next unless $name =~ /^$case(?:\.iter_[0-9]+)?\.triage\.sh\z/;
    relocate_file($name, [$old_shell_path], $new_shell_path);
  }
  closedir($directory);
}

sub xml_path {
  my ($path) = @_;
  $path =~ s/&/&amp;/g;
  $path =~ s/</&lt;/g;
  $path =~ s/>/&gt;/g;
  $path =~ s/"/&quot;/g;
  $path =~ s/'/&apos;/g;
  return $path;
}

sub relocate_file {
  my ($file, $sources, $replacement) = @_;
  return if -l $file || !-f $file;

  open(my $input, "<", $file) or return cti_error::warning("Cannot read triage file $file: $!");
  my $mode = (stat($input))[2];
  my $contents = do { local $/; <$input> };
  close($input) or return cti_error::warning("Cannot close triage file $file: $!");
  return unless defined($contents);
  return cti_error::warning("Cannot read mode for triage file $file") unless defined($mode);

  my $prefix = join "|", map { quotemeta $_ } @$sources;
  return unless $contents =~ s{(?<![^\s"'=<>])(?:$prefix)(?=[/\s"'<>]|\z)}{$replacement}g;

  # Replace the file rather than truncating a potentially shared inode.
  my ($output, $temporary) = eval { tempfile(".cti-relocate-XXXXXX", DIR => dirname($file)) };
  return cti_error::warning("Cannot stage relocated triage file $file: $@") unless $output;
  my $written = print {$output} $contents;
  my $closed = close($output);
  unless ($written && $closed && chmod($mode & 0777, $temporary) && rename($temporary, $file)) {
    my $error = $!;
    unlink($temporary);
    cti_error::warning("Cannot publish relocated triage file $file: $error");
  }
}


#
# clean up the triage keep directory from all the files that are not required
# for triaging or that can be regenerated later. Used to save space.
#
sub cleanTriageKeepDirectory
{
  my ($triage_keep_dir, $result) = @_;

  # check the keep directory actually exists
  my $dir_exists = (-e $triage_keep_dir && -d $triage_keep_dir);
  if (!$dir_exists) {
      cti_error::warning("Triage keep directory does not exist: $triage_keep_dir");
      return;
  }

  # if the test passed under TRIAGE, nuke the KEEP directory to save space
  if ($result eq "SuccessExec" && doTriage()) {
      system("rm -rf $triage_keep_dir");
      return;
  }

  # delete files that can be regenerated from the KEEP directory to save space
  my $selection = "! -name buildlog.xml";
  $selection .= " -a ! -name \"_ipa*\"";
  $selection .= " -a ! -name buildme";
  $selection .= " -a ! -name Makefile";
  system("cd $triage_keep_dir && find ./* $selection -exec rm -f \{\} \\;");
}


#
# generates a script that performs triaging using the KEEP
# directory specified in HP_BE_DEBUG.
#
sub generateTriageScript
{
  my $triage_script = shift;   # script name
  my $test          = shift;   # test base name
  my $itertag       = shift;   # iteration tag
  my $keep_dir      = shift;   # keep dir
  my $new_file      = shift;   # output file
  my $esave_file    = shift;   # env file

  # build list of test scripts to use
  my $cdiff_script = "${test}${itertag}.compare-err.sh";
  my $run_script   = "${test}${itertag}.run.sh";
  my $rdiff_script = "${test}${itertag}.compare-out.sh";
  my @ct_scripts = ();
  my @rt_scripts = ();
  push(@ct_scripts, $cdiff_script) if (-e $cdiff_script);
  push(@rt_scripts, $run_script)   if (-e $run_script);
  push(@rt_scripts, $rdiff_script) if (-e $rdiff_script);

  # Recipes already execute from the test directory. Keep local dependencies
  # relative so a restored workspace can be opened from a different path.
  my @args = ("--keep-directory", workspace_path($keep_dir), "--test-directory", ".");
  push(@args, "--ct-scripts", join(",", @ct_scripts)) if @ct_scripts;
  push(@args, "--rt-scripts", join(",", @rt_scripts)) if @rt_scripts;
  my $analyzer = workspace_path(getRequiredEnvVar("TRIAGE_SCRIPT"));

  open(my $script, ">", $triage_script) or error("can't open $triage_script: $!");
  emitScriptPreamble($script, $test, "triage", "generateTriageScript", $esave_file);
  print {$script} "unset HP_BE_DEBUG\n";
  print {$script} "RESULT_FILE=", shell_literal("$test.result"), "\n";
  print {$script} "TRIAGE_LOG=", shell_literal($new_file), "\n";
  print {$script} <<'TRIAGE_SETUP';
if [ -L "$TRIAGE_LOG" ] || { [ -e "$TRIAGE_LOG" ] && [ ! -f "$TRIAGE_LOG" ]; }; then
    printf 'Cannot write triage transcript %s\n' "$TRIAGE_LOG" >&2
    exit 1
fi
transcript_dir=$(mktemp -d ./.cti-triage-log.XXXXXX) || exit 1
run_triage() {
    if [ ! -f "$RESULT_FILE" ] || ! result=$(cat "$RESULT_FILE"); then
        printf 'Cannot read saved triage result %s\n' "$RESULT_FILE"
        return 1
    fi
    case "$result" in
TRIAGE_SETUP

  my $types = buildResultTypes();
  for my $result (sort keys %$types) {
    print {$script} "        ", shell_literal($result), ") error_type=", shell_literal($types->{$result}), " ;;\n";
  }
  print {$script} <<'TRIAGE_RESULT';
        *) printf 'Cannot triage this type of error: %s\n' "$result"; return 1 ;;
    esac
TRIAGE_RESULT
  print {$script} "    /usr/bin/perl -w ", join(" ", map { shell_literal($_) } ($analyzer, @args)),
                  " --error-type \"\$error_type\"\n";
  print {$script} <<'TRIAGE_RUN';
}
status=0
run_triage > "$transcript_dir/output" 2>&1 || status=$?
if ! mv -f "$transcript_dir/output" "$TRIAGE_LOG"; then
    printf 'Cannot publish triage transcript %s. Output saved in %s\n' "$TRIAGE_LOG" "$transcript_dir" >&2
    exit 1
fi
rmdir "$transcript_dir"
exit "$status"
TRIAGE_RUN
  close($script) or error("can't close $triage_script: $!");
  chmod(0777, $triage_script) or error("can't make $triage_script executable: $!");

}

sub workspace_path {
  my ($path) = @_;
  my $cwd = getcwd();
  return "." if $path eq $cwd;
  if (index($path, "$cwd/") == 0) {
    my $local = substr($path, length($cwd) + 1);
    return "./$local" unless $local =~ m{(?:^|/)\.\.(?:/|$)};
  }
  return $path;
}


1;

