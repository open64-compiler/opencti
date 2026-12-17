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
package customizeOptions;

#
# Options customization functions for CTI drivers. When making
# any changes to this module, be sure to run the Regression/ctidriver
# group afterwards to insure that you have not broken anything.
#

use strict;
#use warnings;
use Exporter ();
use vars qw( @ISA @EXPORT $VERSION );
@ISA = qw( Exporter );
@EXPORT = qw(&customizeOptions &unCustomizeOptions &sharedTestOptionComponents);
$VERSION = "1.00";

use FindBin;
use lib "$FindBin::Bin/lib";
use readTmConfigFile;
use readTestLevelCustomizableOptions;
use chopSrcExtension;
use getEnvVar;
use cti_error;

# Private subroutine: installVarSetting
# 
# Arguments: $1 -- variable to customize
#            $2 -- value to set var to 
#            $3 -- group/test level of customization, e.g. 
#                  "Regression_bbopt_mumble".
#
# Overrides the specified setting.
#
sub installVarSetting {
  my $var = shift;
  my $val = shift;
  
  $ENV{$var} = $val;
}

# Get the resolved value at this level, falling back to the environment.
sub getCustomizedEnvVar {
  my ($var, $settings) = @_;
  return $settings->{$var} // getEnvVar($var);
}

# Private subroutine: validateTLCO
# 
# Arguments: $1 -- option
#            $2 -- tmconfig setting it appears in
#            $3 -- tmconfig path
#            $4 -- ref of hash containing test level customizable options 
# 
# Checks to make sure option is ok for appearing in tmconfig file.
#
sub validateTLCO {
  my $v = shift;
  my $setting = shift;
  my $tmconfig_path = shift;
  my $tco_hashref = shift;

  # check hash
  if (! defined($$tco_hashref{$v})) {
    my $tag = (($setting eq $v) ? "" : " in setting $setting");
    error("customizeOptions: error -- tmconfig file $tmconfig_path sets variable $v${tag} (not present on master list of test-level customizable options)");
  }
}

# Qualifier values come from the same resolved leaf settings for every
# target, before qualifiers are appended to any of those source values.
sub addQualifiers {
  my ($qualifiers, $resolved, $settings, $separator) = @_;
  for my $option (keys %$qualifiers) {
    my $value = getCustomizedEnvVar($option, $settings);
    for my $name (split ' ', $qualifiers->{$option}) {
      my $suffix = getCustomizedEnvVar($name, $resolved);
      $value .= "$separator$suffix" if $suffix ne "";
    }
    $settings->{$option} = $value;
  }
}

# Private subroutine: append_or_prepend
# 
# Arguments: $1 -- value to append or prepend 
#            $2 -- "pre" or "post"
#            $3 -- string to append or prepend to 
#
# This tiny helper appends/prepends options onto an existing string.
#
sub append_or_prepend {
  my $v = shift;
  my $tag = shift;
  my $res = shift;
  if (!defined $v || $v eq "") {
    return $res;
  }
  if ($res eq "") {
    return $v;
  }
  if ($tag eq "pre") {
    return "$v $res";
  } else {
    return "$res $v";
  }
}

# Private subroutine: apply_prepost
# 
# Arguments: $1 -- "pre" or "post" tag
#            $2 -- EXTRA option we're looking at (may include iter)
#            $3 -- leaf flag
#            $4 -- hash of variables from the tmconfig (also final hash)
#            $5 -- hash of var settings from level-specific environment
#
# This helper routine handles applying of EXTRA_PRE_* and EXTRA_POST_*
# options. Unlike most other cases in options customizatio, the EXTRA
# options are additive, which means that if you have multiple settings
# at a level (for example, a Regression_foo_EXTRA_PRE_DATA_MODE setting
# and a setting in the Regression/foo tmconfig), then the settings
# need to be glommed together instead of one overriding the other.
#
# Return value is as follows. For the non-leaf case, we return ""
# (indicating that no extra work needs to be done). In the leaf
# case, we return a blob to be appended or prepended to the TCO
# in question, assuming that there is a blob to be applied.
#
sub apply_prepost {
  my $tag = shift;
  my $prepostvar = shift;
  my $leaf = shift;
  my $vhashref = shift;
  my $lhashref = shift;

  my $contrib = "";
  $contrib = append_or_prepend(getEnvVar("$prepostvar"), $tag, $contrib );
  $contrib = append_or_prepend($$vhashref{ $prepostvar }, $tag, $contrib );
  $contrib = append_or_prepend($$lhashref{ $prepostvar }, $tag, $contrib );
    
  if ($leaf) {
    return $contrib;
  } else {
    if ($contrib ne "") { 
      $$vhashref{$prepostvar} = "$contrib";
    }
    return "";
  }
}

