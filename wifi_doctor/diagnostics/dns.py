"""DNS resolution time and reliability for the system resolver(s) and public references.

Three query classes per resolver:
- first:    first lookup of popular names (may or may not be in the resolver cache)
- cached:   repeated lookups of the same names (answer is cached at the resolver)
- uncached: random never-before-seen names (forces full recursion; NXDOMAIN is a
            valid answer). This measures the resolver's upstream path.
"""

from __future__ import annotations

import secrets
from concurrent.futures import ThreadPoolExecutor

from ..collectors.dig import DigResult, dig_command, parse_dig
from ..core import stats
from ..core.config import Profile
from ..core.models import ModuleResult, NetworkContext
from ..core.runner import Runner

UNCACHED_ZONES = ("example.com", "example.net", "example.org")


class DnsDiagnostic:
    name = "dns"
    description = "DNS response time (cached / uncached) and failure rate per resolver"

    def _query(self, runner: Runner, server: str, name: str) -> DigResult:
        r = runner.run(dig_command(server, name), timeout=6)
        if r.error:
            return DigResult(server, name, None, None, error=r.error)
        return parse_dig(r.stdout, server, name)

    def _resolver(self, runner: Runner, server: str, profile: Profile) -> dict[str, list[DigResult]]:
        out: dict[str, list[DigResult]] = {"first": [], "cached": [], "uncached": []}
        for rnd in range(profile.dns_rounds):
            for d in profile.dns_domains:
                out["first" if rnd == 0 else "cached"].append(self._query(runner, server, d))
        for i in range(profile.dns_uncached_queries):
            zone = UNCACHED_ZONES[i % len(UNCACHED_ZONES)]
            out["uncached"].append(self._query(runner, server, f"wd-{secrets.token_hex(6)}.{zone}"))
        return out

    def run(self, ctx: NetworkContext, runner: Runner, profile: Profile) -> ModuleResult:
        res = ModuleResult(self.name)
        system = list(ctx.dns_servers)
        resolvers = system + [s for s in profile.dns_public_resolvers if s not in system]
        if not resolvers:
            res.unavailable("dns_cached_median_ms", "no DNS servers configured", source="scutil --dns")
            return res.finish()
        with ThreadPoolExecutor(max_workers=len(resolvers)) as pool:
            results = dict(zip(resolvers, pool.map(lambda s: self._resolver(runner, s, profile), resolvers)))
        for server, classes in results.items():
            role = "system" if server in system else "public reference"
            all_q = [q for qs in classes.values() for q in qs]
            failures = [q for q in all_q if not q.ok]
            res.add("dns_failure_pct", 100.0 * len(failures) / len(all_q), "%", source="dig", target=server,
                    n=len(all_q), detail=f"{role}; {len(failures)} of {len(all_q)} queries failed")
            for cls, qs in classes.items():
                times = [q.query_ms for q in qs if q.ok and q.query_ms is not None]
                metric = f"dns_{cls}_median_ms"
                if times:
                    res.add(metric, stats.median(times), "ms", source="dig", target=server, samples=times,
                            detail=role)
                    res.add(f"dns_{cls}_p90_ms", stats.percentile(times, 90), "ms", source="dig", target=server,
                            n=len(times), detail=role)
                else:
                    res.unavailable(metric, "no successful queries", source="dig", target=server, unit="ms")
        res.facts["system_resolvers"] = system
        res.facts["resolvers"] = resolvers
        res.notes.append("dig reports server response time only; it excludes macOS's own resolver cache.")
        return res.finish()
