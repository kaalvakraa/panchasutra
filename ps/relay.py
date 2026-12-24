"""The daily email's relay client (v0.3 part 6): the owner's Google Apps Script (tools/daily-email/Code.gs) emails at
most one end-of-day summary per trading day. Standard library only (tools/daily_precheck.py runs it before anything
is installed).

    POST JSON {token, kind, date, source, ...} to the relay URL. kind: check | status | summary | test.
    Apps Script answers a POST with a redirect to script.googleusercontent.com: the POST has already run by then, and
    the JSON reply is read with a GET of the redirect.

30 s timeout; network errors are retried twice with a back-off; a bad token is never retried. The URL and the token
never appear in a log line, an error or a URL query (the token travels in the POST body only).
"""
import json
import os
import time
import urllib.error
import urllib.request

TIMEOUT = 30
RETRIES = 2


class RelayError(Exception):
    """kind: 'bad_token' (never retried), 'unreachable', or the relay's own error word."""
    def __init__(self, kind, text=""):
        super().__init__(f"relay: {kind}" + (f" ({text})" if text else ""))
        self.kind = kind


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a, **k):
        return None                                 # read the Location ourselves, as a GET


def _open(req, timeout):
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        return opener.open(req, timeout=timeout)
    except urllib.error.HTTPError as e:
        if e.code in (301, 302, 303, 307, 308):
            return e                                # its headers carry the Location
        raise


class Relay:
    def __init__(self, url, token, source="pc", calendar=None, sleep=time.sleep):
        if not url or not token:
            raise RelayError("not_set", "no relay URL or token")
        self._url, self._token, self.source = url, token, source
        self.calendar = calendar or (lambda: {})    # {"holidays": [...], "special": {...}}, sent with every request
        self.sleep = sleep

    def __repr__(self):                             # never the URL or the token
        return f"Relay(source={self.source!r})"

    def _post(self, body):
        data = json.dumps(body).encode()
        last = None
        for attempt in range(RETRIES + 1):
            try:
                req = urllib.request.Request(self._url, data=data, method="POST", headers={"Content-Type": "application/json"})
                r = _open(req, TIMEOUT)
                loc = r.headers.get("Location") if getattr(r, "status", getattr(r, "code", 200)) in (301, 302, 303, 307, 308) else None
                raw = urllib.request.urlopen(urllib.request.Request(loc, method="GET"), timeout=TIMEOUT).read() if loc else r.read()
                out = json.loads(raw.decode() or "{}")
                if not out.get("ok", False):
                    err = out.get("error") or "failed"
                    raise RelayError(err, str(out.get("detail") or "")[:120])
                return out
            except RelayError:
                raise                               # the relay answered: bad_token, busy... not a network problem
            except (urllib.error.URLError, OSError, ValueError) as e:
                last = e
                if attempt < RETRIES:
                    self.sleep(2 * (attempt + 1))
        raise RelayError("unreachable", type(last).__name__ if last else "")

    def _req(self, kind, date, **extra):
        cal = {}
        try:
            cal = self.calendar() or {}
        except Exception:
            pass
        return self._post({"token": self._token, "kind": kind, "date": date, "source": self.source,
                           "run_id": os.environ.get("GITHUB_RUN_ID", ""), **cal, **extra})

    def check(self, date):
        return self._req("check", date)

    def status(self, date, stage, note="", coverage=""):
        return self._req("status", date, stage=stage, note=note, coverage=coverage)

    def summary(self, date, report, force=False):
        return self._req("summary", date, subject=report["subject"], text=report["text"], html=report.get("html", ""),
                         attachments=report.get("attachments", []), inline=report.get("inline", []),
                         partial=bool(report.get("partial")), force=bool(force))

    def test(self, date, subject="Panchasutra test email", text="The relay works."):
        return self._req("test", date, subject=subject, text=text)


def from_env(source="cloud", calendar=None):
    """The cloud job's relay (GitHub secrets PS_RELAY_URL and PS_RELAY_TOKEN), or None when not set."""
    url, token = os.environ.get("PS_RELAY_URL", ""), os.environ.get("PS_RELAY_TOKEN", "")
    return Relay(url, token, source, calendar) if url and token else None