# Private subroutine: collectEnvSettingsAtLevel
# 
# Arguments: $1 -- environment variable formulation for path. Ex: for
#                  unit "Regression/bbopt", epath = "Regression_bbopt"
#            $2 -- ref of hash containing test level customizable options 
#
# This routine walks the environment and collects all path-specific 
# variable settings that apply to this particular point in the test
# source hierarchy. For example, if called with epath set to 
# "SPEC_SPECint2000", it will collect all environment variable settings
# of the form "SPEC_SPECint2000_<var>=<setting>", including all the
# assorted variants including EXTRA_PRE, etc. The result is returned
# as a hash.
#
sub collectEnvSettingsAtLevel {
  my ($path, $customizable) = @_;
  my %settings;
  for my $name (keys %ENV) {
    next unless $name =~ /^\Q$path\E_(.+)\z/;
    my $key = $1;
    my $option = $key;
    if (!exists($customizable->{$option})) {
      $option =~ s/^EXTRA_(?:PRE|POST)_//;
      $option =~ s/_(?:ITERATION_\d+|X?QUALIFIERS)\z//;
    }
    $settings{$key} = $ENV{$name} if exists $customizable->{$option};
  }
  return %settings;
}

# Private subroutine: customizeForLevel
# 
# Arguments: $1 -- path to unit
#            $2 -- name of test (or "" if we're not processing a test)
#            $3 -- environment variable formulation for path. Ex: for
#                  unit "Regression/bbopt", epath = "Regression_bbopt"
#            $4 -- ref of hash containing test level customizable options 
#            $5 -- leaf boolean: if true, we are customizing for a
#                  leaf node in the groups hierarchy
#            $6 -- historical literal test prefix, if different
#
# This helper routine customizes options for a particular group, unit,
# or test. 
#
# Our overall strategy will be to build up a hash containing variables
# that we need to customize at this level, then we'll walk through
# hash and customize everything we find.
#
sub customizeForLevel {
  my $unitpath = shift;
  my $testname = shift;
  my $epath = shift;
  my $hashref = shift;
  my $leaf = shift;
  my $legacy_path = shift;
  my %tco_hash = %$hashref;
  my $iter = getEnvVar("ITERATION");

  #
  # Step 1: process tmconfig file for entity. We check to make sure
  # that each variable mentioned in the tmconfig file is on the master
  # list of test-level customizable options.  The exceptions to this
  # rule are add-ons such as <VAR>_QUALIFIERS, <VAR>_QUALIFIERS,
  # <VAR>_ITERATION_*.  and EXTRA_{PRE,POST}_<VAR>.  Also, we need to
  # special case ERROR_OUTPUT_QUALIFIERS and
  # RUNTIME_OUTPUT_QUALIFIERS-- these feed directly into the
  # regression script.  
  #
  my %vhash;
  my %thash;
  my $tmconfig_path = getEnvVar("CTI_GROUPS") . "/${unitpath}/";
  if ($testname ne "") {
    #
    # If we have a specific test, check tmconfig.env and
    # then change tmconfig_path to check for test specific env.
    #

    if (-f "${tmconfig_path}/tmconfig.env") {
      %thash = readTmConfigEnvFile("${tmconfig_path}/tmconfig.env", $testname);
    }
    $tmconfig_path = "${tmconfig_path}Src/${testname}.";
  }
  $tmconfig_path = "${tmconfig_path}tmconfig";
  if (-f $tmconfig_path) {
    # 
    # Read in the contents of the file
    #
    %vhash = readTmConfigFile($tmconfig_path);
  }

  # Merge thash into vhash, vhash takes precedence if they define same var.

  for my $env (keys %thash) {
    $vhash{$env} = $thash{$env} if ! exists $vhash{$env};
  }

  if (%vhash) {
    #
    # Perform checking of variables. Order is important here.
    #
    my $v;
    for $v (keys %vhash) {
      if ($v =~ /^EXTRA_PRE_(.+)_ITERATION_\d+$/) {
	validateTLCO($1, $v, $tmconfig_path, \%tco_hash);
	next;
      }
      if ($v =~ /^EXTRA_POST_(.+)_ITERATION_\d+$/) {
	validateTLCO($1, $v, $tmconfig_path, \%tco_hash);
	next;
      }
      if ($v =~ /^(.+)_ITERATION_(\d+)$/) {
	validateTLCO($1, $v, $tmconfig_path, \%tco_hash);
	next;
      }
      if ($v =~ /^(.+)_X?QUALIFIERS$/) {
	if ($v eq "ERROR_OUTPUT_QUALIFIERS" ||
	    $v eq "RUNTIME_OUTPUT_QUALIFIERS") {
	  next;
	}
	validateTLCO($1, $v, $tmconfig_path, \%tco_hash);
	next;
      }
      if ($v =~ /^EXTRA_PRE_(.+)$/) {
	validateTLCO($1, $v, $tmconfig_path, \%tco_hash);
	next;
      }
      if ($v =~ /^EXTRA_POST_(.+)$/) {
	validateTLCO($1, $v, $tmconfig_path, \%tco_hash);
	next;
      }
      validateTLCO($v, $v, $tmconfig_path, \%tco_hash);
    }
  }

  #
  # Collect the set of environment variables that are targets
  # for this specific level.
  #
  my %lhash;
  %lhash = collectEnvSettingsAtLevel($legacy_path, \%tco_hash) if defined $legacy_path;
  %lhash = (%lhash, collectEnvSettingsAtLevel($epath, \%tco_hash));

  # A campaign with iterations applies leaf transformations only once the
  # driver has selected an iteration.
  my $iterations = $lhash{'MULTIPLE_ITERATIONS'} // $vhash{'MULTIPLE_ITERATIONS'};
  $leaf = 0 if defined($iterations) && $iter eq "";

  for my $key (keys %lhash) {
    if ($key =~ /_X?QUALIFIERS\z/ ||
        (!$leaf && $key =~ /_ITERATION_\d+\z/ && $key !~ /^EXTRA_(?:PRE|POST)_/)) {
      $vhash{$key} = $lhash{$key};
    }
  }
  if (!$leaf) {
    my %at_level = (%vhash, %lhash);
    for my $key (keys %at_level) {
      if ($key =~ /^EXTRA_(PRE|POST)_.+_ITERATION_\d+\z/) {
        apply_prepost(lc($1), $key, $leaf, \%vhash, \%lhash);
      }
    }
  }

  #
  # Walk through each TCO and apply the appropriate settings.
  #  
  my $tco;
  for $tco (sort keys %tco_hash) {

    # First vanilla customizations. Environment takes precedence
    # over tmconfig setting.
    #
    if (defined $lhash{ $tco }) {
      $vhash{ $tco } = $lhash { $tco };
    }

    if ($iter ne "" && $leaf) {
      my $key = "${tco}_ITERATION_${iter}";
      my $value = $lhash{$key} // $vhash{$key} // $ENV{$key};
      $vhash{$tco} = $value if defined $value;
    }

    # Now handle vanilla EXTRA_PRE/EXTRA_POST. These are rather tricky.  In
    # the case of non-leaf customizations, we add to the EXTRA_{PRE,POST}
    # environment variable setting, otherwise we add to the tco itself.
    # We also examine the iteration flavors of pre-post at this point
    # as well.
    #
    my $epretco = "EXTRA_PRE_${tco}";
    my $pre = apply_prepost("pre", $epretco, $leaf, \%vhash, \%lhash);
    my $eposttco = "EXTRA_POST_${tco}";
    my $post = apply_prepost("post", $eposttco, $leaf, \%vhash, \%lhash);
    my $ipre = "";
    my $ipost = "";
    if ($iter ne "" && $leaf) {
      my $epretcoi = "${epretco}_ITERATION_${iter}";
      $ipre = apply_prepost("pre", $epretcoi, $leaf,
			    \%vhash, \%lhash);
      my $eposttcoi = "${eposttco}_ITERATION_${iter}";
      $ipost = apply_prepost("post", $eposttcoi, $leaf,
			     \%vhash, \%lhash);
    }
    if ($ipre ne "" || $pre ne "" || $post ne "" || $ipost ne "") {
      my $rawval = getCustomizedEnvVar($tco, \%vhash);
      my $final = "";
      $final = append_or_prepend($pre, "pre", $rawval);
      $final = append_or_prepend($ipre, "pre", $final);
      $final = append_or_prepend($post, "post", $final);
      $final = append_or_prepend($ipost, "post", $final);
      $vhash{$tco} = "$final";
    }
  }
  
  #
  # Step 3: handle the <VAR>_QUALIFIERS feature. If the variable
  # FOO_QUALIFIERS is set to "BAR BAZ" then append the settings
  # of $BAR and $BAZ to the value previously set up for FOO.
  # We only apply qualifiers if this is a leaf customization-- 
  # we don't want to be continually adding things to the setting
  # of FOO at each level.
  #
  if ($leaf) {
    my %qualifiers_vhash;
    my %xqualifiers_vhash;
    for $tco (sort keys %tco_hash) {
      my $qualsetting = getCustomizedEnvVar("${tco}_QUALIFIERS", \%vhash);
      if ($qualsetting ne "") {
	$qualifiers_vhash{ $tco } = $qualsetting;
      }
      my $xqualsetting = getCustomizedEnvVar("${tco}_XQUALIFIERS", \%vhash);
      if ($xqualsetting ne "") {
	$xqualifiers_vhash{ $tco } = $xqualsetting;
      }
    }
    my %resolved = %vhash;
    addQualifiers(\%qualifiers_vhash, \%resolved, \%vhash, ".");
    addQualifiers(\%xqualifiers_vhash, \%resolved, \%vhash, "");
  }
  
  # 
  # Install the variable settings
  #
  my $var;
  my $itag = (($iter ne "") ? " iteration $iter" : "");
  verbose("customizeOptions: settings at level $unitpath $testname${itag}:");
  for $var (sort keys %vhash) {
    verbose("+ $var = $vhash{$var}");
    installVarSetting($var, $vhash{$var});
  }
}

