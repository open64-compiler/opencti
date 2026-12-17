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

use Cwd qw(abs_path getcwd);
use File::Basename qw(basename dirname);
use File::Find;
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
sub getHpBeDebugKeepDir {
  for my $option (split /:/, getEnvVar("HP_BE_DEBUG")) {
    return "keep" if $option eq "KEEP";
    return formatHpBeDebug($1, 0) if $option =~ /\AKEEP=(.+)\z/s;
  }
  return undef;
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
# Flat cases lose their temporary directory. Directory tests keep the saved case name.
sub fixTriageKeepDirectory
{
  my ($triage_keep_dir, $test_dir, $testbase, $saved_case) = @_;
  my $worker = getEnvVar("TEST_WORK_DIR");
  my $saved = getEnvVar("SAVED_TEST_WORK_DIR");
  return unless length($worker) && length($saved);

  if ($test_dir && $testbase) {
    $worker = "$worker/$test_dir/$testbase";
    $saved = "$saved/$test_dir";
    $saved .= "/$saved_case" if defined $saved_case;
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
sub cleanTriageKeepDirectory {
  my ($triage_keep_dir, $result) = @_;
  return unless defined($triage_keep_dir) && length($triage_keep_dir);

  my $keep = File::Spec->canonpath($triage_keep_dir);
  my $root = !-l $keep && -d $keep ? abs_path($keep) : undef;
  my $workspace = getcwd();
  unless (defined($root) && index($root, "$workspace/") == 0) {
    cti_error::warning("Cannot clean triage KEEP outside the case or through a link: $keep");
    return;
  }

  # Only the driver-created KEEP directory reaches this routine.
  if ($result eq "SuccessExec") {
    system("rm", "-rf", $root) == 0 or cti_error::warning("Cannot remove triage KEEP $root");
    return;
  }

  my (@generated, %linked);
  find({no_chdir => 1, wanted => sub {
    my $path = $File::Find::name;
    return if $path eq $root;
    # The historical cleanup's ./* excluded top-level hidden entries.
    if (substr($path, length($root) + 1, 1) eq ".") {
      $File::Find::prune = 1;
      return;
    }
    if (-l $path) {
      my $target = abs_path($path);
      $linked{$target} = 1 if defined($target) && index($target, "$root/") == 0;
      return;
    }
    return unless -f $path;
    return if basename($path) =~ /\A(?:buildlog\.xml\z|_ipa|buildme\z|Makefile\z)/;
    push @generated, $path;
  }}, $root);

  # Preserve a linked file or directory inside KEEP with the link itself.
  for my $file (@generated) {
    my $ancestor = $file;
    $ancestor = dirname($ancestor) until $ancestor eq $root || $linked{$ancestor};
    next unless $ancestor eq $root;
    unlink($file) or cti_error::warning("Cannot remove generated KEEP file $file: $!");
  }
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

