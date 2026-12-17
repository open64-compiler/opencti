#!/usr/bin/env perl
# Export a trusted Classic schedule for the read-only dashboard.
use strict;
use warnings;
use FindBin qw($RealBin);
use lib "$RealBin/../lib";
use CTI_lib;
use TestInfo;
use Cwd qw(abs_path);
use JSON::PP;
use Digest::SHA;
use File::Basename qw(basename);

our (@Test_Schedule, %SCHED_Menu, $SCHED_Title, $SCHED_old_log, $SCHED_show_setup,
     $SCHED_Cache_dir, $SCHED_known_failures, $SCHED_filterout_KF);
# Operator compatibility for trusted executable schedules and caches.
if (@ARGV && $ARGV[0] eq '--operator-cache') {
    shift @ARGV;
    die "Supply one absolute cache file path\n" unless @ARGV == 1 && $ARGV[0] =~ m{^/} && -f $ARGV[0];
    my $cache = CTI_lib::retrieve_cache($ARGV[0]);
    print JSON::PP->new->utf8->encode($cache || {});
    exit;
}
my $operator = @ARGV && $ARGV[0] eq '--operator-schedule';
shift @ARGV if $operator;
my $editable = @ARGV && $ARGV[0] eq '--editable-failures';
my $failures = $editable || (@ARGV && $ARGV[0] eq '--failures');
shift @ARGV if $failures;
die "Usage: export-classic-schedule [--failures|--editable-failures] /absolute/path/site.sched\n"
    unless @ARGV == 1 && $ARGV[0] =~ m{^/} && -f $ARGV[0];
my $schedule = abs_path($ARGV[0]);
my $status = do $schedule;
die "Unable to load schedule: " . ($@ || $! || "schedule returned false") . "\n" unless $status;

if ($operator) {
    my @tests;
    for my $test (@Test_Schedule) {
        my %fields = %$test;
        delete $fields{_permitted};
        push @tests, \%fields;
    }
    print JSON::PP->new->utf8->encode({
        rows => \@tests, cache_dir => $SCHED_Cache_dir,
        home => $CTI_lib::CTI_HOME, shell => $CTI_lib::Secure_Shell,
        cleartool => $CTI_lib::CT,
    });
    exit;
}

my @rows;
for my $test (@Test_Schedule)
{
    my %logs = map { $_ => scalar $test->get_logname($_) } qw(mon tue wed thu fri sat sun xxx);
    push @rows, {
        options => $test->{OPTIONS},
        view => $test->{VIEW},
        tag => $test->{WRKROOT} || $test->{VIEW},
        actions => $test->{ACTIONS},
        color => $test->{CELLCOLOR},
        logs => \%logs,
    };
}
my $json = JSON::PP->new->utf8->canonical->pretty;
if ($failures) {
    print $json->encode(failure_snapshot());
    exit;
}
print $json->encode({
    schema => 'opencti.classic-schedule/v1',
    schedule => $schedule,
    title => $SCHED_Title || 'Schedule',
    defaults => {
        old_log => $SCHED_old_log ? JSON::PP::true : JSON::PP::false,
        show_setup => $SCHED_show_setup ? JSON::PP::true : JSON::PP::false,
    },
    menu => \%SCHED_Menu,
    rows => \@rows,
});

# Executable Classic caches are evaluated only by this local, operator-run export.
sub failure_snapshot {
    my $cache_dir = $SCHED_Cache_dir || "$CTI_lib::CTI_HOME/data/" . basename($schedule) . "..cache_dir";
    my @days = qw(mon tue wed thu fri sat sun);
    my %caches = map { $_ => CTI_lib::retrieve_cache("$cache_dir/errors.$_.cache") || {} } @days;
    my $known = CTI_lib::retrieve_cache("$cache_dir/errors.known_failures.cache") || {};
    my %codes = CTI_lib::get_failcodes("$CTI_lib::CTI_HOME/conf/TestResultTypes.conf");
    my @buckets;
    for my $index (0 .. $#Test_Schedule) {
        my $test = $Test_Schedule[$index];
        my @known;
        my %cells;
        my %seen;
        for my $day (@days) {
            my $log = $rows[$index]{logs}{$day};
            my $annotations = $known->{$log} || {};
            unless ($seen{$log}++) {
                push @known, map {failure_entry($_, $annotations->{$_}, \%codes)}
                    grep {ref($annotations->{$_}) eq 'HASH'} sort keys %$annotations;
            }
            my $cache = $caches{$day};
            my $result = $cache->{$log} || {};
            my @entries;
            for my $name (sort keys %$result) {
                next unless ref($result->{$name}) eq 'HASH';
                my $entry = failure_entry($name, $result->{$name}, \%codes);
                $entry->{has_message} = defined $result->{$name}->{ERR_MSG} ? JSON::PP::true : JSON::PP::false if $editable;
                $entry->{known} = CTI_lib::is_known_failure($test, $name, $result->{$name}, $known)
                    ? JSON::PP::true : JSON::PP::false;
                push @entries, $entry;
            }
            my ($digest, @reruns);
            if (-f $log && open(my $input, '<:raw', $log)) {
                $digest = Digest::SHA->new(256)->addfile($input)->hexdigest;
                close($input);
                my $work = CTI_lib::get_log_header($log)->{TEST_WORK_DIR};
                if ($work && opendir(my $folder, $work)) {
                    @reruns = map {"$work/$_"} sort grep { /^rerun\..*\.log$/ && -f "$work/$_" } readdir($folder);
                    closedir($folder);
                }
            }
            $cells{$day} = {
                log => $log, failures => \@entries, status => $result->{STATUS} || [],
                sha256 => $digest, reruns => \@reruns,
            };
        }
        push @buckets, {
            options => $rows[$index]{options}, view => $rows[$index]{view},
            days => [grep {$test->check_day($_)} @days],
            keywords => [split /,/, $test->{KEYWORDS}],
            known => [sort {$a->{test} cmp $b->{test}} @known],
            cells => \%cells,
        };
    }
    my %extra;
    if ($editable) {
        my @annotations;
        for my $log (sort keys %$known) {
            next unless ref($known->{$log}) eq 'HASH';
            for my $name (sort keys %{$known->{$log}}) {
                my $raw = $known->{$log}->{$name};
                next unless ref($raw) eq 'HASH';
                my $entry = failure_entry($name, $raw, \%codes);
                $entry->{has_message} = defined $raw->{ERR_MSG} ? JSON::PP::true : JSON::PP::false;
                $entry->{log} = $log;
                push @annotations, $entry;
            }
        }
        $extra{annotations} = \@annotations;
        $extra{codes} = \%codes;
    }
    return {
        %extra,
        schema => $editable ? 'opencti.classic-failures/v2' : 'opencti.classic-failures/v1', schedule => $schedule, cache_dir => $cache_dir,
        known_failures => $SCHED_known_failures ? JSON::PP::true : JSON::PP::false,
        hide_known => $SCHED_filterout_KF ? JSON::PP::true : JSON::PP::false,
        buckets => \@buckets,
    };
}

sub failure_entry {
    my ($name, $entry, $codes) = @_;
    my $type = $entry->{ERR_TYPE} // '';
    return {test => $name, type => $type, code => $codes->{$type},
            message => $entry->{ERR_MSG} // '', comment => $entry->{ERR_COMM} // '',
            date => $entry->{ERR_COMM_DATE} // ''};
}
