"""Paper only: refuse every broker address and stream topic that could place, change or cancel an order, or read
positions, holdings, funds or trade updates. lab/brokers.call and the MQTT client both pass through here, so a
mistake anywhere in the app is stopped before it leaves the computer."""
import re
from urllib.parse import unquote, urlparse


class Blocked(PermissionError):
    pass


# words that only appear in trading, portfolio and funds paths of the brokers the app knows. The first pattern matches
# whole words of a path; the second the run-together names some brokers use (PlaceOrderRequest, PositionBook, getRMS).
_PATH = re.compile(r"(?:^|[/_.\-])(?:orders?|placeorder|modifyorder|cancelorder|orderbook|tradebook|trades|positions?|"
                   r"holdings?|funds?|margins?|limits|portfolio|gtt|basket|convertposition|exitposition|squareoff)(?:$|[/_.\-?])",
                   re.I)
_JOINED = re.compile(r"(?:place|modify|cancel|exit|multi|cover|bracket|basket|slice|convert)[a-z]{0,8}(?:order|position)|"
                     r"order(?:book|status|hist|report|request|margin|update)|singleord|singleorder|"
                     r"(?:net|all|get|day|open)?position(?:s|book|net|conversion)|tradebook|trade(?:hist|report|detail)|getholding|allholding|"
                     r"fund(?:limit|summary|s?and)|getrms|rmslimit|margin(?:calc|request|/)|/margin$|/holding$|/limits$", re.I)
# whole hosts and sockets that only carry order or trade updates (a host may end in .trade: api.mstock.trade is mStock's)
_HOST = re.compile(r"(?:^|[.\-])orders?(?:[.\-]|$)", re.I)
_SOCKET = re.compile(r"/(?:trade|order|orders|position|positions)(?:/|$)", re.I)
_TOPIC = re.compile(r"^(?:prod/)?updates/|/(?:order|trade|position)s?(?:/|$)", re.I)


def check_url(url):
    u = urlparse(url)
    path, last = u.path or "", None
    while path != last:                              # %2Forders, and the same encoded twice
        last, path = path, unquote(path)
    path = path.replace("\\", "/")
    bad = (".." in path.split("/") or _PATH.search(path) or _JOINED.search(path) or _HOST.search(u.hostname or "")
           or (u.scheme in ("ws", "wss") and _SOCKET.search(path)))
    if bad:
        raise Blocked("Panchasutra is paper only: it never calls a broker's order, position or funds address.")
    return url


def check_topic(topic):
    if _TOPIC.search(topic or ""):
        raise Blocked("Panchasutra is paper only: it never subscribes to order or trade updates.")
    return topic
