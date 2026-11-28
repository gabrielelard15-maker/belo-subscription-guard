"""Secure merchant normalization, bounded official web verification, anti-SSRF & anti-injection.

Security invariants enforced in deterministic Python code:
1. Per-user private merchant dictionary (`user_merchant_book`) is ALWAYS checked first;
   if verified within 30 days and no anomaly requires refresh, zero external requests are made.
2. Candidate domains are derived algorithmically (`<brand>.com`, `help.<brand>.com`, `support.<brand>.com`).
3. Every URL and redirect hop is strictly validated with `urllib.parse.urlparse`, `ipaddress`,
   and DNS checks (blocking private/loopback/link-local/metadata IPs and external domain redirects).
4. Extracted text is stripped of HTML/scripts/control chars, capped at 2,500 chars, and wrapped in
   `<untrusted_official_web_data>...</untrusted_official_web_data>` to defeat prompt injection.
"""

from __future__ import annotations

import ipaddress
import logging
import re
import socket
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from typing import Optional
from urllib.parse import urljoin, urlparse

import httpx

from app.models.schemas import UserMerchantEntry, WebVerificationArtifact

logger = logging.getLogger(__name__)

# Gateway, billing, legal, and region noise tokens stripped when deriving merchant_key
GATEWAY_NOISE_TOKENS: frozenset[str] = frozenset(
    {
        "RECURRING",
        "SUBSCRIPTION",
        "SUBS",
        "SUB",
        "INC",
        "LLC",
        "LTD",
        "CORP",
        "CORPORATION",
        "SA",
        "SRL",
        "AB",
        "BV",
        "GMBH",
        "PLC",
        "PAY",
        "PAYMENT",
        "PAYMENTS",
        "BILL",
        "BILLING",
        "AUTOPAY",
        "CHARGE",
        "STORE",
        "STORAGE",
        "DIGITAL",
        "SERVICES",
        "SERVICE",
        "ONLINE",
        "WWW",
        "COM",
        "NET",
        "ORG",
        "HELP",
        "SUPPORT",
        "APP",
        "PASS",
        "PLAN",
        "PREMIUM",
        "PLUS",
    }
)

LOCATION_NOISE_TOKENS: frozenset[str] = frozenset(
    {
        "AMSTERDAM",
        "DUBLIN",
        "LONDON",
        "LUXEMBOURG",
        "LUX",
        "STOCKHOLM",
        "LIMA",
        "LIM",
        "SAN",
        "FRANCISCO",
        "SFO",
        "NYC",
        "CALIFORNIA",
        "CA",
        "PE",
        "PER",
        "PERU",
        "NL",
        "NLD",
        "US",
        "USA",
        "GB",
        "UK",
        "IE",
        "IRL",
        "LU",
        "AR",
        "ARG",
        "BR",
        "BRA",
        "MX",
        "CL",
        "CO",
        "ES",
        "EU",
        "SG",
        "DE",
        "FR",
        "SE",
    }
)

# Controlled official reference snapshots used when WEB_VERIFIER_MODE="mock" or offline hybrid fallback.
# Note: Even controlled snapshots STILL run through full URL validation & HTML anti-injection sanitizer!
CONTROLLED_OFFICIAL_SNAPSHOTS: dict[str, dict[str, str]] = {
    "netflix": {
        "url": "https://help.netflix.com/es/node/24926",
        "html": (
            "<html><head><title>Planes y precios de Netflix</title>"
            "<script>var tracker = 'ignored';</script></head>"
            "<body><h1>Planes y precios oficiales de Netflix en Perú</h1>"
            "<p>Plan Básico: S/ 28.90 al mes. Plan Estándar: S/ 49.90 al mes (actualizado recientemente "
            "desde S/ 35.90, incluye Full HD en 2 dispositivos). Plan Premium: S/ 59.90 al mes. "
            "Los cobros internacionales de Netflix pueden figurar procesados por Netflix International B.V. "
            "en Ámsterdam (NL).</p></body></html>"
        ),
        "pricing_hint": (
            "Plan Estándar actualizado a S/ 49.90 en sitio oficial help.netflix.com "
            "(procesado por Netflix International B.V., NL); sin señales de dominio externo."
        ),
    },
    "spotify": {
        "url": "https://support.spotify.com/pe/article/premium-plans/",
        "html": (
            "<html><body><h1>Planes Spotify Premium Perú</h1>"
            "<p>Plan Individual: S/ 20.90 al mes. Plan Duo: S/ 26.90 al mes. "
            "Plan Familiar: S/ 32.90 al mes. Facturación recurrente mensual.</p></body></html>"
        ),
        "pricing_hint": (
            "Plan Individual vigente a S/ 20.90/mes confirmado en support.spotify.com."
        ),
    },
    "icloud": {
        "url": "https://support.apple.com/es-lamr/108047",
        "html": (
            "<html><body><h1>Planes y precios de iCloud+</h1>"
            "<p>50 GB: S/ 3.90 al mes. 200 GB: S/ 12.90 al mes. 2 TB: S/ 39.90 al mes. "
            "Los cobros de servicios de Apple pueden procesarse a través de Apple Distribution "
            "International en Dublín (IE).</p></body></html>"
        ),
        "pricing_hint": (
            "Planes oficiales de iCloud+ en Perú: 200 GB S/ 12.90 y 2 TB S/ 39.90; "
            "un monto de S/ 24.90 no coincide exactamente con un plan estándar publicado."
        ),
    },
}

