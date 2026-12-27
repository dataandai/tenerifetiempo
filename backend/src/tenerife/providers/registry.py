"""Which adapter reads a stored response. The receipt and its work decide, never a message."""

from collections.abc import Mapping

from tenerife.providers import aemet, air, cabildo, metar
from tenerife.providers.base import Adapter, UnknownAdapter

ADAPTERS: dict[tuple[str, str], Adapter] = {
    (adapter.provider, adapter.version): adapter
    for adapter in (cabildo.V1, aemet.V1, metar.V1, metar.V2, air.V1)
}
# Work stored without the name of a version, by provider. Closed list: a new provider
# always writes ``adapter`` into its work. Cabildo still does not, so that the program
# before M5.1a can take over at any time.
WITHOUT_VERSION = {"cabildo": "1"}


def adapter_for(provider: str, work: Mapping[str, object]) -> Adapter:
    """The one adapter for this response, or UnknownAdapter. There is no substitute."""
    version = work["adapter"] if "adapter" in work else WITHOUT_VERSION.get(provider)
    found = ADAPTERS.get((provider, version)) if isinstance(version, str) else None
    if found is None:
        raise UnknownAdapter(f"no adapter for provider {provider!r}, version {version!r}"[:300])
    return found
