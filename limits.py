"""Per-IP limits and the monthly bandwidth cap, stored in Upstash Redis."""
import hashlib, hmac, json, os, threading, time, urllib.request
from datetime import datetime, timedelta, timezone

IST = timezone(timedelta(hours=5, minutes=30))
FILES_PER_DAY = int(os.getenv("FILES_PER_DAY", "2"))
MONTHLY_CAP = int(os.getenv("MONTHLY_CAP_MB", "4000")) * 1024 * 1024
DAY = 86400

URL = os.getenv("UPSTASH_REDIS_REST_URL", "").rstrip("/")
TOKEN = os.getenv("UPSTASH_REDIS_REST_TOKEN", "")
ON_RENDER = bool(os.getenv("RENDER"))

# take one file slot; returns 0 when none is left
RESERVE = """local n = tonumber(redis.call('GET', KEYS[1]) or '0')
if n >= tonumber(ARGV[1]) then return 0 end
n = redis.call('INCR', KEYS[1])
if n == 1 or n >= tonumber(ARGV[1]) then redis.call('EXPIRE', KEYS[1], ARGV[2]) end
return n"""
RELEASE = """local n = tonumber(redis.call('GET', KEYS[1]) or '0')
if n > 0 then return redis.call('DECR', KEYS[1]) end
return 0"""
HIT = """local n = redis.call('INCR', KEYS[1])
if n == 1 then redis.call('EXPIRE', KEYS[1], ARGV[1]) end
return n"""


class StoreError(Exception):
    pass


class Upstash:
    def cmd(self, *args):
        req = urllib.request.Request(
            URL, data=json.dumps([str(a) for a in args]).encode(),
            headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return json.load(r)["result"]
        except Exception as e:
            raise StoreError(str(e))


class Memory:
    """For local testing only. Counts are lost on restart."""
    def __init__(self):
        self.d, self.lock = {}, threading.Lock()

    def _get(self, k):
        v = self.d.get(k)
        if v and v[1] and v[1] < time.time():
            del self.d[k]
            v = None
        return v or [0, 0]

    def cmd(self, op, *a):
        with self.lock:
            if op == "GET":
                return self._get(a[0])[0] or None
            if op == "TTL":
                v = self._get(a[0])
                return int(v[1] - time.time()) if v[1] else -2
            if op == "INCRBY":
                v = self._get(a[0])
                self.d[a[0]] = [v[0] + int(a[1]), v[1]]
                return self.d[a[0]][0]
            if op == "EXPIRE":
                v = self._get(a[0])
                self.d[a[0]] = [v[0], time.time() + int(a[1])]
                return 1
            script, key, args = a[0], a[2], a[3:]
            n, exp = self._get(key)
            if script == RESERVE:
                if n >= int(args[0]):
                    return 0
                n += 1
                if n == 1 or n >= int(args[0]):
                    exp = time.time() + int(args[1])
            elif script == RELEASE:
                n = max(0, n - 1)
            else:
                n += 1
                if n == 1:
                    exp = time.time() + int(args[0])
            self.d[key] = [n, exp]
            return n


if URL and TOKEN:
    store = Upstash()
elif ON_RENDER:
    class Missing:
        def cmd(self, *a):
            raise StoreError("Upstash variables are not set")
    store = Missing()
else:
    store = Memory()


def ip_key(ip):
    secret = os.getenv("SECRET_KEY", "dev").encode()
    return hmac.new(secret, ip.encode(), hashlib.sha256).hexdigest()[:24]


def hit(name, ip, ttl):
    return int(store.cmd("EVAL", HIT, 1, f"{name}:{ip_key(ip)}", ttl))


def count(name, ip):
    return int(store.cmd("GET", f"{name}:{ip_key(ip)}") or 0)


def seconds_left(name, ip):
    return max(0, int(store.cmd("TTL", f"{name}:{ip_key(ip)}")))


def reserve_file(ip):
    return int(store.cmd("EVAL", RESERVE, 1, f"files:{ip_key(ip)}", FILES_PER_DAY, DAY)) > 0


def release_file(ip):
    store.cmd("EVAL", RELEASE, 1, f"files:{ip_key(ip)}")


def files_left(ip):
    return max(0, FILES_PER_DAY - count("files", ip))


def _month():
    return "bytes:" + datetime.now(IST).strftime("%Y-%m")


def month_used():
    return int(store.cmd("GET", _month()) or 0)


def add_bytes(n):
    store.cmd("INCRBY", _month(), n)
    store.cmd("EXPIRE", _month(), 40 * DAY)
