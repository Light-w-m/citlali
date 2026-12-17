"""Local quiet hours and one-shot greetings based on session idle time."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Greeting:
    sticker: str
    title: str
    text: str


def welcome(hour):
    if not 7 <= hour < 23:
        return Greeting('wake', '唔……回来啦？', '小声点，夜深啦。')
    if hour < 11:
        return Greeting('wake', '早呀，回来啦！', '今天也一起加油吧。')
    if hour < 18:
        return Greeting('hello', '你回来啦！', '我才没一直等你呢。')
    return Greeting('wink', '晚上好呀。', '回来陪我看会儿书？')


class DailyRoutine:
    AWAY_AFTER = 20 * 60
    WELCOME_INTERVAL = 60 * 60

    def __init__(self):
        self.night = False
        self.last_welcome = float('-inf')
        self.reset_presence()

    @property
    def quiet(self):
        return self.night or self.away

    def reset_presence(self):
        self.idle_since = None
        self.away = False

    def sample(self, now, hour, idle, *, available):
        """Use a monotonic clock for intervals. Wall time only selects the mood."""
        night = not 7 <= hour < 23
        changed = self.night != night
        self.night = night
        if idle is None:
            self.reset_presence()
            return None

        # Never count time before launch or spent in a fullscreen application.
        # Compare input times so a return between polls or after sleep counts.
        if self.idle_since is None:
            self.idle_since = now
        last_input = now - idle
        returned = idle < 3 and last_input - self.idle_since >= self.AWAY_AFTER
        self.idle_since = max(self.idle_since, last_input)
        self.away = idle >= self.AWAY_AFTER
        if not available:
            return None  # Consume the event even when user interaction takes priority.
        if returned:
            if now - self.last_welcome < self.WELCOME_INTERVAL:
                return None
            self.last_welcome = now
            return welcome(hour)
        if changed and idle < 60:
            if night:
                return Greeting('sleep', '夜深啦……', '我会小声一点的。')
            return Greeting('wake', '早上好！', '睡得还好吗？')
        return None
