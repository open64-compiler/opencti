"""Prepare a daily schedule for a qualified packaged local GCC campaign."""

from dataclasses import dataclass

from cti_regression import native_lno_schedule, native_sync_schedule
from cti_regression.native_schedule import packet_for, prepare, schedule_cli

ROOT = native_sync_schedule.ROOT
REVISION = native_sync_schedule.REVISION
SYNC_FAMILIES = (
    "and_and_fetch", "bool_compare_and_swap", "fetch_and_and", "fetch_and_nand",
    "fetch_and_or", "fetch_and_sub", "fetch_and_xor", "lock_release", "lock_test_and_set",
    "nand_and_fetch", "or_and_fetch", "sub_and_fetch", "val_compare_and_swap", "xor_and_fetch",
)
SYNC_REMAINDER = tuple(sorted(["__sync_synchronize"] + [
    f"__sync_{family}{width}" for family in SYNC_FAMILIES for width in ("", "_1", "_2", "_4", "_8")
]))


@dataclass(frozen=True)
class Campaign:
    name: str
    unit: str
    cases: tuple
    configurations: tuple = ()
    runtime: bool = False

    @property
    def tests(self):
        return [f"{self.unit}/{case}.c" for case in self.cases]

    @property
    def release_packet(self):
        return f"cti_regression/{self.name}-inputs.tar"

    def git_packet(self, checkout):
        if self.runtime:
            return native_lno_schedule.git_packet(checkout, cases=self.cases)
        return native_sync_schedule.compile_packet(checkout, self.unit, self.cases, self.configurations)


SYNC = Campaign("regression-sync-remaining-gcc", "Regression/sync", SYNC_REMAINDER,
                ("cti_groups/Regression/sync/tmconfig",))
FRONTEND = Campaign("regression-fe-c-compile-gcc", "Regression/fe", ("bug585_case1", "bug585_case3"), (
    "cti_groups/Regression/fe/Src/bug585_case1.tmconfig", "cti_groups/Regression/fe/Src/bug585_case3.tmconfig",
))
WOPT = Campaign("regression-wopt-compile-gcc", "Regression/wopt", ("bug707",),
                ("cti_groups/Regression/wopt/Src/bug707.tmconfig",))
LNO = Campaign("regression-lno-case1-gcc", "Regression/lno", ("bug15855_case1",), runtime=True)
CAMPAIGNS = {campaign.name: campaign for campaign in (SYNC, FRONTEND, WOPT, LNO)}


def prepare_schedule(store, image, zone, at, *, campaign):
    selected = CAMPAIGNS[campaign]
    return prepare(store, image, zone, at, name=selected.name, tests=selected.tests,
                   packet=lambda: packet_for(ROOT, selected.release_packet, selected.git_packet))


if __name__ == "__main__":
    schedule_cli(__doc__, prepare_schedule, campaigns=CAMPAIGNS)
