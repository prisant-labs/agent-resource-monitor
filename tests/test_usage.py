import unittest

from agent_resource_monitor import usage as U
from agent_resource_monitor.machine import Gpu

from .helpers import BOOT, NOW, SECOND, proc, reading, table


def before(procs, gpu=None, gpu_ok=True, **kw):
    r = reading(procs, **kw)
    return U.Previous(run=1, wall_ft=r.wall_ft, awake=r.awake, boot=r.boot, idle=r.idle, total=r.total, gpu_ok=gpu_ok,
                      cpu={p: (v["start"], v["cpu"]) for p, v in procs.items()}, gpu=gpu or {})


class Cpu(unittest.TestCase):

    def test_average_over_the_interval_as_a_share_of_the_whole_machine(self):
        # 300 s on 10 processors is 3,000 s of CPU time. 600 s of it is 20 percent.
        prev = before(table(proc(200, 100, "a.exe", cpu=50 * SECOND)))
        now = reading(table(proc(200, 100, "a.exe", cpu=650 * SECOND)), at_s=300, idle=2100 * SECOND, total=3000 * SECOND)
        u = U.measure(now, prev, 5)
        self.assertAlmostEqual(u.cpu([200]), 20)
        self.assertAlmostEqual(u.machine_cpu, 30)
        self.assertAlmostEqual(u.unowned_cpu, 10)

    def test_a_new_process_counts_from_zero_and_a_reused_number_is_a_new_process(self):
        prev = before(table(proc(200, 100, "a.exe", cpu=900 * SECOND)))
        reused = proc(200, 100, "b.exe", cpu=300 * SECOND, start=NOW + 10 * SECOND)
        self.assertAlmostEqual(U.measure(reading(table(reused), at_s=300), prev, 5).cpu([200]), 10)

    def test_an_old_process_seen_for_the_first_time_adds_nothing(self):
        old = proc(200, 100, "a.exe", 9, cpu=900 * SECOND)
        self.assertEqual(U.measure(reading(table(old), at_s=300), before(table()), 5).cpu([200]), 0)

    def test_sleep_does_not_dilute_the_average(self):
        # Eight hours pass on the wall clock and 300 s on the awake clock.
        prev = before(table(proc(200, 100, "a.exe")))
        now = reading(table(proc(200, 100, "a.exe", cpu=600 * SECOND)), at_s=8 * 3600, awake_s=300)
        self.assertAlmostEqual(U.measure(now, prev, 5).cpu([200]), 20)


class Baseline(unittest.TestCase):

    def unknown(self, now, prev, minutes=5):
        u = U.measure(now, prev, minutes)
        self.assertEqual((u.cpu([100]), u.gpu([100]), u.machine_cpu, u.machine_gpu), (None,) * 4)

    def test_first_run_reboot_clock_back_and_long_gap_are_unknown_not_zero(self):
        prev = before(table())
        self.unknown(reading(table()), None)
        # The second boot is 5 minutes further on its own awake clock, so only the boot differs.
        self.unknown(reading(table(), at_s=300, boot=BOOT + SECOND), prev)
        self.unknown(reading(table(), at_s=-60, awake_s=300), prev)
        self.unknown(reading(table(), at_s=21 * 60), prev)

    def test_a_long_interval_setting_raises_the_gap_limit(self):
        self.assertIsNotNone(U.elapsed(reading(table(), at_s=61 * 60), before(table()), 30))


class GpuUse(unittest.TestCase):
    P = proc(200, 100, "a.exe")
    Q = proc(201, 100, "b.exe")

    def measure(self, now, then=None, gpu_ok=True, now_ok=True):
        start = {200: self.P["start"], 201: self.Q["start"]}
        gpu = {k: (start.get(k[0], 0), v * SECOND) for k, v in (then or {}).items()}
        prev = before(table(self.P, self.Q), gpu=gpu, gpu_ok=gpu_ok)
        return U.measure(reading(table(self.P, self.Q), at_s=300, gpu=Gpu(
            ok=now_ok, engines={k: v * SECOND for k, v in now.items()})), prev, 5)

    def test_an_owner_shows_its_busiest_engine_summed_over_its_processes(self):
        u = self.measure({(200, "3d"): 130, (201, "3d"): 30, (200, "copy"): 15}, {(200, "3d"): 100})
        self.assertAlmostEqual(u.gpu([200, 201]), 20)
        self.assertAlmostEqual(u.machine_gpu, 20)
        self.assertEqual(u.gpu([100]), 0)

    def test_a_counter_that_restarted_or_first_appeared_counts_from_zero(self):
        u = self.measure({(200, "3d"): 30, (201, "3d"): 60}, {(200, "3d"): 100})
        self.assertAlmostEqual(u.gpu([200]), 10)
        self.assertAlmostEqual(u.gpu([201]), 20)

    def test_a_failed_read_on_either_side_is_unknown(self):
        for ok in ({"gpu_ok": False}, {"now_ok": False}):
            u = self.measure({(200, "3d"): 5000}, **ok)
            self.assertIsNone(u.gpu([200]))
            self.assertIsNone(u.machine_gpu)
            self.assertIsNotNone(u.cpu([200]))


if __name__ == "__main__":
    unittest.main()