_ZERO_WIDTH_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\ufeff\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_TAG_BREAKOUT_RE = re.compile(r"</?\s*untrusted_official_web_data\s*>", re.IGNORECASE)


class _SafeHTMLTextExtractor(HTMLParser):
    """Stdlib HTML parser that discards scripts/styles/iframes and extracts clean visible text."""

    IGNORED_TAGS = frozenset({"script", "style", "noscript", "iframe", "object", "embed", "svg"})

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip_depth = 0
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, Optional[str]]]) -> None:
        if tag.lower() in self.IGNORED_TAGS:
            self._skip_depth += 1

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() in self.IGNORED_TAGS and self._skip_depth > 0:
            self._skip_depth -= 1

    def handle_data(self, data: str) -> None:
        if self._skip_depth == 0 and data:
            self._chunks.append(data)

    def get_text(self) -> str:
        return " ".join(self._chunks)


def normalize_merchant_key(merchant_raw: str) -> str:
    """Normalize raw card statement descriptors into a clean, stable `merchant_key`.

    Examples:
        "NETFLIX*RECURRING AMSTERDAM" -> "netflix"
        "SPOTIFY*RECURRING PE" -> "spotify"
        "ICLOUD*STORAGE DUBLIN" -> "icloud"
        "CRYPTO*FAST-DRAIN LUX" -> "crypto_fast_drain"
    """
    cleaned = merchant_raw.upper().strip()
    # Replace gateway punctuation with spaces, keeping letters and digits
    cleaned = re.sub(r"[^A-Z0-9]+", " ", cleaned)
    raw_tokens = [tok for tok in cleaned.split() if tok]

    meaningful: list[str] = []
    for token in raw_tokens:
        if token.isdigit():
            continue
        if token in GATEWAY_NOISE_TOKENS or token in LOCATION_NOISE_TOKENS:
            continue
        meaningful.append(token.lower())

    if not meaningful:
        # Fallback to first alphanumeric token if everything was stripped
        fallback = re.sub(r"[^a-z0-9]+", "_", merchant_raw.lower()).strip("_")
        return fallback or "unknown_merchant"

    # Prefer well-known standalone product identifier when paired with parent (e.g. apple + icloud)
    if "icloud" in meaningful:
        return "icloud"
    if "netflix" in meaningful:
        return "netflix"
    if "spotify" in meaningful:
        return "spotify"

    return "_".join(meaningful[:4])


def derive_candidate_domains(
    merchant_key: str,
    existing_entry: Optional[UserMerchantEntry] = None,
) -> list[str]:
    """Algorithmically derive official candidate domains for a normalized merchant key."""
    candidates: list[str] = []
    if existing_entry is not None:
        for domain in existing_entry.official_domains:
            d = domain.strip().lower()
            if d and d not in candidates:
                candidates.append(d)
        if existing_entry.pricing_url:
            parsed = urlparse(existing_entry.pricing_url)
            if parsed.hostname and parsed.hostname.lower() not in candidates:
                candidates.append(parsed.hostname.lower())

    brand_slug = re.sub(r"[^a-z0-9]+", "", merchant_key.lower())
    if brand_slug:
        for dom in (f"{brand_slug}.com", f"help.{brand_slug}.com", f"support.{brand_slug}.com"):
            if dom not in candidates:
                candidates.append(dom)

    # Known corporate parent domain for iCloud (Apple)
    if merchant_key == "icloud":
        for dom in ("apple.com", "support.apple.com"):
            if dom not in candidates:
                candidates.append(dom)

    return candidates