sub normalizeOptionComponent {
  my ($name) = @_;
  $name =~ s/[^A-Za-z0-9_]/_/g;
  return $name;
}

# A normalized key is an alias only when it identifies one test basename.
# Use the discovered unit membership before any run selection is applied.
sub sharedTestOptionComponents {
  my ($tests) = @_;
  my (%first, %shared);
  for my $test (@$tests) {
    my $name = chopSrcExtension($test);
    my $component = normalizeOptionComponent($name);
    $first{$component} //= $name;
    $shared{$component} = 1 if $first{$component} ne $name;
  }
  return \%shared;
}

# Subroutine: customizeOptions
#
# Usage: customizeOptions($groupandunit, $test, 0, $shared) # for test in unit
#        customizeOptions($groupandunit, "", $nonleaf) # for unit
#
# Customizes options for a particular unit or test. First parameter
# is group/unit for for test (ex: Regression/bbopt), second parameter
# is invidual test name (ex: foo.c). Third parameter indicates whether
# we need to perform options customization for the entire path leading
# from the root to this unit; this flag is typically only set for
# clients that are not unit drivers.
#
# We assume with this routine that if $test is set to a meaningful
# value, then group/unit option customization has already been
# performed. 
#
sub customizeOptions 
{
  my $groupandunit = shift;
  my $test = shift;
  my $nonleaf = shift;
  my $shared = shift;

  my %tco_hash = readTestLevelCustomizableOptions();

  my @components = split /\//, $groupandunit;
  my $comp;
  my $path = "";
  my $epath = "";
  
  if (! $test) {
    #
    # Perform group/unit level customization.
    #
    for $comp (@components) {
      $path = (($path eq "") ? $comp : "${path}/$comp");
      my $ecomp = normalizeOptionComponent($comp);
      $epath = (($epath eq "") ? $ecomp : "${epath}_$ecomp");
      my $leaf = 0;
      if (! $nonleaf && ($path eq $groupandunit)) {
	$leaf = 1;
      }
      customizeForLevel("${path}",
			"",
			$epath,
			\%tco_hash, 
			$leaf);
    }
  } else {
    #
    # Do test level customization.
    #
    if ($nonleaf) {
      error("can't do test-level customization with non-leaf set");
    }
    my $testname = chopSrcExtension($test);
    for $comp (@components) {
      $path = (($path eq "") ? $comp : "${path}/$comp");
      my $ecomp = normalizeOptionComponent($comp);
      $epath = (($epath eq "") ? $ecomp : "${epath}_$ecomp");
    }
    my $test_component = normalizeOptionComponent($testname);
    $test_component = $testname if defined($shared) && $shared->{$test_component};
    my $legacy_path = $test_component ne $testname ? "${epath}_${testname}" : undef;
    customizeForLevel($path, $testname, "${epath}_${test_component}", \%tco_hash, 1, $legacy_path);
  }
 
  # We're done
  return;
}

# Subroutine: unCustomizeOptions
#
# Usage: unCustomizeOptions(%saved_env)
#
# Restores options (environment) to the values saved
# in the save_env argument.
#
sub unCustomizeOptions 
{
  my $saved_env = shift;
  # In cygwin/Windows, perl crashes if %ENV = ... 
  # Use the following code instead 
  for my $key (keys %ENV) {
     delete $ENV{$key};
  }

  for my $name (keys %$saved_env) {
     $ENV{$name} = $saved_env->{$name};
  }
  verbose("unCustomizeOptions: restoring %ENV");
}

1;
