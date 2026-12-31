import datetime as dt, unittest
from app.schedule import Schedule, around

D = lambda d, h, m=0: dt.datetime(2026, 12, d, h, m)  # 31 December 2026 is a Thursday


class ScheduleTest(unittest.TestCase):
    def test_due_times(self):
        for s, now, want in (
            (Schedule(), D(31, 12), (None, None)),
            (Schedule(freq="daily", time="02:00"), D(30, 1), (D(29, 2), D(30, 2))),
            (Schedule(freq="daily", time="02:00"), D(30, 2), (D(30, 2), D(31, 2))),
            (Schedule(freq="hourly", every=6), D(30, 13), (D(30, 12), D(30, 18))),
            (Schedule(freq="weekly", time="23:30", days=[3]), D(31, 12), (D(24, 23, 30), D(31, 23, 30))),
            (Schedule(freq="weekly", time="01:00", days=[0, 3]), D(29, 12), (D(28, 1), D(31, 1)))):
            self.assertEqual(around(s, now), want, s)
