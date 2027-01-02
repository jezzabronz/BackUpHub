"""When a disk or a quota will be full, if it goes on filling up as it has lately."""
import statistics

DAY = 86400


def days_left(points, limit, least=7):
    """points is [[time, bytes used]], oldest first. Returns days, or None if it cannot be told or it is not filling up.
    The middle of the daily changes is used, so that one big first backup, or one clean-up, does not count for much."""
    last = {}
    for at, used in points:
        last[int(at // DAY)] = used
    days = sorted(last)[-31:]
    if len(days) < least + 1 or not limit:
        return None
    steps = [(last[b] - last[a]) / (b - a) for a, b in zip(days, days[1:])]
    # Backups that run on some days only would have a middle of nothing, so take whichever says it fills up faster.
    pace = max(statistics.median(steps), min(statistics.mean(steps), 3 * statistics.median(sorted(steps)[len(steps) // 2:])))
    if pace <= limit / 100_000:
        return None
    return max(0, (limit - last[days[-1]]) / pace)


def words(days):
    if days is None or days > 3 * 365:
        return None
    return "less than a day" if days < 1 else f"about {round(days)} day{'s' if round(days) != 1 else ''}" if days < 60 else f"about {round(days / 30.4)} months" if days < 700 else "about two years"