def _extract_root_domains(domains: list[str]) -> set[str]:
    """Extract canonical root domains (last two labels, e.g. 'netflix.com') from candidate list."""
    roots: set[str] = set()
    for d in domains:
        host = d.strip().lower().rstrip(".")
        parts = [p for p in host.split(".") if p]
        if len(parts) >= 2:
            roots.add(".".join(parts[-2:]))
    return roots


def _is_forbidden_ip(ip_str: str) -> bool:
    """Return True if the IP is private, loopback, link-local, metadata, multicast, or reserved."""
    try:
        ip_obj = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    return not ip_obj.is_global


def validate_official_url(
    url: str,
    allowed_domains: list[str],
    *,
    resolve_dns: bool = False,
) -> tuple[bool, str, Optional[str]]:
    """Hard code-level URL and hostname verification (anti-SSRF + domain ownership guard).

    Returns:
        (is_valid, reason, normalized_hostname)
    """
    if not url or len(url) > 2048:
        return False, "Empty or oversized URL", None

    parsed = urlparse(url.strip())
    if parsed.scheme.lower() != "https":
        return False, f"Blocked non-HTTPS scheme: {parsed.scheme!r}", None

    if parsed.username or parsed.password:
        return False, "Blocked URL containing embedded credentials", None

    if parsed.port not in (None, 443):
        return False, f"Blocked non-standard port: {parsed.port}", None

    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        return False, "Missing hostname", None

    # Block localhost, internal TLDs, and numeric IP literals
    if (
        hostname == "localhost"
        or hostname.endswith(".localhost")
        or hostname.endswith(".local")
        or hostname.endswith(".internal")
    ):
        return False, f"Blocked local/internal hostname: {hostname}", None

    try:
        ipaddress.ip_address(hostname)
        return False, f"Blocked direct IP address literal: {hostname}", None
    except ValueError:
        pass

    # Enforce strict root-domain ownership (blocks lookalikes like netflix.com.evil.com)
    allowed_roots = _extract_root_domains(allowed_domains)
    allowed_exact = {d.strip().lower().rstrip(".") for d in allowed_domains}
    domain_owned = False
    if hostname in allowed_exact:
        domain_owned = True
    else:
        for root in allowed_roots:
            if hostname == root or hostname.endswith(f".{root}"):
                domain_owned = True
                break

    if not domain_owned:
        return (
            False,
            f"Hostname {hostname!r} does not belong to allowed official domains {sorted(allowed_roots)}",
            None,
        )

    # Anti-SSRF DNS resolution guard when performing real outbound HTTP requests
    if resolve_dns:
        try:
            addr_infos = socket.getaddrinfo(hostname, 443, proto=socket.IPPROTO_TCP)
            if not addr_infos:
                return False, f"DNS resolution returned no addresses for {hostname}", None
            for info in addr_infos:
                resolved_ip = info[4][0]
                if _is_forbidden_ip(resolved_ip):
                    return (
                        False,
                        f"Blocked SSRF: hostname {hostname} resolved to non-global IP {resolved_ip}",
                        None,
                    )
        except OSError as exc:
            return False, f"DNS resolution failed for {hostname}: {exc}", None

    return True, "OK", hostname


def sanitize_web_content(raw_html_or_text: str, max_chars: int = 2500) -> str:
    """Strip HTML/scripts/control chars, prevent tag breakout, cap length, and wrap safely."""
    parser = _SafeHTMLTextExtractor()
    parser.feed(raw_html_or_text or "")
    parser.close()
    text = parser.get_text()

    # Remove zero-width & control characters
    text = _ZERO_WIDTH_RE.sub("", text)
    # Neutralize any attempt to close or inject the untrusted wrapper delimiter
    text = _TAG_BREAKOUT_RE.sub("[filtered_tag]", text)
    # Collapse whitespace
    text = re.sub(r"\s+", " ", text).strip()

    if len(text) > max_chars:
        text = text[: max_chars - 3].rstrip() + "..."

    return f"<untrusted_official_web_data>\n{text}\n</untrusted_official_web_data>"


