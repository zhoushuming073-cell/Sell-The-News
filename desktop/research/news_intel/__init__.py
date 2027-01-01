"""Public news intelligence contracts and adapter registry."""
from .contracts import NewsEvent, event, wire_json
from .adapters import SourceAdapter, SourceRegistry

__all__ = ["NewsEvent", "SourceAdapter", "SourceRegistry", "event", "wire_json"]
from .runtime import AdapterResult, RuntimeResult, AsyncNewsRuntime, NewsRuntime
from .schedule import NewsScheduler, ScheduledJob

__all__ += ["AdapterResult", "RuntimeResult", "AsyncNewsRuntime", "NewsRuntime", "NewsScheduler", "ScheduledJob"]
from .http import HTTPClient, HTTPResponse, HTTPError, RobotsDenied, InvalidURL, ResponseCache, RateLimiter, RobotsPolicy
__all__ += ["HTTPClient", "HTTPResponse", "HTTPError", "RobotsDenied", "InvalidURL", "ResponseCache", "RateLimiter", "RobotsPolicy"]
from .rss import RSSAtomAdapter, RSSAdapter, AtomAdapter, parse_feed
from .web import SitemapAdapter, WebPageAdapter, parse_sitemap, discover_sitemaps, extract_page
__all__ += ["SitemapAdapter", "WebPageAdapter", "parse_sitemap", "discover_sitemaps", "extract_page"]
from .wire import aggregate
__all__ += ["aggregate"]
from .sec import SECAdapter, SEC_FORMS, parse_submissions, parse_atom
__all__ += ["SECAdapter", "SEC_FORMS", "parse_submissions", "parse_atom"]
from .ir import CompanyIRAdapter, IRAdapter, discover_ir_links
__all__ += ["CompanyIRAdapter", "IRAdapter", "discover_ir_links"]
from .dynamic import DynamicPageAdapter, PlaywrightAdapter
__all__ += ["DynamicPageAdapter", "PlaywrightAdapter"]
from .content import clean_text, extract_text, canonical_url, deduplicate, dedupe_events
from .scoring import score_text, score_event, event_score, aggregate_events
__all__ += ["clean_text", "extract_text", "canonical_url", "deduplicate", "dedupe_events", "score_text", "score_event", "event_score", "aggregate_events"]
from .storage import NewsStore
from .publish import EventPublisher
from .health import SourceHealth, HealthMonitor
from .pipeline import NewsIntelPipeline
__all__ += ["NewsStore", "EventPublisher", "SourceHealth", "HealthMonitor", "NewsIntelPipeline"]
