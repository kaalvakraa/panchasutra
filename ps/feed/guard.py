"""Paper only: refuse every broker address and stream topic that could place, change or cancel an order, or read
positions, holdings, funds or trade updates. lab/brokers.call and the MQTT client both pass through here, so a
mistake anywhere in the app is stopped before it leaves the computer."""
import re
from urllib.parse import urlparse


class Blocked(PermissionError):
    pass


# words that only appear in trading, portfolio and funds paths of the brokers the app knows
_PATH = re.compile(r"(?:^|[/_.\-])(?:orders?|placeorder|modifyorder|cancelorder|orderbook|tradebook|trades|positions?|"
                   r"holdings?|funds?|margins?|limits|portfolio|gtt|basket|convertposition|exitposition|squareoff)(?:$|[/_.\-?])",
                   re.I)
# addresses that look like the rules above but are market data (kept explicit, so a review sees each one)
_ALLOW = (
    re.compile(r"/marketdata/", re.I),
)
_TOPIC = re.compile(r"^(?:prod/)?updates/|/(?:order|trade|position)s?(?:/|$)", re.I)


def check_url(url):
    path = urlparse(url).path or ""
    if any(a.search(path) for a in _ALLOW):
        return url
    if _PATH.search(path):
        raise Blocked("Panchasutra is paper only: it never calls a broker's order, position or funds address.")
    return url


def check_topic(topic):
    if _TOPIC.search(topic or ""):
        raise Blocked("Panchasutra is paper only: it never subscribes to order or trade updates.")
    return topic