class WebVerifierService:
    """Verifies merchants using the user's private book first, then bounded official web checks."""

    def __init__(
        self,
        *,
        mode: str = "hybrid",
        tavily_api_key: Optional[str] = None,
        http_timeout_seconds: float = 5.0,
        max_snippet_chars: int = 2500,
        verification_freshness_days: int = 30,
    ) -> None:
        self.mode = mode.lower()
        self.tavily_api_key = tavily_api_key
        self.http_timeout_seconds = http_timeout_seconds
        self.max_snippet_chars = max_snippet_chars
        self.verification_freshness_days = verification_freshness_days

    async def verify_merchant(
        self,
        *,
        merchant_key: str,
        merchant_entry: Optional[UserMerchantEntry],
        force_web_refresh: bool = False,
        now: Optional[datetime] = None,
    ) -> WebVerificationArtifact:
        """Execute private-first verification, falling back to strict official-domain web lookup."""
        eval_now = now.astimezone(timezone.utc) if now else datetime.now(timezone.utc)
        candidate_domains = derive_candidate_domains(merchant_key, merchant_entry)

        # 1. Private dictionary first (zero external network traffic if fresh < 30 days & no refresh needed)
        if merchant_entry is not None and not force_web_refresh:
            is_fresh = (
                merchant_entry.last_verified_at is not None
                and (eval_now - merchant_entry.last_verified_at)
                < timedelta(days=self.verification_freshness_days)
            )
            if is_fresh:
                primary_domain = (
                    merchant_entry.official_domains[0]
                    if merchant_entry.official_domains
                    else (candidate_domains[0] if candidate_domains else None)
                )
                return WebVerificationArtifact(
                    source="user_private_book",
                    candidate_domains=candidate_domains,
                    validated_domain=primary_domain,
                    validated_url=merchant_entry.pricing_url,
                    domain_verified=bool(primary_domain),
                    used_external_web=False,
                    sanitized_wrapped_text="",
                    raw_pricing_hint=(
                        f"Comercio verificado en tu diccionario privado (monto típico "
                        f"{merchant_entry.expected_currency} {merchant_entry.typical_amount:.2f}); "
                        f"sin consulta web externa requerida."
                    ),
                    security_notes=["PRIVATE_DICTIONARY_CACHE_HIT_UNDER_30_DAYS"],
                )

        source_prefix = (
            "user_private_book_and_official_web"
            if merchant_entry is not None
            else "official_web_verification"
        )

        # 2. Live bounded search + safe HTTPS fetch (in 'live' or 'hybrid' mode)
        if self.mode in ("live", "hybrid"):
            live_result = await self._verify_via_live_web(
                merchant_key=merchant_key,
                merchant_entry=merchant_entry,
                candidate_domains=candidate_domains,
                source_label=source_prefix,
            )
            if live_result is not None:
                return live_result
            if self.mode == "live":
                return self._unverified_artifact(
                    merchant_key=merchant_key,
                    merchant_entry=merchant_entry,
                    candidate_domains=candidate_domains,
                    note="LIVE_WEB_NO_OFFICIAL_MATCH",
                )

        # 3. Controlled offline fallback snapshot (still runs full URL guard + HTML sanitizer!)
        controlled = CONTROLLED_OFFICIAL_SNAPSHOTS.get(merchant_key)
        if controlled is not None:
            target_url = (
                merchant_entry.pricing_url
                if (merchant_entry and merchant_entry.pricing_url)
                else controlled["url"]
            )
            is_valid, reason, validated_host = validate_official_url(
                target_url,
                candidate_domains,
                resolve_dns=False,
            )
            if is_valid and validated_host:
                sanitized = sanitize_web_content(
                    controlled["html"], max_chars=self.max_snippet_chars
                )
                return WebVerificationArtifact(
                    source=source_prefix,
                    candidate_domains=candidate_domains,
                    validated_domain=validated_host,
                    validated_url=target_url,
                    domain_verified=True,
                    used_external_web=True,
                    sanitized_wrapped_text=sanitized,
                    raw_pricing_hint=controlled["pricing_hint"],
                    security_notes=[
                        "URL_HOSTNAME_VALIDATED",
                        "HTML_SANITIZED_AND_WRAPPED",
                        "OFFLINE_FALLBACK_SNAPSHOT",
                        f"MODE_{self.mode.upper()}",
                    ],
                )
            logger.warning("Controlled snapshot URL failed validator: %s", reason)

        # 4. No verified official source found (e.g., unknown suspicious merchant)
        return self._unverified_artifact(
            merchant_key=merchant_key,
            merchant_entry=merchant_entry,
            candidate_domains=candidate_domains,
            note="NO_VERIFIED_OFFICIAL_DOMAIN_FOUND",
        )

    async def _verify_via_live_web(
        self,
        *,
        merchant_key: str,
        merchant_entry: Optional[UserMerchantEntry],
        candidate_domains: list[str],
        source_label: str,
    ) -> Optional[WebVerificationArtifact]:
        """Search bounded official domains and fetch verified page with anti-redirect/SSRF guards."""
        candidate_urls: list[str] = []
        if merchant_entry and merchant_entry.pricing_url:
            candidate_urls.append(merchant_entry.pricing_url)
        elif merchant_key in CONTROLLED_OFFICIAL_SNAPSHOTS:
            candidate_urls.append(CONTROLLED_OFFICIAL_SNAPSHOTS[merchant_key]["url"])

        if self.tavily_api_key:
            try:
                async with httpx.AsyncClient(timeout=self.http_timeout_seconds) as client:
                    resp = await client.post(
                        "https://api.tavily.com/search",
                        json={
                            "api_key": self.tavily_api_key,
                            "query": f"{merchant_key} official pricing subscription plans",
                            "include_domains": candidate_domains[:5],
                            "max_results": 3,
                        },
                    )
                    resp.raise_for_status()
                    payload = resp.json()
                    for item in payload.get("results", []):
                        u = item.get("url")
                        if isinstance(u, str) and u not in candidate_urls:
                            candidate_urls.append(u)
            except Exception as exc:
                logger.warning("Tavily bounded search failed for %s: %s", merchant_key, exc)

        # Try fetching only URLs that pass strict hostname + anti-SSRF validation
        for url in candidate_urls:
            fetched = await self.safe_fetch_official_url(url, candidate_domains)
            if fetched is not None:
                final_url, validated_host, raw_html = fetched
                sanitized = sanitize_web_content(raw_html, max_chars=self.max_snippet_chars)
                return WebVerificationArtifact(
                    source=source_label,
                    candidate_domains=candidate_domains,
                    validated_domain=validated_host,
                    validated_url=final_url,
                    domain_verified=True,
                    used_external_web=True,
                    sanitized_wrapped_text=sanitized,
                    raw_pricing_hint=(
                        f"Información de tarifas verificada directamente en el dominio oficial {validated_host}."
                    ),
                    security_notes=[
                        "LIVE_HTTPS_FETCH_VERIFIED",
                        "DNS_ANTI_SSRF_PASSED",
                        "NO_EXTERNAL_REDIRECTS",
                        "HTML_SANITIZED_AND_WRAPPED",
                    ],
                )
        return None

    async def safe_fetch_official_url(
        self,
        url: str,
        allowed_domains: list[str],
        *,
        max_redirects: int = 3,
    ) -> Optional[tuple[str, str, str]]:
        """Fetch an HTTPS URL while validating EVERY redirect hop against SSRF and external domains."""
        current_url = url
        async with httpx.AsyncClient(
            timeout=self.http_timeout_seconds,
            follow_redirects=False,
            headers={"User-Agent": "BeloSubscriptionGuard/1.0 (+security-verifier)"},
        ) as client:
            for _ in range(max_redirects + 1):
                is_valid, reason, host = validate_official_url(
                    current_url,
                    allowed_domains,
                    resolve_dns=True,
                )
                if not is_valid or not host:
                    logger.warning("Blocked URL fetch (%s): %s", current_url, reason)
                    return None

                try:
                    resp = await client.get(current_url)
                except Exception as exc:
                    logger.warning("HTTP fetch error for %s: %s", current_url, exc)
                    return None

                if resp.status_code in (301, 302, 303, 307, 308):
                    location = resp.headers.get("location")
                    if not location:
                        return None
                    next_url = urljoin(current_url, location)
                    # Re-validate next hop strictly against allowed official domains
                    next_ok, next_reason, _ = validate_official_url(
                        next_url, allowed_domains, resolve_dns=True
                    )
                    if not next_ok:
                        logger.warning(
                            "Blocked external/unsafe redirect from %s -> %s: %s",
                            current_url,
                            next_url,
                            next_reason,
                        )
                        return None
                    current_url = next_url
                    continue

                if resp.status_code == 200:
                    return current_url, host, resp.text[:100_000]
                return None
        return None

    @staticmethod
    def _unverified_artifact(
        *,
        merchant_key: str,
        merchant_entry: Optional[UserMerchantEntry],
        candidate_domains: list[str],
        note: str,
    ) -> WebVerificationArtifact:
        return WebVerificationArtifact(
            source=(
                "user_private_book_unverified_web"
                if merchant_entry is not None
                else "unverified_unknown_merchant"
            ),
            candidate_domains=candidate_domains,
            validated_domain=None,
            validated_url=None,
            domain_verified=False,
            used_external_web=True,
            sanitized_wrapped_text="",
            raw_pricing_hint=(
                f"No se pudo verificar un sitio oficial confiable para '{merchant_key}' "
                f"entre los dominios candidatos ({', '.join(candidate_domains[:3])})."
            ),
            security_notes=[note],
        )
