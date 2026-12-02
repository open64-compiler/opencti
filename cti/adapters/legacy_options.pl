# Read stock option values and, when requested, enumerate through the stock modules.
use strict;
use JSON::PP;
use lib '/opt/cti/lib', '/opt/cti/Scripts', '/opt/cti/Scripts/drivers/lib';
use CTI_lib;
use generateUnitList;
use collectTests;
use customizeOptions;
use readTestLevelCustomizableOptions;
require 'tmUtilities.pl';

sub writeErrLog { die "$_[0]\n"; }

open my $request_file, '<', '/cti-options/request.json' or die $!;
my $request = decode_json(do { local $/; <$request_file> });
close $request_file;

my $home = '/opt/cti';
my $groups = '/tmp/opencti/input/groups';
$CTI_lib::CTI_HOME eq $home or die "Unexpected Test Manager installation\n";
@ENV{qw(CTI_TARGET_OS CTI_TARGET_ARCH CTI_TARGET_OS_RELEASE)} = (get_osname(), get_osarch(), get_osrelease());

my %customizable = readTestLevelCustomizableOptions();
my @customizable = sort grep { /^[A-Za-z_][A-Za-z_0-9]*$/ } keys %customizable;
my %known = map { $_ => 1 } (@customizable, @{$request->{global}}, 'CTI_HOME', 'CTI_GROUPS',
                            'ERROR_OUTPUT_QUALIFIERS', 'RUNTIME_OUTPUT_QUALIFIERS');

sub observed {
    my @keys = grep { $known{$_} || /^(?:Regression|Applications|ScriptSuites)_[A-Za-z_0-9]+$/ ||
                      (/^(?:EXTRA_PRE_|EXTRA_POST_)([A-Za-z_0-9]+)$/ && $known{$1}) ||
                      (/^([A-Za-z_0-9]+)_(?:X?QUALIFIERS|ITERATION_[0-9]+)$/ && $known{$1}) } keys %ENV;
    return { map { $_ => $ENV{$_} } @keys };
}

loadOptions("$home/conf/default.conf");
$ENV{CTI_COMPILE_HOST_OS} = $ENV{CTI_TARGET_OS} unless defined $ENV{CTI_COMPILE_HOST_OS};
$ENV{DATA_MODE_CHECK} = 'true' unless defined $ENV{DATA_MODE_CHECK};
$ENV{CTI_GROUPS} = $groups;
my @layers = (['worker conf/default.conf', observed()]);

if ($request->{mode} ne 'defaults') {
    %ENV = (%ENV, %{$request->{early}});
    push @layers, ['-px', observed()];
    $ENV{USER_OPTIONS_FILE} = '/tmp/opencti/input/run.opt';
    loadOptions($ENV{USER_OPTIONS_FILE});
    push @layers, ['stock run.opt', observed()];
    if (-f '/tmp/opencti/input/extra.opt') {
        loadOptions('/tmp/opencti/input/extra.opt');
        push @layers, ['stock extra.opt', observed()];
    }
    %ENV = (%ENV, %{$request->{late}});
    $ENV{CTI_GROUPS} = $groups;
    push @layers, ['-x', observed()];
}

my %catalog;
if ($request->{mode} eq 'oracle') {
    my %base = %ENV;
    my @units = generateUnitList();
    for my $unit (@units) {
        %ENV = %base;
        customizeOptions($unit, '', 1);
        my %unit_options = %ENV;
        my %tests = collectTests($unit, "$groups/$unit/Src");
        for my $name (sort keys %tests) {
            %ENV = %unit_options;
            customizeOptions($unit, $name, 0);
            my %effective = map { $_ => $ENV{$_} } grep { $known{$_} && defined $ENV{$_} } keys %ENV;
            $catalog{"$unit/$name"} = {sources => $tests{$name}, options => \%effective};
        }
    }
}
print 'OPENCTI_CATALOG ' . JSON::PP->new->canonical->encode({customizable => \@customizable, layers => \@layers,
                                                            catalog => \%catalog}) . "\n";
